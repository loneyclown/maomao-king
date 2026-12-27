"""Read verified client notice strings and append a local drop ledger."""
from collections import Counter
from contextlib import contextmanager
import ctypes
from datetime import date, datetime
from pathlib import Path
import re
import struct
import threading

import numpy as np

from .chat.native import ChatReader, MemoryInfo, SnapshotChanged
from .storage import JsonStore
from .windows.control import TaskStop
from .windows.desktop import Cancelled


LINE = re.compile(r'#r#e(\d{4}-\d{2}-\d{2}):#n#k#k玩家#b【([^】\r\n]+)】'
                  r'#k擊殺BOSS#r【([^】\r\n]+)】#k獲得#d#v(\d+)#【#z\4#】')
DISPLAY_PREFIX = re.compile(r'(\d{4}-\d{2}-\d{2}):玩家【([^】\r\n]+)】擊殺BOSS【([^】\r\n]+)】獲得')
DETAIL_PLAYER = re.compile(r'\d{4}-\d{2}-\d{2}:玩家【([^】\r\n]+)】')
FIELDS = ('date', 'player', 'boss', 'item_id')
MARKER = b'#r#e20'
MAX_TEXT = 1024 * 1024
# 与 ChatReader 校验的同一客户端版本：uint32 -> ZXString<char> 名称节点。
ITEM_NAME_VTABLE = 0x7DFD800
RANK_TITLE = '歐洲人排行'
RANK_REWARDS = ('檢視 / 領取獎勵', '檢視獎勵名單')
RANK_ROW = re.compile(r'[0-9]+\s+(.+?)\s+[0-9]+\s*次')


def ranked_players(state):
    if (state is None or state['menu']['dialog_type'] != 6
            or state['menu']['text'].partition('\n')[0].strip() != RANK_TITLE):
        raise ValueError('未确认游戏中的「歐洲人排行」列表')
    players = {}
    for number, label in state['menu']['options']:
        if label in RANK_REWARDS:
            continue
        match = RANK_ROW.fullmatch(label)
        if match is None:
            raise ValueError('排行榜出现未识别的选项，已停止全部读取')
        player = match[1]
        if player in players:
            raise ValueError(f'排行榜角色名不唯一：{player}')
        players[player] = number, label
    if not players:
        raise ValueError('排行榜中没有可读取的玩家')
    return players


def open_drop_ranking(reader):
    from .garden import SYSTEM_IDS, choose, observe, open_system
    from .menu_pointer import MODAL_STACK

    state = observe(reader) if reader.qword(reader.base + MODAL_STACK) else None
    if state is not None and state['menu']['options'] != tuple((number, '') for number in SYSTEM_IDS):
        return state
    state = choose(reader, open_system(reader, state), 19)
    if state is None or '雲遊排行' not in state['menu']['text']:
        raise ValueError('未确认「雲遊排行」菜单')
    return choose(reader, state, 15, '歐洲人出貨排行榜')


def drop_row(stamp, player, boss, item_id):
    date.fromisoformat(stamp)
    if len(player) > 100 or len(boss) > 200 or not 1 <= item_id <= 99999999:
        raise ValueError('掉落记录字段无效')
    return dict(date=stamp, player=player, boss=boss, item_id=item_id)


def parse_list(text):
    rows = []
    for line in text.splitlines():
        match = LINE.fullmatch(line)
        if not match:
            raise ValueError('掉落列表格式不完整，请重新打开游戏中的列表')
        stamp, player, boss, item = match.groups()
        rows.append(drop_row(stamp, player, boss, int(item)))
    if not rows or len({row['player'] for row in rows}) != 1:
        raise ValueError('未找到单个角色的完整掉落列表')
    return rows


def parse_drop_elements(elements, player):
    rows, names, line = [], {}, []
    for element in elements:
        if element['kind'] not in (0, 1):
            raise ValueError('掉落明细包含未适配的元素')
        line.append(element)
        if not element['line_end']:
            continue
        icons = [i for i, part in enumerate(line) if part['kind'] == 1]
        if len(icons) != 1:
            raise ValueError('掉落明细的物品图示不完整')
        icon, = icons
        match = DISPLAY_PREFIX.fullmatch(''.join(part['text'] for part in line[:icon]))
        tail = line[icon+1:]
        annotated = [part for part in tail if part['item_id'] is not None]
        ids = {part['item_id'] for part in annotated}
        name = ''.join(part['text'] for part in annotated)
        if (not match or match[2] != player or len(ids) != 1 or not 1 <= len(name) <= 200
                or name != line[icon]['text'] or ''.join(part['text'] for part in tail) != f'【{name}】'):
            raise ValueError('掉落明细的角色、物品编号或名称不完整')
        item_id, = ids
        if item_id in names and names[item_id] != name:
            raise ValueError('同一编号出现不同的物品名称')
        rows.append(drop_row(*match.groups(), item_id))
        names[item_id] = name
        line.clear()
    if not rows or line:
        raise ValueError('活动掉落明细不完整')
    return dict(rows=rows, names=names)


def read_active_drops(reader, menu, player, known_names):
    elements = reader.read_menu_elements(menu)
    try:
        snapshot = parse_drop_elements(elements, player)
    except ValueError:
        return None
    snapshot['names'] = {item: known_names.get(item, name) for item, name in snapshot['names'].items()}
    return snapshot


def read_string(reader, pointer, maximum):
    header = reader.read(pointer - 16, 16)
    refs, capacity, length = struct.unpack_from('<III', header)
    # 最后四字节是填充，不属于引用计数、容量或长度。
    if not (refs < 65536 and 0 < length <= capacity <= maximum):
        raise ValueError('不是已验证的客户端字符串')
    raw = reader.read(pointer, length + 1)
    if raw[-1:] != b'\0' or b'\0' in raw[:-1]:
        raise ValueError('客户端字符串不完整')
    final = reader.read(pointer - 16, 16 + length + 1)
    if final[:12] != header[:12] or final[16:] != raw:
        raise SnapshotChanged('掉落列表正在更新，请稍后重试')
    return raw


def read_candidate(reader, pointer):
    raw = read_string(reader, pointer, MAX_TEXT)
    references = struct.unpack('<I', reader.read(pointer - 16, 4))[0]
    if not 0 < references < 65536:
        raise ValueError('掉落列表文本已释放，不作为当前列表')
    if not raw.startswith(MARKER):
        raise ValueError('不是掉落列表')
    rows = parse_list(raw[:-1].decode('cp950'))
    return raw, rows


def item_nodes(raw, address, vtable):
    words = np.frombuffer(raw, dtype='<u8', count=len(raw)//8)
    for index in np.flatnonzero(words[:-3] == vtable):
        index = int(index)
        item, pointer = int(words[index+2]), int(words[index+3])
        if 1 <= item <= 99999999 and 0x10000 <= pointer < 0x800000000000:
            yield item, address + index*8, pointer


def resolve_names(reader, nodes, ids):
    names = {}
    for item in ids:
        values = set()
        for node, pointer in nodes.get(item, ()):
            reader.checkpoint()
            try:
                before = reader.read(node, 32)
                vtable, _, current_item, current_pointer = struct.unpack('<4Q', before)
                if (vtable != reader.base + ITEM_NAME_VTABLE or current_item != item
                        or current_pointer != pointer):
                    continue
                raw = read_string(reader, pointer, 2048)
                name = raw[:-1].decode('cp950')
                if (len(name) <= 200 and name.strip() == name and name
                        and not any(ord(c) < 32 for c in name) and '#' not in name
                        and reader.read(node, 32) == before):
                    values.add(name)
            except (ValueError, SnapshotChanged):
                continue
        if len(values) == 1:
            names[item] = values.pop()
    return names


def require_game_exe(game_exe):
    if not isinstance(game_exe, str) or not Path(game_exe).is_file():
        raise ValueError('请先在守护设置中选择游戏 EXE')


def read_list(game_exe, stop, known_ids=(), *, player=None):
    require_game_exe(game_exe)
    reader = ChatReader(game_exe, stop)
    candidates = {}
    nodes = {}
    try:
        address = 0
        while True:
            reader.checkpoint()
            info = MemoryInfo()
            if not reader.api.VirtualQueryEx(reader.handle, address, ctypes.byref(info), ctypes.sizeof(info)):
                break
            begin, end = info.base or 0, (info.base or 0) + info.size
            if end <= address:
                raise RuntimeError('无法枚举游戏内存')
            address = end
            if (info.state != 0x1000 or info.kind != 0x20000 or info.protect & 0x100
                    or info.protect & 255 not in (2, 4, 8, 32, 64, 128)):
                continue
            for position in range(begin, end, 4 * 1024 * 1024):
                reader.checkpoint()
                try:
                    raw = reader.read(position, min(4 * 1024 * 1024 + 32, end-position))
                except SnapshotChanged:
                    continue
                for item, node, pointer in item_nodes(raw, position, reader.base + ITEM_NAME_VTABLE):
                    nodes.setdefault(item, set()).add((node, pointer))
                offset = raw.find(MARKER)
                while offset >= 0:
                    pointer = position + offset
                    try:
                        text, rows = read_candidate(reader, pointer)
                        if player is None or rows[0]['player'] == player:
                            candidates[pointer] = text, rows
                        if len(candidates) > 64:
                            raise RuntimeError('候选列表过多，请重启游戏并只打开要读取的列表')
                    except (ValueError, SnapshotChanged):
                        pass
                    offset = raw.find(MARKER, offset + len(MARKER))
        confirmed = {}
        for pointer, (text, rows) in candidates.items():
            reader.checkpoint()
            try:
                current, _ = read_candidate(reader, pointer)
                if current == text:
                    confirmed[text] = rows
            except (ValueError, SnapshotChanged):
                continue
        if not confirmed:
            raise ValueError('未找到完整掉落列表，请在游戏中打开 BOSS 掉落列表后重试')
        if len(confirmed) != 1:
            raise ValueError('存在多个仍被引用的掉落列表，暂不能确认当前内容；请关闭并重新打开目标列表后再读')
        # shortcut: 未绑定活动 UI 对象；多份仍被引用的不同列表须拒绝，校准窗口链后再消除歧义。
        rows = next(iter(confirmed.values()))
        names = resolve_names(reader, nodes, set(known_ids) | {row['item_id'] for row in rows})
        return dict(rows=rows, names=names)
    finally:
        reader.close()


def validate(document):
    if (not isinstance(document, dict) or document.get('version') != 1
            or not isinstance(document.get('records'), list)):
        raise ValueError('BOSS 掉落台账格式无效')
    for row in document['records']:
        if not isinstance(row, dict):
            raise ValueError('台账记录格式无效')
        for key, limit in (('date', 10), ('player', 100), ('boss', 200), ('captured_at', 40)):
            if not isinstance(row.get(key), str) or not 0 < len(row[key]) <= limit:
                raise ValueError('台账记录字段无效')
        date.fromisoformat(row['date'])
        datetime.fromisoformat(row['captured_at'])
        if type(row.get('item_id')) is not int or not 1 <= row['item_id'] <= 99999999:
            raise ValueError('台账物品编号无效')
        if 'item_name' in row and (not isinstance(row['item_name'], str) or not 1 <= len(row['item_name']) <= 200):
            raise ValueError('台账物品名称无效')
    return document


class BossDropLedger:
    def __init__(self, data, game_exe):
        self.game_exe = game_exe
        self.store = JsonStore(Path(data) / 'boss-drops.json', lambda: dict(version=1, records=[]), validate)
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.closed = False
        self.progress = None

    def load(self):
        return self.store.read()['document']

    @contextmanager
    def _capture_session(self):
        if not self.lock.acquire(blocking=False):
            raise ValueError('正在读取掉落列表，请等待完成')
        try:
            self.stop.clear()
            if self.closed:
                raise ValueError('台账模块已关闭')
            yield
        finally:
            self.lock.release()

    def capture(self):
        from .menu_pointer import MenuReader

        with self._capture_session():
            game_exe = self.game_exe()
            require_game_exe(game_exe)
            saved = self.load()['records']
            names = {row['item_id']: row['item_name'] for row in saved if row.get('item_name')}
            reader = MenuReader(game_exe, self.stop)
            try:
                try:
                    menu = reader.read_menu()
                except SnapshotChanged:
                    menu = None
                match = DETAIL_PLAYER.match(menu['text']) if menu and menu['dialog_type'] == 0 else None
                snapshot = read_active_drops(reader, menu, match[1], names) if match else None
                if snapshot is None:
                    ids = {row['item_id'] for row in saved}
                    snapshot = read_list(game_exe, self.stop, ids, player=match[1] if match else None)
                if match and reader.read_menu() != menu:
                    raise SnapshotChanged('掉落明细在读取期间发生变化，请重新读取')
            except Cancelled:
                raise RuntimeError('读取已取消，未追加记录') from None
            finally:
                reader.close()
            if self.stop.is_set():
                raise RuntimeError('读取已取消，未追加记录')
            return self.append(snapshot['rows'], snapshot['names'])

    @contextmanager
    def _rank_session(self, gate):
        with self._capture_session():
            if not gate.lock.acquire(blocking=False):
                raise ValueError('已有脚本正在操作游戏，请结束后重试')
            try:
                stop = TaskStop(self.stop, gate, gate.epoch)
                if gate.recovering.is_set():
                    raise ValueError('守护正在恢复游戏，请稍后重试')
                yield self.game_exe(), stop
            except Cancelled:
                raise RuntimeError('排行榜读取已取消，已入账的记录已保留') from None
            finally:
                self.progress = None
                gate.lock.release()

    def ranked_roster(self, gate):
        from .garden import GardenReader

        with self._rank_session(gate) as (game_exe, stop):
            reader = GardenReader(game_exe, stop)
            try:
                return list(ranked_players(open_drop_ranking(reader)))
            finally:
                reader.close()

    def capture_all(self, gate):
        with self._rank_session(gate) as (game_exe, stop):
            return self._capture_ranks(game_exe, stop)

    def capture_selected(self, gate, players):
        if not isinstance(players, list) or not players or any(
                not isinstance(player, str) or not 0 < len(player) <= 100 for player in players):
            raise ValueError('请选择至少一个有效角色')
        with self._rank_session(gate) as (game_exe, stop):
            return self._capture_ranks(game_exe, stop, set(players))

    def _capture_ranks(self, game_exe, stop, selected=None):
        from .garden import GardenReader, choose

        saved = self.load()['records']
        ids = {row['item_id'] for row in saved}
        names = {row['item_id']: row['item_name'] for row in saved if row.get('item_name')}
        reader = GardenReader(game_exe, stop)
        completed = 0
        try:
            state = open_drop_ranking(reader)
            roster = ranked_players(state)
            if selected is not None:
                missing = selected.difference(roster)
                if missing:
                    raise ValueError('以下角色已不在排行榜，请重新筛选：' + '、'.join(sorted(missing)))
                roster = [player for player in roster if player in selected]
            totals = dict(read=0, added=0)
            for player in roster:
                self.progress = dict(done=completed, total=len(roster), player=player)
                available = ranked_players(state)
                if player not in available:
                    raise ValueError(f'「{player}」已不在排行榜')
                number, label = available[player]
                detail = choose(reader, state, number, label)
                if (detail is None or detail['menu']['dialog_type'] != 0
                        or not re.match(r'\d{4}-\d{2}-\d{2}:玩家【' + re.escape(player) + '】', detail['menu']['text'])):
                    raise ValueError(f'未确认「{player}」的掉落明细')
                snapshot = read_active_drops(reader, detail['menu'], player, names)
                if snapshot is None:
                    snapshot = read_list(game_exe, stop, ids, player=player)
                if reader.read_buttons() != detail:
                    raise ValueError(f'「{player}」的掉落明细在读取期间发生变化')
                reader.checkpoint()
                result = self.append(snapshot['rows'], snapshot['names'])
                names.update(snapshot['names'])
                ids.update(row['item_id'] for row in snapshot['rows'])
                for key in totals:
                    totals[key] += result[key]
                completed += 1
                state = choose(reader, detail, 1, '确认', timeout=15)
                if state is None and completed < len(roster):
                    # shortcut: 关闭明细后快捷键短暂失效，能读取输入就绪状态后改为检测。
                    if stop.wait(.75):
                        raise Cancelled()
                    state = open_drop_ranking(reader)
            return dict(**totals, players=completed, records=result['records'])
        except (OSError, RuntimeError, ValueError) as error:
            if self.progress is None:
                raise
            raise RuntimeError(f'已更新 {completed}/{len(roster)} 位玩家，处理「{player}」时停止。{error}') from error
        finally:
            reader.close()

    def append(self, rows, names=None):
        names = names or {}
        with self.store.lock:
            saved = self.store.read()
            records = saved['document']['records']
            existing = Counter(tuple(row[key] for key in FIELDS) for row in records)
            seen = Counter()
            added = []
            stamp = datetime.now().astimezone().isoformat(timespec='seconds')
            for row in rows:
                key = tuple(row[field] for field in FIELDS)
                seen[key] += 1
                if seen[key] > existing[key]:
                    added.append(dict(row, captured_at=stamp))
            records.extend(added)
            updated = 0
            for row in records:
                name = names.get(row['item_id'])
                if name and row.get('item_name') != name:
                    row['item_name'] = name
                    updated += 1
            if added or updated:
                self.store.save(saved['document'], saved['revision'])
            return dict(read=len(rows), added=len(added), total=len(records), records=records,
                        unnamed=sum('item_name' not in row for row in rows if row['item_id'] not in names))

    def close(self):
        self.closed = True
        self.stop.set()
