"""Offline flight/landing simulation: no game, keyboard, real waits or process handles."""
import unittest
from unittest.mock import Mock, patch

from maomao.chat.native import SnapshotChanged
from maomao.party.escape import EscapeMap1, MAP_ID, RETURN_MAP, PORTAL_X, PORTAL_Y, LAND_Y, run
from maomao.windows.desktop import Cancelled, Changed


class Simulation:
    def __init__(self):
        self.seconds, self.x, self.y = 0, 55, 165
        self.map_id, self.destination = MAP_ID, 921160200
        self.active, self.source = False, 0
        self.held, self.events, self.messages = set(), [], []
        self.flight_speed, self.walk_speed, self.fall_speed = 180, 180, 180
        self.activation_works = self.cancel_works = self.portal_works = True
        self.pending, self.expires = None, None
        self.cancel, self.lost_focus = False, False
        self.on_location = lambda: None
        self.on_flight = lambda: None
        self.after_wait = lambda: None
        self.reader = Mock(process_identity=(99, 1.2))
        self.reader.location.side_effect = self.location
        self.reader.flight_state.side_effect = self.flight
        self.executor = Mock(expected=(7, 99, 1.2))
        self.executor.check.side_effect = self.check
        self.executor.wait.side_effect = self.wait
        self.executor.key.side_effect = self.key
        self.executor.release_all.side_effect = self.release
        self.loop = EscapeMap1(self.reader, self.executor, self.messages.append, clock=lambda: self.seconds)

    def check(self):
        if self.cancel:
            raise Cancelled()
        if self.lost_focus:
            raise Changed('失焦')

    def location(self):
        self.on_location()
        return dict(map_id=self.map_id, x=round(self.x), y=round(self.y))

    def flight(self):
        self.on_flight()
        return dict(value=int(self.active), source=self.source, active=self.active and self.source == 30021237)

    def set_flight(self, active):
        self.active, self.source = active, 30021237 if active else 0

    def key(self, vk, down):
        self.check()
        self.events.append(dict(key=vk, down=down, time=self.seconds, x=self.x, y=self.y,
                                flight=self.active, held=set(self.held)))
        if not down:
            self.held.discard(vk)
            return
        self.held.add(vk)
        if vk == 115:
            if (not self.active and self.activation_works) or (self.active and self.cancel_works):
                self.pending = (self.seconds+.15, not self.active)
        if vk == 38 and not self.active and abs(self.x-PORTAL_X) <= 5 and abs(self.y-LAND_Y) <= 6:
            if self.portal_works:
                self.map_id = self.destination

    def release(self):
        self.held.clear()

    def wait(self, seconds):
        self.check()
        self.seconds += seconds
        if self.pending and self.seconds >= self.pending[0]:
            self.set_flight(self.pending[1])
            self.pending = None
        if self.expires is not None and self.seconds >= self.expires:
            self.set_flight(False)
        if self.active and 38 in self.held:
            self.y -= self.flight_speed*seconds
        elif not self.active and self.y < LAND_Y:
            self.y = min(LAND_Y, self.y+self.fall_speed*seconds)
        if 39 in self.held:
            self.x += self.walk_speed*seconds
        if 37 in self.held:
            self.x -= self.walk_speed*seconds
        self.after_wait()
        self.check()

    def presses(self, vk):
        return [e for e in self.events if e['key'] == vk and e['down']]


class EscapeMap1Tests(unittest.TestCase):
    def assert_stopped(self, sim):
        self.assertEqual(sim.held, set())
        self.assertIsNone(sim.loop.held)

    def test_full_route_confirms_buff_lands_aligns_and_enters_once(self):
        sim = Simulation()
        message = sim.loop.run()
        self.assertIn('921160200', message)
        self.assertEqual(len(sim.presses(115)), 2)
        cancel = sim.presses(115)[1]
        self.assertTrue(PORTAL_Y-20 <= cancel['y'] <= PORTAL_Y-10)
        self.assertNotIn(38, cancel['held'])
        for movement in sim.presses(39)+sim.presses(37):
            self.assertFalse(movement['flight'])
            self.assertAlmostEqual(movement['y'], LAND_Y)
        up = sim.presses(38)
        self.assertGreaterEqual(len(up), 2)
        self.assertTrue(all(abs(event['x']-PORTAL_X)<=35 for event in up if not event['flight']))
        self.assertTrue(up[0]['flight'])
        self.assertFalse(up[-1]['flight'])
        self.assertLessEqual(abs(up[-1]['x']-PORTAL_X), 5)
        self.assert_stopped(sim)

    def test_existing_buff_is_not_toggled_off_before_ascent(self):
        sim = Simulation()
        sim.set_flight(True)
        sim.loop.run()
        self.assertEqual(len(sim.presses(115)), 1)
        self.assertLessEqual(sim.presses(115)[0]['y'], PORTAL_Y-10)

    def test_no_up_until_delayed_activation_is_confirmed(self):
        sim = Simulation()
        sim.loop.run()
        self.assertGreaterEqual(sim.presses(38)[0]['time'], .15)
        self.assertTrue(sim.presses(38)[0]['flight'])

    def test_failed_activation_retries_four_times_without_moving(self):
        sim = Simulation()
        sim.activation_works = False
        with self.assertRaisesRegex(TimeoutError, '开启飞行共尝试4次'):
            sim.loop.run()
        self.assertEqual([e['key'] for e in sim.events], [115]*4)
        self.assertTrue(all(b['time']-a['time']>=3 for a,b in zip(sim.presses(115),sim.presses(115)[1:])))
        self.assert_stopped(sim)

    def test_activation_succeeds_after_two_ignored_attempts(self):
        sim = Simulation()
        sim.activation_works = False
        def accept_third():
            if len(sim.presses(115)) >= 2:
                sim.activation_works = True
        sim.after_wait = accept_third
        self.assertIn('已过门',sim.loop.run())
        activations=[event for event in sim.presses(115) if not event['flight']]
        self.assertEqual(len(activations),3)
        self.assertTrue(all(event['y']==165 for event in activations))
        self.assertTrue(any('开启飞行，第3/4次' in message for message in sim.messages))
        self.assert_stopped(sim)

    def test_enter_transition_waits_before_first_f4(self):
        sim = Simulation()
        sim.loop.run()
        self.assertGreaterEqual(sim.presses(115)[0]['time'],1)

    def test_late_activation_during_retry_recheck_is_not_toggled_off(self):
        sim = Simulation()
        sim.activation_works = False
        def delayed():
            if len(sim.presses(115))==1 and sim.seconds>=4.18:
                sim.set_flight(True)
        sim.after_wait = delayed
        sim.loop.enable_flight()
        self.assertEqual(len(sim.presses(115)),1)
        self.assertTrue(sim.active)

    def test_unknown_after_first_f4_prevents_retry_and_movement(self):
        sim = Simulation()
        sim.activation_works = False
        def unknown():
            if sim.presses(115):
                raise SnapshotChanged('unknown')
        sim.on_flight = unknown
        with self.assertRaisesRegex(TimeoutError,'无法确认'):
            sim.loop.run()
        self.assertEqual([event['key'] for event in sim.events],[115])
        self.assert_stopped(sim)

    def test_other_source_after_first_f4_prevents_retry(self):
        sim = Simulation()
        sim.activation_works = False
        def other_source():
            if sim.presses(115):
                sim.source = 123
        sim.on_flight = other_source
        with self.assertRaisesRegex(Changed,'来源发生变化'):
            sim.loop.run()
        self.assertEqual([event['key'] for event in sim.events],[115])
        self.assert_stopped(sim)

    def test_other_flight_source_is_not_toggled(self):
        sim = Simulation()
        sim.active, sim.source = True, 123
        with self.assertRaisesRegex(Changed, '其他飞行来源'):
            sim.loop.run()
        self.assertEqual(sim.events, [])

    def test_unreadable_state_is_unknown_and_never_triggers_f4(self):
        sim = Simulation()
        sim.reader.flight_state.side_effect = SnapshotChanged('unknown')
        with self.assertRaisesRegex(TimeoutError, '无法确认'):
            sim.loop.run()
        self.assertEqual(sim.events, [])
        self.assert_stopped(sim)

    def test_transient_unknown_during_flight_releases_up_before_retry(self):
        sim = Simulation()
        raised = []
        def unstable():
            if sim.y < -200 and not raised:
                raised.append(True)
                raise SnapshotChanged('transient')
            if raised and len(raised) == 1:
                self.assertEqual(sim.held, set())
                raised.append(True)
        sim.on_flight = unstable
        sim.loop.run()
        self.assertEqual(len(raised), 2)
        self.assertEqual(len(sim.presses(115)), 2)
        self.assert_stopped(sim)

    def test_persistent_unknown_during_flight_stops_without_cancel_toggle(self):
        sim = Simulation()
        def unstable():
            if sim.y < -200:
                raise SnapshotChanged('unknown')
        sim.on_flight = unstable
        with self.assertRaises(TimeoutError):
            sim.loop.run()
        self.assertEqual(len(sim.presses(115)), 1)
        self.assertEqual(sim.presses(39), [])
        self.assert_stopped(sim)

    def test_early_buff_expiry_stops_without_reopening(self):
        sim = Simulation()
        sim.expires = 2
        with self.assertRaisesRegex(Changed, 'BUFF已结束'):
            sim.loop.run()
        self.assertEqual(len(sim.presses(115)), 1)
        self.assert_stopped(sim)

    def test_expiry_after_up_release_does_not_send_cancel_f4(self):
        sim = Simulation()
        def expire_at_target():
            if sim.y <= PORTAL_Y-10 and 38 not in sim.held:
                sim.set_flight(False)
        sim.on_flight = expire_at_target
        sim.loop.run()
        self.assertEqual(len(sim.presses(115)), 1)

    def test_ascent_stall_times_out_and_releases_up(self):
        sim = Simulation()
        sim.flight_speed = 0
        with self.assertRaisesRegex(TimeoutError, '18秒'):
            sim.loop.run()
        self.assertEqual(sim.presses(39), [])
        self.assert_stopped(sim)

    def test_cancel_must_be_confirmed_before_walking(self):
        sim = Simulation()
        sim.cancel_works = False
        with self.assertRaisesRegex(TimeoutError, '共尝试4次仍未确认'):
            sim.loop.run()
        self.assertEqual(len(sim.presses(115)), 5)
        self.assertEqual(sim.presses(39), [])
        self.assert_stopped(sim)

    def test_cancel_retries_when_first_two_attempts_are_ignored(self):
        sim = Simulation()
        sim.cancel_works = False
        def accept_third_cancel():
            if len(sim.presses(115)) >= 3:
                sim.cancel_works = True
        sim.after_wait = accept_third_cancel
        self.assertIn('已过门', sim.loop.run())
        self.assertEqual(len(sim.presses(115)), 4)
        retries = sim.presses(115)[1:]
        self.assertTrue(all(e['flight'] and 38 not in e['held'] for e in retries))
        self.assertTrue(all(b['time']-a['time'] >= 1 for a, b in zip(retries, retries[1:])))
        self.assertTrue(any('第3/4次' in message for message in sim.messages))
        self.assert_stopped(sim)

    def test_expiry_while_waiting_for_retry_never_reopens_flight(self):
        sim = Simulation()
        sim.cancel_works = False
        def expire_after_first_cancel():
            if len(sim.presses(115)) == 2 and sim.expires is None:
                sim.expires = sim.seconds+.3
        sim.after_wait = expire_after_first_cancel
        self.assertIn('已过门', sim.loop.run())
        self.assertEqual(len(sim.presses(115)), 2)
        self.assert_stopped(sim)

    def test_unknown_state_during_cancel_does_not_trigger_another_f4(self):
        sim = Simulation()
        sim.cancel_works = False
        def unknown():
            if len(sim.presses(115)) >= 2:
                raise SnapshotChanged('unknown')
        sim.on_flight = unknown
        with self.assertRaisesRegex(TimeoutError, '无法确认'):
            sim.loop.run()
        self.assertEqual(len(sim.presses(115)), 2)
        self.assertEqual(sim.presses(39), [])
        self.assert_stopped(sim)

    def test_changed_source_during_cancel_prevents_retry(self):
        sim = Simulation()
        sim.cancel_works = False
        def other_source():
            if len(sim.presses(115)) >= 2:
                sim.source = 123
        sim.on_flight = other_source
        with self.assertRaisesRegex(Changed, '来源发生变化'):
            sim.loop.run()
        self.assertEqual(len(sim.presses(115)), 2)
        self.assert_stopped(sim)

    def test_no_horizontal_motion_when_landing_is_not_confirmed(self):
        sim = Simulation()
        sim.fall_speed = 0
        with self.assertRaisesRegex(TimeoutError, '未稳定落到'):
            sim.loop.run()
        self.assertEqual(sim.presses(39), [])
        self.assert_stopped(sim)

    def test_horizontal_stall_never_attempts_portal(self):
        sim = Simulation()
        sim.walk_speed = 0
        with self.assertRaisesRegex(TimeoutError, '未确认换图'):
            sim.loop.run()
        self.assertEqual(len(sim.presses(38)), 1)
        self.assert_stopped(sim)

    def test_portal_failure_retries_nearby_up_until_bounded_timeout(self):
        sim = Simulation()
        sim.portal_works = False
        with self.assertRaisesRegex(TimeoutError, '未确认换图'):
            sim.loop.run()
        self.assertGreater(len(sim.presses(38)), 3)
        self.assert_stopped(sim)

    def test_returning_to_lobby_is_not_success(self):
        sim = Simulation()
        sim.destination = RETURN_MAP
        with self.assertRaisesRegex(Changed, '大厅'):
            sim.loop.run()
        self.assert_stopped(sim)

    def test_buff_or_platform_changes_while_walking_stop_input(self):
        for flight_change in (True, False):
            sim = Simulation()
            def change():
                if 39 in sim.held:
                    if flight_change:
                        sim.set_flight(True)
                    else:
                        sim.y = LAND_Y+30
            sim.after_wait = change
            with self.assertRaisesRegex(Changed, '离开.*平台.*飞行状态变化'):
                sim.loop.run()
            self.assertEqual(len(sim.presses(38)), 1)
            self.assert_stopped(sim)

    def test_wrong_process_and_cancel_prevent_all_keys(self):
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

    def test_cancel_and_focus_loss_during_flight_release_up(self):
        for cancel in (False, True):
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
            self.assert_stopped(sim)

    def test_map_change_during_ascent_stops(self):
        sim = Simulation()
        def warp():
            if sim.y < -200:
                sim.map_id = 123
        sim.after_wait = warp
        with self.assertRaisesRegex(Changed, '地图1已更换'):
            sim.loop.run()
        self.assert_stopped(sim)

    def test_waits_for_map1_without_keys_and_times_out_if_absent(self):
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

    def test_route_wrapper_closes_reader_on_failure(self):
        reader, executor = Mock(), Mock()
        with patch('maomao.party.escape.LocationReader', return_value=reader), \
                patch.object(EscapeMap1, 'run', side_effect=Changed('failed')):
            with self.assertRaises(Changed):
                run('game.exe', executor, Mock(), Mock())
        reader.close.assert_called_once()
        executor.release_all.assert_called_once()


if __name__ == '__main__':
    unittest.main()
