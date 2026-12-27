"""Background Moo circuit for a bag already containing the statue items."""
from contextlib import ExitStack

from ..actions.background import KEY_PREFLIGHT_ERRORS, BackgroundMovement, MovementModalBusy
from ..actions.background_mouse import BackgroundModalBusy, click, geometry
from ..menu_pointer import MODAL_STACK
from ..windows.desktop import Changed
from .escape_circuit import LOBBY_MAP, validate_maximum
from .moo_circuit import MooCircuit
from .moo_map1 import MooMap1
from .moo_map2 import MooMap2
from .moo_map3 import MooMap3
from .pirate import PirateIO, open_io
from .pirate_circuit import LobbyEntry
from .recovery import recover_step

SCRIPT_ID = 'party/moo/direct-circuit'
LABEL = '姆嗚 · 完整循环-直接过门'


class MooMap2Direct(MooMap2):
    def run(self):
        try:
            self.report('姆嗚 · 地图2（直接过门）：跳过雕像和拾取，向右前往光门')
            self.wait_entry_stable()
            return self.leave_platform()
        finally:
            self.release()


class MooLobbyEntry(LobbyEntry):
    destination = MooMap1.map_id
    label = '姆嗚'

    def enter(self, entry):
        self.same_map()
        reader = self.io.reader
        if not self.io.read(lambda: reader.qword(reader.base+MODAL_STACK)):
            size = geometry(reader)
            if any(size[key] != entry['baseline'][key] for key in ('width', 'height', 'dpi')):
                raise Changed('大厅NPC准心的窗口规格已变化，请重新标定')
            point = entry['point']
            try:
                click(reader, point['x'], point['y'], LOBBY_MAP, no_modal=True)
            except BackgroundModalBusy:
                # A newly opened modal still has to pass the same menu checks below.
                pass
        self.select(7, '嬰兒綠水靈進入<姆嗚遺跡>', body='組隊任務')
        self.select(0, '執行副本', body='姆嗚的遺跡')
        self.confirm_destination()


class MooMovement(BackgroundMovement):
    allow_inactive_key_workspace = True
    scans = {**BackgroundMovement.scans, 0x73: 0x3E}


class MooBackgroundExecutor:
    """Keep the existing route key interface while binding native input to one map."""

    def __init__(self, io, stack):
        self.io, self.stack = io, stack
        self.expected = (geometry(io.reader)['hwnd'], *io.reader.process_identity)
        self.movement = None

    def check(self):
        self.io.check()

    def wait(self, seconds):
        # A portal or the last F1 can change maps before its key-up.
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
            self.movement = None
            self.stack.close()
            if isinstance(error, BackgroundModalBusy):
                raise MovementModalBusy(str(error)) from error
            raise

    def release_all(self):
        self.io.release()


class MooDirectCircuit(MooCircuit):
    routes = (MooMap1, MooMap2Direct, MooMap3)
    label = '姆嗚（直接过门）'

    def __init__(self, lobby, executor, report, completed, entry, restore_count=None):
        super().__init__(lobby.reader, executor, report, completed)
        self.lobby, self.entry = lobby, entry
        self.restore_count = restore_count

    def batch_start(self, maximum):
        current = self.wait_map((LOBBY_MAP, *(route.map_id for route in self.routes)))
        if current != LOBBY_MAP and self.reader.qword(self.reader.base+MODAL_STACK):
            raise Changed('游戏对话尚未关闭，请关闭后再启动姆嗚续跑')
        count = self.restore_count(self.lobby.read(self.reader.character_name)) if self.restore_count else 0
        if count:
            self.report(f'{self.label} · 继续原批次，已完成 {count}/{maximum} 次')
        return count, current

    def enter(self):
        self.wait_map(LOBBY_MAP)
        MooLobbyEntry(self.lobby, self.report).enter(self.entry)

    def recover(self, action, *, current, following=(), route=None):
        resume = None if route is None else lambda: self.run_stage(route, resuming=True)
        return recover_step(action, self.recovery_map, self.executor.wait, self.report,
                            current=current, following=following, resume=resume, clock=self.clock,
                            ready=lambda: not self.reader.qword(self.reader.base+MODAL_STACK))

    def run_stage(self, route, *, resuming=False):
        io = PirateIO(self.reader, self.lobby.menu, route.map_id, self.lobby.stop, self.report,
                      movement_type=MooMovement)
        with ExitStack() as stack:
            executor = MooBackgroundExecutor(io, stack)
            stage = route(self.reader, executor, self.report, clock=self.clock)
            if resuming and route is MooMap1:
                stage.run(resuming=True)
            else:
                stage.run()


def run(game_exe, stop, report, *, entry, maximum=1, completed=lambda count: None, restore_count=None):
    validate_maximum(maximum)
    with open_io(game_exe, stop, report, LOBBY_MAP) as lobby, ExitStack() as stack:
        executor = MooBackgroundExecutor(lobby, stack)
        return MooDirectCircuit(lobby, executor, report, completed, entry, restore_count).run(maximum)
