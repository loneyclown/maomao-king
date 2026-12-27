"""Map-5 offline simulation: no real memory access or keyboard input."""
import unittest
from unittest.mock import Mock, patch

from maomao.chat.native import SnapshotChanged
from maomao.party.escape_map5 import EscapeMap5, MAP_ID, run
from maomao.party.escape import RETURN_MAP
from maomao.windows.desktop import Cancelled, Changed
from tests.test_escape_map2 import Simulation as GroundSimulation


class Simulation(GroundSimulation):
    def __init__(self):
        super().__init__()
        self.map_id, self.destination = MAP_ID, 921160800
        self.x, self.y, self.monsters, self.kills = -1860, -181, 3, 1
        self.f_attempts, self.required_f_attempts = 0, 3
        self.clear_times = []
        self.loop = EscapeMap5(self.reader, self.executor, self.report, clock=lambda: self.seconds)

    def report(self, message):
        self.messages.append(message)
        if '再等待1秒' in message:
            self.clear_times.append(self.seconds)

    def key(self, vk, down):
        super().key(vk, down)
        if vk == 70 and down:
            self.f_attempts += 1
            if self.portal_works and self.f_attempts >= self.required_f_attempts:
                self.map_id = self.destination


class EscapeMap5Tests(unittest.TestCase):
    def assert_stopped(self, sim):
        self.assertEqual(sim.held, set())
        self.assertIsNone(sim.loop.held)

    def test_clear_wait_one_second_then_retry_f_until_confirmed_transition(self):
        sim = Simulation()
        self.assertIn('921160800', sim.loop.run())
        attacks, exits = sim.presses(112), sim.presses(70)
        self.assertEqual(MAP_ID, 921160700)
        self.assertEqual(len(attacks), 3)
        self.assertEqual(len(exits), 3)
        self.assertTrue(all(b['time']-a['time'] >= .5 for a,b in zip(attacks,attacks[1:])))
        self.assertTrue(all(b['time']-a['time'] >= .5 for a,b in zip(exits,exits[1:])))
        self.assertGreaterEqual(exits[0]['time']-sim.clear_times[-1], 1)
        self.assertLess(attacks[-1]['time'], exits[0]['time'])
        self.assertTrue(all(e['monsters'] == 0 for e in exits))
        self.assertEqual({e['key'] for e in sim.events}, {70,112})
        self.assertTrue(all((e['x'], e['y']) == (-1860,-181) for e in sim.events))
        self.assert_stopped(sim)

    def test_already_zero_still_waits_one_second(self):
        sim = Simulation()
        sim.monsters = 0
        sim.loop.run()
        self.assertEqual(sim.presses(112), [])
        self.assertGreaterEqual(sim.presses(70)[0]['time']-sim.clear_times[0], 1)

    def test_respawn_during_one_second_restarts_clear_and_delay(self):
        sim = Simulation()
        sim.monsters = 0
        spawned = False
        def respawn():
            nonlocal spawned
            if sim.clear_times and sim.seconds-sim.clear_times[0] >= .5 and not spawned:
                spawned = True
                sim.monsters = 1
        sim.after_wait = respawn
        sim.loop.run()
        self.assertEqual(len(sim.clear_times), 2)
        self.assertTrue(sim.presses(112))
        self.assertGreaterEqual(sim.presses(70)[0]['time']-sim.clear_times[-1], 1)

    def test_fleeting_zero_does_not_start_one_second_wait(self):
        sim = Simulation()
        counts = iter([3,3,0,0,3])
        original = sim.count
        sim.reader.mob_count.side_effect = lambda: next(counts, original())
        sim.loop.run()
        self.assertEqual(len(sim.clear_times), 1)
        self.assertEqual(len(sim.presses(112)), 3)

    def test_unknown_count_is_never_zero(self):
        sim = Simulation()
        sim.reader.mob_count.side_effect = SnapshotChanged('unknown')
        with self.assertRaisesRegex(TimeoutError, '2秒'):
            sim.loop.run()
        self.assertEqual(sim.events, [])
        self.assert_stopped(sim)

    def test_count_becomes_unknown_during_delay_prevents_f(self):
        sim = Simulation()
        sim.monsters = 0
        def unreadable():
            if sim.clear_times:
                raise SnapshotChanged('unknown')
        sim.on_count = unreadable
        with self.assertRaisesRegex(TimeoutError, '2秒'):
            sim.loop.run()
        self.assertEqual(sim.presses(70), [])
        self.assert_stopped(sim)

    def test_attack_timeout_never_sends_f(self):
        sim = Simulation()
        sim.kills = 0
        with self.assertRaisesRegex(TimeoutError, '30秒.*清空'):
            sim.loop.run()
        self.assertGreater(len(sim.presses(112)), 3)
        self.assertEqual(sim.presses(70), [])
        self.assert_stopped(sim)

    def test_f_timeout_stops_and_releases(self):
        sim = Simulation()
        sim.portal_works = False
        with self.assertRaisesRegex(TimeoutError, '按F30秒'):
            sim.loop.run()
        self.assertGreater(len(sim.presses(70)), 3)
        self.assert_stopped(sim)

    def test_respawn_between_f_attempts_clears_and_waits_again(self):
        sim = Simulation()
        spawned = False
        def respawn():
            nonlocal spawned
            if sim.f_attempts == 1 and not spawned:
                spawned = True
                sim.monsters = 1
        sim.after_wait = respawn
        sim.loop.run()
        self.assertEqual(len(sim.clear_times), 2)
        self.assertGreaterEqual(sim.presses(70)[1]['time']-sim.clear_times[1], 1)
        self.assertTrue(all(e['monsters'] == 0 for e in sim.presses(70)))

    def test_map_changes_during_attack_stops_before_f(self):
        sim = Simulation()
        def warp():
            if sim.presses(112):
                sim.map_id = 123
        sim.after_wait = warp
        with self.assertRaisesRegex(Changed, '地图5已更换'):
            sim.loop.run()
        self.assertEqual(sim.presses(70), [])
        self.assert_stopped(sim)

    def test_lobby_return_is_not_reported_as_success(self):
        sim = Simulation()
        sim.destination = RETURN_MAP
        with self.assertRaisesRegex(Changed, '返回逃脱大厅'):
            sim.loop.run()
        self.assert_stopped(sim)

    def test_destination_requires_two_consecutive_samples(self):
        sim = Simulation()
        sim.required_f_attempts = 1
        reads = 0
        def unstable():
            nonlocal reads
            if sim.f_attempts:
                reads += 1
                if reads == 2:
                    sim.map_id = MAP_ID
        sim.on_location = unstable
        sim.loop.run()
        self.assertEqual(len(sim.presses(70)), 2)

    def test_waiting_in_wrong_map_sends_no_keys(self):
        sim = Simulation()
        sim.map_id = RETURN_MAP
        with self.assertRaisesRegex(TimeoutError, '60秒'):
            sim.loop.run()
        self.assertEqual(sim.events, [])

    def test_delayed_entry_sends_keys_only_after_entry(self):
        sim = Simulation()
        sim.map_id = RETURN_MAP
        def enter():
            if sim.seconds >= 1 and sim.map_id == RETURN_MAP:
                sim.map_id = MAP_ID
        sim.after_wait = enter
        sim.loop.run()
        self.assertGreaterEqual(sim.presses(112)[0]['time'], 1)

    def test_wrong_process_prevents_input(self):
        sim = Simulation()
        sim.reader.process_identity = (100, 1.2)
        with self.assertRaisesRegex(Changed, '进程不一致'):
            sim.loop.run()
        self.assertEqual(sim.events, [])
        self.assert_stopped(sim)

    def test_stop_and_focus_loss_during_attack_or_f_release_all_keys(self):
        for key in (112,70):
            for cancel in (False,True):
                with self.subTest(key=key,cancel=cancel):
                    sim = Simulation()
                    def interrupt():
                        if key in sim.held:
                            if cancel:
                                sim.cancel = True
                            else:
                                sim.lost_focus = True
                    sim.after_wait = interrupt
                    with self.assertRaises(Cancelled if cancel else Changed):
                        sim.loop.run()
                    self.assert_stopped(sim)

    def test_wrapper_reuses_read_only_reader_and_releases_on_failure(self):
        reader,executor = Mock(),Mock()
        with patch('maomao.party.escape_map2.LocationReader',return_value=reader), \
                patch.object(EscapeMap5,'run',side_effect=Changed('failed')):
            with self.assertRaisesRegex(Changed,'failed'):
                run('game.exe',executor,Mock(),Mock())
        reader.close.assert_called_once()
        executor.release_all.assert_called_once()


if __name__ == '__main__':
    unittest.main()
