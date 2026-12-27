"""Moo floor-1 simulation: no live process, real waits or keyboard events."""
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from maomao.chat.native import SnapshotChanged
from maomao.party.moo_map1 import MooMap1, MAP_ID, FLIGHT_Y, PORTAL_X, PORTAL_Y, LAND_Y, PLATFORM_LEFT, PLATFORM_RIGHT, run
from maomao.windows.desktop import Changed, Cancelled
from tests.test_escape_map1 import Simulation as FlightSimulation


class Simulation(FlightSimulation):
    def __init__(self):
        super().__init__()
        self.map_id,self.destination=MAP_ID,867156000
        self.x,self.y=-593,72
        self.flight_speed,self.horizontal_speed,self.fall_speed=1000,1000,600
        self.required_up_attempts,self.up_attempts=1,0
        self.loop=MooMap1(self.reader,self.executor,self.messages.append,clock=lambda:self.seconds)

    def set_flight(self,active):
        super().set_flight(active)
        self.expires=self.seconds+20 if active else None

    def key(self,vk,down):
        super().key(vk,down)
        if vk==38 and down and not self.active and abs(self.y-LAND_Y)<=6 and abs(self.x-PORTAL_X)<=35:
            self.up_attempts+=1
            if self.portal_works and self.up_attempts>=self.required_up_attempts:
                self.map_id=self.destination

    def wait(self,seconds):
        self.check()
        self.seconds+=seconds
        if self.pending and self.seconds>=self.pending[0]:
            self.set_flight(self.pending[1])
            self.pending=None
        if self.expires is not None and self.seconds>=self.expires:
            self.set_flight(False)
        if self.active and 38 in self.held:
            self.y-=self.flight_speed*seconds
        elif not self.active and self.y<LAND_Y:
            self.y=min(LAND_Y,self.y+self.fall_speed*seconds)
        speed=self.horizontal_speed if self.active else self.walk_speed
        if 39 in self.held:
            self.x+=speed*seconds
        if 37 in self.held:
            self.x-=speed*seconds
        self.after_wait()
        self.check()


class MooMap1Tests(unittest.TestCase):
    def assert_stopped(self,sim):
        self.assertEqual(sim.held,set())
        self.assertIsNone(sim.loop.held)

    def test_captured_map_exit_and_platform_match_requested_waypoint(self):
        data=json.loads(Path('tests/fixtures/moo-map1-resources.json').read_text(encoding='utf-8'))
        self.assertEqual(data['map_id'],MAP_ID)
        self.assertEqual((data['portal']['x'],data['portal']['y']),(6387,65))
        self.assertEqual(data['portal']['script'],'PL_MooPQ_Next')
        self.assertEqual(data['platform']['y1'],LAND_Y)
        self.assertEqual((PORTAL_X,PORTAL_Y),(data['portal']['x'],data['portal']['y']))
        self.assertLessEqual(data['platform']['x1'],PORTAL_X)
        self.assertGreaterEqual(data['platform']['x2'],PORTAL_X)
        self.assertEqual((PLATFORM_LEFT,PLATFORM_RIGHT),(data['platform']['x1'],data['platform']['x2']))

    def test_full_route_flies_up_then_right_cancels_lands_and_enters(self):
        sim=Simulation()
        self.assertIn('姆嗚地图1已过门',sim.loop.run())
        f4=sim.presses(115)
        self.assertEqual(len(f4),2)
        flying_right=[event for event in sim.presses(39) if event['flight']]
        self.assertTrue(flying_right)
        self.assertLessEqual(flying_right[0]['y'],FLIGHT_Y)
        self.assertNotIn(38,flying_right[0]['held'])
        self.assertGreaterEqual(f4[-1]['x'],PORTAL_X-10)
        self.assertLessEqual(abs(f4[-1]['x']-PORTAL_X),35)
        self.assertNotIn(39,f4[-1]['held'])
        exits=[event for event in sim.presses(38) if not event['flight']]
        self.assertTrue(exits)
        self.assertTrue(all(abs(event['y']-LAND_Y)<=6 for event in exits))
        self.assertTrue(all(abs(event['x']-PORTAL_X)<=35 for event in exits))
        self.assertTrue(all('姆嗚' in line for line in sim.messages))
        self.assert_stopped(sim)

    def test_resume_at_landed_door_does_not_reenable_flight(self):
        sim = Simulation()
        sim.x, sim.y = PORTAL_X-15, LAND_Y
        sim.loop.run(resuming=True)
        self.assertFalse(sim.presses(115))
        self.assertEqual(sim.map_id, sim.destination)

    def test_resume_midflight_skips_completed_ascent(self):
        sim = Simulation()
        sim.x, sim.y = 3500, FLIGHT_Y-40
        sim.set_flight(True)
        sim.loop.run(resuming=True)
        self.assertEqual(len(sim.presses(115)), 1)
        self.assertFalse(any(event['flight'] for event in sim.presses(38)))
        self.assertEqual(sim.map_id, sim.destination)

    def test_existing_buff_is_used_without_extra_activation(self):
        sim=Simulation()
        sim.set_flight(True)
        sim.loop.run()
        self.assertEqual(len(sim.presses(115)),1)
        self.assertGreaterEqual(sim.presses(115)[0]['x'],PORTAL_X-10)

    def test_ignored_activation_retries_before_moving(self):
        sim=Simulation()
        sim.activation_works=False
        def accept():
            if len(sim.presses(115))>=1:
                sim.activation_works=True
        sim.after_wait=accept
        sim.loop.run()
        self.assertEqual(len(sim.presses(115)),3)
        self.assertTrue(any('开启飞行，第2/4次' in line for line in sim.messages))

    def test_failed_activation_never_moves(self):
        sim=Simulation()
        sim.activation_works=False
        with self.assertRaisesRegex(TimeoutError,'4次'):
            sim.loop.run()
        self.assertEqual([event['key'] for event in sim.events],[115]*4)
        self.assert_stopped(sim)

    def test_ignored_cancel_retries_with_horizontal_key_released(self):
        sim=Simulation()
        sim.cancel_works=False
        def accept():
            if len(sim.presses(115))>=2:
                sim.cancel_works=True
        sim.after_wait=accept
        sim.loop.run()
        self.assertEqual(len(sim.presses(115)),3)
        self.assertTrue(all(39 not in event['held'] for event in sim.presses(115)[1:]))

    def test_realistic_360_speed_renews_buff_without_releasing_right_before_exit(self):
        sim=Simulation()
        sim.flight_speed=sim.horizontal_speed=360
        releases=[]
        original=sim.release
        def release():
            if 39 in sim.held:
                releases.append((sim.x,sim.active))
            original()
        sim.executor.release_all.side_effect=release
        self.assertIn('姆嗚地图1已过门',sim.loop.run())
        renewals=[event for event in sim.presses(115) if 39 in event['held']]
        self.assertEqual(len(renewals),1)
        self.assertFalse(renewals[0]['flight'])
        self.assertLess(renewals[0]['x'],PORTAL_X-10)
        self.assertTrue(releases)
        self.assertTrue(all(round(x)>=PORTAL_X-10 for x,active in releases if active))
        self.assertTrue(any('保持右键续开飞行' in line for line in sim.messages))
        self.assert_stopped(sim)

    def test_excessively_slow_horizontal_flight_is_still_bounded(self):
        sim=Simulation()
        sim.horizontal_speed=150
        with self.assertRaisesRegex(TimeoutError,'时限|续开2次'):
            sim.loop.run()
        self.assertLessEqual(len(sim.presses(115)),3)
        self.assertEqual([event for event in sim.presses(38) if not event['flight']],[])
        self.assert_stopped(sim)

    def test_renewal_failure_retries_f4_while_holding_right_then_stops(self):
        sim=Simulation()
        sim.flight_speed=sim.horizontal_speed=360
        def disallow_renewal():
            if sim.presses(39):
                sim.activation_works=False
        sim.after_wait=disallow_renewal
        with self.assertRaisesRegex(TimeoutError,'4次'):
            sim.loop.run()
        attempts=[event for event in sim.presses(115) if 39 in event['held']]
        self.assertEqual(len(attempts),4)
        self.assertTrue(all(not event['flight'] for event in attempts))
        self.assert_stopped(sim)

    def test_upward_stall_never_starts_rightward_flight(self):
        sim=Simulation()
        sim.flight_speed=0
        with self.assertRaises((Changed,TimeoutError)):
            sim.loop.run()
        self.assertEqual(sim.presses(39),[])
        self.assert_stopped(sim)

    def test_landing_failure_never_presses_up_to_exit(self):
        sim=Simulation()
        sim.fall_speed=0
        with self.assertRaisesRegex(TimeoutError,'未稳定落到'):
            sim.loop.run()
        self.assertEqual([event for event in sim.presses(38) if not event['flight']],[])
        self.assert_stopped(sim)

    def test_exit_retries_and_does_not_require_perfect_x(self):
        sim=Simulation()
        sim.required_up_attempts=3
        sim.loop.run()
        exits=[event for event in sim.presses(38) if not event['flight']]
        self.assertEqual(len(exits),3)
        self.assertGreater(abs(exits[0]['x']-PORTAL_X),5)
        self.assertTrue(all(abs(event['x']-PORTAL_X)<=35 for event in exits))
        self.assert_stopped(sim)

    def test_failed_exit_is_bounded_and_releases_input(self):
        sim=Simulation()
        sim.portal_works=False
        with self.assertRaisesRegex(TimeoutError,'30秒'):
            sim.loop.run()
        self.assertGreater(sim.up_attempts,3)
        self.assert_stopped(sim)

    def test_fast_flight_overshoot_on_exit_platform_is_corrected_after_landing(self):
        sim=Simulation()
        sim.horizontal_speed=10000
        sim.loop.run()
        self.assertTrue(sim.presses(37))
        self.assertTrue(all(not event['flight'] and abs(event['y']-LAND_Y)<=6 for event in sim.presses(37)))
        self.assert_stopped(sim)

    def test_known_return_to_instance_entrance_is_not_success(self):
        sim=Simulation()
        sim.destination=867155800
        with self.assertRaisesRegex(Changed,'返回姆嗚副本入口'):
            sim.loop.run()
        self.assert_stopped(sim)

    def test_wrong_map_waits_without_sending_keys(self):
        sim=Simulation()
        sim.map_id=921160100
        with self.assertRaisesRegex(TimeoutError,'60秒'):
            sim.loop.run()
        self.assertEqual(sim.events,[])

    def test_unreadable_flight_never_activates_or_moves(self):
        sim=Simulation()
        sim.reader.flight_state.side_effect=SnapshotChanged('unknown')
        with self.assertRaisesRegex(TimeoutError,'无法确认'):
            sim.loop.run()
        self.assertEqual(sim.events,[])
        self.assert_stopped(sim)

    def test_unknown_during_horizontal_flight_releases_before_retry(self):
        sim=Simulation()
        once=[]
        def unstable():
            if sim.presses(39) and not once:
                once.append(True)
                raise SnapshotChanged('unknown')
            if len(once)==1:
                self.assertEqual(sim.held,set())
                once.append(True)
        sim.on_flight=unstable
        sim.loop.run()
        self.assertEqual(len(once),2)
        self.assert_stopped(sim)

    def test_map_change_during_horizontal_flight_stops(self):
        sim=Simulation()
        def warp():
            if 39 in sim.held:
                sim.map_id=123
        sim.after_wait=warp
        with self.assertRaisesRegex(Changed,'姆嗚地图1已更换'):
            sim.loop.run()
        self.assert_stopped(sim)

    def test_cancel_or_focus_loss_during_flight_releases_input(self):
        for cancel in (False,True):
            sim=Simulation()
            def interrupt():
                if 39 in sim.held:
                    sim.cancel,sim.lost_focus=cancel,not cancel
            sim.after_wait=interrupt
            with self.assertRaises(Cancelled if cancel else Changed):
                sim.loop.run()
            self.assert_stopped(sim)

    def test_wrapper_reuses_shared_reader_lifecycle(self):
        reader,executor=Mock(),Mock()
        with patch('maomao.party.escape.LocationReader',return_value=reader), \
                patch.object(MooMap1,'run',return_value='done'):
            self.assertEqual(run('game.exe',executor,Mock(),Mock()),'done')
        executor.release_all.assert_called_once()
        reader.close.assert_called_once()


if __name__=='__main__':
    unittest.main()
