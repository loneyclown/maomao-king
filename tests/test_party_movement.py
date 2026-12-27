import unittest

from maomao.actions.background import MovementModalBusy, MovementPositionUnknown

from maomao.party.movement import clear_and_enter_portal, clear_mobs, enter_portal
from maomao.party.escape_map2 import PORTAL_X, PLATFORM_Y
from maomao.windows.desktop import Changed, Cancelled
from tests.test_escape_map2 import Simulation


class PortalMovementTests(unittest.TestCase):
    def simulation(self):
        sim=Simulation()
        sim.x,sim.y,sim.monsters=PORTAL_X+24,PLATFORM_Y,0
        return sim

    def test_near_gate_attempts_up_while_still_correcting_x(self):
        sim=self.simulation()
        original=sim.key
        def key(vk,down):
            original(vk,down)
            if vk==38 and down and abs(sim.events[-1]['x']-PORTAL_X)<=35:
                sim.map_id=sim.destination
        sim.executor.key.side_effect=key
        self.assertIn(str(sim.destination),enter_portal(sim.loop,PORTAL_X,PLATFORM_Y,lambda count:count==0))
        first=sim.presses(38)[0]
        self.assertEqual(first['x'],PORTAL_X+24)
        self.assertIn(37,first['held'])
        self.assertEqual(len(sim.presses(38)),1)
        self.assertEqual(sim.held,set())

    def test_ignored_up_retries_until_it_works_and_stops_in_destination(self):
        sim=self.simulation()
        sim.x=PORTAL_X
        sim.portal_works=False
        def accept():
            if len(sim.presses(38))>=2:
                sim.portal_works=True
        sim.after_wait=accept
        enter_portal(sim.loop,PORTAL_X,PLATFORM_Y,lambda count:count==0)
        self.assertEqual(len(sim.presses(38)),3)
        self.assertTrue(all(b['time']-a['time']>=.35 for a,b in zip(sim.presses(38),sim.presses(38)[1:])))
        self.assertEqual(sim.held,set())

    def test_park_gate_taps_up_while_approaching_then_stops_near_the_door(self):
        sim = self.simulation()
        sim.x = PORTAL_X + 102
        sim.portal_works = False

        def key(vk, down):
            sim.key(vk, down)
            if down and vk == 38 and abs(sim.x - PORTAL_X) <= 5:
                sim.map_id = sim.destination

        sim.executor.key.side_effect = key
        result = enter_portal(sim.loop, PORTAL_X, PLATFORM_Y, lambda count: count == 0,
                              destinations=(sim.destination,), sweep=True)
        self.assertIn(str(sim.destination), result)
        presses = sim.presses(38)
        releases = [event for event in sim.events if event['key'] == 38 and not event['down']]
        self.assertGreater(len(presses), 1)
        self.assertEqual(len(presses), len(releases))
        self.assertEqual(presses[0]['x'], PORTAL_X + 102)
        self.assertIn(37, presses[0]['held'])
        self.assertFalse({37, 39} & presses[-1]['held'])
        for down, up in zip(presses, releases):
            self.assertAlmostEqual(up['time'] - down['time'], .08)
        self.assertFalse(sim.held)

    def test_park_gate_releases_direction_when_dialog_blocks_a_tap(self):
        sim = self.simulation()
        sim.x = PORTAL_X + 102
        sim.portal_works = False
        blocked = []

        def key(vk, down):
            if down and .1 <= sim.seconds < .5:
                blocked.append(vk)
                raise MovementModalBusy('游戏对话尚未关闭')
            sim.key(vk, down)
            if down and vk == 38 and abs(sim.x - PORTAL_X) <= 24:
                sim.map_id = sim.destination

        def check_keys():
            if blocked and sim.seconds < .5:
                self.assertFalse(sim.held)

        sim.executor.key.side_effect = key
        sim.after_wait = check_keys
        enter_portal(sim.loop, PORTAL_X, PLATFORM_Y, lambda count: count == 0,
                     destinations=(sim.destination,), sweep=True)
        self.assertTrue(blocked)
        self.assertGreater(len(sim.presses(38)), 1)
        self.assertGreaterEqual(sim.presses(38)[1]['time'], .5)
        self.assertFalse(sim.held)

    def test_portal_recovers_after_falling_on_the_same_map(self):
        sim = self.simulation()
        sim.y += 50
        recovered = []

        def recover():
            self.assertFalse(sim.held)
            self.assertFalse(sim.presses(38))
            recovered.append(sim.map_id)
            sim.x, sim.y = PORTAL_X, PLATFORM_Y

        enter_portal(sim.loop, PORTAL_X, PLATFORM_Y, lambda count: count == 0,
                     destinations=(sim.destination,), sweep=True, recover_platform=recover)
        self.assertEqual(recovered, [sim.loop.map_id])
        self.assertEqual(sim.map_id, sim.destination)
        self.assertFalse(sim.held)

    def test_unsent_up_is_retried_after_resampling(self):
        for error in (MovementPositionUnknown('坐标正在更新'), MovementModalBusy('对话占用')):
            with self.subTest(error=type(error).__name__):
                sim = self.simulation()
                sim.x = PORTAL_X
                blocked = False

                def key(vk, down):
                    nonlocal blocked
                    if vk == 38 and down and not blocked:
                        blocked = True
                        raise error
                    sim.key(vk, down)

                sim.executor.key.side_effect = key
                enter_portal(sim.loop, PORTAL_X, PLATFORM_Y, lambda count: count == 0)
                self.assertTrue(blocked)
                self.assertEqual(len(sim.presses(38)), 1)
                self.assertEqual(sim.held, set())

    def test_portal_waits_through_a_modal_longer_than_two_seconds(self):
        sim = self.simulation()
        sim.x = PORTAL_X

        def key(vk, down):
            if vk == 38 and down and sim.seconds < 5:
                raise MovementModalBusy('游戏对话尚未关闭')
            sim.key(vk, down)

        sim.executor.key.side_effect = key
        enter_portal(sim.loop, PORTAL_X, PLATFORM_Y, lambda count: count == 0)
        self.assertEqual(len(sim.presses(38)), 1)
        self.assertGreaterEqual(sim.presses(38)[0]['time'], 5)

    def test_map_change_during_failed_preflight_never_replays_up(self):
        sim = self.simulation()

        def key(vk, down):
            if vk == 38 and down:
                sim.map_id = sim.destination
                raise MovementPositionUnknown('地图正在切换')
            sim.key(vk, down)

        sim.executor.key.side_effect = key
        result = enter_portal(sim.loop, PORTAL_X, PLATFORM_Y, lambda count: count == 0,
                              destinations=(sim.destination,))
        self.assertIn(str(sim.destination), result)
        self.assertEqual(sim.presses(38), [])
        self.assertEqual(sim.held, set())

    def test_unknown_delivery_stops_without_replaying_up(self):
        sim = self.simulation()
        sim.x = PORTAL_X

        def key(vk, down):
            sim.key(vk, down)
            if vk == 38 and down:
                raise TimeoutError('后台移动消息未消费')

        sim.executor.key.side_effect = key
        with self.assertRaisesRegex(TimeoutError, '消息未消费'):
            enter_portal(sim.loop, PORTAL_X, PLATFORM_Y, lambda count: count == 0)
        self.assertEqual(len(sim.presses(38)), 1)
        self.assertEqual(sim.held, set())

    def test_persistent_dialog_stops_without_sending_up(self):
        sim = self.simulation()
        sim.x = PORTAL_X

        def key(vk, down):
            if vk == 38 and down:
                raise MovementModalBusy('游戏对话尚未关闭')
            sim.key(vk, down)

        sim.executor.key.side_effect = key
        with self.assertRaisesRegex(TimeoutError, '30秒.*游戏对话尚未关闭'):
            enter_portal(sim.loop, PORTAL_X, PLATFORM_Y, lambda count: count == 0)
        self.assertGreaterEqual(sim.seconds, 30)
        self.assertEqual(sim.presses(38), [])
        self.assertEqual(sim.held, set())

    def test_far_away_or_wrong_height_never_presses_up(self):
        sim=self.simulation()
        sim.x=PORTAL_X-100
        sim.walk_speed=0
        with self.assertRaises(TimeoutError):
            enter_portal(sim.loop,PORTAL_X,PLATFORM_Y,lambda count:count==0)
        self.assertEqual(sim.presses(38),[])
        sim=self.simulation()
        sim.y=45
        with self.assertRaises(Changed):
            enter_portal(sim.loop,PORTAL_X,PLATFORM_Y,lambda count:count==0)
        self.assertEqual(sim.presses(38),[])

    def test_cancel_during_up_pulse_releases_direction_and_up(self):
        sim=self.simulation()
        def cancel():
            if 38 in sim.held:
                sim.cancel=True
        sim.after_wait=cancel
        with self.assertRaises(Cancelled):
            enter_portal(sim.loop,PORTAL_X,PLATFORM_Y,lambda count:count==0)
        self.assertEqual(sim.held,set())

    def test_map2_teleport_is_faster_than_walking_to_gate(self):
        sim=Simulation()
        sim.loop.run()
        self.assertGreater(len(sim.presses(32)),1)
        self.assertLess(sim.presses(66)[0]['time'],(PORTAL_X+835)/sim.walk_speed)
        self.assertEqual(sim.held,set())

    def test_shared_sequence_clears_before_approaching_and_confirms_destination(self):
        sim = Simulation()
        sim.loop.clear = lambda: clear_mobs(sim.loop)

        def approach():
            self.assertEqual(sim.monsters, 0)
            self.assertEqual(sim.held, set())
            self.assertFalse(sim.presses(38))
            sim.x, sim.y = PORTAL_X, PLATFORM_Y

        result = clear_and_enter_portal(sim.loop, approach=approach, destinations=(sim.destination,))
        self.assertIn(str(sim.destination), result)
        self.assertEqual(len(sim.presses(112)), 3)
        self.assertEqual(len(sim.presses(38)), 1)
        self.assertEqual(sim.held, set())

    def test_shared_sequence_stops_on_unknown_counts_or_unexpected_destination(self):
        sim = self.simulation()
        sim.loop.clear = lambda: clear_mobs(sim.loop)
        sim.monsters = None
        with self.assertRaisesRegex(Changed, '实时怪物数量无法确认'):
            clear_and_enter_portal(sim.loop)
        self.assertFalse(sim.events)

        sim = self.simulation()
        sim.x = PORTAL_X
        sim.loop.clear = lambda: clear_mobs(sim.loop)
        with self.assertRaisesRegex(Changed, '不在预期路线内'):
            clear_and_enter_portal(sim.loop, destinations=(sim.destination + 1,))
        self.assertEqual(len(sim.presses(38)), 1)
        self.assertEqual(sim.held, set())
