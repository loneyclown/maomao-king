from itertools import chain, repeat
import struct
import unittest
from unittest.mock import Mock, call, patch

import numpy as np

from maomao import extreme_park as park
from maomao.chat.native import SnapshotChanged
from maomao.guard.native import MOB_POOL
from maomao.windows.desktop import Changed
from maomao.windows.keyboard import virtual_key


def ticket_page(count):
    return dict(text=f'極限公園介紹\n高級怪物公園入場券\n持有：<{count}>',
                options=((0, '第1階段：海邊岩石地帶 [本週已完成]'), (20, '<進入極限公園>')))


class ExtremeParkTests(unittest.TestCase):
    def test_boss_spawn_matches_live_mob_table_and_rejects_changes(self):
        reader = Mock(base=0x140000000)
        reader.position.return_value = dict(map_id=park.ARENA)
        reader.mob_count.return_value = 1
        pool, buckets, node, ref, mob = 0x1000, 0x2000, 0x3000, 0x4000, 0x5000
        reader.qword.side_effect = {
            reader.base + MOB_POOL: pool, ref + 8: mob, mob: reader.base + 0x82E3D58,
        }.__getitem__
        data = {
            (pool + 0x68, 16): struct.pack('<QQ', buckets, 2),
            (buckets, 16): struct.pack('<QQ', node, 0),
            (node, 32): struct.pack('<4Q', reader.base + 0x82E60A8, 0, 500728, ref),
            (mob + 0x518, 4): struct.pack('<I', 500728),
            (mob + 0xE08, 8): struct.pack('<ii', -1023, -1745),
        }
        reader.read.side_effect = lambda address, size: data[address, size]
        target = park.read_boss_spawn(reader)
        self.assertEqual(target, park.BossTarget(mob, 500728, (-1023, -1705)))
        with patch.object(park, 'protected_int', side_effect=[-501, -1653]) as read:
            self.assertEqual(target.position(reader), (-501, -1653))
            self.assertEqual(read.call_args_list, [call(reader, mob + 0x9E0, 'Boss X'),
                                                   call(reader, mob + 0x9C8, 'Boss Y')])
        data[mob + 0x518, 4] = struct.pack('<I', 500729)
        with self.assertRaises(SnapshotChanged):
            park.read_boss_spawn(reader)

    def test_counts_and_boss_hud_are_distinct(self):
        view = park.ExtremeView(Mock())
        hud = np.zeros((40, 340, 3), dtype=np.uint8)
        hud[9:32, 12:315] = view.counters
        self.assertTrue(view.complete(hud))
        self.assertIsNone(view.boss(hud))
        hud[9:32, 12:315] = 0
        hud[10:26, 20:36] = view.icon
        hud[10:13, 68:306, 0] = 200
        self.assertFalse(view.complete(hud))
        self.assertEqual(view.boss(hud), 1.0)

    def test_summon_keeps_f_held_through_a_transient_position_read(self):
        executor, reader = Mock(), Mock()
        executor.clock.return_value = 0
        task = park.ExtremeDaily(reader, Mock(), executor, Mock())
        task.land_near = Mock()
        task.walk_altar = Mock()
        task.view = Mock()
        task.view.complete.return_value = True
        task.view.boss.side_effect = [None, None, 1.0]
        reader.position.side_effect = [
            SnapshotChanged('position updating'),
            dict(map_id=park.ARENA, x=park.ALTAR_X, y=park.GROUND_Y),
        ]
        self.assertEqual(task.summon(), 29)
        self.assertEqual(executor.key.call_args_list,
                         [call(virtual_key('f'), True), call(virtual_key('f'), False)])

    def test_right_portal_and_handbook_are_required_before_completion(self):
        task = park.ExtremeDaily(Mock(), Mock(), Mock(), Mock())
        task.enter, task.clear_arena, task.land_near, task.handbook = (Mock() for _ in range(4))
        task.route.flight = Mock()
        task.location = Mock(side_effect=[park.RETURN_MAP, park.RETURN_MAP, park.LOBBY] * 2)
        completed = Mock()
        with patch.object(park, 'enter_portal') as portal:
            task.handbook.return_value = dict(options=park.HANDBOOK_OPTIONS,
                                              text='★ 每 日 手 冊 ★\n極限公園 未完成 (0/1)')
            with self.assertRaises(Changed):
                task.run(completed)
            completed.assert_not_called()
            portal.assert_called_once_with(task.route.flight, park.RETURN_EXIT_X, park.RETURN_GROUND_Y,
                                           task.route.flight.inactive, destinations=park.ORIGINS, sweep=True)
            task.handbook.return_value['text'] = '★ 每 日 手 冊 ★\n極限公園 已完成'
            self.assertIn('已完成', task.run(completed))
            completed.assert_called_once_with(1)

    def test_locate_follows_live_boss_and_leaves_flight_active(self):
        now = 0
        executor = Mock(clock=lambda: now)

        def wait(seconds):
            nonlocal now
            now += seconds

        executor.wait.side_effect = wait
        task = park.ExtremeDaily(Mock(), Mock(), executor, Mock())
        task.location = Mock(return_value=park.ARENA)
        flight = task.route.flight = Mock()
        buff = dict(active=True, value=1, source=30021237)
        positions = iter([(0, -500), (50, -500), (100, -500), (110, -775)])

        def sample():
            x, y = next(positions, (225, -775))
            return dict(x=x, y=y), buff

        flight.sample.side_effect = sample
        target = Mock(spawn=(100, -600))
        target.position.side_effect = chain(
            [(100, -600), SnapshotChanged('Boss position updating'), (110, -700)], repeat((225, -700)))
        with patch.object(park, 'read_boss_spawn', side_effect=[None, target, target]):
            self.assertIn('(225, -700)', task.locate_boss())

        flight.enable_flight.assert_called_once_with()
        self.assertEqual(flight.hold.call_args_list, [call('right'), call('up'), call('right')])
        flight.assert_has_calls([call.hold('right'), call.sample(), call.release(),
                                 call.sample(), call.hold('up')])
        self.assertEqual(flight.mock_calls[-1], call.release())
        flight.cancel_flight.assert_not_called()
        executor.screenshot.assert_not_called()
        executor.fixed.assert_not_called()

    def test_locate_starts_flight_only_when_in_arena_with_unique_boss(self):
        for origin in (park.LOBBY, park.ARENA):
            with self.subTest(origin=origin):
                task = park.ExtremeDaily(Mock(), Mock(), Mock(), Mock())
                task.location = Mock(return_value=origin)
                task.find_boss = Mock(return_value=None)
                task.route.flight = Mock()
                reason = '极限公园正场' if origin == park.LOBBY else '未找到唯一的 Boss'
                with self.assertRaisesRegex(Changed, reason):
                    task.locate_boss()
                self.assertEqual(task.find_boss.call_count, int(origin == park.ARENA))
                task.route.flight.enable_flight.assert_not_called()

    def test_locate_renews_only_a_confirmed_expired_buff(self):
        for source, expected_enables in ((0, 2), (123, 1)):
            with self.subTest(source=source):
                executor = Mock(clock=lambda: 0)
                task = park.ExtremeDaily(Mock(), Mock(), executor, Mock())
                task.location = Mock(return_value=park.ARENA)
                task.find_boss = Mock(return_value=Mock(position=Mock(return_value=(100, -600))))
                flight = task.route.flight = Mock(inactive=task.route.flight.inactive)
                flight.sample.return_value = dict(x=0, y=-500), dict(active=False, value=0, source=source)
                with self.assertRaisesRegex(Changed, '飞行背包 BUFF'):
                    task.locate_boss()
                self.assertEqual(flight.enable_flight.call_count, expected_enables)
                flight.hold.assert_not_called()
                flight.release.assert_called()

    def test_ticket_menu_requires_the_extreme_park_counter(self):
        self.assertEqual(park.ticket_count(dict(text='極限公園介紹\n高級怪物公園入場券\n持有：<1>')), 1)
        with self.assertRaises(Changed):
            park.ticket_count(dict(text='高級怪物公園入場券\n持有：<1>'))

    def test_ticket_task_runs_six_stages_even_with_ticket_and_stops_after_verification(self):
        for after in (2, 3):
            with self.subTest(after=after):
                task = park.ExtremeDaily(Mock(), Mock(), Mock(), Mock())
                task.location = Mock(return_value=park.RETURN_MAP)
                task.ticket_menu = Mock(side_effect=[ticket_page(2), ticket_page(after)])
                task.choose, task.wait_map, task.route = Mock(), Mock(), Mock()
                completed = Mock()
                if after > 2:
                    self.assertIn('2 → 3', task.run_ticket(completed))
                    completed.assert_called_once_with(1)
                else:
                    with self.assertRaisesRegex(Changed, '门票未增加'):
                        task.run_ticket(completed)
                    completed.assert_not_called()
                self.assertEqual(task.choose.call_count, 1)
                self.assertEqual(task.choose.call_args.args[2], 0)
                self.assertEqual(task.route.stage.call_args_list, [
                    call(index, stages=park.TICKET_STAGES, name=park.TICKET_LABEL) for index in range(6)
                ])
                self.assertEqual(task.ticket_menu.call_args_list, [call(park.RETURN_MAP), call(park.LOBBY)])
                task.executor.screenshot.assert_not_called()

    def test_ticket_resumes_inside_stage_two_and_requires_inventory_increase(self):
        stage_index = 1
        current = park.TICKET_STAGES[stage_index][0]
        for after in (4, 5):
            with self.subTest(after=after):
                reader = Mock()
                reader.item_count.side_effect = [4, after]
                task = park.ExtremeDaily(reader, Mock(), Mock(), Mock())
                task.clock = lambda: 0
                task.location = Mock(side_effect=[current, current, current, park.LOBBY, park.LOBBY])
                task.ticket_menu, task.choose, task.wait_map, task.route = Mock(), Mock(), Mock(), Mock()
                completed = Mock()
                if after == 5:
                    self.assertIn('4 → 5', task.run_ticket(completed))
                    completed.assert_called_once_with(1)
                else:
                    with self.assertRaisesRegex(Changed, '门票未增加'):
                        task.run_ticket(completed)
                    completed.assert_not_called()
                self.assertEqual(task.route.stage.call_args_list, [
                    call(1, stages=park.TICKET_STAGES, name=park.TICKET_LABEL, resuming=True),
                    *[call(index, stages=park.TICKET_STAGES, name=park.TICKET_LABEL) for index in range(2, 6)],
                ])
                self.assertEqual(reader.item_count.call_args_list, [call(4001692), call(4001692)])
                task.ticket_menu.assert_not_called()
                task.choose.assert_not_called()
                task.wait_map.assert_not_called()

    def test_boss_task_accepts_open_ticket_menu_and_never_runs_ticket_route(self):
        for count in (0, 1):
            with self.subTest(count=count):
                task = park.ExtremeDaily(Mock(), Mock(base=0), Mock(), Mock())
                task.location = Mock(return_value=park.LOBBY)
                task.park_menu, task.choose, task.wait_map = Mock(), Mock(), Mock()
                with patch.object(park, 'observe', return_value=dict(menu=ticket_page(count))):
                    if count:
                        task.enter()
                        self.assertEqual(task.choose.call_count, 1)
                        self.assertEqual(task.choose.call_args.args[2], 20)
                        task.wait_map.assert_called_once_with(park.ARENA, task.origins, '进入极限公园')
                    else:
                        with self.assertRaisesRegex(Changed, '请先启动「极限公园·打门票」'):
                            task.enter()
                        task.choose.assert_not_called()
                        task.wait_map.assert_not_called()
                        task.executor.screenshot.assert_not_called()
                task.park_menu.assert_not_called()
