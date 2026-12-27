"""Monster Park daily route through the Road to Extinction."""
from contextlib import ExitStack, closing, contextmanager
import re
import time

from .actions.background import BackgroundMovement, KEY_PREFLIGHT_ERRORS, MovementModalBusy, MovementPositionUnknown
from .actions.background_mouse import BackgroundModalBusy, geometry
from .chat.native import SnapshotChanged
from .daily import TOWN_MAP, is_daily_menu, wait_for_map
from .garden import GardenReader, observe, open_system
from .menu_pointer import MODAL_STACK
from .party.escape import EscapeMap1
from .party.escape_map2 import EscapeMap2
from .party.movement import clear_and_enter_portal, clear_mobs
from .party.pirate import PirateIO
from .party.resources import FieldResources
from .windows.capture import capture_background
from .windows.desktop import Changed
from .windows.keyboard import virtual_key


SCRIPT_ID = 'daily/arcane-park'
JOURNEY_NAME = '消滅的旅途'
LABEL = f'怪物公园·{JOURNEY_NAME}'
ROUNDS = 2
LOBBY = 100030301
ORIGINS = (TOWN_MAP, LOBBY)
# Portal X and the standing Y of the connected foothold underneath.
STAGES = (
    (954070000, 1172, -780),
    (954070100, 1301, -852),
    (954070200, 967, -441),
    (954070300, -32, -388),
    (954070400, 1333, -28),
    (954070500, 1030, 177),
)
JOURNEY_RETURNS = (LOBBY, 951000000)
HANDBOOK_OPTIONS = ((10086, '刷新'), (10088, '領取全部完成獎勵'), (10087, '關閉'))
# shortcut: the Extreme Park HUD crop was calibrated at this client size and DPI.
HUD_BASELINE = dict(width=1920, height=1080, dpi=96)


class ParkMovement(BackgroundMovement):
    allow_inactive_key_workspace = True
    scans = {**BackgroundMovement.scans, 0x28: 0xD0, 0x58: 0x2D, 0x73: 0x3E}
    direction_keys = (*BackgroundMovement.direction_keys, 0x28, 0x46)


class ParkBackgroundExecutor:
    clock = staticmethod(time.monotonic)

    def __init__(self, reader, report, map_id):
        self.reader, self.report = reader, report
        self.expected = (geometry(reader)['hwnd'], *reader.process_identity)
        self.stack = ExitStack()
        self.movement = None
        self.bind_map(map_id)

    def bind_map(self, map_id):
        self.release_all()
        self.io = PirateIO(self.reader, self.reader, map_id, self.reader.stop, self.report,
                           self.clock, movement_type=ParkMovement)
        self.check()

    def check(self):
        self.io.check()
        if geometry(self.reader)['hwnd'] != self.expected[0]:
            raise Changed('后台怪物公园的游戏窗口已更换')

    def wait(self, seconds):
        self.io.pause(seconds)

    def key(self, vk, down):
        try:
            if down:
                self.check()
                if self.movement is None:
                    self.movement = self.stack.enter_context(self.io.motion())
            if self.movement is not None:
                self.movement.key(vk, down)
        except (*KEY_PREFLIGHT_ERRORS, BackgroundModalBusy) as error:
            self.release_all()
            if isinstance(error, BackgroundModalBusy):
                raise MovementModalBusy(str(error)) from error
            raise

    def fixed(self, step):
        try:
            for key in step['keys']:
                self.key(key, True)
            self.wait(step['hold_ms'] / 1000)
        finally:
            self.release_all()

    def release_all(self):
        self.movement = None
        self.stack.close()

    def screenshot(self):
        self.check()
        window = geometry(self.reader)
        if any(window[key] != value for key, value in HUD_BASELINE.items()):
            raise Changed('极限公园计数需要 1920×1080 游戏客户区和 100% 缩放')
        image = capture_background(window['hwnd'], window['width'], window['height'], self.check)
        if geometry(self.reader) != window:
            raise Changed('后台截图期间游戏窗口已变化')
        return image


def handbook_progress(menu):
    if (not re.search(r'^★\s*每\s*日\s*手\s*冊\s*★', menu['text'])
            or menu['options'] != HANDBOOK_OPTIONS):
        raise Changed('未确认游戏备忘的《每日手冊》')
    entries = re.findall(
        r'(?<!\S)怪物公園神秘河\s+(未完成|已完成)\s*(?:\(\s*(\d+)\s*/\s*(\d+)\s*\))?',
        menu['text'])
    if len(entries) != 1:
        raise Changed('每日手冊中未确认唯一的怪物公園神秘河进度')
    status, count, limit = entries[0]
    if status == '已完成' and not count:
        return ROUNDS
    if limit == str(ROUNDS) and (count == str(ROUNDS) or (status == '未完成' and count in ('0', '1'))):
        return int(count)
    raise Changed('每日手冊的怪物公園神秘河次数无法确认')


def handbook_result(menu):
    progress = handbook_progress(menu)
    if progress != ROUNDS:
        raise Changed(f'每日手冊：怪物公園神秘河 {progress}/{ROUNDS}')
    return f'每日手冊：怪物公園神秘河 {progress}/{ROUNDS}'


def is_handbook_directory(menu):
    options = menu['options']
    return (menu['dialog_type'] == 6
            and menu['text'].startswith('楓葉戰士入門說明書')
            and any(line.strip() == '日常手冊' for line in menu['text'].splitlines())
            and tuple(number for number, _ in options) == (111, 1, 2, 112, 4, 5, 10086)
            and options[-1][1] == '受詛咒的魔導書返回:上一頁')


class ParkFlightExpired(Changed):
    """The verified backpack BUFF ended normally before alignment completed."""


class ParkRoute(EscapeMap2):
    upper_floor = None
    fly_from_platform = False
    final_destinations = (LOBBY,)

    def __init__(self, reader, executor, report, clock):
        super().__init__(reader, executor, report, clock)
        self.flight = EscapeMap1(reader, executor, report, clock)
        self.flight_attempts = 0

    def clear(self):
        clear_mobs(self)

    def read_exit_platform(self):
        deadline = self.clock() + 2
        while True:
            self.executor.check()
            try:
                return self.exit_bounds(FieldResources(self.reader))
            except SnapshotChanged as error:
                if self.clock() >= deadline:
                    raise SnapshotChanged(f'{self.label}：无法确认出口平台（{error}）') from error
                self.executor.wait(.1)

    def exit_bounds(self, resources):
        return resources.level_platform(self.map_id, self.portal_x, self.platform_y)

    def on_exit_platform(self, position, bounds):
        left, right = bounds
        return left <= position['x'] <= right and abs(position['y'] - self.platform_y) <= 6

    def on_upper_platform(self, position):
        return position['y'] == self.upper_floor and abs(position['x'] - self.portal_x) <= 30

    def approach_exit(self):
        bounds = self.read_exit_platform()
        flight = self.flight
        position, buff = flight.sample()
        if not self.fly_from_platform and flight.inactive(buff) and (
                self.on_exit_platform(position, bounds) or self.on_upper_platform(position)):
            if self.wait_for_landing(bounds):
                return
        while self.flight_attempts < 3:
            if self.flight_attempts:
                self.report(f'{self.label}：未落在出口平台，重新飞回出口')
            self.flight_attempts += 1
            self.fly_to_exit(bounds)
            if self.wait_for_landing(bounds):
                return
        raise TimeoutError(f'{self.label}：本关已尝试飞往出口 3 次，仍未在出口平台站稳')

    def flying_position(self):
        position, buff = self.flight.sample()
        if buff['active']:
            return position
        if self.flight.inactive(buff):
            raise ParkFlightExpired(f'{self.label}：到达出口前飞行BUFF结束')
        raise Changed(f'{self.label}：飞行来源异常，已松键停止')

    def fly_to_exit(self, bounds):
        flight = self.flight
        deadline = self.clock() + 40
        renewals = preflight_retries = 0
        while self.clock() < deadline:
            try:
                flight.enable_flight()
                self.align_in_flight(bounds, deadline)
                flight.cancel_flight()
                return
            except ParkFlightExpired:
                if renewals >= 2:
                    raise
                renewals += 1
                self.report(f'{self.label}：飞行BUFF已关闭，重新确认后续开（{renewals}/2）')
            except MovementPositionUnknown:
                if preflight_retries >= 2:
                    raise
                preflight_retries += 1
                self.report(f'{self.label}：发键前坐标更新，松键重读（{preflight_retries}/2）')
            finally:
                flight.release()
        raise TimeoutError(f'{self.label}：40秒内未飞到出口平台')

    def align_in_flight(self, bounds, deadline):
        flight = self.flight
        left, right = bounds
        inset = min(25, (right - left) // 2)
        target_x = min(max(self.portal_x, left + inset), right - inset)
        at_height, direction = False, None
        while self.clock() < deadline:
            position = self.flying_position()
            at_height = at_height or position['y'] <= self.platform_y - 20
            offset = target_x - position['x']
            toward = 'right' if offset > 0 else 'left'
            if not at_height:
                flight.hold('up')
            elif abs(offset) <= 100 or (direction is not None and direction != toward):
                x = self.settle_flight_x(deadline)
                while 20 < abs(target_x - x) <= 100:
                    distance = abs(target_x - x)
                    # In the stage-5 background probe, 40–80 ms produced no movement.
                    duration = .32 if distance <= 40 else .45 if distance <= 65 else .60
                    flight.hold('right' if target_x > x else 'left')
                    self.executor.wait(min(duration, max(0, deadline - self.clock())))
                    x = self.settle_flight_x(deadline)
                if abs(target_x - x) <= 20 and left <= x <= right:
                    break
                direction = None
            else:
                direction = toward
                flight.hold(direction)
            self.executor.wait(.04)
        else:
            raise TimeoutError(f'{self.label}：飞行未能在出口上方稳定对齐')

    def settle_flight_x(self, deadline):
        self.flight.release()
        anchor = None
        stable_since = self.clock()
        while self.clock() < deadline:
            x = self.flying_position()['x']
            now = self.clock()
            if anchor is None or abs(x - anchor) > 2:
                anchor, stable_since = x, now
            elif now - stable_since >= .24:
                return x
            self.executor.wait(.04)
        raise TimeoutError(f'{self.label}：松开方向键后未能确认横向停稳')

    def wait_for_landing(self, bounds):
        flight = self.flight
        position = None
        stable = upper = below = 0
        drop_pending = self.upper_floor is not None
        deadline = self.clock() + 8
        while self.clock() < deadline:
            position, buff = flight.sample()
            if not flight.inactive(buff):
                raise Changed(f'{self.label}：落地时飞行状态发生变化')
            stable = stable + 1 if self.on_exit_platform(position, bounds) else 0
            if stable == 3:
                return True
            below = below + 1 if position['y'] > self.platform_y + 8 else 0
            if below == 3:
                break
            # Some exits sit below a platform that catches the first landing.
            if drop_pending:
                upper = upper + 1 if self.on_upper_platform(position) else 0
                if upper == 3:
                    self.executor.fixed(dict(kind='keys', keys=[virtual_key('down'), virtual_key('c')],
                                             hold_ms=80))
                    drop_pending = False
                    deadline = self.clock() + 6
            self.executor.wait(.08)
        last = f'({position["x"]}, {position["y"]})' if position is not None else '未知'
        self.report(f'{self.label}：未在出口平台站稳（最后位置 {last}，出口 {self.portal_x}, {self.platform_y}）')
        return False

    def stage(self, index, *, stages=STAGES, name=JOURNEY_NAME, resuming=False):
        self.flight_attempts = 0
        self.stage_number = index + 1
        self.map_id, self.portal_x, self.platform_y, *upper = stages[index]
        self.upper_floor = upper[0] if upper else None
        self.label = self.flight.label = f'{name} · 第{self.stage_number}关'
        self.flight.map_id = self.map_id
        self.executor.bind_map(self.map_id)
        deadline = self.clock() + 10
        zero_since = None
        while self.clock() < deadline:
            position, count = self.sample()
            if count > 0:
                break
            if resuming and count == 0:
                now = self.clock()
                zero_since = now if zero_since is None else zero_since
                if now - zero_since >= 1.5:
                    break
            else:
                zero_since = None
            self.executor.wait(.12)
        else:
            raise TimeoutError(f'{self.label}：未确认怪物已载入')
        if resuming:
            self.report(f'{self.label}：从当前位置 ({position["x"]}, {position["y"]}) 继续，剩余怪物 {count}')
        destinations = (stages[index + 1][0],) if index + 1 < len(stages) else self.final_destinations
        clear_and_enter_portal(self, approach=self.approach_exit, destinations=destinations, sweep=True,
                               recover_platform=self.approach_exit)


class JourneyRoute(ParkRoute):
    fly_from_platform = True
    final_destinations = JOURNEY_RETURNS

    def exit_bounds(self, resources):
        name = 'final00' if self.map_id == STAGES[-1][0] else 'next00'
        portals = resources.field_value(self.map_id, 'portal')
        matches = [door for door in portals.values() if isinstance(door, dict) and door.get('pn') == name]
        if (len(matches) != 1 or matches[0].get('pt') != 7 or matches[0].get('x') != self.portal_x
                or type(matches[0].get('y')) is not int or abs(matches[0]['y'] - self.platform_y) > 8):
            raise SnapshotChanged(f'{name} 的资源坐标与已采样出口不符')
        return super().exit_bounds(resources)

    def align_in_flight(self, bounds, deadline):
        flight = self.flight
        left, right = bounds
        position = self.flying_position()
        while position['y'] > self.platform_y - 50:
            if self.clock() >= deadline:
                raise TimeoutError(f'{self.label}：未飞到出口上方')
            flight.hold('up')
            self.executor.wait(.03)
            position = self.flying_position()

        x = self.settle_flight_x(deadline)
        while not (left + 25 <= x <= right - 25 and abs(x - self.portal_x) <= 95):
            step = 1 if x < self.portal_x else -1
            direction = 'right' if step == 1 else 'left'
            brake_x = self.portal_x - step * 30
            x = self.flying_position()['x']
            while step * (brake_x - x) > 0:
                if self.clock() >= deadline:
                    raise TimeoutError(f'{self.label}：横飞未到出口平台（最后X={x}，制动X={brake_x}）')
                # A transient sample can release the key. Reasserting the held direction is idempotent.
                flight.hold(direction)
                self.executor.wait(.03)
                x = self.flying_position()['x']
            x = self.settle_flight_x(deadline)


class ParkDaily:
    origins = None
    route_type = JourneyRoute

    def __init__(self, reader, menus, executor, report):
        self.reader, self.menus, self.executor, self.report = reader, menus, executor, report
        self.clock = executor.clock
        self.route = self.route_type(reader, executor, report, self.clock)

    def location(self):
        self.executor.check()
        return self.reader.location()['map_id']

    def wait_entry(self, origin):
        self.wait_map(STAGES[0][0], (origin,), f'进入{JOURNEY_NAME}')

    def wait_map(self, destination, origins, action):
        deadline, previous = self.clock() + 15, None
        while self.clock() < deadline:
            try:
                current = self.location()
            except SnapshotChanged:
                previous = None
            else:
                if current == destination and current == previous:
                    return
                if current != destination and current not in origins:
                    raise Changed(f'{action}时到达意外地图 {current}')
                previous = current
            self.executor.wait(.12)
        raise TimeoutError(f'未确认{action}，未重发选择')

    def wait_menu(self, accepts, name, origin, *, after=None, timeout=6):
        deadline, previous = self.clock() + timeout, None
        while self.clock() < deadline:
            try:
                if self.location() != origin:
                    raise Changed(f'打开{name}时地图改变')
                menu = self.menus.read_menu()
            except SnapshotChanged:
                previous = None
            else:
                if menu == previous and menu != after:
                    if not accepts(menu):
                        raise Changed(f'当前对话不是预期的{name}')
                    return menu
                previous = menu
            self.executor.wait(.12)
        raise TimeoutError(f'未确认{name}已打开')

    def system_menu(self, origin):
        if self.origins is not None and origin not in self.origins:
            raise Changed('当前地图不支持打开怪物公园任务菜单')
        self.executor.bind_map(origin)
        if origin == LOBBY:
            self.executor.wait(1)
        return open_system(self.menus, None, retry_map=origin)['menu']

    def choose(self, origin, menu, number=None, label=None):
        self.executor.release_all()
        deadline = self.clock() + 3
        while self.clock() < deadline:
            try:
                if self.location() != origin:
                    raise Changed('提交选项前地图已改变')
                state = self.menus.read_buttons()
            except SnapshotChanged:
                self.executor.wait(.08)
                continue
            if state['menu'] != menu:
                raise Changed('提交选项前对话已改变')
            targets = [row for row in state['buttons']
                       if (number is None or row['id'] == number) and (label is None or label(row['label']))]
            if len(targets) != 1:
                raise Changed('未确认唯一的怪物公园菜单选项')
            if state['confirmable'] and targets[0]['enabled']:
                self.menus.submit_button(state, targets[0]['index'])
                return
            self.executor.wait(.08)
        raise Changed('怪物公园菜单选项尚不可提交')

    def park_menu(self, origin):
        system = self.system_menu(origin)
        self.choose(origin, system, 9)
        daily = self.wait_menu(
            lambda menu: is_daily_menu(dict(menu=menu)) and
            sum('前往<怪物公園>' in label for _, label in menu['options']) == 1,
            '日常任務菜单', origin, after=system)
        self.choose(origin, daily, label=lambda text: '前往<怪物公園>' in text)
        return self.wait_menu(lambda menu: sum('進入怪物公園神秘河' in label for _, label in menu['options']) == 1,
                              '怪物公園入口', origin, after=daily)

    def start_round(self, origin):
        if self.menus.qword(self.menus.base + MODAL_STACK):
            state = observe(self.menus)
            if state is not None:
                menu = state['menu']
                if menu['options'] == HANDBOOK_OPTIONS:
                    self.close_handbook(origin, menu)
                elif is_handbook_directory(menu):
                    self.dismiss_handbook_directory(origin, state)
        menu = self.system_menu(origin)
        for number, next_number, title in ((9, 88, '日常任務菜单'), (88, 111, '怪物公園入口'), (111, 0, '副本列表')):
            self.choose(origin, menu, number)
            menu = self.wait_menu(
                lambda page: page['dialog_type'] == 6
                and (number != 9 or is_daily_menu(dict(menu=page)))
                and sum(option == next_number for option, _ in page['options']) == 1,
                title, origin, after=menu)
        self.choose(origin, menu, 0)
        self.wait_entry(origin)

    def run_round(self, count, origin):
        start = next((index for index, stage in enumerate(STAGES) if stage[0] == origin), None)
        if start is None:
            self.report(f'{LABEL}：准备进入副本' if count is None else f'{LABEL}：准备第 {count}/{ROUNDS} 轮')
            self.start_round(origin)
            start = 0
        else:
            self.route.stage(start, resuming=True)
            start += 1
        for index in range(start, len(STAGES)):
            self.route.stage(index)

    def handbook(self, origin):
        system = self.system_menu(origin)
        self.choose(origin, system, 129)
        return self.wait_menu(lambda menu: menu['options'] == HANDBOOK_OPTIONS, '每日手冊',
                              origin, after=system)

    def current_handbook(self, origin):
        if self.location() != origin:
            raise Changed('读取《每日手冊》前地图已改变')
        if self.menus.qword(self.menus.base + MODAL_STACK):
            state = observe(self.menus)
            if state is not None:
                menu = state['menu']
                if menu['options'] == HANDBOOK_OPTIONS:
                    return menu
                if is_handbook_directory(menu):
                    self.dismiss_handbook_directory(origin, state)
        return self.handbook(origin)

    def dismiss_handbook_directory(self, origin, state):
        menu = state['menu']
        if self.location() != origin or not is_handbook_directory(menu) or not state['confirmable']:
            raise Changed('未确认可关闭的《每日手冊》返回目录')
        self.menus.dismiss_list(state)
        if observe(self.menus, after=menu) is not None:
            raise Changed('《每日手冊》返回目录关闭后仍有对话')

    def close_handbook(self, origin, menu):
        self.choose(origin, menu, 10087)
        state = observe(self.menus, after=menu)
        if state is not None:
            self.dismiss_handbook_directory(origin, state)

    def run(self, completed):
        origin = self.location()
        self.run_round(None, origin)
        origin = self.location()
        if origin not in JOURNEY_RETURNS:
            raise Changed(f'{LABEL}：未确认返回怪物公园大厅')
        menu = self.current_handbook(origin)
        count = handbook_progress(menu)
        if not count:
            raise Changed('已返回大厅，但每日手冊未确认通关次数')
        completed(count)
        while count < ROUNDS:
            self.close_handbook(origin, menu)
            self.run_round(count + 1, origin)
            origin = self.location()
            if origin not in JOURNEY_RETURNS:
                raise Changed(f'{LABEL}：未确认返回怪物公园大厅')
            menu = self.current_handbook(origin)
            if handbook_progress(menu) != count + 1:
                raise Changed('本轮已返回大厅，但每日手冊未确认次数增加')
            count += 1
            completed(count)
        return f'{LABEL}：{handbook_result(menu)}'


@contextmanager
def park_session(game_exe, stop, report, daily_type):
    with closing(GardenReader(game_exe, stop)) as reader:
        origin = wait_for_map(reader, lambda _: True, '未确认怪物公园起始地图')
        executor = ParkBackgroundExecutor(reader, report, origin)
        try:
            yield daily_type(reader, reader, executor, report)
        finally:
            executor.release_all()


def run(game_exe, stop, report, completed):
    with park_session(game_exe, stop, report, ParkDaily) as task:
        return task.run(completed)
