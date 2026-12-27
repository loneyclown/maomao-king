"""Simulate interruption and continuation inside one counted party task."""
import unittest
from unittest.mock import Mock, patch

from maomao.actions.background import MovementModalBusy, MovementPositionUnknown
from maomao.party.escape_circuit import LOBBY_MAP
from maomao.party.moo_direct_circuit import MooDirectCircuit
from maomao.party.recovery import recover_step
from maomao.windows.desktop import Cancelled, Changed
from tests.test_escape_circuit import Simulation


class PartyRecoveryTests(unittest.TestCase):
    def test_moo_continues_current_stage_and_counts_after_return(self):
        sim = Simulation()
        lobby = Mock(reader=sim.reader)
        circuit = MooDirectCircuit(lobby, sim.executor, Mock(), sim.progress.append, {})
        circuit.clock = lambda: sim.seconds
        sim.reader.position.side_effect = sim.reader.location.side_effect
        sim.reader.base = 0
        sim.reader.qword.side_effect = lambda _: int(sim.seconds < 1)
        first, second, third = circuit.routes
        stages = []

        def stage(route, *, resuming=False):
            stages.append((route, resuming))
            if route is first and not resuming:
                raise MovementModalBusy('游戏对话尚未关闭')
            sim.map_id = {first: second.map_id, second: third.map_id, third: LOBBY_MAP}[route]

        with patch.object(circuit, 'enter', side_effect=lambda: setattr(sim, 'map_id', first.map_id)), \
                patch.object(circuit, 'run_stage', side_effect=stage):
            circuit.run(1)
        self.assertEqual(stages, [(first, False), (first, True), (second, False), (third, False)])
        self.assertEqual(sim.progress, [1])
        self.assertGreaterEqual(sim.seconds, 1)

    def test_two_observations_are_required_before_using_next_map_without_replay(self):
        sim = Simulation()
        action = Mock(side_effect=TimeoutError('消息未消费'))
        resume = Mock()
        observe = Mock(side_effect=[2, 1, 2, 2])
        next_map = recover_step(action, observe, sim.wait, Mock(), current=1, following=(2,),
                                resume=resume, clock=lambda: sim.seconds)
        self.assertEqual(next_map, 2)
        self.assertEqual(observe.call_count, 4)
        action.assert_called_once()
        resume.assert_not_called()

    def test_unknown_delivery_on_same_map_does_not_restart_stage(self):
        sim = Simulation()
        action = Mock(side_effect=TimeoutError('消息未消费'))
        resume = Mock()
        with self.assertRaisesRegex(TimeoutError, '消息未消费'):
            recover_step(action, lambda: 1, sim.wait, Mock(), current=1, following=(2,),
                         resume=resume, clock=lambda: sim.seconds)
        resume.assert_not_called()

    def test_unexpected_destination_stops_with_a_map_error(self):
        sim = Simulation()
        action = Mock(side_effect=MovementPositionUnknown('坐标正在更新'))
        resume = Mock()
        with self.assertRaisesRegex(Changed, '地图 3 不属于当前交接'):
            recover_step(action, lambda: 3, sim.wait, Mock(), current=1, following=(2,),
                         resume=resume, clock=lambda: sim.seconds)
        resume.assert_not_called()

    def test_repeat_limit_and_cancellation(self):
        sim = Simulation()
        action = Mock(side_effect=MovementPositionUnknown('坐标正在更新'))
        with self.assertRaises(MovementPositionUnknown):
            recover_step(action, lambda: 1, sim.wait, Mock(), current=1, resume=action,
                         clock=lambda: sim.seconds)
        self.assertEqual(action.call_count, 3)

        observe = Mock()
        with self.assertRaises(Cancelled):
            recover_step(Mock(side_effect=Cancelled), observe, sim.wait, Mock(), current=1,
                         following=(2,), clock=lambda: sim.seconds)
        observe.assert_not_called()
