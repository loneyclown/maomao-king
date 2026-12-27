"""Shared bounded background I/O for independent pirate-map tests."""
from contextlib import ExitStack, contextmanager
import logging
import time

from ..actions.background import BackgroundMovement, MovementBusy, MovementFocusBusy, MovementKeysBusy, MovementPositionUnknown, MovementSceneChanged
from ..actions.background_mouse import click as background_click, geometry
from ..chat.native import SnapshotChanged
from ..dialog import DialogClient
from ..familiar.input import GameForeground, foreground_pid
from ..guard.native import LocationReader
from ..windows.desktop import Changed, Cancelled
from .recovery import recover_step
from .resources import FieldResources

class PirateIO:
    def __init__(self, reader, menu, map_id, stop, report, clock=time.monotonic, *, movement_type=None):
        self.reader, self.menu, self.map_id = reader, menu, map_id
        self.stop, self.report, self.clock = stop, report, clock
        self.movement_type = movement_type
        self.active = None

    def check(self):
        self.reader.checkpoint()
        if self.stop.is_set():
            raise Cancelled()
        if foreground_pid() == self.reader.process_identity[0]:
            raise GameForeground(self.reader.process_identity[0], '请先切换到其他软件，保持游戏打开且未最小化')
        geometry(self.reader)

    def recovery_map(self):
        self.check()
        return self.reader.position()['map_id']

    def read(self, action, *, transient=SnapshotChanged):
        deadline = None
        while True:
            self.check()
            try:
                return action()
            except transient as error:
                self.release()
                if deadline is None:
                    deadline = self.clock()+2
                if self.clock() >= deadline:
                    if isinstance(error, MovementKeysBusy):
                        logging.getLogger(__name__).warning('后台移动键表诊断 地图=%s %s',
                                                            self.map_id, error.diagnostic)
                    if isinstance(error, MovementBusy):
                        raise MovementBusy('等待后台移动输入就绪超过2秒：'+str(error)) from error
                    raise SnapshotChanged('连续2秒读取未知，已停止：'+str(error)) from error
                self.pause(.05)

    def position(self):
        self.last_position = self.read(self.reader.position)
        return self.last_position

    def pause(self, seconds):
        deadline = self.clock()+seconds
        while self.clock() < deadline:
            self.check()
            if self.stop.wait(min(.05, max(0, deadline-self.clock()))):
                raise Cancelled()

    def release(self):
        if self.active is not None:
            self.active.release_all()

    def calibrated_size(self):
        value = geometry(self.reader)
        if (value['width'], value['height'], value['dpi']) != (1920, 1080, 96):
            raise Changed('组队后台点击目前仅校准1920×1080、DPI96；尺寸不符，未发送输入')
        return value

    @contextmanager
    def motion(self):
        with ExitStack() as stack:
            focus_clicked = False

            def start():
                nonlocal focus_clicked
                try:
                    location = self.position()
                except SnapshotChanged as error:
                    raise MovementPositionUnknown(str(error)) from error
                if location['map_id'] != self.map_id:
                    raise MovementSceneChanged('移动前地图已变化，须重新确认地图')
                movement = (self.movement_type or BackgroundMovement)(self.reader)
                if movement.map_id != self.map_id:
                    raise MovementSceneChanged('初始化输入时地图已变化，须重新确认地图')
                try:
                    movement.check()
                except MovementFocusBusy:
                    if focus_clicked:
                        raise
                    movement.check(for_focus=True)
                    # Keep the focus click in the same relative part of the scene after resizing.
                    background_click(self.reader, 960, 200, self.map_id, no_modal=True,
                                     reference_size=(1920, 1080))
                    focus_clicked = True
                return stack.enter_context(movement)

            movement = self.read(start, transient=MovementBusy)
            self.active = movement
            try:
                yield movement
            finally:
                self.active = None

    def tap(self, key, *, duration=None):
        self.read(lambda: self._tap(key, duration), transient=MovementPositionUnknown)

    def _tap(self, key, duration):
        with self.motion() as movement:
            movement.key(key, True)
            try:
                if duration is not None:
                    self.pause(duration)
                elif key == 0x26:
                    self.pause(.08)
                else:
                    movement.wait(.15)
            finally:
                movement.key(key, False)

    def teleport(self, direction):
        self.read(lambda: self._teleport(direction), transient=MovementPositionUnknown)

    def _teleport(self, direction):
        with self.motion() as movement:
            movement.teleport(direction)
            movement.wait(.25)

    def move(self, x, *, teleports=False):
        deadline = self.clock()+30
        self.read(lambda: self._move(x, teleports, deadline))

    def _move(self, x, teleports, deadline):
        with self.motion() as movement:
            while self.clock() < deadline:
                loc = self.position()
                if loc['map_id'] != self.map_id:
                    raise Changed('移动期间换图，已停止')
                error = x-loc['x']
                if abs(error) <= 20:
                    movement.release_all()
                    self.pause(.4)
                    if abs(self.position()['x']-x) <= 35:
                        return
                elif teleports and abs(error) > 400:
                    movement.teleport('right' if error > 0 else 'left')
                    movement.wait(.2)
                else:
                    key = 0x27 if error > 0 else 0x25
                    if key not in movement.held:
                        movement.release_all()
                        movement.key(key, True)
                    movement.wait(.05)
            raise TimeoutError('30秒未到目标X，已停止并松键')

    def up(self):
        self.teleport('up')
        self.pause(1)

    def jump_interact(self):
        self.read(self._jump_interact, transient=MovementPositionUnknown)

    def _jump_interact(self):
        with self.motion() as movement:
            movement.jump()
            movement.wait(.12)
            movement.key(0x46, True)
            try:
                self.pause(.08)
            finally:
                movement.key(0x46, False)

    def enter_portal(self, x, y, *, teleports=False):
        self.move(x, teleports=teleports)
        deadline = self.clock()+20
        self.read(lambda: self._sweep_portal(x, y, deadline))

    def _sweep_portal(self, x, y, deadline):
        if self.position()['map_id'] != self.map_id:
            return
        next_up = self.clock()
        direction = 0x27
        with self.motion() as movement:
            while self.clock() < deadline:
                loc = self.position()
                if loc['map_id'] != self.map_id:
                    return
                if abs(loc['y']-y) > 8:
                    raise Changed('过门时离开光门平台，已停止')
                offset = loc['x']-x
                if offset >= 12:
                    direction = 0x25
                elif offset <= -12:
                    direction = 0x27
                if direction not in movement.held:
                    movement.release_all()
                    movement.key(direction, True)
                if abs(offset) <= 35 and self.clock() >= next_up:
                    movement.key(0x26, True)
                    try:
                        # Up may immediately change maps, so wait without the old-scene guard.
                        self.pause(.08)
                    finally:
                        movement.key(0x26, False)
                    next_up = self.clock()+.35
                else:
                    self.pause(.03)
        raise TimeoutError('左右微调并重试按上20秒仍未确认换图')

    def mobs(self):
        return self.read(self.reader.mob_count)

    def item_count(self, item_id):
        return self.read(lambda: self.reader.item_count(item_id))

    def click_world(self, x, y, *, near=False, destination=None, settle=1.5, screen_box=None):
        size = self.calibrated_size()
        viewport_options = {} if screen_box is None else {'anchor': (x, y, screen_box)}
        self.pause(settle)
        deadline = self.clock()+3
        while True:
            before = self.position()
            if before['map_id'] != self.map_id:
                raise Changed('点击前地图已变化')
            try:
                if near and (abs(before['x']-x) > 35 or abs(before['y']-y-40) > 8):
                    if settle:
                        raise Changed('未站到目标前方，未发送点击')
                    raise SnapshotChanged('尚未站稳在目标前方')
                view = self.reader.viewport(size['width'], size['height'], **viewport_options)
                if not settle:
                    self.pause(.1)
                after = self.position()
                if (before != after or self.reader.viewport(size['width'], size['height'], **viewport_options) != view
                        or geometry(self.reader) != size):
                    raise SnapshotChanged('点击前角色、镜头或尺寸变化')
                cx, cy = x-view[0], y-view[1]
                if (not view[0] <= after['x'] <= view[2] or not view[1] <= after['y'] <= view[3]
                        or not 0 <= cx < size['width'] or not 0 <= cy < size['height']):
                    raise SnapshotChanged('镜头与当前角色或目标不一致')
                break
            except SnapshotChanged as error:
                if self.clock() >= deadline:
                    raise SnapshotChanged('镜头点击定位未通过，未发送点击：'+str(error)) from error
                self.pause(.1)
        self.report(f'后台点击：世界点({x}, {y}) → 客户区({int(cx)}, {int(cy)})')
        background_click(self.reader, int(cx), int(cy), self.map_id, destination=destination)

    def npc(self, *, destination=None, npc_id=2094002, spawn_click=None):
        npc = self.read(lambda: FieldResources(self.reader).npc(self.map_id, npc_id))
        if spawn_click is not None:
            expected_position, expected_npc, client_point = spawn_click
            loc = self.position()
            if (loc['map_id'] == self.map_id and (loc['x'], loc['y']) == expected_position
                    and (npc['x'], npc['y']) == expected_npc):
                self.calibrated_size()
                self.report(f'NPC {npc["id"]}：使用已验证出生点准星{client_point}')
                background_click(self.reader, *client_point, self.map_id, destination=destination)
                return
        self.click_world(npc['x'], npc['y']-40, destination=destination)

    def acknowledge(self, expected):
        self.check()
        if self.menu.process_identity != self.reader.process_identity:
            raise Changed('NPC对话与角色进程不一致')
        state = self.read(self.menu.read_buttons)
        text = state['menu']['text']
        self.report('NPC：'+text)
        if (expected not in text or not state.get('confirmable') or len(state['buttons']) != 1
                or state['buttons'][0]['id'] != 0x2001 or not state['buttons'][0].get('enabled', True)):
            raise Changed('NPC正文或确认按钮与当前步骤不符，未提交')
        self.menu.submit_button(state, 0)
        self.pause(.3)

    def chat(self):
        return self.read(self.reader.poll)

    def close(self):
        self.release()

class PirateMap:
    map_id = destination = None
    label = '海盗船'

    def __init__(self, io, report, clock=time.monotonic):
        self.io, self.report, self.clock = io, report, clock

    def run(self, *, single=True):
        try:
            loc = self.io.position()
            if loc['map_id'] != self.map_id:
                raise Changed(f'{self.label}只接受地图{self.map_id}，当前{loc["map_id"]}；未发送游戏输入')
            if single:
                self.report(f'{self.label}：开始单图后台测试')
            self.execute()
            if single:
                self.confirm_destination()
            else:
                recover_step(self.confirm_destination, self.io.recovery_map, self.io.pause, self.report,
                             current=self.map_id, following=(self.destination,), clock=self.clock)
            suffix = '；单图停止' if single else ''
            return f'{self.label}已完成，确认到地图{self.destination}{suffix}'
        except Exception as error:
            self.report(f'{self.label}停止：{error}；最后确认位置{getattr(self.io, "last_position", "未知")}')
            raise
        finally:
            self.io.close()

    def same_map(self):
        loc = self.io.position()
        if loc['map_id'] != self.map_id:
            raise Changed(f'当前地图{loc["map_id"]}与本图{self.map_id}不符')
        return loc

    def clear(self, timeout=30):
        deadline, zeros = self.clock()+timeout, 0
        while self.clock() < deadline:
            self.same_map()
            count = self.io.mobs()
            self.report(f'{self.label}：实时怪物数{count}')
            zeros = zeros+1 if count == 0 else 0
            if zeros >= 3:
                return
            if count:
                self.io.tap(0x70)
            self.io.pause(.4)
        raise TimeoutError('清怪超时，未确认连续3次为0')

    def collect(self, requirements, timeout=30):
        deadline, attack_at = self.clock()+timeout, self.clock()
        while self.clock() < deadline:
            self.same_map()
            counts = {item: self.io.item_count(item) for item in requirements}
            self.report(f'{self.label}：背包任务物品{counts}')
            if all(counts[item] >= quantity for item, quantity in requirements.items()):
                return
            if self.clock() >= attack_at and self.io.mobs():
                self.io.tap(0x70)
                attack_at = self.clock()+.6
            self.io.pause(.25)
        raise TimeoutError('等待宠物自动拾取超时，背包任务道具数量不足')

    def confirm_destination(self, timeout=20):
        deadline, stable = self.clock()+timeout, 0
        while self.clock() < deadline:
            current = self.io.position()['map_id']
            if current == self.destination:
                stable += 1
                if stable >= 2:
                    return
            elif current == self.map_id:
                stable = 0
            else:
                raise Changed(f'过图目的地不符：期望{self.destination}，实际{current}')
            self.io.pause(.1)
        raise TimeoutError(f'未确认换图到{self.destination}')

    def portal(self, x, y, *, teleports=False):
        self.report(f'{self.label}：左右微调并间歇按上过门')
        self.io.enter_portal(x, y, teleports=teleports)

@contextmanager
def open_io(game_exe, stop, report, map_id, *, expected_process=None):
    reader = LocationReader(game_exe, stop)
    menu = None
    try:
        if expected_process is not None and reader.process_identity != expected_process:
            raise Changed('海盗船游戏进程已变化，本轮停止')
        menu = DialogClient(game_exe, stop)
        if menu.process_identity != reader.process_identity:
            raise Changed('海盗船对话与地图进程不一致')
        io = PirateIO(reader, menu, map_id, stop, report)
        try:
            yield io
        finally:
            io.close()
    finally:
        if menu is not None:
            menu.close()
        reader.close()

def run_route(game_exe, stop, report, route_type):
    with open_io(game_exe, stop, report, route_type.map_id) as io:
        return route_type(io, report).run()

def main():
    import argparse
    import signal
    import threading
    from .pirate_routes import ROUTES
    parser = argparse.ArgumentParser(description='独立运行一张海盗船地图，成功换图后停止')
    parser.add_argument('map', type=int, choices=range(1, 7))
    parser.add_argument('--game-exe', required=True)
    args = parser.parse_args()
    stop = threading.Event()
    previous = signal.signal(signal.SIGINT, lambda *_: stop.set())
    try:
        print(ROUTES[f'party/pirate/map{args.map}'].run(args.game_exe, stop, print))
    except Cancelled:
        print('已取消单图测试并松键')
    finally:
        signal.signal(signal.SIGINT, previous)

if __name__ == '__main__':
    main()
