from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from maomao import daily
from maomao.storage import JsonStore
from maomao.windows.desktop import Changed


def page(kind, text, options=()):
    return dict(menu=dict(dialog_type=kind, text=text, options=options))


def task(ring, owned, remaining, resets):
    return page(6, f'>>> 正在進行第 {ring} 環任務：\n描述：請收集物品\n目標：收集 黑暗墜飾 50 個。\n'
                   f'進度：目前擁有 \n黑暗墜飾\n {owned} 個',
                ((2, '1.傳送到目標地圖'), (0, f'2.重置任務 可重置次數：{resets} 次'),
                 (1, f'3.完成任務 可完成次數：{remaining} 次')))


def intro(remaining, resets):
    return page(1, f'{daily.INTRO}\n您今日可完成次數：{remaining} 次\n您今日可重置次數：{resets} 次\n是否接任務？')


class DailyRingTests(unittest.TestCase):
    def test_public_return_to_town_is_idempotent(self):
        reader = Mock()
        with (patch.object(daily, 'wait_for_map', return_value=daily.TOWN_MAP),
              patch.object(daily, 'open_system') as open_system):
            self.assertEqual(daily.return_to_town(reader), daily.TOWN_MAP)
        open_system.assert_not_called()

    def test_heart_demon_runs_use_live_remaining_and_count_only_after_return(self):
        for updates_remaining in (True, False):
            with self.subTest(updates_remaining=updates_remaining):
                town = daily.TOWN_MAP
                challenge_maps = {0: 999100001, 3: 999100004}
                current_map = town
                position_updating = False
                remaining = {0: 4, 1: 0, 2: 0, 3: 1}
                entered = []
                completed = Mock()
                cultivation = page(6, '魔法之書\n境界')
                system = page(6, '', daily.SYSTEM_OPTIONS)
                def open_system(reader, state, *, retry_map):
                    nonlocal position_updating
                    self.assertEqual(retry_map, current_map)
                    if current_map != town:
                        position_updating = True
                    return system

                def choose(reader, state, number, label=None):
                    nonlocal current_map
                    if state is system and number == 22:
                        return cultivation
                    if state is cultivation and number == 116:
                        return page(6, '<Boss：心魔>\n挑戰', tuple(
                            (idx, f'<心魔[{name}]> <剩餘{remaining[idx]}次> <需要境界6以上>')
                            for idx, name in daily.HEART_DEMONS))
                    if state is system and number == 1:
                        self.assertEqual(current_map, challenge_maps[entered[-1]])
                        current_map = town
                        return None
                    self.assertEqual(current_map, town)
                    entered.append(number)
                    if updates_remaining:
                        remaining[number] -= 1
                    current_map = challenge_maps[number]
                    return None

                reader = Mock()
                def position():
                    nonlocal position_updating
                    if position_updating:
                        position_updating = False
                        raise daily.SnapshotChanged('地图或坐标正在更新')
                    return dict(map_id=current_map)

                reader.position.side_effect = position
                reader.stop.wait.return_value = False
                def record(count):
                    self.assertEqual(current_map, town)
                    completed(count)

                with (patch.object(daily, 'GardenReader', return_value=reader),
                      patch.object(daily, 'open_system', side_effect=open_system),
                      patch.object(daily, 'observe', return_value=None),
                      patch.object(daily, 'choose', side_effect=choose)):
                    if updates_remaining:
                        result = daily.run_heart_demons('game.exe', [0, 2, 3], reader.stop, Mock(), record)
                        self.assertIn('完成 5 次', result)
                    else:
                        with self.assertRaisesRegex(Changed, '剩余次数未减少'):
                            daily.run_heart_demons('game.exe', [0, 2, 3], reader.stop, Mock(), record)
                expected = [0, 0, 0, 0, 3] if updates_remaining else [0]
                self.assertEqual(entered, expected)
                self.assertEqual([call.args[0] for call in completed.call_args_list], list(range(1, len(expected) + 1)))
                reader.close.assert_called_once()

    def test_heart_demon_selection_round_trips_and_rejects_invalid_ids(self):
        with TemporaryDirectory() as directory:
            store = JsonStore(Path(directory) / 'daily-heart-demons.json',
                              lambda: dict(version=1, selected=[]), daily.validate_heart_demons)
            self.assertEqual(store.read()['document']['selected'], [])
            saved = store.save(dict(version=1, selected=[3, 0]), '')
            self.assertEqual(saved['document']['selected'], [0, 3])
            for invalid in ([0, 0], [True], [4], ['1']):
                with self.assertRaises(ValueError):
                    store.save(dict(version=1, selected=invalid), saved['revision'])
            self.assertEqual(store.read(), saved)

    def test_run_enters_daily_then_ring_from_system_menu(self):
        system = page(6, '系統功能', daily.SYSTEM_OPTIONS)
        daily_menu = page(6, '日常任務', ((0, '楓之谷世界椅環球跑環<每日>'),))
        with (patch.object(daily, 'GardenReader') as reader,
              patch.object(daily, 'observe', return_value=None),
              patch.object(daily, 'open_system', return_value=system),
              patch.object(daily, 'choose', side_effect=[daily_menu, intro(0, 3), None]) as choose):
            self.assertEqual(daily.run('game.exe', Mock(), Mock()), (0, '今日可完成次数已用完'))
        self.assertEqual([call.args[2] for call in choose.call_args_list], [9, 0, 7])
        reader.return_value.close.assert_called_once()

    def test_completes_equal_quantity_and_checks_next_ring_before_repeating(self):
        with patch.object(daily, 'choose', side_effect=[
                page(0, daily.BONUS_SUCCESS), intro(1, 2), task(7, 55, 1, 2), page(0, daily.SUCCESS), None
        ]) as choose:
            completed, reason = daily.run_tasks(Mock(), task(6, 50, 2, 2), Mock())
        self.assertEqual((completed, reason), (2, '今日可完成次数已用完'))
        self.assertEqual([call.args[2] for call in choose.call_args_list], [1, 1, 6, 1, 1])

    def test_insufficient_quantity_resets_until_exhausted(self):
        reader, final = Mock(), task(3, 0, 8, 0)
        with (patch.object(daily, 'choose', side_effect=[task(3, 7, 8, 1), intro(8, 0), final]) as choose,
              patch.object(daily, 'observe', return_value=None) as observe):
            completed, reason = daily.run_tasks(reader, task(3, 49, 8, 2), Mock())
        self.assertEqual(completed, 0)
        self.assertIn('重置次数已用完', reason)
        self.assertEqual([call.args[2] for call in choose.call_args_list], [0, 0, 6])
        reader.dismiss_list.assert_called_once_with(final)
        observe.assert_called_once_with(reader, after=final['menu'])

    def test_last_completion_closes_returned_daily_menu(self):
        reader = Mock()
        daily_menu = page(6, '日常任務', ((0, '環球跑環<每日>'),))
        with (patch.object(daily, 'choose', side_effect=[page(0, daily.SUCCESS), intro(0, 3), daily_menu]) as choose,
              patch.object(daily, 'observe', return_value=None) as observe):
            self.assertEqual(daily.run_tasks(reader, task(10, 50, 1, 3), Mock()),
                             (1, '今日可完成次数已用完'))
        self.assertEqual([call.args[2] for call in choose.call_args_list], [1, 1, 7])
        reader.dismiss_list.assert_called_once_with(daily_menu)
        observe.assert_called_once_with(reader, after=daily_menu['menu'])

    def test_reset_cannot_repeat_if_budget_did_not_decrease(self):
        with patch.object(daily, 'choose', return_value=task(2, 7, 9, 1)) as choose:
            with self.assertRaisesRegex(Changed, '重置后的环数或剩余次数不符'):
                daily.run_tasks(Mock(), task(2, 4, 9, 1), Mock())
        choose.assert_called_once()

    def test_invalid_stock_or_unknown_result_does_not_submit_again(self):
        state = task(1, 80, 10, 3)
        state['menu']['text'] = state['menu']['text'].replace('目前擁有 \n黑暗墜飾', '目前擁有 \n其他物品')
        with patch.object(daily, 'choose', return_value=page(0, '未知对话')) as choose:
            with self.assertRaises(Changed):
                daily.run_tasks(Mock(), state, Mock())
            choose.assert_not_called()
            with self.assertRaisesRegex(Changed, '未确认完成提示'):
                daily.run_tasks(Mock(), task(1, 80, 10, 3), Mock())
            choose.assert_called_once()
