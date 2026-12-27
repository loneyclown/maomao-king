import json
from pathlib import Path
import unittest
from unittest.mock import Mock, call, patch

from maomao import arcane_park as park
from maomao.actions.background import MovementPositionUnknown
from maomao.windows.desktop import Changed
from maomao.windows.keyboard import virtual_key


def handbook(progress):
    return dict(options=park.HANDBOOK_OPTIONS,
                text=f'★ 每 日 手 冊 ★\n怪物公園神秘河 {progress}  極限公園 未完成 (0/1)')


class ArcaneParkTests(unittest.TestCase):
    def flight_route(self):
        now = 0
        executor = Mock()

        def wait(seconds):
            nonlocal now
            now += seconds

        executor.wait.side_effect = wait
        return park.ParkRoute(Mock(), executor, Mock(), lambda: now)

    def test_system_shortcut_waits_for_lobby_and_uses_background_menu(self):
        reader, menus, executor = Mock(), Mock(base=0), Mock()
        task = park.ParkDaily(reader, menus, executor, Mock())
        with patch.object(park, 'open_system', return_value={'menu': 'opened'}) as open_system:
            self.assertEqual(task.system_menu(park.LOBBY), 'opened')
        open_system.assert_called_once_with(menus, None, retry_map=park.LOBBY)
        executor.bind_map.assert_called_once_with(park.LOBBY)
        executor.wait.assert_called_once_with(1)
        executor.fixed.assert_not_called()

    def test_submit_uses_only_verified_matching_modal_option(self):
        reader, menus, executor = Mock(), Mock(), Mock()
        executor.clock.return_value = 0
        reader.location.return_value = dict(map_id=park.LOBBY)
        menu = dict(options=((10, '回城'), (111, '進入怪物公園神秘河')))
        state = dict(menu=menu, confirmable=True,
                     buttons=[dict(id=111, index=1, label='進入怪物公園神秘河', enabled=True)])
        menus.read_buttons.return_value = state
        task = park.ParkDaily(reader, menus, executor, Mock())
        task.choose(park.LOBBY, menu, 111)
        menus.submit_button.assert_called_once_with(state, 1)
        with self.assertRaises(Changed):
            task.choose(park.LOBBY, dict(options=((111, '另一個選項'),)), 111)
        self.assertEqual(menus.submit_button.call_count, 1)
        executor.fixed.assert_not_called()

    def test_two_rounds_use_verified_handbook_progress(self):
        task = park.ParkDaily(Mock(), Mock(), Mock(), Mock())
        task.location = Mock(side_effect=[park.TOWN_MAP, park.LOBBY, park.LOBBY])
        events = Mock()
        task.start_round = events.start_round
        task.route = events.route
        task.current_handbook = events.handbook
        task.close_handbook = events.close
        one, two = (handbook(progress) for progress in ('未完成 (1/2)', '已完成 (2/2)'))
        events.handbook.side_effect = [one, two]
        self.assertIn('2/2', task.run(events.completed))
        stages = [call.route.stage(index) for index in range(6)]
        self.assertEqual(events.mock_calls, [
            call.start_round(park.TOWN_MAP), *stages, call.handbook(park.LOBBY), call.completed(1),
            call.close(park.LOBBY, one), call.start_round(park.LOBBY), *stages,
            call.handbook(park.LOBBY), call.completed(2),
        ])

    def test_resume_stage_two_then_start_only_the_missing_round(self):
        task = park.ParkDaily(Mock(), Mock(), Mock(), Mock())
        events = Mock()
        task.location = Mock(side_effect=[park.STAGES[1][0], park.LOBBY, park.LOBBY])
        task.start_round, task.route = events.start_round, events.route
        task.current_handbook, task.close_handbook = events.handbook, events.close
        one, two = handbook('未完成 (1/2)'), handbook('已完成')
        events.handbook.side_effect = [one, two]
        task.run(events.completed)
        self.assertEqual(events.mock_calls, [
            call.route.stage(1, resuming=True), *[call.route.stage(index) for index in range(2, 6)],
            call.handbook(park.LOBBY), call.completed(1), call.close(park.LOBBY, one),
            call.start_round(park.LOBBY), *[call.route.stage(index) for index in range(6)],
            call.handbook(park.LOBBY), call.completed(2),
        ])

    def test_resume_already_second_round_does_not_enter_again(self):
        task = park.ParkDaily(Mock(), Mock(), Mock(), Mock())
        task.location = Mock(side_effect=[park.STAGES[-1][0], park.JOURNEY_RETURNS[-1]])
        task.current_handbook = Mock(return_value=handbook('已完成'))
        task.route, task.start_round, completed = Mock(), Mock(), Mock()
        task.run(completed)
        task.route.stage.assert_called_once_with(5, resuming=True)
        task.start_round.assert_not_called()
        completed.assert_called_once_with(2)

    def test_close_and_restart_handle_verified_handbook_directory(self):
        task = park.ParkDaily(Mock(), Mock(base=0), Mock(), Mock())
        task.location = Mock(return_value=park.LOBBY)
        task.choose, task.handbook = Mock(), Mock()
        menu = handbook('未完成 (1/2)')
        fixture = Path(__file__).with_name('fixtures') / 'arcane-park-handbook-directory.json'
        directory = json.loads(fixture.read_text(encoding='utf-8'))
        directory['options'] = tuple(map(tuple, directory['options']))
        state = dict(menu=directory, confirmable=True)
        with patch.object(park, 'observe', side_effect=[state, None]) as observe:
            task.close_handbook(park.LOBBY, menu)
        task.choose.assert_called_once_with(park.LOBBY, menu, 10087)
        task.menus.dismiss_list.assert_called_once_with(state)
        self.assertEqual(observe.call_args_list, [call(task.menus, after=menu), call(task.menus, after=directory)])
        task.menus.dismiss_list.reset_mock()
        with patch.object(park, 'observe', side_effect=[state, None]):
            self.assertIs(task.current_handbook(park.LOBBY), task.handbook.return_value)
        task.menus.dismiss_list.assert_called_once_with(state)
        task.handbook.assert_called_once_with(park.LOBBY)
        task.menus.dismiss_list.reset_mock()
        unknown = dict(state, menu=dict(directory, text='其他对话'))
        with patch.object(park, 'observe', return_value=unknown), self.assertRaises(Changed):
            task.close_handbook(park.LOBBY, menu)
        task.menus.dismiss_list.assert_not_called()

    def test_handbook_rejects_incomplete_or_unrelated_progress(self):
        for progress in ('未完成 (1/2)', '已完成 (1/2)', '未完成'):
            with self.subTest(progress=progress), self.assertRaises(Changed):
                park.handbook_result(handbook(progress))
        self.assertEqual(park.handbook_progress(handbook('已完成')), 2)
        with self.assertRaises(Changed):
            park.handbook_result(dict(handbook('已完成 (2/2)'), options=()))

    def test_enters_journey_by_number_from_outside_the_route(self):
        reader, menus, executor = Mock(), Mock(base=0), Mock()
        menus.qword.return_value = 0
        task = park.ParkDaily(reader, menus, executor, Mock())
        task.system_menu = Mock(return_value='system menu')
        task.choose = Mock()
        origin, first_stage = 100000000, park.STAGES[0][0]
        reader.location.side_effect = [dict(map_id=number) for number in (origin, first_stage, first_stage)]
        menu_pages = iter([
            dict(dialog_type=6, text='日常任務', options=((0, '環球跑環'), (88, '前往<怪物公園>'))),
            dict(dialog_type=6, text='', options=((111, '進入怪物公園神秘河'),)),
            dict(dialog_type=6, text='', options=((0, '1階段：風化的開心與憤怒的地'),)),
        ])

        def wait_menu(accepts, name, origin, **kwargs):
            menu = next(menu_pages)
            self.assertTrue(accepts(menu), name)
            self.assertFalse(accepts(dict(menu, options=menu['options'] + (menu['options'][-1],))))
            return menu

        task.wait_menu = wait_menu
        executor.clock.return_value = 0
        task.start_round(origin)
        self.assertEqual([entry.args[2] for entry in task.choose.call_args_list], [9, 88, 111, 0])
        self.assertEqual(reader.location.call_count, 3)

    def test_six_journey_exits_match_the_exported_client_resources(self):
        fixture = Path(__file__).with_name('fixtures') / 'journey-park-exits.json'
        captured = json.loads(fixture.read_text(encoding='utf-8'))
        self.assertEqual(captured['name'], park.JOURNEY_NAME)
        self.assertEqual(len(captured['maps']), len(park.STAGES))
        route = park.JourneyRoute(Mock(), Mock(), Mock(), lambda: 0)
        for stage, sample in zip(park.STAGES, captured['maps']):
            route.map_id, route.portal_x, route.platform_y = stage
            self.assertEqual(stage, (sample['map_id'], sample['door']['x'], sample['standing_y']))
            resources = Mock()
            resources.field_value.return_value = {'0': sample['door']}
            resources.level_platform.return_value = tuple(sample['platform_x'])
            self.assertEqual(route.exit_bounds(resources), tuple(sample['platform_x']))
            resources.level_platform.assert_called_once_with(*stage)

    def test_stage_waits_for_spawn_and_confirms_expected_destination(self):
        route = park.ParkRoute(Mock(), Mock(), Mock(), lambda: 0)
        route.sample = Mock(side_effect=[({}, count) for count in (0, 0, 40)])
        with patch.object(park, 'clear_and_enter_portal') as advance:
            route.stage(0)
            advance.assert_called_once_with(route, approach=route.approach_exit,
                                            destinations=(park.STAGES[1][0],), sweep=True,
                                            recover_platform=route.approach_exit)
        self.assertEqual(route.sample.call_count, 3)
        self.assertEqual(route.flight.map_id, 954070000)
        route.executor.bind_map.assert_called_once_with(954070000)

    def test_resumed_stage_accepts_sustained_zero_before_approaching_exit(self):
        executor, report = Mock(), Mock()
        now = 0
        def wait(seconds):
            nonlocal now
            now += seconds
        executor.wait.side_effect = wait
        route = park.ParkRoute(Mock(), executor, report, lambda: now)
        route.sample = Mock(return_value=(dict(map_id=954070100, x=1301, y=-852), 0))
        with patch.object(park, 'clear_and_enter_portal') as advance:
            route.stage(1, resuming=True)
        self.assertGreaterEqual(now, 1.5)
        self.assertIn('(1301, -852)', report.call_args.args[0])
        advance.assert_called_once_with(route, approach=route.approach_exit,
                                        destinations=(954070200,), sweep=True,
                                        recover_platform=route.approach_exit)

    def test_shared_route_accepts_observed_stage_two_and_three_landings(self):
        inactive = dict(value=0, source=0, active=False)
        active = dict(value=1, source=30021237, active=True)
        for stage, landed_x, edges in (
            ((954080100, 1931, -636), 2020, (1892, 2042, 2076)),
            ((954080200, 4689, 160), 4791, (4499, 4799, 4857)),
        ):
            route = self.flight_route()
            route.map_id, route.portal_x, route.platform_y = stage
            left, join, right = edges
            y = route.platform_y
            footholds = {'0': {'0': {
                '1': dict(x1=left, x2=join, y1=y, y2=y, prev=0, next=2),
                '2': dict(x1=join, x2=right, y1=y, y2=y, prev=1, next=0),
                '3': dict(x1=right, x2=right+50, y1=y, y2=y, prev=0, next=0),
            }}}
            landed = (dict(x=landed_x, y=y), inactive)
            above = (dict(x=route.portal_x, y=y-70), active)
            for flies in (False, True):
                with self.subTest(stage=stage, flies=flies):
                    cancel = Mock()
                    sample = Mock(side_effect=lambda: above if flies and not cancel.called else landed)
                    with patch.object(park.FieldResources, 'field_value', return_value=footholds) as read, \
                            patch.multiple(route.flight, sample=sample,
                                           enable_flight=Mock(), cancel_flight=cancel):
                        route.approach_exit()
                        read.assert_called_once_with(route.map_id, 'foothold')
                        self.assertEqual(route.flight.enable_flight.called, flies)
                        self.assertEqual(cancel.called, flies)
            self.assertFalse(route.on_exit_platform(dict(x=right+1, y=y), (left, right)))
            self.assertFalse(route.on_exit_platform(dict(x=landed_x, y=y+40), (left, right)))

    def test_fourth_stage_drops_only_from_the_observed_upper_platform(self):
        route = self.flight_route()
        executor = route.executor
        route.stage_number, route.portal_x, route.platform_y = 4, 4715, 160
        route.upper_floor = -2
        route.flight = Mock()
        active, inactive = dict(active=True), dict(active=False)
        route.flight.inactive.side_effect = lambda buff: not buff['active']
        opening = iter([
            (dict(x=4500, y=170), inactive), (dict(x=4500, y=170), active),
            (dict(x=4500, y=125), active),
        ])

        def sample():
            if route.flight.cancel_flight.called:
                y = 160 if executor.fixed.called else -2
                return dict(x=4723, y=y), inactive
            return next(opening, (dict(x=4710, y=125), active))

        route.flight.sample.side_effect = sample
        with patch.object(route, 'read_exit_platform', return_value=(4685, 4745)):
            route.approach_exit()
        self.assertEqual(route.flight.hold.call_args_list, [call('up'), call('right')])
        route.flight.cancel_flight.assert_called_once()
        executor.fixed.assert_called_once_with(dict(kind='keys', keys=[virtual_key('down'), virtual_key('c')],
                                                    hold_ms=80))

    def test_fifth_stage_retries_a_missed_landing(self):
        route = self.flight_route()
        route.map_id, route.portal_x, route.platform_y = (954080400, 1590, -344)
        route.label = '第5关'
        inactive = dict(value=0, source=0, active=False)
        fallen = (dict(x=1705, y=156), inactive)
        landed = (dict(x=1590, y=-344), inactive)
        with patch.object(route, 'read_exit_platform', return_value=(1319, 1683)), \
                patch.object(route, 'fly_to_exit') as fly, \
                patch.object(route.flight, 'sample', side_effect=[fallen, *[fallen]*3, *[landed]*3]):
            route.approach_exit()
            self.assertEqual(fly.call_count, 2)
        self.assertTrue(any('重新飞回出口' in event.args[0] for event in route.report.call_args_list))

    def test_flight_waits_out_inertia_before_reversing_and_cancelling(self):
        route = self.flight_route()
        route.map_id, route.portal_x, route.platform_y = (954080400, 1590, -344)
        active = dict(value=1, source=30021237, active=True)
        reversals, cancellations = [], []

        def sample():
            now = route.clock()
            if reversals:
                x = 1590 if now - reversals[0] >= .12 else 1610
            elif now < .12:
                x = 1530
            elif now < .32:
                x = 1560 + round((now - .12) * 300)
            else:
                x = 1620
            return dict(x=x, y=-390), active

        with patch.multiple(route.flight, sample=Mock(side_effect=sample), enable_flight=Mock(),
                            hold=Mock(side_effect=lambda key: reversals.append(route.clock())),
                            cancel_flight=Mock(side_effect=lambda: cancellations.append(route.clock()))):
            route.fly_to_exit((1319, 1683))
            route.flight.hold.assert_called_once_with('left')
        self.assertGreaterEqual(reversals[0], .55)
        self.assertGreaterEqual(cancellations[0] - reversals[0], .56)
        route.executor.wait.assert_any_call(.32)

    def test_journey_flight_releases_before_the_door_in_both_directions(self):
        for starting_x, direction in ((850, 'right'), (1360, 'left')):
            with self.subTest(direction=direction):
                route = park.JourneyRoute(Mock(), Mock(), Mock(), Mock())
                route.map_id, route.portal_x, route.platform_y = park.STAGES[0]
                route.label = '第1关'
                now, x, held = 0, starting_x, None
                released, held_events = [], []
                interrupted = False

                def wait(seconds):
                    nonlocal now, x
                    now += seconds
                    if held == 'right':
                        x += 12
                    elif held == 'left':
                        x -= 12

                def hold(key):
                    nonlocal held
                    if held != key:
                        held_events.append(key)
                    held = key

                def release():
                    nonlocal held, x
                    if held:
                        released.append(x)
                        x += 28 if held == 'right' else -28
                    held = None

                route.clock = lambda: now
                route.executor.wait.side_effect = wait
                route.flight = Mock()
                route.flight.hold.side_effect = hold
                route.flight.release.side_effect = release
                def sample():
                    nonlocal held, interrupted
                    if held and not interrupted:
                        held = None  # EscapeMap1.sample() released the key on a transient read.
                        interrupted = True
                    return dict(x=x, y=-900), dict(active=True)

                route.flight.sample.side_effect = sample
                route.fly_to_exit((186, 1409))
                self.assertTrue(interrupted)
                self.assertEqual(held_events, [direction, direction])
                self.assertEqual(len(released), 1)
                self.assertGreaterEqual(abs(released[0] - route.portal_x), 18)
                self.assertLessEqual(abs(x - route.portal_x), 12)
                route.flight.cancel_flight.assert_called_once()

    def test_park_routes_retry_unsent_input_and_renews_only_after_confirmed_expiry(self):
        for route_type in (park.ParkRoute, park.JourneyRoute):
            with self.subTest(route=route_type.__name__):
                route = route_type(Mock(), Mock(), Mock(), lambda: 0)
                route.label = '第6关'
                route.flight = Mock()
                route.flight.inactive.side_effect = lambda buff: buff['value'] == buff['source'] == 0
                route.flight.enable_flight.side_effect = [MovementPositionUnknown('地图或坐标正在更新'), None, None]
                buffs = iter([
                    dict(active=False, value=0, source=0),
                    dict(active=True, value=1, source=30021237),
                ])
                route.flight.sample.side_effect = lambda: (dict(x=-1332, y=108), next(buffs))
                route.align_in_flight = Mock(side_effect=lambda bounds, deadline: route.flying_position())
                route.fly_to_exit((-1574, 1216))
                self.assertEqual(route.flight.enable_flight.call_count, 3)
                self.assertEqual(route.align_in_flight.call_count, 2)
                route.flight.cancel_flight.assert_called_once()
                self.assertEqual(route.report.call_count, 2)

    def test_journey_never_reopens_an_unrecognized_flight_source(self):
        route = park.JourneyRoute(Mock(), Mock(), Mock(), lambda: 0)
        route.label = '第6关'
        route.flight = Mock()
        route.flight.inactive.return_value = False
        route.flight.sample.return_value = (dict(x=0, y=0), dict(active=False, value=1, source=123))
        with self.assertRaisesRegex(Changed, '飞行来源异常'):
            route.fly_to_exit((-1574, 1216))
        route.flight.enable_flight.assert_called_once()
        route.flight.release.assert_called_once()
        route.flight.cancel_flight.assert_not_called()
