"""Offline rope, statue drop and pickup simulation; no game input."""
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from maomao.chat.native import SnapshotChanged
from maomao.party.moo_map2 import (MooMap2, MAP_ID, ROPE_X, JUMP_X, GROUND_Y, PLATFORM_Y,
                                   STATUE_X, STATUES, STATUE_APPROACH, STATUE_STAND, ICON_Y,
                                   PLATFORM_RIGHT, PORTAL_X, PICKUP_RADIUS, run)
from maomao.windows.desktop import Changed, Cancelled
from tests.test_escape_map1 import Simulation as BaseSimulation


class Simulation(BaseSimulation):
    def __init__(self):
        super().__init__()
        self.map_id=MAP_ID
        self.x,self.y=154,GROUND_Y
        self.rope_works,self.jump_works=True,True
        self.mounted=False
        self.pending_jump=None
        self.jump_velocity=0
        self.clicks=[]
        self.drops=[]
        self.click_counts={}
        self.spawn_after=10
        self.pickup_works=True
        self.fall_works=True
        self.reader.drops.side_effect=lambda:list(self.drops)
        self.loop=MooMap2(self.reader,self.executor,self.messages.append,clock=lambda:self.seconds)
        self.loop.icon_point=Mock(return_value=(640,320))
        self.executor.fixed.side_effect=self.click
        self.executor.client_bounds.side_effect=lambda:self.executor.frame.bounds

    def key(self,vk,down):
        super().key(vk,down)
        if vk==38 and down and abs(self.x-PORTAL_X)<=35 and abs(self.y-GROUND_Y)<=6 and self.portal_works:
            self.map_id=867156100
        if vk==90 and down and self.pickup_works and self.drops:
            self.drops.pop(0)
        if vk==67 and down and abs(self.y-GROUND_Y)<=6:
            if self.jump_works:
                self.pending_jump=self.seconds
                self.jump_velocity=self.walk_speed if 39 in self.held else 0

    def wait(self,seconds):
        self.check()
        self.seconds+=seconds
        if self.pending_jump is not None:
            age=self.seconds-self.pending_jump
            self.x+=self.jump_velocity*seconds
            if self.rope_works and 38 in self.held and abs(round(self.x)-ROPE_X)<=4:
                self.mounted=True
                self.pending_jump=None
                self.x,self.y=ROPE_X,-5
            elif age<.8:
                self.y=-5
            else:
                self.pending_jump=None
                self.y=GROUND_Y
        if self.mounted:
            if 38 in self.held:
                self.y-=150*seconds
            if self.y<=-143:
                self.y=PLATFORM_Y
                self.mounted=False
        elif self.pending_jump is None:
            if 39 in self.held:
                self.x+=self.walk_speed*seconds
            if 37 in self.held:
                self.x-=self.walk_speed*seconds
        if self.x>PLATFORM_RIGHT and self.y<GROUND_Y and self.fall_works:
            self.y=min(GROUND_Y,self.y+450*seconds)
        self.after_wait()
        self.check()

    def click(self,step):
        self.check()
        self.clicks.append(dict(step,time=self.seconds,world_x=self.x,world_y=self.y,held=set(self.held)))
        target=self.loop.statue_x
        self.click_counts[target]=self.click_counts.get(target,0)+1
        if self.click_counts[target]==self.spawn_after:
            self.drops.extend([dict(id=target+i,item_id=4000545,x=target,y=PLATFORM_Y) for i in range(2)])


class MooMap2Tests(unittest.TestCase):
    def assert_stopped(self,sim):
        self.assertEqual(sim.held,set())
        self.assertIsNone(sim.loop.held)

    def test_resource_fixture_and_requested_click_offset(self):
        sample=json.loads(Path('tests/fixtures/moo-map2-resources.json').read_text(encoding='utf-8'))
        self.assertEqual(sample['map_id'],MAP_ID)
        self.assertEqual(sample['rope']['x'],ROPE_X)
        self.assertEqual((sample['rope']['y1'],sample['rope']['y2']),(-143,-3))
        self.assertEqual(sample['platform']['y1'],PLATFORM_Y)
        self.assertEqual(PLATFORM_Y-ICON_Y,118)
        self.assertEqual((sample['exit_portal']['x'],sample['exit_portal']['y']), (PORTAL_X,70))

    def test_full_route_walks_jumps_climbs_and_processes_three_statues(self):
        sim=Simulation()
        self.assertIn('867156100',sim.loop.run())
        self.assertGreaterEqual(sim.events[0]['time'],1.5)
        self.assertEqual(len(sim.presses(67)),1)

        jump=sim.presses(67)[0]
        self.assertLessEqual(abs(round(jump['x'])-JUMP_X),4)
        self.assertIn(39,jump['held'])
        self.assertEqual(len(sim.clicks),30)
        self.assertTrue(all(min(abs(round(row['world_x'])-x) for x in STATUES)<=STATUE_STAND and row['world_y']==PLATFORM_Y for row in sim.clicks))
        self.assertTrue(all(row['held']==set() for row in sim.clicks))
        self.assertTrue(all((row['x'],row['y'])==(640,320) for row in sim.clicks))
        self.assertTrue(all(b['time']-a['time']>=.19 for a,b in zip(sim.clicks,sim.clicks[1:])))
        self.assertTrue(any('绳段内持续上升' in row for row in sim.messages))
        self.assertEqual(sim.presses(115),[])
        self.assertEqual(sim.presses(66),[])
        self.assert_stopped(sim)

    def test_entry_waits_for_delayed_landing_without_sending_movement(self):
        sim=Simulation()
        sim.y=-40
        def landing():
            sim.y=-40 if sim.seconds<2.1 else GROUND_Y
        sim.after_wait=landing
        location=sim.loop.wait_entry_stable()
        self.assertEqual(location['y'],GROUND_Y)
        self.assertGreaterEqual(sim.seconds,2.4)
        self.assertEqual(sim.events,[])
        self.assertEqual(sim.clicks,[])

    def test_entry_wait_rejects_wrong_height_and_keeps_all_keys_released(self):
        sim=Simulation()
        sim.y=200
        with self.assertRaisesRegex(TimeoutError,'进图10秒'):
            sim.loop.run()
        self.assertEqual(sim.events,[])
        self.assertEqual(sim.clicks,[])
        self.assert_stopped(sim)

    def test_entry_wait_obeys_cancel_and_does_not_move(self):
        sim=Simulation()
        def cancel():sim.cancel=True
        sim.after_wait=cancel
        with self.assertRaises(Cancelled):sim.loop.run()
        self.assertEqual(sim.events,[])
        self.assert_stopped(sim)

    def test_jump_key_order_preserves_up_after_releasing_c_and_right(self):
        sim=Simulation()
        sim.x=JUMP_X
        sim.loop.jump_to_rope()
        self.assertEqual([(e['key'],e['down']) for e in sim.events],
                         [(39,True),(67,True),(38,True),(67,False),(39,False)])
        self.assertEqual(sim.held,{38})
        self.assertEqual(sim.loop.held,'up')
        self.assertLessEqual(sim.events[2]['time']-sim.events[1]['time'],.01)

    def test_each_statue_clicks_until_spawn_then_moves_with_z_before_next_statue(self):
        sim=Simulation()
        sim.spawn_after=4
        sim.loop.run()
        self.assertEqual(sim.click_counts,{x:4 for x in STATUES})
        self.assertEqual(len(sim.presses(90)),6)
        self.assertTrue(all(e['held'] & {37,39} for e in sim.presses(90)))
        for previous,target in zip(STATUES,STATUES[1:]):
            first=next(c for c in sim.clicks if abs(c['world_x']-target)<STATUE_STAND)
            last=max(e['time'] for e in sim.presses(90) if abs(e['x']-previous)<100)
            self.assertGreaterEqual(first['time']-last,1)
        self.assertEqual(sim.drops,[])
        self.assert_stopped(sim)

    def test_existing_drop_skips_clicking_and_other_statue_drop_does_not(self):
        sim=Simulation()
        sim.x,sim.y=STATUE_X,PLATFORM_Y
        sim.drops=[dict(id=1,item_id=4000545,x=STATUE_X,y=PLATFORM_Y)]
        sim.loop.click_statue()
        self.assertEqual(sim.clicks,[])
        sim.drops[0]['x']=STATUES[1]
        sim.loop.click_statue()
        self.assertEqual(len(sim.clicks),10)

    def test_missing_drop_times_out_without_pickup_or_next_statue(self):
        sim=Simulation()
        sim.spawn_after=100000
        with self.assertRaisesRegex(TimeoutError,'点击60秒'):
            sim.loop.run()
        self.assertEqual(set(sim.click_counts),{STATUE_X})
        self.assertEqual(sim.presses(90),[])
        self.assert_stopped(sim)

    def test_pickup_failure_keeps_z_and_walks_both_directions_then_stops(self):
        sim=Simulation()
        sim.pickup_works=False
        with self.assertRaisesRegex(TimeoutError,'按Z45秒'):
            sim.loop.run()
        self.assertEqual(set(sim.click_counts),{STATUE_X})
        self.assertTrue(sim.presses(37) and sim.presses(39))
        self.assertGreater(len(sim.presses(90)),10)
        self.assertEqual(PICKUP_RADIUS,20)
        self.assertTrue(all(abs(e['x']-STATUE_X)<40 for e in sim.presses(90)))
        self.assert_stopped(sim)

    def test_after_third_statue_walks_off_right_edge_and_retries_portal(self):
        sim=Simulation()
        sim.x,sim.y=STATUES[2],PLATFORM_Y
        sim.portal_works=False
        def retry():
            if len(sim.presses(38))>=3:
                sim.portal_works=True
        sim.after_wait=retry
        sim.loop.run()
        self.assertEqual(sim.map_id,867156100)
        self.assertGreaterEqual(len(sim.presses(38)),4)
        self.assertTrue(all(e['y']==GROUND_Y and abs(e['x']-PORTAL_X)<=35 for e in sim.presses(38)))
        self.assert_stopped(sim)

    def test_cannot_reach_lower_ground_does_not_attempt_portal(self):
        sim=Simulation()
        sim.x,sim.y=STATUES[2],PLATFORM_Y
        sim.fall_works=False
        with self.assertRaisesRegex(TimeoutError,'走下雕像平台'):
            sim.loop.run()
        self.assertEqual(sim.presses(38),[])
        self.assert_stopped(sim)

    def test_drop_read_failure_is_unknown_and_sends_no_click_or_z(self):
        sim=Simulation()
        sim.x,sim.y=STATUE_X,PLATFORM_Y
        sim.reader.drops.side_effect=SnapshotChanged('unknown')
        with self.assertRaisesRegex(TimeoutError,'掉落物状态'):
            sim.loop.run()
        self.assertEqual(sim.clicks,[])
        self.assertEqual(sim.presses(90),[])
        self.assert_stopped(sim)

    def test_brief_empty_and_unknown_read_reset_clear_confirmation(self):
        sim=Simulation()
        sim.x,sim.y=STATUE_X,PLATFORM_Y
        drop=dict(id=1,item_id=4000545,x=STATUE_X,y=PLATFORM_Y)
        def drops():
            if .4 <= sim.seconds < .6:
                raise SnapshotChanged('updating')
            return [drop] if .9 <= sim.seconds < 1.1 else []
        sim.reader.drops.side_effect=drops
        sim.loop.collect_drops()
        self.assertGreaterEqual(sim.seconds,2.1)
        self.assert_stopped(sim)

    def test_cancellation_or_focus_loss_during_pickup_releases_keys(self):
        for cancel in (False,True):
            sim=Simulation()
            sim.pickup_works=False
            def stop():
                if sim.presses(90):
                    sim.cancel,sim.lost_focus=cancel,not cancel
            sim.after_wait=stop
            with self.assertRaises(Cancelled if cancel else Changed):
                sim.loop.run()
            self.assert_stopped(sim)


    def test_each_failed_jump_repositions_to_509_before_retrying(self):
        sim=Simulation()
        sim.rope_works=False
        with self.assertRaises(TimeoutError):
            sim.loop.run()
        self.assertEqual(len(sim.presses(67)),3)
        self.assertTrue(all(abs(round(e['x'])-JUMP_X)<=4 for e in sim.presses(67)))
        self.assertEqual(sim.clicks,[])
        self.assert_stopped(sim)

    def test_runup_does_not_stop_right_at_509_before_jump(self):
        sim=Simulation()
        stopped=[]
        original=sim.release
        def release():
            if 39 in sim.held and not sim.presses(67):
                stopped.append(sim.x)
            original()
        sim.executor.release_all.side_effect=release
        sim.loop.run()
        self.assertEqual(stopped,[])

    def test_cancel_or_focus_loss_during_right_c_up_transition_releases_all(self):
        for cancel in (False,True):
            sim=Simulation()
            def interrupt():
                if {39,67,38}.issubset(sim.held):
                    sim.cancel,sim.lost_focus=cancel,not cancel
            sim.after_wait=interrupt
            with self.assertRaises(Cancelled if cancel else Changed):
                sim.loop.run()
            self.assert_stopped(sim)
            self.assertEqual(sim.clicks,[])

    def test_starting_on_platform_skips_rope_and_walks_to_first_statue(self):
        sim=Simulation()
        sim.x,sim.y=775,PLATFORM_Y
        sim.loop.run()
        self.assertEqual(sim.presses(67),[])
        self.assertTrue(sim.presses(37))
        self.assertEqual(len(sim.clicks),30)

    def test_reported_x710_is_already_close_enough_and_clicks_without_walking(self):
        sim=Simulation()
        sim.x,sim.y=710,PLATFORM_Y
        sim.loop.run()
        before=sim.events[:next(i for i,e in enumerate(sim.events) if e['key']==90)]
        self.assertFalse(any(e['key'] in (37,39) and e['down'] for e in before[:-1]))
        self.assertEqual(len(sim.clicks),30)
        self.assert_stopped(sim)

    def test_inertia_to_710_does_not_trigger_left_right_recalibration(self):
        sim=Simulation()
        sim.x,sim.y=ROPE_X,PLATFORM_Y
        drifted=[]
        def drift():
            if not sim.held and sim.x>=STATUE_X-STATUE_APPROACH and not drifted:
                sim.x=710
                drifted.append(True)
        sim.after_wait=drift
        sim.loop.run()
        self.assertTrue(drifted)
        self.assertTrue(all(row["world_x"]==710 for row in sim.clicks[:10]))
        self.assertEqual(len(sim.clicks),30)

    def test_click_guard_accepts_large_statue_area_but_rejects_outside_it(self):
        sim=Simulation()
        sim.x,sim.y=STATUE_X+STATUE_STAND,PLATFORM_Y
        sim.loop.click_statue()
        self.assertEqual(len(sim.clicks),10)
        sim=Simulation()
        sim.x,sim.y=STATUE_X+STATUE_STAND+1,PLATFORM_Y
        with self.assertRaisesRegex(Changed,'X=741'):
            sim.loop.click_statue()
        self.assertEqual(sim.clicks,[])

    def test_starting_on_rope_continues_up_without_jumping_off(self):
        sim=Simulation()
        sim.x,sim.y,sim.mounted=ROPE_X,-50,True
        sim.loop.run()
        self.assertEqual(sim.presses(67),[])
        self.assertEqual(len(sim.clicks),30)

    def test_jump_failure_is_retried_three_times_and_never_clicks(self):
        sim=Simulation()
        sim.jump_works=False
        with self.assertRaisesRegex(TimeoutError,'3次'):
            sim.loop.run()
        self.assertEqual(len(sim.presses(67)),3)
        self.assertEqual(sim.clicks,[])
        self.assert_stopped(sim)

    def test_jumping_through_rope_coordinates_is_not_enough_to_click(self):
        sim=Simulation()
        sim.rope_works=False
        with self.assertRaises(TimeoutError):
            sim.loop.run()
        self.assertEqual(sim.clicks,[])
        self.assert_stopped(sim)

    def test_walking_stall_prevents_jump_and_clicks(self):
        sim=Simulation()
        sim.walk_speed=0
        with self.assertRaisesRegex(TimeoutError,'目标X'):
            sim.loop.run()
        self.assertEqual(sim.presses(67),[])
        self.assertEqual(sim.clicks,[])

    def test_active_flight_prevents_rope_input(self):
        sim=Simulation()
        sim.set_flight(True)
        with self.assertRaisesRegex(Changed,'关闭飞行背包'):
            sim.loop.run()
        self.assertEqual(sim.events,[])
        self.assertEqual(sim.clicks,[])

    def test_unknown_memory_prevents_input(self):
        sim=Simulation()
        sim.reader.flight_state.side_effect=SnapshotChanged('unknown')
        with self.assertRaisesRegex(TimeoutError,'无法确认'):
            sim.loop.run()
        self.assertEqual(sim.events,[])
        self.assertEqual(sim.clicks,[])

    def test_wrong_map_waits_without_input(self):
        sim=Simulation()
        sim.map_id=867155900
        with self.assertRaisesRegex(TimeoutError,'60秒'):
            sim.loop.run()
        self.assertEqual(sim.events,[])

    def test_wrong_process_prevents_input(self):
        sim=Simulation()
        sim.reader.process_identity=(100,1.2)
        with self.assertRaises(Changed):
            sim.loop.run()
        self.assertEqual(sim.events,[])

    def test_map_change_after_visual_positioning_prevents_click(self):
        sim=Simulation()
        sim.x,sim.y=STATUE_X,PLATFORM_Y
        def warp():
            sim.map_id=123
            return 640,320
        sim.loop.icon_point.side_effect=warp
        with self.assertRaises(Changed):
            sim.loop.run()
        self.assertEqual(sim.clicks,[])

    def test_leaving_platform_between_clicks_stops_remaining_clicks(self):
        sim=Simulation()
        def fall():
            if len(sim.clicks)>=3:
                sim.y=72
        sim.after_wait=fall
        with self.assertRaises(Changed):
            sim.loop.run()
        self.assertEqual(len(sim.clicks),3)
        self.assert_stopped(sim)

    def test_stop_or_focus_loss_during_clicks_does_not_send_the_remaining_clicks(self):
        for cancel in (False,True):
            sim=Simulation()
            def stop():
                if len(sim.clicks)>=3:
                    sim.cancel,sim.lost_focus=cancel,not cancel
            sim.after_wait=stop
            with self.assertRaises(Cancelled if cancel else Changed):
                sim.loop.run()
            self.assertEqual(len(sim.clicks),3)
            self.assert_stopped(sim)

    def memory_locator(self):
        sim=Simulation()
        sim.x,sim.y=1109,PLATFORM_Y
        sim.loop.statue_x=STATUES[2]
        sim.executor.frame=SimpleNamespace(bounds=(1,31,1367,799))
        sim.reader.viewport.return_value=(398,-635,1764,133)
        return sim

    def test_world_to_client_coordinates_use_real_viewport_and_character(self):
        sim=self.memory_locator()
        self.assertEqual(MooMap2.icon_point(sim.loop),(705,372))
        sim.reader.viewport.assert_called_with(1366,768)
        sim.executor.desktop.frame.assert_not_called()

    def test_click_conversion_uses_resized_client_not_old_entry_frame(self):
        sim=self.memory_locator()
        sim.executor.frame.bounds=(0,0,1920,1080)
        sim.executor.client_bounds.side_effect=None
        sim.executor.client_bounds.return_value=(1,31,1367,799)
        self.assertEqual(MooMap2.icon_point(sim.loop),(705,372))
        sim.reader.viewport.assert_called_with(1366,768)
        sim.executor.desktop.frame.assert_not_called()

    def test_camera_scroll_changes_click_without_any_image(self):
        sim=self.memory_locator()
        sim.x=992
        sim.reader.viewport.return_value=(337,-635,1703,133)
        self.assertEqual(MooMap2.icon_point(sim.loop),(766,372))
        for target in STATUES:
            sim.loop.statue_x=target
            self.assertEqual(MooMap2.icon_point(sim.loop),(target-337,372))

    def test_unknown_viewport_is_retried_without_click_then_times_out(self):
        sim=self.memory_locator()
        sim.reader.viewport.side_effect=SnapshotChanged('unknown camera')
        with self.assertRaisesRegex(TimeoutError,'镜头坐标'):
            MooMap2.icon_point(sim.loop)
        self.assertEqual(sim.clicks,[])
        self.assert_stopped(sim)

    def test_camera_change_between_reads_is_retried_before_using_coordinates(self):
        sim=self.memory_locator()
        sim.reader.viewport.side_effect=[(398,-635,1764,133),(397,-635,1763,133),
                                         (337,-635,1703,133),(337,-635,1703,133)]
        self.assertEqual(MooMap2.icon_point(sim.loop),(766,372))
        self.assertGreaterEqual(sim.seconds,.05)

    def test_target_outside_client_and_window_change_prevent_coordinate_use(self):
        sim=self.memory_locator()
        sim.reader.viewport.return_value=(2000,-635,3366,133)
        with self.assertRaisesRegex(Changed,'不在游戏客户区'):
            MooMap2.icon_point(sim.loop)
        sim=self.memory_locator()
        sim.lost_focus=True
        with self.assertRaises(Changed):
            MooMap2.icon_point(sim.loop)

    def test_restart_near_third_statue_does_not_reclick_finished_left_statues(self):
        sim=Simulation()
        sim.x,sim.y=STATUES[2],PLATFORM_Y
        self.assertIn('867156100',sim.loop.run())
        self.assertEqual(sim.click_counts,{STATUES[2]:10})
        self.assertEqual(sim.presses(67),[])
        self.assert_stopped(sim)

    def test_wrapper_reuses_reader_cleanup(self):
        reader,executor=Mock(),Mock()
        with patch('maomao.party.escape.LocationReader',return_value=reader),patch.object(MooMap2,'run',return_value='done'):
            self.assertEqual(run('game.exe',executor,Mock(),Mock()),'done')
        reader.close.assert_called_once()
        executor.release_all.assert_called_once()


if __name__=='__main__':
    unittest.main()
