from contextlib import nullcontext
from itertools import count
import threading
import time
import unittest
from unittest.mock import Mock, call, patch

from maomao.actions.background import MovementBusy, MovementModalBusy
from maomao.actions.background_mouse import BackgroundModalBusy
from maomao.chat.native import SnapshotChanged
from maomao.familiar.input import GameForeground
from maomao.party.dragon_rider import (
    CircuitProgress, DragonFlightMovement, DragonRider, LOBBY_MAP, MAPS, OCCUPIED_TEXT, PORTALS, reward_index,
)
from maomao.party.recovery import PartySnapshotTimeout
from maomao.windows.desktop import Changed


def reward():
    return {
        'confirmable': True,
        'menu': {'dialog_type': 1, 'text': '御龍魔已死， 是否 領取獎勵離開?'},
        'buttons': [
            {'index': 0, 'id': 7, 'enabled': True},
            {'index': 1, 'id': 6, 'enabled': True},
        ],
    }


def chat(sequence, text, channel=11):
    return dict(sequence=sequence, channel=channel, text=text)


POINTS = '【組隊積分】:獲得 2 點組隊積分'
FLYING = dict(value=1, source=20021026, active=True)


class DragonRiderTests(unittest.TestCase):
    def test_resume_known_lobby_menu_reports_occupied_channel_without_waiting_for_map(self):
        route = DragonRider(Mock(), threading.Event(), Mock())
        route.progress = CircuitProgress()
        route.io = Mock()
        dungeon = {'menu': {'dialog_type': 6, 'text': '<肝帝副本：御龍魔>'}}
        blocked = {'menu': {'dialog_type': 0, 'text': OCCUPIED_TEXT}}
        with (patch.object(route, 'bind'),
              patch.object(route, 'same_map'),
              patch.object(route, 'modal', return_value=True),
              patch.object(route, 'open_lobby_menu') as click,
              patch.object(route, 'wait_map') as wait,
              patch('maomao.party.dragon_rider.observe', return_value=dungeon),
              patch('maomao.party.dragon_rider.choose', return_value=blocked) as choose):
            with self.assertRaisesRegex(Changed, '手动换频道'):
                route.enter('entry', resume=True)
        choose.assert_called_once_with(route.reader, dungeon, 0, '執行副本')
        click.assert_not_called()
        wait.assert_not_called()
        self.assertFalse(route.progress.entry_requested)

    def test_transition_waits_for_stable_destination(self):
        reader = Mock()
        route = DragonRider(reader, threading.Event(), Mock())
        reader.position.side_effect = [{'map_id': m} for m in (123, MAPS[1], MAPS[1])]
        with patch.object(route, 'pause'):
            route.wait_map(MAPS[1], MAPS[0])
        self.assertEqual(reader.position.call_count, 3)

    def test_lobby_waits_again_if_a_dialog_blocks_click_before_mouse_down(self):
        reader = Mock(base=0)
        reader.position.return_value = {'map_id': LOBBY_MAP}
        reader.qword.return_value = 0
        route = DragonRider(reader, threading.Event(), Mock())
        size = {'width': 1920, 'height': 1080, 'dpi': 96}
        entry = {'baseline': size, 'point': {'x': 541, 'y': 582}}
        root = {'menu': {'dialog_type': 6, 'text': '組隊任務'}}
        dungeon = {'menu': {'dialog_type': 6, 'text': '<肝帝副本：御龍魔>'}}
        with patch('maomao.party.dragon_rider.PirateIO') as io, \
                patch('maomao.party.dragon_rider.background_click', side_effect=(BackgroundModalBusy(), None)) as click, \
                patch('maomao.party.dragon_rider.observe', return_value=root), \
                patch('maomao.party.dragon_rider.choose', side_effect=(dungeon, None)), \
                patch('maomao.party.dragon_rider.time.monotonic', side_effect=count(step=.2)), \
                patch.object(route, 'pause'), patch.object(route, 'wait_map') as arrival:
            io.return_value.calibrated_size.return_value = size
            route.enter(entry)
        self.assertEqual(click.call_args_list, [call(reader, 541, 582, LOBBY_MAP, no_modal=True)]*2)
        arrival.assert_called_once_with(MAPS[0], LOBBY_MAP)

    def test_map4_keeps_right_held_through_stationary_samples(self):
        reader, keys = Mock(), Mock()
        route = DragonRider(reader, threading.Event(), Mock())
        route.map_id, route.io, route.flight = MAPS[3], Mock(), Mock(return_value=FLYING)
        route.io.motion.return_value = nullcontext(keys)
        reader.position.side_effect = [{'map_id': MAPS[3], 'x': x} for x in (0, 30, 30, 30, 30, 30, 125)]

        route.hold_right_to(100, time.monotonic()+1)

        self.assertEqual(keys.key.call_args_list, [call(0x27, True), call(0x27, False)])
        self.assertEqual(keys.wait.call_count, 6)

    def test_map4_releases_for_realigning_after_sustained_stall(self):
        reader, keys = Mock(), Mock()
        route = DragonRider(reader, threading.Event(), Mock())
        route.map_id, route.io, route.flight = MAPS[3], Mock(), Mock(return_value=FLYING)
        route.io.motion.return_value = nullcontext(keys)
        reader.position.return_value = {'map_id': MAPS[3], 'x': 1049, 'y': -195}

        with patch('maomao.party.dragon_rider.time.monotonic', side_effect=count(step=.25)):
            route.hold_right_to(1459, 38)

        self.assertEqual(keys.key.call_args_list, [call(0x27, True), call(0x27, False)])
        self.assertIn('(1049, -195)', route.report.call_args.args[0])

    def test_map4_releases_on_unknown_snapshot_and_stops_on_dialog(self):
        reader, first, second = Mock(), Mock(), Mock()
        route = DragonRider(reader, threading.Event(), Mock())
        route.map_id, route.io, route.flight = MAPS[3], Mock(), Mock(return_value=FLYING)
        route.io.motion.side_effect = (nullcontext(first), nullcontext(second))
        reader.position.side_effect = ({'map_id': MAPS[3], 'x': 0}, SnapshotChanged('坐标正在更新'),
                                       {'map_id': MAPS[3], 'x': 30})
        second.wait.side_effect = MovementBusy('游戏对话尚未关闭')

        with self.assertRaises(MovementBusy):
            route.hold_right_to(100, time.monotonic()+1)

        for keys in (first, second):
            self.assertEqual(keys.key.call_args_list, [call(0x27, True), call(0x27, False)])

    def test_flight_tap_uses_shared_preflight_retry_with_original_duration(self):
        route = DragonRider(Mock(), threading.Event(), Mock())
        route.io = Mock()
        route.tap('up', .32)
        route.io.tap.assert_called_once_with(0x26, duration=.32)

    def test_enable_flight_keeps_an_already_active_alternate_source(self):
        reader = Mock()
        reader.flight_state.return_value = FLYING
        route = DragonRider(reader, threading.Event(), Mock())
        with patch.object(route, 'tap') as tap:
            route.enable_flight()
        reader.flight_state.assert_called_once_with(dragon_rider=True)
        tap.assert_not_called()

    def test_boss_teleport_measures_displacement_around_shared_retry(self):
        reader = Mock()
        reader.position.side_effect = ({'map_id': MAPS[-1], 'x': -250}, {'map_id': MAPS[-1], 'x': -594})
        route = DragonRider(reader, threading.Event(), Mock())
        route.map_id, route.io = MAPS[-1], Mock()
        self.assertEqual(route.teleport('left'), 344)
        route.io.teleport.assert_called_once_with('left')

    def test_reward_portal_changes_x_after_up_gets_no_response(self):
        route = DragonRider(Mock(), threading.Event(), Mock())
        x, y = PORTALS[-1]
        pos = dict(x=x, y=y, map_id=MAPS[-1])
        opened = False

        def input_key(key, duration=.08):
            nonlocal opened
            if key == 'left':
                pos['x'] -= 12
            elif key == 'up':
                opened = pos['x'] == x-12

        with (patch.object(route, 'same_map', side_effect=lambda: dict(pos)),
              patch.object(route, 'modal', side_effect=lambda: opened),
              patch.object(route, 'tap', side_effect=input_key) as tap,
              patch.object(route, 'pause')):
            route.open_reward()
        self.assertEqual([event.args[0] for event in tap.call_args_list], ['up', 'left', 'up'])
        self.assertIn('X 偏移 -12', route.report.call_args.args[0])

    def test_circuit_counts_only_after_returning_to_lobby(self):
        events, reader = Mock(), Mock()
        reader.position.return_value = {'map_id': LOBBY_MAP}
        route = DragonRider(reader, threading.Event(), Mock())
        with patch.object(route, 'enter', events.enter), patch.object(route, 'stage', events.stage), \
                patch.object(route, 'return_lobby', events.return_lobby), patch.object(route, 'reward_receipt', return_value=(True, None)):
            events.return_lobby.side_effect = (None, Changed('未返回大厅'))
            with self.assertRaises(Changed):
                route.circuit('entry', 2, events.completed)
        events.enter.assert_called_with('entry', resume=False)
        events.stage.assert_called_with(5, claim=True)
        self.assertEqual(events.return_lobby.call_count, 2)
        events.completed.assert_called_once_with(1)

    def test_resumes_map4_with_saved_rounds_and_retries_a_read_only_interruption(self):
        reader = Mock(process_identity=(1, 2), character_name=Mock(return_value='角色'))
        reader.position.return_value = {'map_id': MAPS[3]}
        route = DragonRider(reader, threading.Event(), Mock())
        progress = CircuitProgress(identity=((1, 2), '角色'), rounds=1, step=4)
        completed = Mock()
        with (patch.object(route, 'enter') as enter,
              patch.object(route, 'stage', side_effect=(PartySnapshotTimeout(), None, None)) as stage,
              patch.object(route, 'recovery_map', return_value=MAPS[3]),
              patch.object(route, 'modal', return_value=False),
              patch.object(route, 'return_lobby'),
              patch.object(route, 'reward_receipt', return_value=(True, None)),
              patch.object(route, 'pause')):
            route.circuit('entry', 2, completed, progress=progress, resume=True)
        enter.assert_not_called()
        self.assertEqual(stage.call_args_list, [call(4, claim=True), call(4, claim=True), call(5, claim=True)])
        completed.assert_called_once_with(2)
        self.assertEqual((progress.rounds, progress.step, progress.reward), (2, 0, 'pending'))

    def test_resume_rejects_wrong_character_or_unrelated_map_before_sending_input(self):
        reader = Mock(process_identity=(1, 2), character_name=Mock(return_value='另一角色'))
        reader.position.return_value = {'map_id': MAPS[0]}
        route = DragonRider(reader, threading.Event(), Mock())
        progress = CircuitProgress(identity=((1, 2), '角色'), rounds=1, step=4)
        with patch.object(route, 'enter') as enter, patch.object(route, 'stage') as stage, patch.object(route, 'pause'):
            with self.assertRaisesRegex(Changed, '原游戏进程和角色'):
                route.circuit('entry', 2, Mock(), progress=progress, resume=True)
            reader.character_name.return_value = '角色'
            with self.assertRaisesRegex(Changed, '与御龙魔中断进度不符'):
                route.circuit('entry', 2, Mock(), progress=progress, resume=True)
        enter.assert_not_called()
        stage.assert_not_called()

    def test_resume_settlement_at_lobby_does_not_submit_reward_twice(self):
        reader = Mock(process_identity=(1, 2), character_name=Mock(return_value='角色'), base=0)
        reader.position.return_value = {'map_id': LOBBY_MAP}
        reader.qword.return_value = 0
        route = DragonRider(reader, threading.Event(), Mock())
        progress = CircuitProgress(identity=((1, 2), '角色'), rounds=1, step=5, reward='submitted')
        completed = Mock()
        with (patch.object(route, 'stage') as stage,
              patch.object(route, 'pause'),
              patch.object(route, 'reward_receipt', return_value=(True, None)),
              patch('maomao.party.dragon_rider.PirateIO')):
            route.circuit('entry', 2, completed, progress=progress, resume=True)
        stage.assert_not_called()
        reader.submit_button.assert_not_called()
        completed.assert_called_once_with(2)

    def test_lobby_resume_restarts_only_unsettled_round(self):
        reader = Mock()
        reader.position.return_value = {'map_id': LOBBY_MAP}
        route = DragonRider(reader, threading.Event(), Mock())
        progress = CircuitProgress(rounds=1, step=5, entry_requested=True, boss_cleared=True)
        with patch.object(route, 'pause'):
            route.locate_step(progress)
        self.assertEqual((progress.rounds, progress.step), (1, 0))
        self.assertFalse(progress.entry_requested)
        self.assertFalse(progress.boss_cleared)

    def test_fresh_batch_can_start_in_current_dragon_instance(self):
        reader = Mock()
        reader.position.return_value = {'map_id': MAPS[-1]}
        route = DragonRider(reader, threading.Event(), Mock())
        completed = Mock()
        with (patch.object(route, 'enter') as enter, patch.object(route, 'stage') as stage,
              patch.object(route, 'reward_receipt', return_value=(True, None)),
              patch.object(route, 'return_lobby'), patch.object(route, 'pause')):
            route.circuit('entry', 1, completed)
        enter.assert_not_called()
        stage.assert_called_once_with(5, claim=True)
        completed.assert_called_once_with(1)

    def test_uncertain_reward_submission_blocks_resume_and_counting(self):
        reader = Mock(process_identity=(1, 2), character_name=Mock(return_value='角色'), base=0)
        reader.position.return_value = {'map_id': MAPS[-1]}
        reader.qword.return_value = 1
        reader.submit_button.side_effect = OSError('提交结果未知')
        route = DragonRider(reader, threading.Event(), Mock())
        progress = CircuitProgress(identity=((1, 2), '角色'), step=5, reward_cursor=42)
        completed = Mock()
        with (patch('maomao.party.dragon_rider.PirateIO'),
              patch('maomao.party.dragon_rider.observe', return_value=reward()),
              patch.object(route, 'pause')):
            with self.assertRaises(OSError):
                route.circuit('entry', 1, completed, progress=progress, resume=True)
            with self.assertRaisesRegex(Changed, '奖励提交结果不明'):
                route.circuit('entry', 1, completed, progress=progress, resume=True)
        self.assertEqual(reader.submit_button.call_count, 1)
        completed.assert_not_called()

    def test_resume_counts_manual_reward_using_only_fresh_local_receipt(self):
        reader = Mock(process_identity=(1, 2), character_name=Mock(return_value='角色'), managers={1: 5010})
        reader.position.return_value = {'map_id': LOBBY_MAP}
        reader.poll.side_effect = (
            [chat(4987, POINTS), chat(4989, '【組隊任務】:玩家 隊友 幸運女神眷顧獲得雙倍獎勵！今日已完成60次獎勵。', 21)],
            [chat(4990, POINTS), chat(5000, '【累計獎勵】已領取 30 次，額外獲得 機器人碎片隨機 x1')],
        )
        route = DragonRider(reader, threading.Event(), Mock())
        progress = CircuitProgress(identity=((1, 2), '角色'), rounds=29, step=5, reward_cursor=4987)
        completed = Mock()
        with (patch.object(route, 'enter') as enter, patch.object(route, 'stage') as stage,
              patch.object(route, 'return_lobby'), patch.object(route, 'pause')):
            route.circuit('entry', 30, completed, progress=progress, resume=True)
        enter.assert_not_called()
        stage.assert_not_called()
        reader.submit_button.assert_not_called()
        completed.assert_called_once_with(30)
        self.assertEqual(reader.poll.call_count, 2)
        self.assertIsNone(progress.reward_cursor)
        self.assertFalse(progress.exhausted)

    def test_daily_limit_stops_before_next_round_and_denial_does_not_count(self):
        for rows, expected_count in (
            ([chat(6491, POINTS), chat(6501, '【累計獎勵】已領取 60 次，額外獲得 機器人碎片隨機 x1')], 60),
            ([chat(6529, '今日已經領取了 60 次獎勵，無法再次領取基礎獎勵')], 59),
        ):
            with self.subTest(expected_count=expected_count):
                reader = Mock(process_identity=(1, 2), character_name=Mock(return_value='角色'),
                              managers={1: 6529})
                reader.position.return_value = {'map_id': LOBBY_MAP}
                reader.poll.return_value = rows
                route = DragonRider(reader, threading.Event(), Mock())
                progress = CircuitProgress(identity=((1, 2), '角色'), rounds=59, step=5, reward='submitted',
                                           reward_cursor=6488, exit_map=LOBBY_MAP)
                completed = Mock()
                with (patch.object(route, 'enter') as enter, patch.object(route, 'return_lobby'),
                      patch.object(route, 'pause')):
                    result = route.circuit('entry', 65, completed, progress=progress, resume=True)
                enter.assert_not_called()
                self.assertEqual(completed.call_args_list, [call(60)] if expected_count == 60 else [])
                self.assertEqual(progress.rounds, expected_count)
                self.assertTrue(progress.exhausted)
                self.assertIn(f'本批次确认 {expected_count}/65 次', result)

    def test_return_already_in_lobby_confirms_without_opening_system_menu(self):
        reader = Mock(base=0)
        reader.qword.return_value = 0
        reader.position.return_value = {'map_id': LOBBY_MAP}
        route = DragonRider(reader, threading.Event(), Mock())
        with patch('maomao.party.dragon_rider.PirateIO'), \
                patch('maomao.party.dragon_rider.open_system') as system, \
                patch.object(route, 'pause') as pause:
            route.return_lobby()
        system.assert_not_called()
        pause.assert_called_once_with(.15)
        route.report.assert_called_once_with(f'已确认组队大厅 {LOBBY_MAP}')

    def test_return_from_other_map_uses_validated_system_menu_sequence(self):
        reader = Mock(base=0)
        reader.qword.return_value = 0
        reader.position.side_effect = [{'map_id': number} for number in (240080050, 240080050, LOBBY_MAP, LOBBY_MAP)]
        route = DragonRider(reader, threading.Event(), Mock())
        system = object()
        travel = {'menu': {'dialog_type': 6, 'text': '雲遊冒險島'}}
        party = {'menu': {'dialog_type': 6, 'text': '請選擇目的地:'}}
        with patch('maomao.party.dragon_rider.PirateIO'), \
                patch('maomao.party.dragon_rider.open_system', return_value=system), \
                patch('maomao.party.dragon_rider.choose', side_effect=(travel, party, None)) as choose, \
                patch.object(route, 'pause'):
            route.return_lobby()
        self.assertEqual(choose.call_args_list, [call(reader, system, 5), call(reader, travel, 1, '組隊宗門'),
                                                 call(reader, party, 1, '【組隊大廳】')])

    def test_reward_defaults_to_observe_and_claim_uses_button_row(self):
        reader = Mock()
        reader.base = 0
        reader.qword.return_value = 1
        reader.position.return_value = {'map_id': MAPS[-1]}
        route = DragonRider(reader, threading.Event(), Mock())
        state = reward()
        with patch('maomao.party.dragon_rider.observe', return_value=state), \
                patch('maomao.party.dragon_rider.PirateIO') as io, \
                patch.object(route, 'wait_reward_exit') as wait:
            route.stage(5)
            reader.submit_button.assert_not_called()
            io.return_value.check.side_effect = (None, GameForeground(99))
            with self.assertRaises(GameForeground):
                route.stage(5, claim=True)
            reader.submit_button.assert_not_called()
            io.return_value.check.side_effect = None
            route.stage(5, claim=True)
            reader.submit_button.assert_called_once_with(state, 1)
            wait.assert_called_once_with()

    def test_other_dialog_or_disabled_confirm_is_rejected(self):
        state = reward()
        state['buttons'][1]['enabled'] = False
        with self.assertRaises(Changed):
            reward_index(state)
        state = reward()
        state['menu']['text'] = '是否離開?'
        with self.assertRaises(Changed):
            reward_index(state)

    def test_unrelated_map5_dialog_is_a_retryable_block_without_reward_submission(self):
        reader = Mock()
        route = DragonRider(reader, threading.Event(), Mock())
        state = {'menu': {'dialog_type': 0, 'text': '其他对话'}}
        with (patch.object(route, 'bind'), patch.object(route, 'same_map'),
              patch.object(route, 'modal', return_value=True),
              patch.object(route, 'report_blocked_dialog') as report,
              patch('maomao.party.dragon_rider.observe', return_value=state)):
            with self.assertRaises(MovementModalBusy):
                route.stage(5, claim=True)
        report.assert_called_once_with()
        reader.submit_button.assert_not_called()

    def test_flight_stage_uses_background_flight_backend(self):
        reader, report = Mock(), Mock()
        reader.position.return_value = {'map_id': MAPS[0]}
        stop = threading.Event()
        route = DragonRider(reader, stop, report)
        with patch('maomao.party.dragon_rider.PirateIO') as io, \
                patch.object(route, 'enable_flight') as enable, \
                patch.object(route, 'clear') as clear, \
                patch.object(route, 'fly_to_portal') as portal:
            route.stage(1)
            io.assert_called_once_with(reader, reader, MAPS[0], stop, report, movement_type=DragonFlightMovement)
            io.return_value.check.assert_called_once_with()
            enable.assert_called_once_with()
            clear.assert_called_once_with()
            portal.assert_called_once_with(*PORTALS[0], MAPS[1])
