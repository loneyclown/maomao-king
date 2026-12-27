"""Extreme Park ticket, Boss fight and Boss positioning tasks."""
from dataclasses import dataclass
from pathlib import Path
import re
import struct

import numpy as np
from PIL import Image

from .arcane_park import HANDBOOK_OPTIONS, LOBBY, ORIGINS, ParkDaily, ParkRoute, park_session
from .chat.native import SnapshotChanged
from .garden import observe
from .guard.mobs import MOB_IDENTITY, MOB_VTABLE, MOB_X, MOB_Y, read_mob_table
from .guard.native import protected_int
from .menu_pointer import MODAL_STACK
from .party.movement import enter_portal
from .windows.desktop import Changed
from .windows.keyboard import virtual_key


SCRIPT_ID = 'daily/extreme-park'
LABEL = '极限公园·打 Boss'
LOCATE_SCRIPT_ID = 'daily/extreme-park-locate'
LOCATE_LABEL = '极限公园·定位 Boss'
TICKET_SCRIPT_ID = 'daily/extreme-park-ticket'
TICKET_LABEL = '极限公园·打门票'
TICKET_ITEM_ID = 4001692
ARENA, RETURN_MAP = 951000300, 951000400
ALTAR_X, EXIT_X, GROUND_Y = 1631, 2087, -1761
RETURN_EXIT_X, RETURN_GROUND_Y = -725, -81
TICKET_STAGES = (
    (954107000, 1339, -586),
    (954107100, 1419, 110),
    (954107200, 1508, -202, -439),
    (954107300, 2126, 109),
    (954107400, 2288, 109, -102),
    (954107500, 1023, -143),
)
BOSS_MARKERS = ((1631, -1768), (1917, -546), (1834, -2728), (-1059, -2642),
                (-1023, -1705), (-772, -841), (4285, -1112), (4398, -2134), (4210, -2656))
BOSS_SPAWNS = {(x, y - 40): (x, y) for x, y in BOSS_MARKERS}
ASSETS = Path(__file__).parent / 'party' / 'assets'


def is_ticket_menu(menu):
    return ('極限公園介紹' in menu['text']
            and (20, '<進入極限公園>') in menu['options']
            and any(number == 0 and text.startswith('第1階段：海邊岩石地帶')
                    for number, text in menu['options']))


def ticket_count(menu):
    match = re.search(r'高級怪物公園入場券\s*持有：<(\d+)>', menu['text'])
    if '極限公園介紹' not in menu['text'] or not match:
        raise Changed('未确认极限公园入场券持有量')
    return int(match[1])


def verify_handbook(menu):
    if (menu['options'] != HANDBOOK_OPTIONS
            or not re.search(r'^★\s*每\s*日\s*手\s*冊\s*★', menu['text'])):
        raise Changed('未确认游戏备忘的《每日手冊》')
    row = re.search(r'(?<!\S)極限公園\s+(已完成|未完成)(?:\s*\(\s*(\d+)\s*/\s*(\d+)\s*\))?',
                    menu['text'])
    if not row or row[1] != '已完成' or (row[2], row[3]) not in ((None, None), ('1', '1')):
        raise Changed('已走右侧光门，但《每日手冊》未确认极限公园完成')


def load_asset(name):
    with Image.open(ASSETS / name) as image:
        return np.array(image.convert('RGB'))


@dataclass(frozen=True)
class BossTarget:
    address: int
    ident: int
    spawn: tuple

    def position(self, reader):
        def identity():
            return struct.unpack('<I', reader.read(self.address + MOB_IDENTITY, 4))[0]

        if reader.qword(self.address) != reader.base + MOB_VTABLE or identity() != self.ident:
            raise SnapshotChanged('Boss 实体已变化')
        x = protected_int(reader, self.address + MOB_X, 'Boss X')
        y = protected_int(reader, self.address + MOB_Y, 'Boss Y')
        if identity() != self.ident or not (-2250 <= x <= 5500 and -3250 <= y <= 180):
            raise SnapshotChanged('Boss 坐标正在变化')
        return x, y


def read_boss_spawn(reader):
    """Match a live entity to the field's boss-only spawn markers."""
    # shortcut: this is the verified arena's spawn field, not a moving entity's position.
    if reader.position()['map_id'] != ARENA:
        raise Changed('极限公园已换图')
    def describe(mob, object_id):
        spawn = struct.unpack('<2i', reader.read(mob + 0xE08, 8))
        if spawn in BOSS_SPAWNS:
            return BossTarget(mob, object_id, BOSS_SPAWNS[spawn])
        return None

    found = [target for target in read_mob_table(reader, describe) if target is not None]
    if reader.position()['map_id'] != ARENA:
        raise SnapshotChanged('读取期间极限公园已换图')
    return found[0] if len(found) == 1 else None


class ExtremeView:
    def __init__(self, executor):
        self.executor = executor
        self.icon = load_asset('extreme-boss-hud.png').astype(np.int16)
        self.counters = load_asset('extreme-complete-hud.png').astype(np.int16)

    def hud(self):
        picture = self.executor.screenshot().crop((600, 12, 1280, 92))
        return np.array(picture.resize((340, 40)))

    def complete(self, hud):
        current = hud[9:32, 12:315].astype(np.int16)
        # Compare the stamped text in every card. The four monster species can change.
        return all(np.abs(current[:, x:x + 47] - self.counters[:, x:x + 47]).mean() < 20
                   for x in (21, 96, 171, 244))

    def boss(self, hud):
        if np.abs(hud[10:26, 20:36].astype(np.int16) - self.icon).mean() >= 26:
            return None
        r, g, b = hud[10:13, 68:306].astype(np.int16).transpose(2, 0, 1)
        return float(((r > 115) & (r > 1.6 * g) & (r > 1.6 * b)).mean())

class ExtremeDaily(ParkDaily):
    route_type = ParkRoute
    origins = (*ORIGINS, RETURN_MAP)

    def tap(self, key, hold=80):
        self.executor.fixed(dict(kind='keys', keys=[virtual_key(key)], hold_ms=hold))

    def ticket_menu(self, origin):
        if origin not in self.origins:
            raise Changed('请在瓦洛拉、怪物公园大厅或极限公园出口启动')
        if self.menus.qword(self.menus.base + MODAL_STACK):
            state = observe(self.menus)
            if state is not None:
                if self.location() != origin:
                    raise Changed('读取门票菜单时地图已改变')
                current = state['menu']
                if is_ticket_menu(current):
                    return current
                if (current['options'] == HANDBOOK_OPTIONS
                        and re.match(r'★\s*每\s*日\s*手\s*冊\s*★', current['text'])):
                    self.menus.dismiss_list(state)
                    if observe(self.menus, after=current) is not None:
                        raise Changed('关闭《每日手冊》后出现额外对话')
        menu = self.park_menu(origin)
        self.choose(origin, menu, 0, lambda text: text.endswith('進入極限公園'))
        return self.wait_menu(is_ticket_menu, '极限公园菜单', origin, after=menu)

    def ticket_inventory(self, map_id):
        deadline = self.clock() + 2
        while True:
            try:
                if self.location() != map_id:
                    raise Changed('核对门票时地图已改变')
                count = self.reader.item_count(TICKET_ITEM_ID)
                if self.location() != map_id:
                    raise Changed('读取门票期间地图已改变')
                return count
            except SnapshotChanged as error:
                if self.clock() >= deadline:
                    raise Changed(f'未能确认背包门票数量（{error}）') from error
                self.executor.wait(.12)

    def run_ticket(self, completed):
        origin = self.location()
        start = next((index for index, stage in enumerate(TICKET_STAGES) if stage[0] == origin), None)
        resuming = start is not None
        if resuming:
            before = self.ticket_inventory(origin)
            self.report(f'当前持有 {before} 张门票，从海邊岩石地帶第 {start + 1} 关继续')
            self.route.stage(start, stages=TICKET_STAGES, name=TICKET_LABEL, resuming=True)
            start += 1
        else:
            menu = self.ticket_menu(origin)
            before = ticket_count(menu)
            self.report(f'当前持有 {before} 张门票，开始海邊岩石地帶取票')
            self.choose(origin, menu, 0, lambda text: text.startswith('第1階段：海邊岩石地帶'))
            self.wait_map(TICKET_STAGES[0][0], self.origins, '进入海邊岩石地帶')
            start = 0
        for index in range(start, len(TICKET_STAGES)):
            self.route.stage(index, stages=TICKET_STAGES, name=TICKET_LABEL)
        after = self.ticket_inventory(LOBBY) if resuming else ticket_count(self.ticket_menu(LOBBY))
        if after <= before:
            raise Changed(f'取票路线已通关，但门票未增加（{before} → {after} 张）')
        completed(1)
        return f'{TICKET_LABEL}：门票 {before} → {after} 张'

    def enter(self):
        origin = self.location()
        menu = self.ticket_menu(origin)
        if ticket_count(menu) == 0:
            raise Changed('没有极限公园入场券，请先启动「极限公园·打门票」')
        self.executor.screenshot()
        self.choose(origin, menu, 20, lambda text: text == '<進入極限公園>')
        self.wait_map(ARENA, self.origins, '进入极限公园')

    def walk_altar(self):
        flight = self.route.flight
        deadline, stable = self.clock() + 8, 0
        try:
            while self.clock() < deadline:
                pos, state = flight.sample()
                if abs(pos['y'] - GROUND_Y) > 8 or not flight.inactive(state):
                    raise Changed('前往祭坛时角色不在起始平台')
                delta = ALTAR_X - pos['x']
                if abs(delta) <= 22:
                    flight.release()
                    stable += 1
                    if stable == 3:
                        return
                else:
                    stable = 0
                    flight.hold('right' if delta > 0 else 'left')
                self.executor.wait(.05)
        finally:
            flight.release()
        raise TimeoutError('未到达祭坛')

    def fly(self, axis, target, deadline):
        flight = self.route.flight
        try:
            while self.clock() < deadline:
                pos, state = flight.sample()
                if not state['active']:
                    return None
                delta = target - pos[axis]
                if abs(delta) <= 55:
                    return None
                flight.hold(('right' if delta > 0 else 'left') if axis == 'x' else ('down' if delta > 0 else 'up'))
                self.executor.wait(.03)
        finally:
            flight.release()

    def land_near(self, x):
        flight = self.route.flight
        def on_altar_platform(pos, state):
            return 925 <= pos['x'] <= 2140 and abs(pos['y'] - GROUND_Y) <= 8 and flight.inactive(state)
        pos, state = flight.sample()
        if on_altar_platform(pos, state):
            return
        flight.enable_flight()
        finish = self.clock() + 17
        self.fly('x', x, finish)
        self.fly('y', GROUND_Y - 95, finish)
        flight.cancel_flight()
        deadline = self.clock() + 4
        while self.clock() < deadline:
            pos, state = flight.sample()
            if on_altar_platform(pos, state):
                return
            self.executor.wait(.08)
        raise TimeoutError('未确认落回祭坛平台')

    def summon(self):
        self.land_near(ALTAR_X)
        self.walk_altar()
        deadline = self.clock() + 45
        if not self.view.complete(self.view.hud()):
            self.tap('f1')
            self.report('计数需要重新刷满，已按 F1')
        while not self.view.complete(self.view.hud()):
            if self.clock() >= deadline:
                raise TimeoutError('上方四类怪物计数未齐')
            try:
                if self.location() != ARENA:
                    raise Changed('等待击杀计数时已离开极限公园')
            except SnapshotChanged:
                pass
            self.executor.wait(.25)
        self.report('四项计数已满，在祭坛长按 F')
        key = virtual_key('f')
        self.executor.check()
        self.executor.key(key, True)
        try:
            deadline = self.clock() + 14
            last_position = self.clock()
            while self.clock() < deadline:
                self.executor.wait(.15)
                if self.view.boss(self.view.hud()) is not None:
                    self.report('已确认 Boss 血条和逃跑倒计时')
                    return self.clock() + 29
                try:
                    pos = self.reader.position()
                except SnapshotChanged:
                    if self.clock() - last_position > 2:
                        raise Changed('长按 F 时无法确认祭坛位置')
                    continue
                last_position = self.clock()
                if pos['map_id'] != ARENA or abs(pos['x'] - ALTAR_X) > 35 or abs(pos['y'] - GROUND_Y) > 8:
                    raise Changed('长按 F 时离开祭坛')
        finally:
            self.executor.key(key, False)
        raise TimeoutError('持续长按 F 后仍未确认 Boss 出现')

    def fight(self, target, deadline, flight_end):
        flight = self.route.flight
        self.report(f'在实时怪物表确认 Boss 出生点 {target.spawn}')
        try:
            x, y = target.position(self.reader)
        except SnapshotChanged:
            x, y = target.spawn
        self.fly('x', x, min(deadline - 3, flight_end))
        try:
            x, y = target.position(self.reader)
        except SnapshotChanged:
            pass
        self.fly('y', y - 75, min(deadline - 2, flight_end))
        self.fly('x', x, min(deadline - 2, flight_end))
        flight.cancel_flight()
        self.executor.wait(.25)
        attacks, absent, lowest_hp = 0, 0, 1.0
        while self.clock() < deadline:
            hp = self.view.boss(self.view.hud())
            if hp is None:
                absent += 1
                if absent == 3:
                    self.report(f'Boss 血条消失，已按 X {attacks} 次，最低可见血量约 {lowest_hp:.0%}')
                    return attacks > 0 and (lowest_hp < .15 or self.clock() < deadline - 5)
                self.executor.wait(.15)
                continue
            absent = 0
            lowest_hp = min(lowest_hp, hp)
            try:
                pos, _ = flight.sample()
            except Changed:
                if attacks and self.location() == RETURN_MAP:
                    return True
                raise
            try:
                x, y = target.position(self.reader)
            except SnapshotChanged:
                self.executor.wait(.08)
                continue
            dx = x - pos['x']
            if abs(pos['y'] - y) > 130:
                self.executor.wait(.1)
                continue
            direction = 'right' if dx > 0 else 'left'
            if abs(dx) > 195:
                self.tap(direction, 170)
                continue
            if abs(dx) > 22:
                self.tap(direction, 45)
            if attacks == 0:
                self.report(f'按 X 攻击 Boss，站位 ({pos["x"]}, {pos["y"]})，目标 ({x}, {y})')
            self.tap('x', 145)
            attacks += 1
            self.executor.wait(.18)
        self.report(f'逃跑倒计时结束，已按 X {attacks} 次，最低可见血量约 {lowest_hp:.0%}')
        return False

    def find_boss(self):
        deadline = self.clock() + 3
        while self.clock() < deadline:
            try:
                target = read_boss_spawn(self.reader)
            except SnapshotChanged:
                target = None
            if target is not None:
                return target
            self.executor.wait(.12)
        return None

    def locate_boss(self):
        if self.location() != ARENA:
            raise Changed('请在极限公园正场召唤 Boss 后使用「定位BOSS」')
        flight = self.route.flight
        flight.map_id, flight.label = ARENA, LOCATE_LABEL
        self.executor.bind_map(ARENA)
        self.report('正在查找已召唤的 Boss')
        target = self.find_boss()
        if target is None:
            raise Changed('未找到唯一的 Boss，请确认已召唤且仍在场')

        self.report('已找到 Boss，正在飞往目标')
        try:
            flight.enable_flight()
            last_target = self.clock()
            deadline = last_target + 30
            near_since = None
            renewed = False
            while self.clock() < deadline:
                pos, buff = flight.sample()
                try:
                    x, y = target.position(self.reader)
                except SnapshotChanged as error:
                    flight.release()
                    near_since = None
                    if self.clock() - last_target >= 2:
                        raise Changed('无法继续确认 Boss 位置，已松键停止') from error
                    self.executor.wait(.08)
                    continue
                last_target = self.clock()
                if not buff['active']:
                    if renewed or not flight.inactive(buff):
                        raise Changed('飞行背包 BUFF 已结束或来源变化，已松键停止')
                    self.report('飞行 BUFF 已结束，续开后继续定位')
                    flight.enable_flight()
                    renewed = True
                    near_since = None
                    continue

                dx, dy = x - pos['x'], y - 75 - pos['y']
                if abs(dx) > 55:
                    near_since = None
                    flight.hold('right' if dx > 0 else 'left')
                elif abs(dy) > 55:
                    near_since = None
                    flight.hold('down' if dy > 0 else 'up')
                else:
                    flight.release()
                    if near_since is None:
                        near_since = last_target
                    elif last_target - near_since >= .24:
                        if read_boss_spawn(self.reader) != target:
                            raise Changed('到达时未能在当前地图确认同一个 Boss')
                        return f'已飞到 Boss 附近，Boss 坐标 ({x}, {y})'
                self.executor.wait(.05)
            raise TimeoutError('30 秒内未飞到 Boss 附近，已松键停止')
        finally:
            flight.release()

    def clear_arena(self):
        self.route.flight.map_id = ARENA
        self.route.flight.label = LABEL
        self.executor.bind_map(ARENA)
        self.view = ExtremeView(self.executor)
        self.executor.wait(1)
        self.walk_altar()
        for _ in range(4):
            deadline = self.summon()
            found = self.find_boss()
            if found:
                self.route.flight.enable_flight()
                if self.fight(found, deadline, self.clock() + 17):
                    self.report('Boss 战结束，前往祭坛右侧光门')
                    return
            else:
                self.report('本轮未找到唯一的 Boss 出生点')
            self.route.flight.cancel_flight()
            while self.clock() < deadline + 3 and self.view.boss(self.view.hud()) is not None:
                self.executor.wait(.25)
            self.report('本轮未确认 Boss 击杀，返回祭坛等待计数补齐')
        raise TimeoutError('四轮召唤后仍未确认 Boss 击杀')

    def finish(self):
        flight = self.route.flight
        self.executor.wait(1)
        if self.location() == ARENA:
            try:
                self.land_near(EXIT_X - 25)
                enter_portal(flight, EXIT_X, GROUND_Y, flight.inactive, destinations=(RETURN_MAP,), sweep=True)
            except Changed:
                if self.location() != RETURN_MAP:
                    raise
        if self.location() != RETURN_MAP:
            raise Changed('未确认进入极限公园结算出口图')
        flight.map_id = RETURN_MAP
        flight.label = LABEL
        self.executor.bind_map(RETURN_MAP)
        self.report('已到结算出口图，走右侧光门')
        flight.cancel_flight()
        enter_portal(flight, RETURN_EXIT_X, RETURN_GROUND_Y, flight.inactive, destinations=ORIGINS, sweep=True)
        self.executor.wait(1)
        verify_handbook(self.handbook(self.location()))

    def run(self, completed):
        self.enter()
        self.clear_arena()
        self.finish()
        completed(1)
        return f'{LABEL}：右侧光门已退出，《每日手冊》已完成'


def run(game_exe, stop, report, completed):
    with park_session(game_exe, stop, report, ExtremeDaily) as task:
        return task.run(completed)


def run_ticket(game_exe, stop, report, completed):
    with park_session(game_exe, stop, report, ExtremeDaily) as task:
        return task.run_ticket(completed)


def locate_boss(game_exe, stop, report):
    with park_session(game_exe, stop, report, ExtremeDaily) as task:
        return task.locate_boss()
