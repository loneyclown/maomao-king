"""Extract attributable trade and Boss rewards from timestamped chat captures."""
from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime
from os import fstat
import re
import threading

from .boss_reward_pools import RANDOM_REWARD_POOLS


LINE = re.compile(
    r'^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\] \[(采集|历史) #(\d+)\] '
    r'\[([^\]]+)\] (?:\[角色=([^\]]+)\] )?(.*)$')
TRADE = re.compile(
    r'^==沙漠[貿贸]易==[:：]\s*沙漠旅行家【(.+?)】本次跑商之旅[結结][束朿][剌啦了！!\s]*'
    r'[總总]盈利\s*[:：]\s*([+-]?\d[\d,]*)\s*[貨货][幣币]')
GIFT = re.compile(r'^沙漠[貿贸]易\s*[:：]\s*恭喜玩家【(.+?)】.*?[獲获]取了神秘[禮礼]物')
GIFT_ITEM = re.compile(r'^(?:埃[蘇苏](?:武器|防具)|暴君防具|最高黎明[飾饰]品)[隨随][機机]箱子$')
ITEM = re.compile(r'^已[獲获]得\s*(.+?)\s+道具\s*(\d+)\s*[個个]')
BOSS_REWARD = re.compile(r'^【(.+?)】[:：]\s*恭喜你[獲获]得([獨独]有|[額额]外)[獎奖][勵励]')
BOSS_ITEM = re.compile(r'^(.+?)\s*[:：]\s*\{(.+?)\}(?:\s*[xX×]\s*(\d+))?\s*是我[從从]\[BOSS-(.+?)\]中[獲获]得')
BOSS_DAMAGE = re.compile(r'^BOSS-(.+?)[:：]\s*玩家【(.+?)】[對对]BOSS造成的[傷伤]害值[為为]')
LOGIN_NOTICE = re.compile(r'^上[線线]提醒[:：]\s*<([^>]+)>')
MARSHAL_DRAGON_KILL = re.compile(
    r'^挑戰-元帥巨龍[:：]\s*由\s*<([^>]+)>\s*組成的攻堅隊成功擊殺'
    r'<元帥巨龍\((傑德元帥|阿朱爾元帥|史嘉雷元帥)\)>')
MARSHAL_DRAGON_DAMAGE = re.compile(r'^挑戰-元帥巨龍[:：]\s*玩家【([^】]+)】對BOSS造成的總傷害值為')
MARSHAL_DRAGON_ITEM = re.compile(
    r'^(.+?)\s*[:：]\s*\{(.+?)\}(?:\s*[xX×]\s*(\d+))?\s*是我從【極限挑戰】\s*-\s*(.+?)\s*-\s*中獲得')


@dataclass(frozen=True)
class Entry:
    time: datetime
    sequence: int
    channel: str
    owner: str | None
    text: str
    history: bool = False


def parse_entry(line, *, include_history=False):
    match = LINE.match(line)
    if match:
        timestamp, kind, sequence, channel, owner, text = match.groups()
        if kind == '采集' or include_history:
            return Entry(datetime.fromisoformat(timestamp), int(sequence), channel, owner, text, kind == '历史')
    return None


def nearby(entries, index, *, span=48, seconds=6):
    origin = entries[index]
    previous = origin
    for pos in range(index + 1, len(entries)):
        row = entries[pos]
        if (row.sequence <= previous.sequence or row.sequence - origin.sequence > span
                or abs((row.time - origin.time).total_seconds()) > seconds):
            break
        yield row
        previous = row


def loot(row):
    match = ITEM.match(row.text) if row.channel == '道具／收益提示' else None
    return (match[1], int(match[2])) if match else None


def trade_totals(entries, name):
    tokens = trips = unknown = 0
    gifts = Counter()
    for index, row in enumerate(entries):
        end = TRADE.match(row.text) if row.channel == '类型 1' else None
        if not end or end[1] != name:
            continue
        tokens += int(end[2].replace(',', ''))
        trips += 1
        items = Counter()
        for after in nearby(entries, index, span=12):
            if TRADE.match(after.text) or BOSS_REWARD.match(after.text):
                break
            notice = GIFT.match(after.text) if after.channel == '公告／任务' else None
            if notice and notice[1] == name:
                gifts.update(items)
                unknown += not items
                break
            item = loot(after)
            if item and GIFT_ITEM.fullmatch(item[0]) and (not after.owner or after.owner == name):
                items[item[0]] += item[1]
    return dict(tokens=tokens, trips=trips, gifts=dict(gifts), unknown_gifts=unknown)


def boss_name(name):
    if name.startswith('黛米安★'):
        return '戴' + name[1:]
    return re.sub(r'^[歐欧][啦拉]{2}(?=★)', '歐啦啦', name)


def boss_drop(row, name):
    award = BOSS_ITEM.match(row.text) if row.channel == '物品广播' else None
    if award and award[1].strip() == name:
        return boss_name(award[4]), award[2], int(award[3] or 1)
    return None


def boss_entries(entries):
    live = None
    history = []
    for row in entries:
        if row.history:
            if history and row.sequence <= history[-1].sequence:
                history.clear()
            history.append(row)
            continue
        if (history and live and live.owner and live.owner == row.owner and live.time.date() == row.time.date()
                and len(history) == row.sequence - history[0].sequence
                and all(h.sequence == history[0].sequence + i and live.time <= h.time <= row.time
                        and h.owner in (None, row.owner) for i, h in enumerate(history))):
            if (history[0].sequence == live.sequence + 1 and len(history) <= 48
                    and (row.time - live.time).total_seconds() <= 60):
                yield from (replace(h, owner=row.owner) for h in history)
            elif history[0].sequence in (0, 1) and row.sequence <= live.sequence:
                # The new session's first messages identify who logged in before any rewards.
                login_names = set()
                first_login = None
                for i, h in enumerate(history):
                    if h.channel == '挂机提示' and (login := LOGIN_NOTICE.match(h.text)):
                        login_names.add(login[1])
                        if first_login is None:
                            first_login = i
                if login_names == {row.owner}:
                    yield from (replace(h, owner=row.owner) for h in history[first_login:])
        history.clear()
        yield row
        live = row


def boss_reward_evidence(entries, index, name, boss):
    row = entries[index]
    for prior in reversed(entries[max(0, index - 2):index]):
        if (prior.history == row.history and prior.owner == name
                and 0 < row.sequence - prior.sequence <= 2 and prior.channel == '公告／任务'
                and (damage := BOSS_DAMAGE.match(prior.text))
                and boss_name(damage[1]) == boss and damage[2] == name):
            return row.sequence, prior.text
    return None


def marshal_dragon_totals(entries, name):
    bosses = {}
    for index, row in enumerate(entries):
        if row.channel != '公告／任务' or row.owner not in (None, name):
            continue
        kill = MARSHAL_DRAGON_KILL.match(row.text)
        if not kill or name not in re.split(r'[\s、,，]+', kill[1].strip()):
            continue
        stage = kill[2]
        if stage in bosses:
            continue
        items, broadcast = Counter(), Counter()
        detail = bosses[stage] = dict(name=f'元帥巨龍({stage})', kills=1, items=items)
        neighbors = iter(nearby(entries, index))
        damage_row = next(neighbors, None)
        if (damage_row is None or damage_row.sequence != row.sequence + 1
                or damage_row.history != row.history or damage_row.owner != name
                or damage_row.channel != '公告／任务' or not (damage := MARSHAL_DRAGON_DAMAGE.match(damage_row.text))
                or damage[1] != name):
            continue
        previous = damage_row.sequence
        for neighbor in neighbors:
            if neighbor.sequence != previous + 1 or neighbor.history != row.history or neighbor.owner != name:
                break
            previous = neighbor.sequence
            if gain := loot(neighbor):
                items[gain[0]] += gain[1]
            elif (neighbor.channel == '物品广播' and (award := MARSHAL_DRAGON_ITEM.match(neighbor.text))
                  and award[1].strip() == name and award[4] == stage):
                broadcast[award[2]] += int(award[3] or 1)
            else:
                break
        if key_items := items & broadcast:
            detail['key_items'] = key_items
    return list(bosses.values())


def boss_totals(entries, name):
    bosses = {}
    claims = []
    seen = set()
    for index, row in enumerate(entries):
        header = BOSS_REWARD.match(row.text) if row.channel == '挂机提示' else None
        if not header or not header[2].endswith('有') or row.owner != name:
            continue
        boss = boss_name(header[1])
        evidence = boss_reward_evidence(entries, index, name, boss)
        if not row.history and evidence:
            seen.add(evidence)
        claims.append((index, row, boss, evidence))

    for index, row, boss, evidence in claims:
        if row.history:
            if not evidence or evidence in seen:
                continue
            seen.add(evidence)
        detail = bosses.setdefault(boss, dict(name=boss, kills=0, items=Counter()))
        detail['kills'] += 1

        items, random_items, broadcast = Counter(), Counter(), Counter()
        pool = RANDOM_REWARD_POOLS.get(boss, ())
        extra = False
        for neighbor in nearby(entries, index):
            if neighbor.history and not row.history:
                continue
            if (row.history and not neighbor.history) or (neighbor.owner and neighbor.owner != name):
                break
            follow = BOSS_REWARD.match(neighbor.text) if neighbor.channel == '挂机提示' else None
            if (follow and neighbor.owner == name and boss_name(follow[1]) == boss
                    and follow[2].endswith('外') and not extra):
                extra = True
                continue
            if neighbor.owner == name and (gain := loot(neighbor)):
                items[gain[0]] += gain[1]
                if extra and gain[0] in pool:
                    random_items[gain[0]] += gain[1]
                continue
            award = boss_drop(neighbor, name)
            if award and award[0] == boss:
                broadcast[award[1]] += award[2]
                continue
            break
        detail['items'].update(items)
        if key_items := random_items | (items & broadcast):
            detail.setdefault('key_items', Counter()).update(key_items)
    return [*bosses.values(), *marshal_dragon_totals(entries, name)]


class RewardLog:
    """Index today's captures and cache attributable rewards by character."""
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.day = self.file_id = None
        self.offset = 0
        self.entries = []
        self.cached = {}

    def read(self, name, day, *, rebuild=False):
        with self.lock:
            try:
                stream = self.path.open('rb')
            except FileNotFoundError:
                if rebuild:
                    raise ValueError('还没有聊天日志可同步') from None
                return trade_totals((), name), [], 0
            with stream:
                stat = fstat(stream.fileno())
                file_id = stat.st_dev, stat.st_ino
                reset = rebuild or (self.day, self.file_id) != (day, file_id) or stat.st_size < self.offset
                offset = 0 if reset else self.offset
                entries = []
                prefix = f'[{day} '.encode()
                stream.seek(offset)
                for line in stream:
                    if not line.endswith(b'\n'):
                        break
                    offset += len(line)
                    if line.startswith(prefix):
                        row = parse_entry(line.decode('utf-8', errors='replace').rstrip('\r\n'), include_history=True)
                        if row:
                            entries.append(row)
                if reset:
                    self.day, self.file_id = day, file_id
                    self.entries.clear()
                self.offset = offset
                self.entries.extend(entries)
                if reset or entries:
                    self.cached.clear()
            if name not in self.cached:
                bosses = boss_totals(list(boss_entries(self.entries)), name)
                key_drops = sum(sum(boss.get('key_items', {}).values()) for boss in bosses)
                live = [row for row in self.entries if not row.history]
                self.cached[name] = trade_totals(live, name), bosses, key_drops
            return self.cached[name]
