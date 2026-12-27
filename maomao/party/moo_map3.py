"""Moo final floor: repeat F1 until the verified public party lobby returns."""
from ..actions.background import KEY_PREFLIGHT_ERRORS
from .escape_circuit import EscapeCircuit, LOBBY_MAP
from .escape import run as run_route
from .movement import press
from ..windows.desktop import Changed

SCRIPT_ID = 'party/moo/map3'
MAP_ID = 867156100


class MooMap3:
    map_id = MAP_ID

    def __init__(self, reader, executor, report, clock=None):
        kwargs = {} if clock is None else dict(clock=clock)
        self.state = EscapeCircuit(reader, executor, report, lambda count: None, **kwargs)
        self.executor, self.report = executor, report

    def run(self):
        deadline, stable = self.state.clock()+300, 0
        input_blocked_since = None
        self.report('姆嗚 · 地图3：间歇F1，等待返回组队大厅')
        try:
            while self.state.clock() < deadline:
                current = self.state.location()['map_id']
                if current == LOBBY_MAP:
                    self.executor.release_all()
                    stable += 1
                    if stable >= 2:
                        return '姆嗚地图3已完成，已确认返回组队大厅'
                    self.executor.wait(.1)
                elif current == MAP_ID:
                    stable = 0
                    try:
                        press(self, 'f1')
                    except KEY_PREFLIGHT_ERRORS as error:
                        self.executor.release_all()
                        now = self.state.clock()
                        if input_blocked_since is None:
                            input_blocked_since = now
                            self.report(f'姆嗚 · 地图3：F1 发键前已暂停，重新确认地图（{error}）')
                        elif now-input_blocked_since >= 15:
                            raise TimeoutError(f'姆嗚地图3的 F1 连续15秒未就绪（{error}）') from error
                        self.executor.wait(.2)
                        continue
                    input_blocked_since = None
                    self.executor.wait(.5)
                else:
                    raise Changed(f'姆嗚地图3出现非预期地图 {current}，已停止')
            raise TimeoutError('地图3持续F1达300秒仍未返回组队大厅，已停止')
        finally:
            self.executor.release_all()


def run(game_exe, executor, stop, report):
    return run_route(game_exe, executor, stop, report, loop_type=MooMap3)
