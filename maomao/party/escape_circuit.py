"""One counted run: party lobby, verified escape stages, then the same lobby."""
from pathlib import Path
import time

import numpy as np
from PIL import Image

from ..chat.native import SnapshotChanged
from ..guard.native import LocationReader
from ..trade.vision import find_feature
from ..windows.desktop import Changed
from .config import require as require_entry
from .escape import EscapeMap1
from .escape_map2 import EscapeMap2
from .escape_map3 import EscapeMap3
from .escape_map4 import EscapeMap4
from .escape_map5 import EscapeMap5
from .recovery import PartySnapshotTimeout, recover_step

SCRIPT_ID = 'party/escape/circuit'
LOBBY_MAP = 100030301
ROUTES = (EscapeMap1, EscapeMap2, EscapeMap3, EscapeMap4, EscapeMap5)
DIALOG_TEMPLATES = ('dialog-close.png', 'dialog-close-current.png')


def validate_maximum(value):
    if type(value) is not int or not 1 <= value <= 1000000:
        raise ValueError('完整流程执行次数须为1～1000000的整数')
    return value


class EscapeCircuit:
    routes = None
    label = '逃脱'
    def __init__(self, reader, executor, report, completed, clock=time.monotonic):
        self.reader, self.executor = reader, executor
        self.report, self.completed, self.clock = report, completed, clock
        self.keys = EscapeMap2(reader, executor, report, clock)

    def location(self):
        deadline = self.clock()+2
        while self.clock() < deadline:
            self.executor.check()
            if self.reader.process_identity != self.executor.expected[1:]:
                raise Changed('组队副本内存与目标进程不一致，已停止')
            try:
                return self.reader.location()
            except SnapshotChanged:
                self.executor.release_all()
                self.executor.wait(.05)
        raise PartySnapshotTimeout('连续2秒无法确认组队地图')

    def wait_map(self, expected, previous=None, seconds=30):
        allowed = expected if isinstance(expected, tuple) else (expected,)
        deadline, stable = self.clock()+seconds, 0
        destination = None
        while self.clock() < deadline:
            current = self.location()['map_id']
            if current in allowed:
                stable = stable+1 if current == destination else 1
                destination = current
                if stable >= 2:
                    return current
            elif current == previous:
                stable, destination = 0, None
            else:
                raise Changed(f'组队流程地图不符：期望 {expected}，实际 {current}；本次未计数')
            self.executor.wait(.1)
        raise TimeoutError(f'{seconds}秒内未确认进入地图 {expected}；本次未计数')

    def feature(self, *names):
        self.executor.check()
        frame = self.executor.desktop.frame()
        original = self.executor.frame
        if (frame.identity != original.identity or frame.bounds != self.executor.client_bounds()
                or not frame.foreground):
            raise Changed('入口定位期间游戏窗口已变化，已停止')
        pixels = np.asarray(frame.image)
        region = (0, 0, frame.image.width, frame.image.height)
        for name in names:
            with Image.open(Path(__file__).parent/'assets'/name) as image:
                template = np.asarray(image.convert('RGB'))
            self.executor.check()
            result = find_feature(pixels, template, region, .9, unique=True)
            self.executor.check()
            if result is not None:
                return result
        return None

    def enter(self):
        self.wait_map(LOBBY_MAP)
        self.report('组队入口：使用已标定准心点击拉克里斯，确认对话后按两次回车')
        if self.feature(*DIALOG_TEMPLATES):
            raise Changed('大厅已有对话窗口，请先关闭对话后启动完整流程')
        deadline = self.clock()+10
        attempt, next_click, reason = 0, self.clock(), '尚未确认对话'
        while self.clock() < deadline:
            self.wait_map(LOBBY_MAP)
            if self.feature(*DIALOG_TEMPLATES):
                break
            if self.clock() >= next_click:
                try:
                    x, y = self.npc_point()
                    self.wait_map(LOBBY_MAP)
                    self.executor.check()
                    self.executor.play(dict(id='party-entry',name='大厅NPC准心',kind='fixed',
                                            baseline=self.executor.party_entry['baseline'],
                                            steps=[dict(kind='click',x=x,y=y,hold_ms=80)]))
                    attempt += 1
                    self.report(f'组队入口：点击拉克里斯，第{attempt}次，客户区({x},{y})')
                    next_click = self.clock()+1
                except SnapshotChanged as error:
                    self.executor.release_all()
                    reason = str(error)
            self.executor.wait(.2)
        else:
            raise TimeoutError(f'10秒内点击拉克里斯后未确认对话窗口：{reason}；未发送回车')
        for _ in range(2):
            self.wait_map(LOBBY_MAP)
            self.keys.press('enter')
            self.executor.wait(.6)
        self.wait_map((self.routes or ROUTES)[0].map_id, previous=LOBBY_MAP)

    def npc_point(self):
        self.executor.check()
        entry = require_entry(self.executor.party_entry)
        left, top, right, bottom = self.executor.client_bounds()
        if (right-left,bottom-top) != (entry['baseline']['width'],entry['baseline']['height']):
            raise Changed('大厅NPC准心标定的窗口尺寸已变化，请重新标定')
        self.wait_map(LOBBY_MAP)
        return entry['point']['x'], entry['point']['y']

    def run_stage(self, route):
        route(self.reader, self.executor, self.report, clock=self.clock).run()

    def recovery_map(self):
        self.executor.check()
        if self.reader.process_identity != self.executor.expected[1:]:
            raise Changed('组队恢复时游戏进程已更换')
        return self.reader.position()['map_id']

    def recover(self, action, *, current, following=(), route=None):
        return recover_step(action, self.recovery_map, self.executor.wait, self.report,
                            current=current, following=following, clock=self.clock)

    def batch_start(self, maximum):
        return 0, LOBBY_MAP

    def run(self, maximum):
        validate_maximum(maximum)
        routes = self.routes or ROUTES
        try:
            completed, current = self.batch_start(maximum)
            for count in range(completed+1, maximum+1):
                self.report(f'{self.label} · 完整循环：开始第 {count}/{maximum} 次')
                resuming = current != LOBBY_MAP
                if resuming:
                    start = next(index for index, route in enumerate(routes) if route.map_id == current)
                    self.report(f'{self.label} · 从当前地图 {current} 继续')
                else:
                    start = 0
                    first = getattr(routes[0], 'map_ids', (routes[0].map_id,))
                    self.recover(self.enter, current=LOBBY_MAP, following=first)
                    current = self.recover(lambda: self.wait_map(first), current=LOBBY_MAP, following=first)
                for index in range(start, len(routes)):
                    route = routes[index]
                    expected = getattr(route,'map_ids',(route.map_id,))
                    following = getattr(routes[index+1],'map_ids',(routes[index+1].map_id,)) if index+1 < len(routes) else (LOBBY_MAP,)
                    visited = set()
                    while True:
                        visited.add(current)
                        self.report(f'{self.label} · 完整循环：执行实际地图 {current}')
                        remaining = tuple(map_id for map_id in expected if map_id not in visited)
                        # Fly through every intermediate field before handing off to map 600.
                        next_maps = remaining+following if hasattr(route,'map_ids') else following
                        checked_next = tuple(map_id for map_id in next_maps if map_id != LOBBY_MAP)
                        step = (lambda: self.run_stage(route, resuming=True)) if resuming else (lambda: self.run_stage(route))
                        self.recover(step, current=current, following=checked_next, route=route)
                        resuming = False
                        current = self.recover(lambda: self.wait_map(next_maps, previous=current),
                                               current=current, following=next_maps)
                        if current in following:
                            break
                self.completed(count)
                self.report(f'{self.label} · 完整循环：已返回组队大厅，完成 {count}/{maximum} 次')
                if count < maximum:
                    self.executor.wait(.5)
            return f'{self.label}完整流程已完成 {maximum}/{maximum} 次，当前位于组队大厅'
        finally:
            self.executor.release_all()


def run(game_exe, executor, stop, report, *, maximum=1, completed=lambda count: None, loop_type=None):
    validate_maximum(maximum)
    reader = LocationReader(game_exe, stop)
    try:
        return (loop_type or EscapeCircuit)(reader, executor, report, completed).run(maximum)
    finally:
        try:
            executor.release_all()
        finally:
            reader.close()
