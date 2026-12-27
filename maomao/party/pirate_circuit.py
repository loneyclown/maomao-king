"""Run the six existing background stages from the party lobby and back."""
from ..chat.native import SnapshotChanged
from ..dialog import DialogPreflightChanged
from ..menu_pointer import MODAL_STACK
from ..windows.desktop import Cancelled, Changed
from .escape_circuit import LOBBY_MAP, validate_maximum
from .pirate import PirateMap, background_click, open_io
from .pirate_routes import ROUTES
from .recovery import recover_step

SCRIPT_ID = 'party/pirate/circuit'
LABEL = '海盗船 · 完整循环'
STAGES = tuple(module.Route for module in ROUTES.values())


class LobbyEntry(PirateMap):
    map_id, destination = LOBBY_MAP, STAGES[0].map_id
    label = '海盗船'

    def enter(self, entry):
        self.same_map()
        size = self.io.calibrated_size()
        if any(size[key] != entry['baseline'][key] for key in ('width', 'height', 'dpi')):
            raise Changed('大厅NPC准心的窗口规格已变化，请重新标定')
        reader = self.io.reader
        if self.io.read(lambda: reader.qword(reader.base+MODAL_STACK)):
            raise Changed('请先关闭大厅已有的对话')
        self.same_map()
        point = entry['point']
        background_click(reader, point['x'], point['y'], LOBBY_MAP)
        self.select(3, '猩猩龐克進入<海盜船>')
        self.select(0, '執行副本', body='海盜船組隊任務')
        self.confirm_destination()

    def select(self, number, label, *, body=''):
        def ready():
            self.same_map()
            state = self.io.menu.read_buttons()
            if state['menu']['dialog_type'] != 6 or body not in state['menu']['text']:
                raise SnapshotChanged(f'等待{self.label}入口对话：{label}')
            matches = [i for i, button in enumerate(state['buttons'])
                       if button['id'] == number
                       and ''.join(button['label'].split()) == label]
            if len(matches) != 1 or not state.get('confirmable') or not state['buttons'][matches[0]].get('enabled', True):
                raise SnapshotChanged(f'未确认可用的{self.label}入口选项：{label}')
            return state, matches[0]

        def submit():
            state, index = ready()
            self.same_map()
            try:
                self.io.menu.submit_button(state, index)
            except DialogPreflightChanged:
                raise
            except SnapshotChanged as error:
                raise Changed(f'{self.label}入口选项提交未确认，停止重发：{error}') from error

        self.io.read(submit)
        self.report(f'{self.label}入口：{label}')


def run(game_exe, stop, report, *, entry, maximum=1, completed=lambda count: None):
    validate_maximum(maximum)
    with open_io(game_exe, stop, report, LOBBY_MAP) as lobby:
        owner = lobby.reader.process_identity
        for count in range(1, maximum+1):
            report(f'{LABEL}：开始第 {count}/{maximum} 次')
            recover_step(lambda: LobbyEntry(lobby, report).enter(entry), lobby.recovery_map,
                         lobby.pause, report, current=LOBBY_MAP, following=(STAGES[0].map_id,))
            for index, stage in enumerate(STAGES):
                with open_io(game_exe, stop, report, stage.map_id, expected_process=owner) as io:
                    report(f'{LABEL}：执行{stage.label}')
                    following = (STAGES[index+1].map_id,) if index+1 < len(STAGES) else ()
                    result = recover_step(lambda: stage(io, report).run(single=False), io.recovery_map,
                                          io.pause, report, current=stage.map_id, following=following)
                    if isinstance(result, str):
                        report(result)
            if stop.is_set():
                raise Cancelled()
            completed(count)
            report(f'{LABEL}：已确认返回组队大厅，完成 {count}/{maximum} 次')
            if count < maximum:
                lobby.pause(.5)
    return f'海盗船完整流程已完成 {maximum}/{maximum} 次，当前位于组队大厅'
