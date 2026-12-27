"""Offline single-map contracts; these tests never connect to a game."""
from collections import deque
from contextlib import contextmanager
import threading
import unittest
from unittest.mock import Mock, patch
from maomao.actions.background import MovementBusy, MovementFocusBusy, MovementKeysBusy, MovementPositionUnknown

from maomao.party import pirate_map1, pirate_map2, pirate_map3, pirate_map4, pirate_map5, pirate_map6
from maomao.party.pirate import PirateIO
from maomao.party.pirate_routes import ROUTES, choices
from maomao.chat.native import SnapshotChanged
from maomao.windows.desktop import Changed, Cancelled

MODULES = (pirate_map1, pirate_map2, pirate_map3, pirate_map4, pirate_map5, pirate_map6)

class World:
    def __init__(self, route):
        self.route, self.now = route, 0.
        self.loc = dict(map_id=route.map_id, x=-481, y=240)
        if route.map_id == 925100000:
            self.loc.update(x=-1862, y=242)
        elif route.map_id in (925100100, 925100200, 925100500, 925100600):
            self.loc.update(x=-484, y=238)
        self.events, self.pending, self.inventory = [], [], {}
        self.mob_values = deque([3, 0, 0, 0])
        self.last_mobs, self.closed = 0, False
        self.pickup, self.door_prompts, self.all_prompt, self.portal_enabled = True, True, True, True
        self.door_count, self.deck = 0, False
        self.cancel = False
        self.actual_destination = route.destination

    def position(self):
        if self.cancel: raise Cancelled()
        return dict(self.loc)

    def pause(self, seconds):
        self.now += seconds

    def tap(self, key):
        self.events.append(('key', key))
        if key == 0x70 and self.pickup:
            self.inventory.update({4001120: 20, 4001121: 20, 4001122: 20, 4001117: 8})
        if key == 0x26 and self.portal_enabled:
            self.loc['map_id'] = self.actual_destination

    def teleport(self, direction):
        self.events.append(('teleport', direction))
        if direction in ('left', 'right'):
            self.loc['x'] += 344 if direction == 'right' else -344
        else:
            self.up()

    def enter_portal(self, x, y, *, teleports=False):
        self.move(x, teleports=teleports)
        self.tap(0x26)
        if not self.portal_enabled:
            raise TimeoutError('光门重试超时')

    def move(self, x, *, teleports=False):
        self.events.append(('move', x, teleports))
        self.loc['x'] = x
        if self.route.map_id == 925100000:
            if x == 1490:
                self.loc['y'], self.deck = 80, True
            elif x == 1421 and not self.deck:
                self.loc['y'] = 242
        if self.route.map_id == 925100100 and x == 1324:
            self.loc['y'] = 238
        if self.route.map_id == 925100400 and x == 1327:
            self.loc['y'] = 240

    def up(self):
        self.events.append(('up',))
        self.loc['y'] = {925100000: (48 if self.loc['x'] < 0 else -3),
                         925100100: -13, 925100400: 76}[self.route.map_id]

    def mobs(self):
        if self.mob_values:
            self.last_mobs = self.mob_values.popleft()
        self.events.append(('mob-count', self.last_mobs))
        return self.last_mobs

    def item_count(self, item_id):
        self.events.append(('item-count', item_id))
        return self.inventory.get(item_id, 0)

    def click_world(self, x, y, *, near=False, destination=None, settle=1.5, screen_box=None):
        self.events.append(('click', x, y, near, dict(self.loc)))
        if self.route.map_id == 925100000 and self.pickup:
            self.inventory[4001260] = 1
        if self.route.map_id == 925100400 and self.door_prompts:
            self.door_count += 1
            self.pending.append(dict(text='入口已被關閉!', sequence=self.door_count))
            if self.door_count == 4 and self.all_prompt:
                self.pending.append(dict(text='所有入口已被關閉!', sequence=5))

    def npc(self, *, destination=None, npc_id=2094002, spawn_click=None):
        self.events.append(('npc', destination, npc_id, spawn_click))
        if destination and self.portal_enabled:
            self.loc['map_id'] = self.actual_destination

    def jump_interact(self):
        self.events.append(('jump-interact', self.loc['x']))
        if self.portal_enabled and self.events.count(('jump-interact', self.loc['x'])) == 2:
            self.loc['map_id'] = self.actual_destination

    def acknowledge(self, expected):
        self.events.append(('ack', expected))

    def chat(self):
        pending, self.pending = self.pending, []
        return pending

    def close(self):
        self.closed = True

class PirateMapTests(unittest.TestCase):
    def execute(self, module, setup=None):
        world = World(module.Route)
        if setup: setup(world)
        route = module.Route(world, Mock(), clock=lambda: world.now)
        return world, route

    def test_six_single_maps_have_expected_ids_and_destinations(self):
        self.assertEqual([m.Route.map_id for m in MODULES],
                         [925100000, 925100100, 925100200, 925100400, 925100500, 925100600])
        self.assertEqual([v['label'] for v in choices()], [f'海盗船 · 地图{n}' for n in range(1, 7)])
        self.assertEqual(len(ROUTES), 6)
        for module in MODULES:
            with self.subTest(module=module.SCRIPT_ID):
                world, route = self.execute(module)
                self.assertIn(str(module.Route.destination), route.run())
                self.assertTrue(world.closed)
                self.assertEqual(world.loc['map_id'], module.Route.destination)

    def test_every_map_refuses_wrong_start_without_any_input(self):
        for module in MODULES:
            world, route = self.execute(module, lambda w: w.loc.update(map_id=100030301))
            with self.subTest(module=module.SCRIPT_ID), self.assertRaises(Changed):
                route.run()
            self.assertEqual(world.events, [])
            self.assertTrue(world.closed)

    def test_map1_requires_inventory_key_not_disappearing_ground_drop(self):
        world, route = self.execute(pirate_map1, lambda w: setattr(w, 'pickup', False))
        with self.assertRaisesRegex(TimeoutError, '背包'):
            route.run()
        self.assertFalse(any(v[:2] == ('move', 1421) for v in world.events))
        self.assertTrue(world.closed)

    def test_map1_steps_off_roof_before_trying_exit(self):
        world, route = self.execute(pirate_map1)
        route.run()
        self.assertLess(world.events.index(('item-count', 4001260)),
                        world.events.index(('move', 1421, True)))
        moves = [v[1] for v in world.events if v[0] == 'move']
        self.assertIn(1490, moves)
        self.assertLess(moves.index(1490), len(moves)-1)

    def test_map2_exactly_two_right_teleports_then_three_verified_dialog_steps(self):
        world, route = self.execute(pirate_map2)
        route.run()
        self.assertEqual([v for v in world.events if v[0] == 'teleport'], [('teleport', 'right')]*2)
        self.assertEqual([v[1] for v in world.events if v[0] == 'ack'], ['中級', '老手', '下一階段'])
        self.assertEqual(len([v for v in world.events if v[0] == 'npc']), 3)
        self.assertLess(world.events.index(('ack', '下一階段')),
                        world.events.index(('move', 1324, True)))

    def test_map2_missing_items_never_clicks_npc(self):
        world, route = self.execute(pirate_map2, lambda w: setattr(w, 'pickup', False))
        with self.assertRaises(TimeoutError): route.run()
        self.assertFalse(any(v[0] == 'npc' for v in world.events))

    def test_collect_waits_for_pet_to_fill_inventory_without_pickup_input(self):
        world, route = self.execute(pirate_map2)
        world.mob_values = deque([0])
        world.item_count = Mock(side_effect=[12, 18, 20])
        route.collect({4001120: 20})
        self.assertEqual(world.item_count.call_count, 3)
        self.assertEqual(world.now, .5)
        self.assertFalse(any(event[0] == 'key' for event in world.events))

    def test_map3_uses_teleport_approach_and_only_the_real_exit(self):
        world, route = self.execute(pirate_map3)
        route.run()
        self.assertIn(('move', 2133, True), world.events)
        self.assertFalse(any(v[0] == 'move' and v[1] in (523, 1653) for v in world.events))

    def test_map4_each_click_occurs_in_front_of_the_correct_platform(self):
        world, route = self.execute(pirate_map4)
        route.run()
        clicks = [v for v in world.events if v[0] == 'click']
        self.assertEqual(len(clicks), 4)
        for event, (x, y) in zip(clicks, pirate_map4.DOORS):
            self.assertTrue(event[3])
            self.assertLessEqual(abs(event[4]['x']-x), 35)
            self.assertLessEqual(abs(event[4]['y']-y), 8)
        self.assertGreater(world.events.index(('move', 1327, True)), world.events.index(clicks[-1]))

    def test_map4_never_counts_unconfirmed_click_or_skips_to_exit(self):
        world, route = self.execute(pirate_map4, lambda w: setattr(w, 'door_prompts', False))
        with self.assertRaisesRegex(TimeoutError, '关门提示'): route.run()
        self.assertEqual(len([v for v in world.events if v[0] == 'click']), 1)
        self.assertFalse(any(v[:2] == ('move', 1327) for v in world.events))

    def test_map4_requires_all_closed_message_even_after_four_individual_events(self):
        world, route = self.execute(pirate_map4, lambda w: setattr(w, 'all_prompt', False))
        with self.assertRaisesRegex(Changed, '所有入口'): route.run()
        self.assertFalse(any(v[:2] == ('move', 1327) for v in world.events))

    def test_map5_zero_confirmation_precedes_repeated_jump_interaction(self):
        world, route = self.execute(pirate_map5)
        route.run()
        jump_index = world.events.index(('jump-interact', 1))
        self.assertEqual([v for v in world.events[:jump_index] if v[0] == 'mob-count'][-3:], [('mob-count', 0)]*3)
        self.assertEqual(world.events[jump_index:], [('jump-interact', 1)]*2)
        self.assertFalse(any(v[0] in ('npc', 'click', 'up') for v in world.events))

    def test_map6_does_not_accept_internal_return_as_party_lobby(self):
        world, route = self.execute(pirate_map6, lambda w: setattr(w, 'actual_destination', 925100700))
        with self.assertRaisesRegex(Changed, '目的地'): route.run()
        self.assertEqual(world.events, [
            ('npc', 100030301, 2094001, ((-16, 238), (698, -24), (1160, 376)))])
        self.assertTrue(world.closed)

    def test_read_failure_cancellation_and_timeout_stop_and_release(self):
        for failure in (SnapshotChanged('unknown'), Cancelled()):
            world, route = self.execute(pirate_map3)
            world.mobs = Mock(side_effect=failure)
            with self.assertRaises(type(failure)): route.run()
            self.assertTrue(world.closed)
        world, route = self.execute(pirate_map5, lambda w: setattr(w, 'portal_enabled', False))
        with self.assertRaises(TimeoutError): route.run()
        self.assertTrue(world.closed)

class PirateIOTests(unittest.TestCase):
    def io(self):
        reader = Mock(process_identity=(99, 1.0))
        reader.position.return_value = dict(map_id=925100000, x=-855, y=48)
        stop, now = threading.Event(), [0.]
        io = PirateIO(reader, Mock(process_identity=(99, 1.0)), 925100000, stop, Mock(), clock=lambda: now[0])
        io.pause = lambda seconds: now.__setitem__(0, now[0]+seconds)
        self.enterContext(patch('maomao.party.pirate.foreground_pid', return_value=100))
        self.enterContext(patch('maomao.party.pirate.geometry', return_value=dict(width=1920, height=1080, dpi=96, hwnd=7)))
        return io, reader

    def test_tap_retries_only_before_keydown_is_published(self):
        for key, options in ((0x70, {}), (0x5A, {}), (0x26, {'duration': .32})):
            with self.subTest(key=key):
                io, reader = self.io()
                events = []

                @contextmanager
                def motion():
                    events.append('enter')
                    movement = Mock()
                    def send(code, down):
                        if down and events == ['enter']:
                            raise MovementPositionUnknown('地图或坐标正在更新')
                        events.append((code, down))
                    movement.key.side_effect = send
                    try:
                        yield movement
                    finally:
                        events.append('exit')

                io.motion = motion
                io.tap(key, **options)
                self.assertEqual(events, ['enter', 'exit', 'enter', (key, True), (key, False), 'exit'])
                if options:
                    self.assertAlmostEqual(io.clock(), .05+.32)

    def test_tap_does_not_repeat_when_delivery_is_unknown(self):
        io, reader = self.io()
        movement = Mock()
        movement.key.side_effect = SnapshotChanged('输入消息消费状态未知')

        @contextmanager
        def motion():
            yield movement

        io.motion = motion
        with self.assertRaisesRegex(SnapshotChanged, '消费状态未知'):
            io.tap(0x5A)
        movement.key.assert_called_once_with(0x5A, True)

    def test_teleport_retries_before_space_but_not_after_it(self):
        io, _ = self.io()
        before, after = Mock(), Mock()
        before.teleport.side_effect = MovementPositionUnknown('空格发送前坐标正在更新')
        after.wait.side_effect = SnapshotChanged('空格发送后状态未知')
        closed = []

        @contextmanager
        def motion():
            movement = before if not closed else after
            try:
                yield movement
            finally:
                closed.append(movement)

        io.motion = motion
        with self.assertRaisesRegex(SnapshotChanged, '空格发送后'):
            io.teleport('right')
        self.assertEqual(closed, [before, after])
        before.teleport.assert_called_once_with('right')
        after.teleport.assert_called_once_with('right')
        after.wait.assert_called_once_with(.25)

    def test_portal_sweeps_both_directions_and_pulses_up_until_map_changes(self):
        io, reader = self.io()
        io.map_id = 925100200
        loc = dict(map_id=io.map_id, x=2153., y=238)
        reader.position.side_effect = lambda: loc.copy()
        io.move = Mock()
        held, directions, pulses = set(), [], []
        now = io.clock
        pause = io.pause
        last = [None]

        def key(code, down):
            if not down:
                held.discard(code)
                return
            held.add(code)
            if code == 0x26:
                pulses.append((now(), loc['x']))
            else:
                directions.append(code)

        def advance(seconds):
            loc['x'] += seconds*200*((0x27 in held)-(0x25 in held))
            if len(pulses) == 3 and 0x26 in held:
                loc['map_id'] = 925100400
            pause(seconds)

        @contextmanager
        def motion():
            try:
                yield Mock(held=held, key=key, release_all=held.clear)
            finally:
                last[0] = loc['map_id']
                held.clear()

        io.pause, io.motion = advance, motion
        io.enter_portal(2133, 238, teleports=True)
        io.move.assert_called_once_with(2133, teleports=True)
        self.assertEqual(directions[:2], [0x25, 0x27])
        self.assertEqual(len(pulses), 3)
        self.assertTrue(all(abs(x-2133) <= 35 for _, x in pulses))
        self.assertTrue(all(b-a >= .42 for (a, _), (b, _) in zip(pulses, pulses[1:])))
        self.assertEqual(last[0], 925100400)
        self.assertFalse(held)

    def test_fast_chest_click_waits_for_platform_and_stable_camera(self):
        io, reader = self.io()
        ground = dict(map_id=io.map_id, x=-855, y=242)
        platform = dict(ground, y=48)
        reader.position.side_effect = [ground, platform, platform, platform, platform]
        old_view, settled = (-1815, -600, 105, 480), (-1825, -598, 95, 482)
        reader.viewport.side_effect = [old_view, settled, settled, settled]
        with patch('maomao.party.pirate.background_click') as click:
            io.click_world(-855, 10, near=True, settle=0)
        click.assert_called_once_with(reader, 970, 608, io.map_id, destination=None)
        self.assertLess(io.clock(), 1.5)

    def test_map6_spawn_click_is_used_only_at_calibrated_position(self):
        io, reader = self.io()
        io.map_id = 925100600
        reader.position.return_value = dict(map_id=io.map_id, x=-16, y=238)
        with patch('maomao.party.pirate.FieldResources') as resources, \
                patch('maomao.party.pirate.background_click') as click, \
                patch.object(io, 'click_world') as world_click:
            resources.return_value.npc.return_value = dict(x=698, y=-24, id=2094001)
            io.npc(destination=100030301, npc_id=2094001, spawn_click=pirate_map6.SPAWN_CLICK)
            click.assert_called_once_with(reader, 1160, 376, 925100600, destination=100030301)
            world_click.assert_not_called()
            reader.position.return_value['x'] = -17
            io.npc(destination=100030301, npc_id=2094001, spawn_click=pirate_map6.SPAWN_CLICK)
            self.assertEqual(click.call_count, 1)
            world_click.assert_called_once_with(698, -64, destination=100030301)

    def test_map4_up_teleport_recovers_after_movement_scope_cleanup(self):
        io, reader = self.io()
        io.map_id = 925100400
        reader.position.return_value = dict(map_id=io.map_id, x=435, y=240)
        events = []

        def movement(_):
            control = Mock()
            failed = not events
            @contextmanager
            def scope():
                events.append('enter')
                try:
                    yield control
                finally:
                    events.append('exit')
            control.teleport.side_effect = (MovementPositionUnknown('空格发送前地图或坐标正在更新')
                                            if failed else lambda direction: events.append(direction))
            manager = scope()
            manager.check = control.check
            manager.map_id = io.map_id
            return manager

        with patch('maomao.party.pirate.BackgroundMovement', side_effect=movement):
            io.up()
        self.assertEqual(events, ['enter', 'exit', 'enter', 'up', 'exit'])

    def test_map4_waits_for_busy_input_before_focus_or_key(self):
        io, reader = self.io()
        io.map_id = 925100400
        reader.position.return_value = dict(map_id=io.map_id, x=536, y=240)
        busy, ready = Mock(map_id=io.map_id), Mock()
        busy.check.side_effect = MovementBusy('游戏对话或界面尚未释放移动输入')
        @contextmanager
        def scope():
            yield ready
        manager = scope()
        manager.check = ready.check
        manager.map_id = io.map_id
        with patch('maomao.party.pirate.BackgroundMovement', side_effect=[busy, manager]), \
                patch('maomao.party.pirate.background_click') as focus:
            io.tap(0x70)
        busy.key.assert_not_called()
        focus.assert_not_called()
        self.assertEqual([call.args for call in ready.key.call_args_list], [(0x70, True), (0x70, False)])
        self.assertGreaterEqual(io.clock(), .05)

    def test_key_preflight_logs_diagnostic_once_at_timeout(self):
        io, _ = self.io()
        error = MovementKeysBusy('游戏内键表与预期不符', diagnostic='invalid_scans=12 matched_keys=08')
        movement = Mock(map_id=io.map_id)
        movement.check.side_effect = error
        with patch('maomao.party.pirate.BackgroundMovement', return_value=movement), \
                self.assertLogs('maomao.party.pirate', level='WARNING') as logs:
            with self.assertRaisesRegex(MovementBusy, '后台移动输入就绪超过2秒') as caught:
                io.tap(0x70)
        self.assertIs(caught.exception.__cause__, error)
        self.assertEqual(len(logs.output), 1)
        self.assertIn(f'地图={io.map_id} {error.diagnostic}', logs.output[0])
        movement.key.assert_not_called()

    def test_map1_restores_scene_focus_before_strict_movement_check(self):
        io, _ = self.io()
        ready = Mock()
        order = []

        def check(*, for_focus=False):
            order.append('focus check' if for_focus else 'movement check')
            if not for_focus and 'blank click' not in order:
                raise MovementFocusBusy('游戏界面尚未释放移动输入')

        @contextmanager
        def scope():
            check()
            yield ready

        manager = scope()
        manager.check = check
        manager.map_id = io.map_id
        ready.key.side_effect = lambda key, down: order.append((key, down))
        with patch('maomao.party.pirate.BackgroundMovement', return_value=manager), \
                patch('maomao.party.pirate.background_click', side_effect=lambda *a, **k: order.append('blank click')) as click:
            io.tap(0x70)
        self.assertEqual(order, ['movement check', 'focus check', 'blank click', 'movement check',
                                 (0x70, True), (0x70, False)])
        self.assertTrue(click.call_args.kwargs['no_modal'])
        self.assertEqual(click.call_args.kwargs['reference_size'], (1920, 1080))

    def test_keyboard_ready_after_resize_does_not_require_mouse_calibration(self):
        io, _ = self.io()
        movement = Mock()
        @contextmanager
        def scope():
            yield movement
        manager = scope()
        manager.check = movement.check
        manager.map_id = io.map_id
        with patch('maomao.party.pirate.geometry', return_value=dict(width=1280, height=720, dpi=120, hwnd=7)), \
                patch('maomao.party.pirate.BackgroundMovement', return_value=manager), \
                patch('maomao.party.pirate.background_click') as click:
            io.tap(0x70)
        click.assert_not_called()
        self.assertEqual([call.args for call in movement.key.call_args_list], [(0x70, True), (0x70, False)])

    def test_unknown_viewport_never_sends_click(self):
        io, reader = self.io()
        reader.viewport.side_effect = SnapshotChanged('ambiguous renderer')
        with patch('maomao.party.pirate.background_click') as click, self.assertRaises(SnapshotChanged):
            io.click_world(-855, 10, near=True)
        click.assert_not_called()

    def test_not_at_target_never_clicks_even_when_viewport_is_valid(self):
        io, reader = self.io()
        reader.position.return_value['x'] = 0
        with patch('maomao.party.pirate.background_click') as click, self.assertRaises(Changed):
            io.click_world(-855, 10, near=True)
        click.assert_not_called()

    def test_foreground_game_stops_without_any_input(self):
        io, reader = self.io()
        with patch('maomao.party.pirate.foreground_pid', return_value=99), self.assertRaises(Changed):
            io.position()
        reader.position.assert_not_called()

    def test_npc_wrong_text_or_disabled_button_never_submits(self):
        io, reader = self.io()
        io.menu.read_buttons.return_value = dict(menu=dict(text='其他任务'), confirmable=True,
                                                buttons=[dict(id=0x2001, enabled=True)])
        with self.assertRaises(Changed): io.acknowledge('下一階段')
        io.menu.submit_button.assert_not_called()
        io.menu.read_buttons.return_value['menu']['text'] = '下一階段'
        io.menu.read_buttons.return_value['buttons'][0]['enabled'] = False
        with self.assertRaises(Changed): io.acknowledge('下一階段')
        io.menu.submit_button.assert_not_called()
