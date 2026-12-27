"""Direct-door variant preserves the original circuit; offline inputs only."""
from contextlib import ExitStack, nullcontext
import unittest
from unittest.mock import MagicMock, Mock, patch

from maomao.actions.background import MovementPositionUnknown
from maomao.party.moo_circuit import MooCircuit
from maomao.chat.native import SnapshotChanged
from maomao.party.moo_direct_circuit import (
    LOBBY_MAP, MooBackgroundExecutor, MooDirectCircuit, MooLobbyEntry, MooMap2Direct, run,
)
from maomao.party.moo_map1 import MooMap1
from maomao.party.moo_map2 import MooMap2, STATUES, PLATFORM_Y
from maomao.party.moo_map3 import MooMap3
from maomao.windows.desktop import Changed
from tests.test_moo_map2 import Simulation
from tests.test_pirate_circuit import ENTRY


class MooDirectTests(unittest.TestCase):
    def simulation(self):
        sim=Simulation()
        sim.loop=MooMap2Direct(sim.reader,sim.executor,sim.messages.append,clock=lambda:sim.seconds)
        for name in ('climb_rope','click_statue','collect_drops'):
            setattr(sim.loop,name,Mock(side_effect=AssertionError('must skip statue route')))
        return sim

    def test_background_circuit_only_substitutes_the_map2_route(self):
        self.assertEqual(MooCircuit.routes,(MooMap1,MooMap2,MooMap3))
        self.assertEqual(MooDirectCircuit.routes,(MooMap1,MooMap2Direct,MooMap3))
        self.assertIs(MooDirectCircuit.run,MooCircuit.run)

    def circuit_at(self, map_id, *, modal=False):
        lobby, executor, completed, restore = Mock(), Mock(), Mock(), Mock(return_value=3)
        lobby.reader.base = 0
        lobby.reader.qword.return_value = int(modal)
        lobby.reader.location.return_value = {'map_id': map_id}
        lobby.reader.character_name.return_value = '姆嗚测试角色'
        lobby.read.side_effect = lambda action: action()
        executor.expected = (7, 99, 1.0)
        lobby.reader.process_identity = (99, 1.0)
        circuit = MooDirectCircuit(lobby, executor, Mock(), completed, ENTRY, restore)
        return circuit, lobby.reader.location.return_value

    def test_start_in_verified_moo_floor_and_continue_remaining_rounds(self):
        routes = MooDirectCircuit.routes
        maps = [route.map_id for route in routes] + [LOBBY_MAP]
        for index, start in enumerate(maps[:-1]):
            with self.subTest(start=start):
                circuit, location = self.circuit_at(start)

                def enter():
                    self.assertEqual(location['map_id'], LOBBY_MAP)
                    location['map_id'] = maps[0]

                def stage(route, *, resuming=False):
                    self.assertEqual(location['map_id'], route.map_id)
                    location['map_id'] = maps[maps.index(route.map_id)+1]

                circuit.enter = Mock(side_effect=enter)
                circuit.run_stage = Mock(side_effect=stage)
                circuit.run(5)
                circuit.restore_count.assert_called_once_with('姆嗚测试角色')
                circuit.enter.assert_called_once_with()
                stages = circuit.run_stage.call_args_list
                self.assertEqual([call.args[0] for call in stages], [*routes[index:], *routes])
                self.assertEqual([call.kwargs for call in stages], [{'resuming': True}] + [{}] * (len(stages)-1))
                self.assertEqual([call.args for call in circuit.completed.call_args_list], [(4,), (5,)])

    def test_dungeon_start_rejects_an_unrelated_map_or_open_dialog(self):
        for map_id, message in ((123, '组队流程地图不符'), (MooMap1.map_id, '请关闭后再启动')):
            with self.subTest(map_id=map_id):
                circuit, _ = self.circuit_at(map_id, modal=True)
                circuit.run_stage = Mock()
                with self.assertRaisesRegex(Changed, message):
                    circuit.run(1)
                circuit.run_stage.assert_not_called()
                circuit.restore_count.assert_not_called()
                circuit.completed.assert_not_called()

    def test_ground_entry_walks_right_to_portal_without_statues_or_pickup(self):
        sim=self.simulation()
        self.assertIn('867156100',sim.loop.run())
        self.assertEqual(sim.clicks,[])
        for vk in (67,90,66,115,112):self.assertEqual(sim.presses(vk),[])
        self.assertTrue(sim.presses(39))
        self.assertTrue(sim.presses(38))
        first_up = sim.presses(38)[0]['time']
        self.assertEqual(len([e for e in sim.presses(39) if e['time'] < first_up]), 1)
        self.assertGreaterEqual(sim.events[0]['time'],1.5)
        sim.reader.drops.assert_not_called()
        sim.reader.viewport.assert_not_called()
        self.assertEqual(sim.held,set())

    def test_platform_start_also_walks_down_before_door(self):
        sim=self.simulation()
        sim.x,sim.y=STATUES[2],PLATFORM_Y
        sim.loop.run()
        self.assertTrue(all(e['y']==72 for e in sim.presses(38)))
        self.assertEqual(sim.map_id,867156100)

    def test_blocked_door_retries_then_stops_without_falling_back_to_statues(self):
        sim=self.simulation()
        sim.portal_works=False
        with self.assertRaisesRegex(TimeoutError,'30秒'):sim.loop.run()
        self.assertGreater(len(sim.presses(38)),5)
        self.assertEqual(sim.clicks,[])
        self.assertEqual(sim.presses(90),[])
        self.assertEqual(sim.held,set())

    def test_wrong_map_never_moves(self):
        sim=self.simulation()
        sim.map_id=123
        with self.assertRaises(Changed):sim.loop.run()
        self.assertEqual(sim.events,[])

    def test_lobby_uses_game_ids_7_and_0_even_when_their_row_indices_differ(self):
        for already_open in (False, True):
            with self.subTest(already_open=already_open):
                io = Mock()
                io.reader.base = 0
                io.reader.qword.return_value = int(already_open)
                io.read.side_effect = lambda action: action()
                io.calibrated_size.return_value = ENTRY['baseline']
                io.position.side_effect = [{'map_id': LOBBY_MAP}]*5 + [{'map_id': MooMap1.map_id}]*2
                first = dict(menu=dict(dialog_type=6, text='組隊任務'), confirmable=True, buttons=[
                    dict(id=1, label='廢棄都市'), dict(id=7, label='嬰兒綠水靈進入<姆嗚遺跡>')])
                second = dict(menu=dict(dialog_type=6, text='<姆嗚的遺跡>'), confirmable=True, buttons=[
                    dict(id=4, label='復仇戒指'), dict(id=0, label='執行副本')])
                io.menu.read_buttons.side_effect = [first, second]
                size = dict(width=1280, height=720, dpi=120) if already_open else ENTRY['baseline']
                with patch('maomao.party.moo_direct_circuit.geometry', return_value=size) as geometry, \
                        patch('maomao.party.moo_direct_circuit.click') as click:
                    MooLobbyEntry(io, Mock()).enter(ENTRY)
                self.assertEqual(geometry.called, not already_open)
                if already_open:
                    click.assert_not_called()
                else:
                    click.assert_called_once_with(io.reader, 541, 582, LOBBY_MAP, no_modal=True)
                self.assertEqual([call.args for call in io.menu.submit_button.call_args_list],
                                 [(first, 1), (second, 1)])

    def test_wrong_rotation_does_not_submit_id_7(self):
        io = Mock()
        io.position.return_value = dict(map_id=LOBBY_MAP)
        io.calibrated_size.return_value = ENTRY['baseline']
        io.reader.base = 0
        io.reader.qword.return_value = 1
        io.read.side_effect = lambda action: action()
        io.menu.read_buttons.return_value = dict(
            menu=dict(dialog_type=6, text='組隊任務'), confirmable=True,
            buttons=[dict(id=7, label='嬰兒綠水靈星期日<姆嗚遺跡>')])
        with self.assertRaises(SnapshotChanged):
            MooLobbyEntry(io, Mock()).enter(ENTRY)
        io.menu.submit_button.assert_not_called()

    def test_background_key_wait_can_cross_a_map_transition_and_release(self):
        io = Mock()
        io.reader.process_identity = (99, 1.)
        motion = io.motion.return_value = MagicMock()
        movement = motion.__enter__.return_value
        with patch('maomao.party.moo_direct_circuit.geometry', return_value=dict(hwnd=7)), ExitStack() as stack:
            executor = MooBackgroundExecutor(io, stack)
            executor.wait(.1)
            io.motion.assert_not_called()
            executor.key(38, True)
            executor.wait(.08)
            executor.key(38, False)
        self.assertEqual([call.args for call in movement.key.call_args_list], [(38, True), (38, False)])
        motion.__exit__.assert_called_once()

    def test_key_preflight_failure_discards_native_movement_before_next_attempt(self):
        io = Mock()
        io.reader.process_identity = (99, 1.)
        first, second = MagicMock(), MagicMock()
        io.motion.side_effect = [first, second]
        first.__enter__.return_value.key.side_effect = MovementPositionUnknown('地图或坐标正在更新')
        with patch('maomao.party.moo_direct_circuit.geometry', return_value=dict(hwnd=7)), ExitStack() as stack:
            executor = MooBackgroundExecutor(io, stack)
            with self.assertRaises(MovementPositionUnknown):
                executor.key(38, True)
            first.__exit__.assert_called_once()
            executor.key(38, False)
            executor.key(38, True)
            executor.key(38, False)
        first.__enter__.return_value.key.assert_called_once_with(38, True)
        self.assertEqual([call.args for call in second.__enter__.return_value.key.call_args_list],
                         [(38, True), (38, False)])
        second.__exit__.assert_called_once()

    def test_wrapper_keeps_counting_on_the_shared_circuit(self):
        lobby, callback = Mock(), Mock()
        lobby.reader.process_identity = (99, 1.)
        with patch('maomao.party.moo_direct_circuit.open_io', return_value=nullcontext(lobby)), \
                patch('maomao.party.moo_direct_circuit.geometry', return_value=dict(hwnd=7)), \
                patch.object(MooDirectCircuit, 'run', autospec=True, return_value='done') as loop:
            self.assertEqual(run('game.exe', Mock(), Mock(), entry=ENTRY, maximum=3, completed=callback), 'done')
        circuit, count = loop.call_args.args
        self.assertIs(circuit.completed, callback)
        self.assertEqual(count, 3)


if __name__=='__main__':unittest.main()
