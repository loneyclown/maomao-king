"""Map-2 offline simulation; never opens the game or sends real keys."""
import unittest
from unittest.mock import Mock, patch

from maomao.chat.native import SnapshotChanged
from maomao.party.escape_map2 import EscapeMap2, MAP_ID, RETURN_MAP, PORTAL_X, PLATFORM_Y, run
from maomao.windows.desktop import Cancelled, Changed


class Simulation:
    def __init__(self):
        self.seconds, self.x, self.y, self.monsters = 0, -835, -75, 12
        self.map_id, self.destination = MAP_ID, 921160300
        self.held, self.events, self.messages = set(), [], []
        self.kills, self.pending_kills = 4, []
        self.walk_speed, self.hook_speed, self.hook_target = 180, 600, None
        self.portal_x, self.platform_y = PORTAL_X, PLATFORM_Y
        self.min_x, self.max_x = -1170, 1574
        self.teleport_distance = 400
        self.hook_works, self.portal_works = True, True
        self.hook_failures, self.hook_drift, self.hook_y = 0, 0, PLATFORM_Y
        self.cancel, self.lost_focus = False, False
        self.on_location = lambda: None
        self.on_count = lambda: None
        self.after_wait = lambda: None
        self.reader = Mock(process_identity=(99, 1.2))
        self.reader.location.side_effect = self.location
        self.reader.mob_count.side_effect = self.count
        self.executor = Mock(expected=(7, 99, 1.2))
        self.executor.check.side_effect = self.check
        self.executor.key.side_effect = self.key
        self.executor.release_all.side_effect = self.release
        self.executor.wait.side_effect = self.wait
        self.loop = EscapeMap2(self.reader, self.executor, self.messages.append, clock=lambda: self.seconds)

    def check(self):
        if self.cancel:
            raise Cancelled()
        if self.lost_focus:
            raise Changed('失焦')

    def location(self):
        self.on_location()
        return dict(map_id=self.map_id, x=round(self.x), y=round(self.y))

    def count(self):
        self.on_count()
        return self.monsters

    def key(self, vk, down):
        self.check()
        self.events.append(dict(key=vk, down=down, time=self.seconds, x=round(self.x), y=round(self.y),
                                monsters=self.monsters, held=set(self.held)))
        if not down:
            self.held.discard(vk)
            return
        self.held.add(vk)
        if vk == 112:
            self.pending_kills.append(self.seconds+.2)
        if vk == 32 and self.map_id == MAP_ID and 39 in self.held:
            self.x = min(self.max_x,self.x+self.teleport_distance)
        if vk == 66:
            if self.hook_failures:
                self.hook_failures -= 1
            elif self.hook_works:
                self.hook_target = self.hook_y
                self.x += self.hook_drift
        if vk == 38 and abs(round(self.x)-self.portal_x) <= 5 and abs(round(self.y)-self.platform_y) <= 8 and not self.monsters:
            if self.portal_works:
                self.map_id = self.destination

    def release(self):
        self.held.clear()

    def wait(self, seconds):
        self.check()
        self.seconds += seconds
        due = [t for t in self.pending_kills if t <= self.seconds]
        self.monsters = max(0, self.monsters-self.kills*len(due))
        self.pending_kills = [t for t in self.pending_kills if t > self.seconds]
        if 39 in self.held:
            self.x = min(self.max_x, self.x+self.walk_speed*seconds)
        if 37 in self.held:
            self.x = max(self.min_x, self.x-self.walk_speed*seconds)
        if self.hook_target is not None:
            self.y = max(self.hook_target, self.y-self.hook_speed*seconds)
        self.after_wait()
        self.check()

    def presses(self, vk):
        return [e for e in self.events if e['down'] and e['key'] == vk]


class EscapeMap2Tests(unittest.TestCase):
    def assert_stopped(self, sim):
        self.assertEqual(sim.held, set())
        self.assertIsNone(sim.loop.held)

    def test_full_route_attacks_during_movement_clears_hooks_and_enters(self):
        sim = Simulation()
        self.assertIn('921160300', sim.loop.run())
        attacks = sim.presses(112)
        self.assertEqual(len(attacks), 3)
        self.assertTrue(any(39 in attack['held'] for attack in attacks))
        self.assertTrue(sim.presses(32))
        self.assertTrue(all(39 in event['held'] for event in sim.presses(32)))
        self.assertTrue(all(b['time']-a['time'] >= .5 for a, b in zip(attacks, attacks[1:])))
        self.assertEqual(len(sim.presses(66)), 1)
        hook = sim.presses(66)[0]
        self.assertLessEqual(abs(hook['x']-PORTAL_X), 25)
        self.assertEqual(hook['monsters'], 0)
        self.assertNotIn(39, hook['held'])
        up = sim.presses(38)
        self.assertGreaterEqual(len(up), 1)
        self.assertLessEqual(abs(up[0]['x']-PORTAL_X), 35)
        self.assertLessEqual(abs(up[0]['y']-PLATFORM_Y), 8)
        self.assertTrue(all(e['time'] < hook['time'] for e in attacks))
        self.assert_stopped(sim)

    def test_already_empty_map_skips_f1(self):
        sim = Simulation()
        sim.monsters = 0
        sim.loop.run()
        self.assertEqual(sim.presses(112), [])
        self.assertEqual(len(sim.presses(66)), 1)

    def test_zero_must_be_confirmed_three_times(self):
        sim = Simulation()
        sim.kills = 0
        counts = iter([12, 12, 0, 0, 6, 0, 0, 0])
        observed = []
        def fluctuate():
            sim.monsters = next(counts, 0)
            observed.append(sim.monsters)
        sim.on_count = fluctuate
        sim.loop.run()
        self.assertEqual(observed[:8], [12, 12, 0, 0, 6, 0, 0, 0])
        self.assertEqual(sim.monsters, 0)

    def test_clear_timeout_stops_f1_and_never_hooks(self):
        sim = Simulation()
        sim.kills = 0
        with self.assertRaisesRegex(TimeoutError, '未确认怪物清空'):
            sim.loop.run()
        self.assertGreater(len(sim.presses(112)), 1)
        self.assertEqual(sim.presses(66), [])
        self.assertEqual(sim.presses(38), [])
        self.assert_stopped(sim)

    def test_unreadable_count_is_not_zero_and_does_not_send_keys(self):
        sim = Simulation()
        sim.reader.mob_count.side_effect = SnapshotChanged('unknown')
        with self.assertRaisesRegex(TimeoutError, '无法确认'):
            sim.loop.run()
        self.assertEqual(sim.events, [])
        self.assert_stopped(sim)

    def test_transient_unknown_releases_right_before_retry(self):
        sim = Simulation()
        raised = []
        def transient():
            if sim.x > -700 and not raised:
                raised.append(True)
                raise SnapshotChanged('transient')
            if len(raised) == 1:
                self.assertEqual(sim.held, set())
                raised.append(True)
        sim.on_count = transient
        sim.loop.run()
        self.assertEqual(len(raised), 2)
        self.assert_stopped(sim)

    def test_persistent_unknown_while_moving_stops_before_hook(self):
        sim = Simulation()
        def unknown():
            if sim.x > -700:
                raise SnapshotChanged('unknown')
        sim.on_count = unknown
        with self.assertRaises(TimeoutError):
            sim.loop.run()
        self.assertEqual(sim.presses(66), [])
        self.assert_stopped(sim)

    def test_monsters_reappearing_after_clear_prevent_hook(self):
        sim = Simulation()
        def respawn():
            if sim.loop.cleared:
                sim.monsters = 1
        sim.on_count = respawn
        with self.assertRaisesRegex(Changed, '重新出现'):
            sim.loop.run()
        self.assertEqual(sim.presses(66), [])
        self.assert_stopped(sim)

    def test_alignment_stall_prevents_hook(self):
        sim = Simulation()
        sim.monsters, sim.walk_speed = 0, 0
        with self.assertRaisesRegex(TimeoutError, '未对齐光门X'):
            sim.loop.run()
        self.assertEqual(sim.presses(66), [])
        self.assert_stopped(sim)

    def test_overshoot_is_corrected_left_before_hook(self):
        sim = Simulation()
        sim.x, sim.monsters = PORTAL_X+70, 0
        sim.loop.run()
        self.assertTrue(sim.presses(37))
        self.assertLessEqual(abs(sim.presses(66)[0]['x']-PORTAL_X), 25)

    def test_hook_retries_up_to_three_times(self):
        sim = Simulation()
        sim.hook_failures = 2
        sim.loop.run()
        self.assertEqual(len(sim.presses(66)), 3)
        hooks = sim.presses(66)
        self.assertTrue(all(b['time']-a['time'] >= 2 for a, b in zip(hooks, hooks[1:])))
        self.assert_stopped(sim)

    def test_hook_failure_never_attempts_portal_from_lower_platform(self):
        sim = Simulation()
        sim.hook_works = False
        sim.y = 45
        with self.assertRaisesRegex(TimeoutError, '未确认钩锁'):
            sim.loop.run()
        self.assertEqual(len(sim.presses(66)), 3)
        self.assertEqual(sim.presses(38), [])
        self.assert_stopped(sim)

    def test_passing_through_platform_height_is_not_landing(self):
        sim = Simulation()
        sim.hook_y = -450
        with self.assertRaisesRegex(TimeoutError, '未确认钩锁'):
            sim.loop.run()
        self.assertEqual(sim.presses(38), [])
        self.assert_stopped(sim)

    def test_already_on_upper_platform_does_not_press_b(self):
        sim = Simulation()
        sim.y = PLATFORM_Y
        sim.loop.run()
        self.assertEqual(sim.presses(66), [])

    def test_hook_horizontal_drift_is_corrected_before_portal(self):
        sim = Simulation()
        sim.hook_drift = 70
        sim.loop.run()
        self.assertTrue(sim.presses(37))
        self.assertLessEqual(abs(sim.presses(38)[0]['x']-PORTAL_X), 35)

    def test_falling_off_platform_during_final_alignment_stops(self):
        sim = Simulation()
        def fall():
            if sim.messages and '反复按上' in sim.messages[-1]:
                sim.y, sim.hook_target = 45, None
        sim.on_location = fall
        with self.assertRaisesRegex(Changed, '离开光门平台'):
            sim.loop.run()
        self.assertEqual(sim.presses(38), [])
        self.assert_stopped(sim)

    def test_portal_timeout_retries_up_then_stops(self):
        sim = Simulation()
        sim.portal_works = False
        with self.assertRaisesRegex(TimeoutError, '未确认换图'):
            sim.loop.run()
        self.assertGreater(len(sim.presses(38)), 3)
        self.assert_stopped(sim)

    def test_return_to_lobby_is_not_success(self):
        sim = Simulation()
        sim.destination = RETURN_MAP
        with self.assertRaisesRegex(Changed, '大厅'):
            sim.loop.run()
        self.assert_stopped(sim)

    def test_wrong_process_and_cancel_prevent_input(self):
        for cancel in (False, True):
            sim = Simulation()
            if cancel:
                sim.cancel = True
            else:
                sim.reader.process_identity = (100, 1.2)
            with self.assertRaises(Cancelled if cancel else Changed):
                sim.loop.run()
            self.assertEqual(sim.events, [])
            self.assert_stopped(sim)

    def test_cancel_or_focus_loss_during_attacks_releases_all_keys(self):
        for cancel in (False, True):
            sim = Simulation()
            def interrupt():
                if 112 in sim.held:
                    if cancel:
                        sim.cancel = True
                    else:
                        sim.lost_focus = True
            sim.after_wait = interrupt
            with self.assertRaises(Cancelled if cancel else Changed):
                sim.loop.run()
            self.assert_stopped(sim)

    def test_map_change_while_attacking_stops(self):
        sim = Simulation()
        def warp():
            if sim.x > -700:
                sim.map_id = 123
        sim.after_wait = warp
        with self.assertRaisesRegex(Changed, '地图2已更换'):
            sim.loop.run()
        self.assert_stopped(sim)

    def test_wait_for_map2_does_not_attack_in_another_map(self):
        sim = Simulation()
        sim.map_id = RETURN_MAP
        def enter():
            if sim.seconds >= .3 and sim.map_id == RETURN_MAP:
                sim.map_id = MAP_ID
        sim.after_wait = enter
        sim.loop.run()
        self.assertGreaterEqual(sim.events[0]['time'], .3)
        sim = Simulation()
        sim.map_id = RETURN_MAP
        with self.assertRaisesRegex(TimeoutError, '60秒'):
            sim.loop.run()
        self.assertEqual(sim.events, [])

    def test_reader_is_closed_if_route_fails(self):
        reader, executor = Mock(), Mock()
        with patch('maomao.party.escape_map2.LocationReader', return_value=reader), \
                patch.object(EscapeMap2, 'run', side_effect=Changed('failed')):
            with self.assertRaises(Changed):
                run('game.exe', executor, Mock(), Mock())
        reader.close.assert_called_once()
        executor.release_all.assert_called_once()


if __name__ == '__main__':
    unittest.main()
