"""Shared flight route for escape maps 1 and 3, with confirmed landing and portal entry."""
import time

from ..chat.native import SnapshotChanged
from ..guard.native import LocationReader
from ..windows.desktop import Changed
from ..windows.keyboard import virtual_key
from .movement import enter_portal, press
from .recovery import PartySnapshotTimeout

SCRIPT_ID = 'party/escape/map1'
MAP_ID = 921160100
RETURN_MAP = 921160000
# shortcut: maps 1 and 3 share these calibrated coordinates; recalibrate after layout changes.
PORTAL_X, PORTAL_Y = 213, -1570
LAND_X, LAND_Y = 55, -1568


class EscapeMap1:
    map_id = MAP_ID
    map_name = '隐藏之塔'
    stage_number = 1

    def __init__(self, reader, executor, report, clock=time.monotonic):
        self.reader, self.executor, self.report, self.clock = reader, executor, report, clock
        self.held = None
        self.label = f'逃脱 · 地图{self.stage_number}'

    def release(self):
        self.held = None
        self.executor.release_all()

    def hold(self, key):
        if self.held != key:
            self.release()
            self.executor.check()
            self.executor.key(virtual_key(key), True)
            self.held = key

    def sample(self, *, other_map=False):
        deadline = self.clock()+2
        while self.clock() < deadline:
            self.executor.check()
            if self.reader.process_identity != self.executor.expected[1:]:
                raise Changed(f'{self.label}：内存与游戏目标进程不一致，已停止')
            try:
                location = self.reader.location()
                if location['map_id'] != self.map_id:
                    if other_map:
                        return location, None
                    raise Changed(f'{self.label.replace(" · ", "")}已更换，已停止')
                return location, self.reader.flight_state()
            except SnapshotChanged:
                self.release()
                self.executor.wait(.05)
        raise PartySnapshotTimeout(f'{self.label}：地图或飞行状态连续2秒无法确认，已松键')

    @staticmethod
    def inactive(flight):
        return flight['value'] == 0 and flight['source'] == 0

    def tap(self, key):
        self.release()
        try:
            self.hold(key)
            self.executor.wait(.08)
        finally:
            self.release()

    def enable_flight(self, *, keep_direction=False):
        if not keep_direction:
            self.release()
        for attempt in range(1, 5):
            # A readable field can precede input readiness during the entry transition.
            ready_at = self.clock()+(0 if keep_direction else 1 if attempt == 1 else .2)
            while True:
                location, flight = self.sample()
                if flight['active']:
                    return location
                if not self.inactive(flight):
                    raise Changed('开启前存在其他飞行来源，未按F4')
                if self.clock() >= ready_at:
                    break
                self.executor.wait(.05)
            self.report(f'{self.label}：开启飞行，第{attempt}/4次')
            if keep_direction:
                press(self, 'f4')
            else:
                self.tap('f4')
            deadline = self.clock()+3
            while True:
                location, flight = self.sample()
                if flight['active']:
                    return location
                if not self.inactive(flight):
                    raise Changed('开启时飞行来源发生变化，已停止')
                if self.clock() >= deadline:
                    break
                self.executor.wait(.05)
        raise TimeoutError('开启飞行共尝试4次仍未确认BUFF，已松键停止')

    def cancel_flight(self):
        self.release()
        for attempt in range(1, 5):
            _, flight = self.sample()
            if self.inactive(flight):
                return
            if not flight['active']:
                raise Changed('取消前飞行来源发生变化，已停止')
            self.report(f'{self.label}：取消飞行，第{attempt}/4次')
            self.tap('f4')
            deadline = self.clock()+1
            while True:
                _, flight = self.sample()
                if self.inactive(flight):
                    return
                if not flight['active']:
                    raise Changed('取消时飞行来源发生变化，已停止')
                if self.clock() >= deadline:
                    break
                self.executor.wait(.05)
        raise TimeoutError('取消飞行共尝试4次仍未确认，已松键停止')

    def run(self):
        try:
            self.report(f'{self.label}：等待进入{self.map_name}')
            deadline = self.clock()+60
            while True:
                location, flight = self.sample(other_map=True)
                if location['map_id'] == self.map_id:
                    break
                if self.clock() >= deadline:
                    raise TimeoutError(f'60秒内未进入逃脱地图{self.stage_number}，未发送按键')
                self.executor.wait(.1)
            self.report(f'{self.label}：开启飞行并等待BUFF确认')
            if not flight['active']:
                self.enable_flight()
            self.report(f'{self.label}：按上飞至光门上方约10–20')
            deadline = self.clock()+18
            while self.clock() < deadline:
                location, flight = self.sample()
                if not flight['active']:
                    raise Changed('到达目标高度前飞行BUFF已结束，已松键停止')
                if location['y'] <= PORTAL_Y-10:
                    break
                self.hold('up')
                self.executor.wait(.03)
            else:
                raise TimeoutError('18秒内未飞到目标高度，已松键停止')
            self.release()
            self.cancel_flight()
            self.report(f'{self.label}：等待落到光门平台')
            deadline, stable, previous_y = self.clock()+6, 0, None
            while self.clock() < deadline:
                location, flight = self.sample()
                if not self.inactive(flight):
                    raise Changed('落地时飞行状态异常，已停止')
                landed = (abs(location['y']-LAND_Y) <= 6 and abs(location['x']-LAND_X) <= 30
                          and previous_y is not None and abs(location['y']-previous_y) <= 1)
                stable = stable+1 if landed else 0
                if stable >= 3:
                    break
                previous_y = location['y']
                self.executor.wait(.05)
            else:
                raise TimeoutError('6秒内未稳定落到光门平台，未发送横向移动')
            def ready(flight):
                if not self.inactive(flight):
                    raise Changed('过门时离开平台或飞行状态变化，已停止')
                return True
            return enter_portal(self, PORTAL_X, LAND_Y, ready)
        finally:
            self.release()


def run(game_exe, executor, stop, report, *, loop_type=EscapeMap1):
    reader = LocationReader(game_exe, stop)
    try:
        return loop_type(reader, executor, report).run()
    finally:
        try:
            executor.release_all()
        finally:
            reader.close()
