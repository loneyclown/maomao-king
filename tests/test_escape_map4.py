"""Map-4 teleport and portal retries using simulated input and clock only."""
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from maomao.chat.native import SnapshotChanged
from maomao.party.escape_map4 import EscapeMap4, MAP_ID, PORTAL_X, PORTAL_Y, PLATFORM_Y, run
from maomao.party.escape import RETURN_MAP
from maomao.windows.desktop import Cancelled, Changed
from tests.test_escape_map2 import Simulation as GroundSimulation


class Simulation(GroundSimulation):
    def __init__(self):
        super().__init__()
        self.x, self.y, self.monsters = 807, PLATFORM_Y, 8
        self.portal_x, self.platform_y = PORTAL_X, PLATFORM_Y
        self.min_x, self.max_x = 636, 3328
        self.map_id, self.destination = MAP_ID, 921160700
        self.teleport_distance = 400
        self.up_attempts, self.required_up_attempts = 0, 3
        self.loop = EscapeMap4(self.reader, self.executor, self.messages.append, clock=lambda: self.seconds)

    def key(self, vk, down):
        enabled = self.portal_works
        if vk == 38 and down:
            self.up_attempts += 1
            self.portal_works = enabled and self.up_attempts >= self.required_up_attempts
        try:
            super().key(vk, down)
        finally:
            self.portal_works = enabled
        if vk == 32 and down:
            if 39 in self.held:
                self.x = min(self.max_x, self.x+self.teleport_distance)
            if 37 in self.held:
                self.x = max(self.min_x, self.x-self.teleport_distance)


class EscapeMap4Tests(unittest.TestCase):
    def assert_stopped(self, sim):
        self.assertEqual(sim.held, set())
        self.assertIsNone(sim.loop.held)

    def test_captured_identity_gate_and_platform(self):
        data=json.loads((Path(__file__).parent/'fixtures/escape-map4-resources.json').read_text(encoding='utf-8'))
        self.assertEqual(MAP_ID,921160600)
        self.assertEqual(data['entry']['map_id'],MAP_ID)
        self.assertEqual((data['portal']['x'],data['portal']['y']),(PORTAL_X,PORTAL_Y))
        self.assertEqual(data['platform']['y1'],PLATFORM_Y)
        self.assertLessEqual(data['platform']['x1'],PORTAL_X)
        self.assertGreaterEqual(data['platform']['x2'],PORTAL_X)

    def test_teleport_then_align_then_attack_then_intermittent_up(self):
        sim=Simulation()
        self.assertIn('地图4已过门',sim.loop.run())
        teleports,attacks,up=sim.presses(32),sim.presses(112),sim.presses(38)
        self.assertGreater(len(teleports),1)
        self.assertTrue(all(39 in event['held'] for event in teleports))
        self.assertTrue(all(not {37,39,32}.intersection(event['held']) for event in attacks))
        self.assertTrue(all(abs(event['x']-PORTAL_X)<=35 for event in attacks))
        self.assertLess(teleports[-1]['time'],attacks[0]['time'])
        self.assertLess(attacks[-1]['time'],up[0]['time'])
        self.assertEqual(len(up),3)
        self.assertTrue(all(event['monsters']==0 and abs(event['x']-PORTAL_X)<=35 for event in up))
        self.assertTrue(all(b['time']-a['time']>=.35 for a,b in zip(up,up[1:])))
        self.assertEqual(sim.presses(115),[])
        self.assertEqual(sim.presses(66),[])
        self.assert_stopped(sim)

    def test_observed_teleport_distance_switches_to_walking(self):
        sim=Simulation()
        sim.teleport_distance=1000
        sim.loop.run()
        self.assertEqual(len(sim.presses(32)),2)
        self.assertLessEqual(abs(sim.presses(112)[0]['x']-PORTAL_X),35)

    def test_single_large_teleport_overshoot_is_corrected_without_left_teleport(self):
        sim=Simulation()
        sim.teleport_distance=3000
        sim.loop.run()
        self.assertEqual(len(sim.presses(32)),1)
        self.assertTrue(sim.presses(37))
        self.assertTrue(all(39 in event['held'] for event in sim.presses(32)))
        self.assertLessEqual(abs(sim.presses(112)[0]['x']-PORTAL_X),35)

    def test_near_gate_skips_space_and_fine_aligns(self):
        for x in (PORTAL_X-60,PORTAL_X+60):
            sim=Simulation()
            sim.x=x
            sim.loop.run()
            self.assertEqual(sim.presses(32),[])
            self.assertLessEqual(abs(sim.presses(112)[0]['x']-PORTAL_X),35)

    def test_no_movement_stops_teleport_before_attacking(self):
        sim=Simulation()
        sim.teleport_distance,sim.walk_speed=0,0
        with self.assertRaisesRegex(TimeoutError,'3秒未向右移动'):
            sim.loop.run()
        self.assertEqual(sim.presses(112),[])
        self.assertEqual(sim.presses(38),[])
        self.assert_stopped(sim)

    def test_blocked_fine_alignment_does_not_attack(self):
        sim=Simulation()
        sim.x,sim.walk_speed=PORTAL_X-60,0
        with self.assertRaisesRegex(TimeoutError,'未对齐光门X'):
            sim.loop.run()
        self.assertEqual(sim.presses(112),[])
        self.assert_stopped(sim)

    def test_wrong_platform_height_prevents_attack_and_up(self):
        sim=Simulation()
        sim.y=PLATFORM_Y+50
        with self.assertRaisesRegex(Changed,'离开光门平台'):
            sim.loop.run()
        self.assertEqual(sim.presses(112),[])
        self.assertEqual(sim.presses(38),[])
        self.assert_stopped(sim)

    def test_already_empty_map_skips_f1_but_still_retries_up(self):
        sim=Simulation()
        sim.monsters=0
        sim.loop.run()
        self.assertEqual(sim.presses(112),[])
        self.assertEqual(len(sim.presses(38)),3)

    def test_attack_timeout_never_attempts_portal(self):
        sim=Simulation()
        sim.kills=0
        with self.assertRaisesRegex(TimeoutError,'怪物清空'):
            sim.loop.run()
        self.assertGreater(len(sim.presses(112)),1)
        self.assertEqual(sim.presses(38),[])
        self.assert_stopped(sim)

    def test_attack_knockback_is_realigned_before_more_f1(self):
        sim=Simulation()
        drifted=[]
        def knockback():
            if 112 in sim.held and not drifted:
                sim.x-=25
                drifted.append(True)
        sim.after_wait=knockback
        sim.loop.run()
        self.assertTrue(drifted)
        self.assertTrue(all(abs(event['x']-PORTAL_X)<=35 for event in sim.presses(112)))

    def test_respawn_between_up_attempts_is_cleared_before_next_up(self):
        sim=Simulation()
        respawned=[]
        def respawn():
            if sim.up_attempts==1 and not respawned:
                sim.monsters=4
                respawned.append(True)
        sim.after_wait=respawn
        sim.loop.run()
        first=sim.presses(38)[0]['time']
        self.assertTrue(any(event['time']>first for event in sim.presses(112)))
        self.assertTrue(all(event['monsters']==0 for event in sim.presses(38)))
        self.assert_stopped(sim)

    def test_drift_between_up_attempts_is_corrected(self):
        sim=Simulation()
        drifted=[]
        def drift():
            if sim.up_attempts==1 and not drifted:
                sim.x+=20
                drifted.append(True)
        sim.after_wait=drift
        sim.loop.run()
        self.assertTrue(sim.presses(37))
        self.assertTrue(all(abs(event['x']-PORTAL_X)<=35 for event in sim.presses(38)))

    def test_portal_retries_are_bounded_when_it_never_opens(self):
        sim=Simulation()
        sim.portal_works=False
        with self.assertRaisesRegex(TimeoutError,'重试按上30秒'):
            sim.loop.run()
        self.assertGreater(len(sim.presses(38)),3)
        self.assertLessEqual(len(sim.presses(38)),75)
        self.assert_stopped(sim)

    def test_return_to_lobby_is_not_success(self):
        sim=Simulation()
        sim.destination=RETURN_MAP
        with self.assertRaisesRegex(Changed,'大厅'):
            sim.loop.run()
        self.assert_stopped(sim)

    def test_unknown_count_before_start_does_not_move_or_attack(self):
        sim=Simulation()
        sim.reader.mob_count.side_effect=SnapshotChanged('unknown')
        with self.assertRaisesRegex(TimeoutError,'无法确认'):
            sim.loop.run()
        self.assertEqual(sim.events,[])
        self.assert_stopped(sim)

    def test_transient_unknown_releases_direction_and_space(self):
        sim=Simulation()
        raised=[]
        def transient():
            if sim.presses(32) and not raised:
                raised.append(True)
                raise SnapshotChanged('unknown')
            if len(raised)==1:
                self.assertEqual(sim.held,set())
                raised.append(True)
        sim.on_count=transient
        sim.loop.run()
        self.assertEqual(len(raised),2)
        self.assert_stopped(sim)

    def test_unknown_count_after_clear_never_presses_up(self):
        sim=Simulation()
        def unknown():
            if sim.messages and '反复按上' in sim.messages[-1]:
                raise SnapshotChanged('unknown')
        sim.on_count=unknown
        with self.assertRaises(TimeoutError):
            sim.loop.run()
        self.assertEqual(sim.presses(38),[])
        self.assert_stopped(sim)

    def test_wrong_process_and_cancel_prevent_input(self):
        for cancel in (False,True):
            sim=Simulation()
            if cancel:
                sim.cancel=True
            else:
                sim.reader.process_identity=(100,1.2)
            with self.assertRaises(Cancelled if cancel else Changed):
                sim.loop.run()
            self.assertEqual(sim.events,[])
            self.assert_stopped(sim)

    def test_focus_loss_or_cancel_during_teleport_releases_both_keys(self):
        for cancel in (False,True):
            sim=Simulation()
            def interrupt():
                if 32 in sim.held:
                    if cancel:
                        sim.cancel=True
                    else:
                        sim.lost_focus=True
            sim.after_wait=interrupt
            with self.assertRaises(Cancelled if cancel else Changed):
                sim.loop.run()
            self.assert_stopped(sim)

    def test_map_change_before_clear_stops(self):
        sim=Simulation()
        def warp():
            if sim.presses(32):
                sim.map_id=123
        sim.after_wait=warp
        with self.assertRaisesRegex(Changed,'地图4已更换'):
            sim.loop.run()
        self.assertEqual(sim.presses(112),[])
        self.assert_stopped(sim)

    def test_wait_for_map4_never_sends_keys_in_another_map(self):
        sim=Simulation()
        sim.map_id=921160400
        with self.assertRaisesRegex(TimeoutError,'60秒'):
            sim.loop.run()
        self.assertEqual(sim.events,[])

    def test_wrapper_reuses_reader_lifecycle_and_selects_map4(self):
        reader,executor=Mock(),Mock()
        with patch('maomao.party.escape_map2.LocationReader',return_value=reader), \
                patch.object(EscapeMap4,'run',return_value='map4 done') as route:
            self.assertEqual(run('game.exe',executor,Mock(),Mock()),'map4 done')
        route.assert_called_once_with()
        reader.close.assert_called_once()
        executor.release_all.assert_called_once()


if __name__=='__main__':
    unittest.main()
