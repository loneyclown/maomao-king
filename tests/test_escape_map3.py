"""Map 3 uses map 1's simulated physics and the shared flight route, without game input."""
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from maomao.chat.native import SnapshotChanged
from maomao.party.escape import PORTAL_X, PORTAL_Y, LAND_X, LAND_Y
from maomao.party.escape_map3 import EscapeMap3, MAP_ID, run
from maomao.windows.desktop import Cancelled, Changed
from tests.test_escape_map1 import Simulation as FlightSimulation


class Simulation(FlightSimulation):
    def __init__(self):
        super().__init__()
        self.map_id, self.destination = MAP_ID, 921160600
        self.loop = EscapeMap3(self.reader, self.executor, self.messages.append, clock=lambda: self.seconds)


class EscapeMap3Tests(unittest.TestCase):
    def test_captured_map_identity_and_platform_match_shared_route(self):
        raw = json.loads((Path(__file__).parent/'fixtures/escape-map3-resources.json').read_text(encoding='utf-8'))
        self.assertEqual(MAP_ID, 921160500)
        self.assertEqual(EscapeMap3.map_id, raw['map_id'])
        self.assertEqual((raw['entry']['x'], raw['entry']['y']), (55, 165))
        self.assertEqual((raw['portal']['x'], raw['portal']['y']), (PORTAL_X, PORTAL_Y))
        self.assertLessEqual(raw['platform']['x1'], LAND_X)
        self.assertGreaterEqual(raw['platform']['x2'], PORTAL_X)
        self.assertEqual(raw['platform']['y1'], LAND_Y)
        self.assertEqual(raw['platform']['y2'], LAND_Y)

    def test_full_flight_landing_alignment_and_portal_with_map3_logs(self):
        sim = Simulation()
        message = sim.loop.run()
        self.assertIn('逃脱地图3已过门', message)
        self.assertEqual(len(sim.presses(115)), 2)
        self.assertLessEqual(sim.presses(115)[1]['y'], PORTAL_Y-10)
        self.assertTrue(all(not e['flight'] for e in sim.presses(39)))
        portal = sim.presses(38)[-1]
        self.assertLessEqual(abs(portal['x']-PORTAL_X), 5)
        self.assertLessEqual(abs(portal['y']-LAND_Y), 6)
        self.assertTrue(all('地图3' in text for text in sim.messages))
        self.assertEqual(sim.held, set())

    def test_maps_outside_flight_group_do_not_send_keys(self):
        for wrong_map in (921160100, 921160600):
            sim = Simulation()
            sim.map_id = wrong_map
            with self.assertRaisesRegex(TimeoutError, '地图3'):
                sim.loop.run()
            self.assertEqual(sim.events, [])

    def test_all_three_flight_fields_use_shared_route_with_actual_identity(self):
        for map_id in (921160300,921160400,921160500):
            with self.subTest(map_id=map_id):
                sim = Simulation()
                sim.map_id = map_id
                self.assertIn('地图3已过门',sim.loop.run())
                self.assertEqual(sim.loop.map_id,map_id)
                self.assertEqual(len(sim.presses(115)),2)
                self.assertTrue(any(f'实际飞行地图 {map_id}' in text for text in sim.messages))
                self.assertEqual(sim.held,set())

    def test_existing_buff_is_preserved_and_only_cancelled_at_height(self):
        sim = Simulation()
        sim.set_flight(True)
        sim.loop.run()
        self.assertEqual(len(sim.presses(115)), 1)
        self.assertLessEqual(sim.presses(115)[0]['y'], PORTAL_Y-10)

    def test_activation_retries_are_shared_and_report_map3(self):
        sim = Simulation()
        sim.activation_works = False
        def accept():
            if len(sim.presses(115))>=1:
                sim.activation_works = True
        sim.after_wait = accept
        self.assertIn('地图3已过门',sim.loop.run())
        self.assertEqual(len(sim.presses(115)),3)
        self.assertTrue(any('地图3：开启飞行，第2/4次' in text for text in sim.messages))
        self.assertEqual(sim.held,set())

    def test_cancel_retries_are_shared_and_report_map3(self):
        sim = Simulation()
        sim.cancel_works = False
        def accept():
            if len(sim.presses(115)) >= 3:
                sim.cancel_works = True
        sim.after_wait = accept
        sim.loop.run()
        self.assertEqual(len(sim.presses(115)), 4)
        self.assertTrue(any('地图3：取消飞行，第3/4次' in text for text in sim.messages))

    def test_early_expiry_does_not_reopen_buff_or_move_right(self):
        sim = Simulation()
        sim.expires = 2
        with self.assertRaisesRegex(Changed, 'BUFF已结束'):
            sim.loop.run()
        self.assertEqual(len(sim.presses(115)), 1)
        self.assertEqual(sim.presses(39), [])
        self.assertEqual(sim.held, set())

    def test_unknown_buff_prevents_input(self):
        sim = Simulation()
        sim.reader.flight_state.side_effect = SnapshotChanged('unknown')
        with self.assertRaises(TimeoutError):
            sim.loop.run()
        self.assertEqual(sim.events, [])

    def test_unconfirmed_landing_never_moves_right(self):
        sim = Simulation()
        sim.fall_speed = 0
        with self.assertRaisesRegex(TimeoutError, '未稳定落到'):
            sim.loop.run()
        self.assertEqual(sim.presses(39), [])
        self.assertEqual(sim.held, set())

    def test_cancel_and_focus_loss_release_held_up(self):
        for cancel in (True, False):
            sim = Simulation()
            def interrupt():
                if sim.seconds > 1:
                    if cancel:
                        sim.cancel = True
                    else:
                        sim.lost_focus = True
            sim.after_wait = interrupt
            with self.assertRaises(Cancelled if cancel else Changed):
                sim.loop.run()
            self.assertEqual(sim.held, set())

    def test_failed_portal_retries_up_then_stops(self):
        sim = Simulation()
        sim.portal_works = False
        with self.assertRaisesRegex(TimeoutError, '未确认换图'):
            sim.loop.run()
        self.assertGreater(len(sim.presses(38)), 3)
        self.assertEqual(sim.held, set())

    def test_wrapper_selects_map3_class_and_closes_shared_reader(self):
        reader, executor = Mock(), Mock()
        with patch('maomao.party.escape.LocationReader', return_value=reader), \
                patch.object(EscapeMap3, 'run', return_value='map3 done') as route:
            self.assertEqual(run('game.exe', executor, Mock(), Mock()), 'map3 done')
        route.assert_called_once_with()
        reader.close.assert_called_once()
        executor.release_all.assert_called_once()


if __name__ == '__main__':
    unittest.main()
