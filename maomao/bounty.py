"""One pass through the live bounty list, with verified travel, combat and loot."""
import re
import time
from contextlib import closing

from .arcane_park import ParkMovement
from .chat.native import SnapshotChanged
from .daily import return_to_town, wait_for_map
from .garden import GardenReader, choose, observe, open_system, require_map, require_page
from .menu_pointer import MODAL_STACK
from .party.pirate import PirateIO
from .windows.desktop import Cancelled, Changed
from .windows.keyboard import virtual_key


REFRESH = re.compile(
    r'==\s*野外BOSS\s*全部刷新\s*==[:：]\s*所有BOSS已在\s*[0-9?？]+\s*道刷新[！!]\s*'
    r'下次刷新時[間间][:：]\s*((?:[01]?[0-9]|2[0-3]):[0-5][0-9])')
LOOT = re.compile(r'已獲得有價值的戰利品\s+道具\s*[1-9][0-9]*\s*個[。.]\s*[（(]\s*其他\s*[）)]')
ROSTER_TITLE = '========== 野外BOSS列表 =========='
INTRO = '你現在想出發消滅'

# In menu ID order, verified from each destination's live monster table.
BOSSES = (
    ('骷髏總司令官', 931050410, 9300471),
    ('精靈教母', 931050411, 9300472),
    ('玩具黑騎士', 931050412, 9300473),
    ('咕咕鐘', 931050413, 9300475),
    ('葛雷金剛', 931050414, 9300476),
    ('仙人長老', 931050415, 9300477),
    ('妖怪蜈蚣', 931050416, 9300478),
    ('黑皮', 931050417, 9300474),
    ('法師的手下', 931050418, 9300470),
    ('妖怪侏儒', 931050419, 9300479),
    ('大師哈維', 931050420, 9300480),
    ('妖怪綿羊', 931050421, 9300481),
    ('半人馬王', 931050422, 9300482),
    ('企鵝皇后', 931050423, 9300483),
    ('墮落的凱雷特', 931050424, 9300487),
)


def refresh_time(text):
    match = REFRESH.fullmatch(text.strip())
    return match[1].zfill(5) if match else None


def roster(state):
    require_page(state, 6, ROSTER_TITLE, feature='赏金 BOSS')
    order = []
    for number, label in state['menu']['options']:
        if 0 <= number < len(BOSSES):
            if label.strip() != BOSSES[number][0] or number in order:
                raise Changed(f'赏金 BOSS 名单中编号 {number} 的名称或位置未确认')
            order.append(number)
    if len(order) != len(BOSSES):
        raise Changed(f'赏金 BOSS 名单只读到 {len(order)}/{len(BOSSES)} 项')
    return order


class BountyRun:
    def __init__(self, reader, report):
        self.reader, self.report = reader, report
        self.character = reader.character_name()

    def wait(self, seconds):
        if self.reader.stop.wait(seconds):
            raise Cancelled()

    def check_scene(self, map_id):
        position = self.reader.position()
        if position['map_id'] != map_id or self.reader.character_name() != self.character:
            raise Changed('赏金 BOSS 期间地图或角色已更换')
        if self.reader.qword(self.reader.base + MODAL_STACK):
            raise Changed('赏金 BOSS 期间出现额外对话，已停止输入')

    def attack(self, map_id):
        self.check_scene(map_id)
        io = PirateIO(self.reader, self.reader, map_id, self.reader.stop, self.report,
                      movement_type=ParkMovement)
        io.tap(virtual_key('f1'), duration=.08)

    def open_roster(self):
        origin = wait_for_map(self.reader, lambda _: True, '未确认赏金 BOSS 起点')
        if self.reader.character_name() != self.character:
            raise Changed('打开赏金名单前角色已更换')
        state = observe(self.reader)
        if state is None or ('萌新專區' not in state['menu']['text']
                             and ROSTER_TITLE not in state['menu']['text']):
            state = open_system(self.reader, state, retry_map=origin)
            state = choose(self.reader, state, 2)
        if state is not None and ROSTER_TITLE not in state['menu']['text']:
            require_page(state, 6, '萌新專區', feature='赏金 BOSS')
            state = choose(self.reader, state, 100, '賞金獵人')
        order = roster(state)
        require_map(self.reader, origin, '打开赏金名单后')
        return state, order

    def enter(self, state, number):
        name, map_id, _ = BOSSES[number]
        prompt = require_page(choose(self.reader, state, number, name), 1, INTRO, feature='赏金 BOSS')
        if ''.join(prompt['menu']['text'].split()).rstrip('？?') != INTRO + name + '嗎':
            raise Changed(f'{name}的出发确认未核对')
        if choose(self.reader, prompt, 6, '是') is not None:
            raise Changed(f'{name}传送后出现额外对话')
        wait_for_map(self.reader, lambda current: current == map_id, f'未确认进入{name}地图 {map_id}')
        self.wait(1.5)

    def chat_cursor(self):
        self.reader.poll()
        if not self.reader.managers:
            raise SnapshotChanged('拾取提示的聊天来源尚未就绪')
        return max(self.reader.managers.values())

    def loot_received(self, cursor):
        return any(row['sequence'] > cursor and not row.get('reset') and row['channel'] == 32
                   and LOOT.fullmatch(row['text'].strip()) for row in self.reader.poll())

    def fight(self, number):
        name, map_id, mob_id = BOSSES[number]
        deadline = time.monotonic() + 35
        loot_deadline = None
        next_attack = 0
        absent = 0
        cursor = None
        received = False
        while time.monotonic() < (loot_deadline or deadline):
            try:
                self.check_scene(map_id)
                mobs = self.reader.mobs(expected_map_id=map_id)['monsters']
                present = any(row['mob_id'] == mob_id for row in mobs)
                if cursor is not None and not received:
                    received = self.loot_received(cursor)
                absent = 0 if present else absent + 1
                if absent >= 3:
                    if cursor is None:
                        return False
                    if received:
                        return True
                    if loot_deadline is None:
                        loot_deadline = time.monotonic() + 35
                        self.report(f'{name}已消失，原地等待宠物拾取有價值的戰利品')
                if present and loot_deadline is None and time.monotonic() >= next_attack:
                    baseline = self.chat_cursor() if cursor is None else cursor
                    self.attack(map_id)
                    cursor = baseline
                    next_attack = time.monotonic() + .5
            except SnapshotChanged:
                absent = 0
            self.wait(.12)
        if loot_deadline is not None:
            raise TimeoutError(f'{name}未确认拾取「有價值的戰利品」，等待宠物超时，本轮停在该地图')
        raise TimeoutError(f'{name}未能确认击杀或地图怪物状态')

    def run(self):
        state, order = self.open_roster()
        picked_up = 0
        for index, number in enumerate(order, start=1):
            name = BOSSES[number][0]
            self.report(f'赏金 BOSS {index}/{len(order)} · {name}')
            self.enter(state, number)
            found = self.fight(number)
            picked_up += found
            self.report(f'{name}：' + ('已拾取有價值的戰利品' if found else '进图未发现 BOSS，跳过'))
            if index < len(order):
                state, _ = self.open_roster()
        final_map = BOSSES[order[-1]][1]
        self.check_scene(final_map)
        self.report('赏金 BOSS 名单已处理完，正在返回主城')
        return_to_town(self.reader, origin=final_map)
        return f'赏金 BOSS 本轮完成 · 已拾取 {picked_up}，无 BOSS {len(order) - picked_up}，已回主城'


def run(game_exe, process, stop, report):
    with closing(GardenReader(game_exe, stop)) as reader:
        if process is not None and reader.process_identity != process:
            raise Changed('收到刷新公告的游戏进程已更换')
        return BountyRun(reader, report).run()
