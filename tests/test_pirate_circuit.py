from contextlib import contextmanager
import threading
import unittest
from unittest.mock import Mock, patch

from maomao.party import pirate_circuit as circuit
from maomao.party.pirate import PirateIO
from maomao.chat.native import SnapshotChanged
from maomao.dialog import DialogPreflightChanged
from maomao.windows.desktop import Changed


ENTRY = dict(point=dict(x=541, y=582), baseline=dict(width=1920, height=1080, dpi=96))


class PirateCircuitTests(unittest.TestCase):
    def test_lobby_retries_only_menu_read_and_safe_preflight_failures(self):
        menu = Mock()
        state = dict(menu=dict(dialog_type=6, text='海盜船組隊任務'), confirmable=True,
                     buttons=[dict(id=0, label='執行副本')])
        now = [0.]
        io = PirateIO(Mock(), menu, circuit.LOBBY_MAP, threading.Event(), Mock(), clock=lambda: now[0])
        io.check = Mock()
        io.position = Mock(return_value=dict(map_id=circuit.LOBBY_MAP))
        io.pause = lambda interval: now.__setitem__(0, now[0]+interval)
        entry = circuit.LobbyEntry(io, Mock())
        menu.read_buttons.side_effect = [SnapshotChanged('NPC菜单文字尚未稳定'), state, state]
        menu.submit_button.side_effect = [DialogPreflightChanged('未写入'), None]
        entry.select(0, '執行副本', body='海盜船組隊任務')
        self.assertEqual(menu.read_buttons.call_count, 3)
        self.assertEqual(menu.submit_button.call_count, 2)
        menu.submit_button.reset_mock(side_effect=True)
        menu.read_buttons.side_effect = None
        menu.read_buttons.return_value = state
        menu.submit_button.side_effect = SnapshotChanged('准备提交时对话发生变化')
        with self.assertRaisesRegex(Changed, '停止重发'):
            entry.select(0, '執行副本', body='海盜船組隊任務')
        menu.submit_button.assert_called_once_with(state, 0)

    def test_lobby_click_selects_pirate_and_execute_by_menu_row(self):
        io = Mock()
        io.calibrated_size.return_value = ENTRY['baseline']
        io.reader.base = 0
        io.reader.qword.return_value = 0
        io.read.side_effect = lambda action: action()
        io.position.side_effect = [
            {'map_id': map_id} for map_id in
            [circuit.LOBBY_MAP]*6 + [925100000]*2]
        first = dict(menu=dict(dialog_type=6, text='組隊任務'), confirmable=True, buttons=[
            dict(id=5, label='逃脫監獄'), dict(id=3, label='猩猩龐克進入<海 盜 船>')])
        second = dict(menu=dict(dialog_type=6, text='海盜船組隊任務'), confirmable=True,
                      buttons=[dict(id=0, label='執行副本')])
        io.menu.read_buttons.side_effect = [first, second]
        with patch.object(circuit, 'background_click') as click:
            circuit.LobbyEntry(io, Mock()).enter(ENTRY)
        click.assert_called_once_with(io.reader, 541, 582, circuit.LOBBY_MAP)
        self.assertEqual([call.args for call in io.menu.submit_button.call_args_list],
                         [(first, 1), (second, 0)])

        io.menu.read_buttons.side_effect = None
        io.menu.read_buttons.return_value = dict(first, buttons=[first['buttons'][0]])
        io.position.side_effect = None
        io.position.return_value = {'map_id': circuit.LOBBY_MAP}
        io.menu.submit_button.reset_mock()
        with self.assertRaises(SnapshotChanged):
            circuit.LobbyEntry(io, Mock()).select(3, '猩猩龐克進入<海盜船>')
        io.menu.submit_button.assert_not_called()

    def test_rounds_reuse_order_and_count_after_return_only(self):
        order = [925100000, 925100100, 925100200, 925100400, 925100500, 925100600]
        self.assertEqual([stage.map_id for stage in circuit.STAGES], order)
        self.assertEqual([stage.destination for stage in circuit.STAGES], order[1:]+[circuit.LOBBY_MAP])
        events = []
        owner = (99, 1.0)
        io = Mock()
        io.reader.process_identity = owner

        @contextmanager
        def open_io(exe, stop, report, map_id, *, expected_process=None):
            if map_id != circuit.LOBBY_MAP:
                self.assertEqual(expected_process, owner)
                events.append(map_id)
            yield io

        with patch.object(circuit, 'open_io', open_io), patch.object(circuit, 'LobbyEntry') as lobby:
            stages = tuple(Mock(map_id=stage.map_id, label=stage.label) for stage in circuit.STAGES)
            lobby.return_value.enter.side_effect = lambda entry: events.append('enter')
            with patch.object(circuit, 'STAGES', stages):
                circuit.run('game.exe', threading.Event(), Mock(), entry=ENTRY,
                            maximum=2, completed=lambda count: events.append(('count', count)))
                self.assertEqual(events, ['enter', *order, ('count', 1), 'enter', *order, ('count', 2)])
                events.clear()
                stages[-1].return_value.run.side_effect = Changed('wrong destination')
                with self.assertRaises(Changed):
                    circuit.run('game.exe', threading.Event(), Mock(), entry=ENTRY,
                                maximum=2, completed=lambda count: events.append(('count', count)))
                self.assertEqual(events, ['enter', *order])
