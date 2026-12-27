"""Escape map 2: teleport with F1, fine alignment, rope lift and portal retries."""
import time

from ..chat.native import SnapshotChanged
from ..guard.native import LocationReader
from ..windows.desktop import Changed
from ..windows.keyboard import virtual_key
from .escape import RETURN_MAP
from .movement import clear_mobs, enter_portal, press

SCRIPT_ID = 'party/escape/map2'
MAP_ID = 921160200
# shortcut: map-2 coordinates are calibrated resources; recalibrate if its layout changes.
PORTAL_X, PORTAL_Y = 1360, -257
PLATFORM_Y = -255


class EscapeMap2:
    map_id = MAP_ID
    portal_x = PORTAL_X
    platform_y = PLATFORM_Y
    stage_number = 2

    def __init__(self, reader, executor, report, clock=time.monotonic):
        self.reader, self.executor, self.report, self.clock = reader, executor, report, clock
        self.held = None
        self.cleared = False

    def release(self):
        self.held = None
        self.executor.release_all()

    def hold(self, key):
        if self.held != key:
            self.release()
            self.executor.check()
            self.executor.key(virtual_key(key), True)
            self.held = key

    def press(self, key):
        press(self, key)

    def approach(self, *, attack=False):
        deadline, step, last_motion, next_attack = self.clock()+20, 0, self.clock(), self.clock()
        location, count = self.sample()
        while self.clock() < deadline:
            if self.portal_x-location['x'] <= max(120, step+40):
                self.release()
                return next_attack
            before = location['x']
            self.hold('right')
            if attack and count and self.clock() >= next_attack:
                self.press('f1')
                next_attack = self.clock()+.5
            self.press('space')
            self.executor.wait(.15)
            location, count = self.sample()
            distance = location['x']-before
            step = max(step, distance)
            if distance > 1:
                last_motion = self.clock()
            if self.clock()-last_motion >= 3:
                raise TimeoutError('瞬移阶段连续3秒未向右移动，已松键停止')
        raise TimeoutError(f'20秒内未接近地图{self.stage_number}光门，已松键停止')

    def sample(self, *, other_map=False):
        deadline = self.clock()+2
        while self.clock() < deadline:
            self.executor.check()
            if self.reader.process_identity != self.executor.expected[1:]:
                raise Changed('逃脱内存与游戏目标进程不一致，已停止')
            try:
                location = self.reader.location()
                if location['map_id'] != self.map_id:
                    if other_map:
                        return location, None
                    raise Changed(f'逃脱地图{self.stage_number}已更换，已停止')
                count = self.reader.mob_count()
                current = self.reader.location()
                if current['map_id'] != self.map_id:
                    raise SnapshotChanged('读取怪物数量期间地图已更换')
                if self.cleared and count:
                    raise Changed('确认清空后怪物重新出现，已停止')
                return current, count
            except SnapshotChanged:
                self.release()
                self.executor.wait(.05)
        raise TimeoutError('地图或怪物数量连续2秒无法确认，已松键停止')

    def align_x(self, *, platform=False, tolerance=5):
        deadline, stable = self.clock()+25, 0
        while self.clock() < deadline:
            location, _ = self.sample()
            if platform and abs(location['y']-self.platform_y) > 8:
                raise Changed('对齐时离开光门平台，已停止')
            error = self.portal_x-location['x']
            if abs(error) <= tolerance:
                self.release()
                stable += 1
                if stable >= 3:
                    return location
            else:
                stable = 0
                self.hold('right' if error > 0 else 'left')
            self.executor.wait(.03)
        raise TimeoutError('25秒内未对齐光门X坐标，已松键停止')

    def climb(self):
        self.release()
        deadline, next_hook, attempts = self.clock()+12, self.clock(), 0
        stable, previous_y, last_motion = 0, None, self.clock()-1
        while self.clock() < deadline:
            location, _ = self.sample()
            if previous_y is not None and abs(location['y']-previous_y) > 1:
                last_motion = self.clock()
            aligned = abs(location['y']-self.platform_y) <= 8
            settled = previous_y is not None and abs(location['y']-previous_y) <= 1
            stable = stable+1 if aligned and settled else 0
            if stable >= 3:
                return
            if (location['y'] > self.platform_y+8 and attempts < 3
                    and self.clock() >= next_hook and self.clock()-last_motion >= 1):
                attempts += 1
                self.report(f'逃脱 · 地图2：按B钩锁上平台，第{attempts}/3次')
                self.press('b')
                next_hook = self.clock()+2
            previous_y = location['y']
            self.executor.wait(.05)
        raise TimeoutError('12秒内未确认钩锁到达光门平台，已停止')

    def run(self):
        try:
            self.report('逃脱 · 地图2：等待进入前往空中监狱的路')
            deadline = self.clock()+60
            while True:
                location, _ = self.sample(other_map=True)
                if location['map_id'] == self.map_id:
                    break
                if self.clock() >= deadline:
                    raise TimeoutError('60秒内未进入逃脱地图2，未发送按键')
                self.executor.wait(.1)
            self.report('逃脱 · 地图2：向右瞬移接近光门，沿途F1清怪')
            next_attack = self.approach(attack=True)
            clear_mobs(self, next_attack=next_attack)
            self.cleared = True
            self.report('逃脱 · 地图2：怪物已清空，对齐光门X=1360')
            self.align_x(tolerance=25)
            self.climb()
            self.report('逃脱 · 地图2：确认平台高度并微调光门X坐标')
            return enter_portal(self, self.portal_x, self.platform_y, lambda count: count == 0)
        finally:
            self.release()


def run(game_exe, executor, stop, report, *, loop_type=EscapeMap2):
    reader = LocationReader(game_exe, stop)
    try:
        return loop_type(reader, executor, report).run()
    finally:
        try:
            executor.release_all()
        finally:
            reader.close()
