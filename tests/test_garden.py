from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, call, patch

from maomao import garden
from maomao.actions.service import ActionService
from maomao.attributes.service import AttributeService
from maomao.automation.service import AutomationService
from maomao.windows.control import InputGate
from maomao.windows.desktop import Changed


def page(kind, text, rows, **extra):
    return dict(menu=dict(dialog_type=kind, text=text, options=tuple(rows) if kind == 6 else ()),
                buttons=[dict(index=index, id=number, label=label, enabled=True)
                         for index, (number, label) in enumerate(rows)], confirmable=True, **extra)


SEED = garden.SEEDS[2]
SEED_ITEM = 2436836
HOME = page(6, garden.MAIN, [(0, '照顧花朵'), (2, '購買種子')])
POTS = page(6, garden.POTS, [*garden.BULK, (10, garden.EMPTY), (20, '生長中'), (30, garden.EMPTY)])
GROWING = page(6, garden.POTS, [*garden.BULK,
    (10, '[永不熄滅的火焰碎片] 剩餘 0天5小時30分 [可澆水]'),
    (20, '[星星碎片] 剩餘 0天0小時2分 [可澆水]'),
    (30, '[永不熄滅的火焰碎片] 剩餘 0天5小時30分')])
CONFIRM = [(1, '确认')]
YES_NO = [(6, '是'), (7, '否')]
SHOP = page(6, '以下是您的等級可以購買的種子', [(2, SEED + '種子'), (0, '其他種子')])
BUY_AMOUNT = page(4, SEED + '種子\n單價：5000000 遊戲幣\n請輸入你要購買的數量：', CONFIRM)
BOUGHT = page(0, '購買成功！', CONFIRM)
SYSTEM = page(6, '', [(number, '') for number in garden.SYSTEM_IDS])
WELFARE = page(6, '福利中心', [(2, '釣魚中心'), (0, '花朵園藝椅子：花壇花園種植')])


def stock_list(stock):
    rows = [(5000001, '[星星碎片種子] 數量：[99]個')]
    if stock:
        rows.append((SEED_ITEM, f'[{SEED}{SEED}種子] 數量：[{stock}]個'))
    return page(6, garden.PLANT_SEEDS + '：\n空花盆數量：2 個', [*rows, (0, '返回')])


def planting_pages(stock, *, default=2, confirmed=2):
    return [page(4, f'空花盆：2 個\n該種子數量：{stock} 個\n最多可種：2 個\n請輸入要種植的數量（1~2）：',
                 CONFIRM, numeric=dict(value=default, minimum=1, maximum=2)),
            page(1, f'確認一鍵種菜？\n種子：\n{SEED}\n數量：{confirmed} 個\n將種入 {confirmed} 個空花盆', YES_NO),
            page(0, f'一鍵種菜完成！\n成功種植：2 個花盆\n種子：\n{SEED}', CONFIRM), HOME, GROWING, None]


class GardenTests(unittest.TestCase):
    def setUp(self):
        self.reader = Mock()
        self.reader.stop = threading.Event()
        self.reader.process_identity = (123, 456)
        self.reader.character_name.return_value = '花園角色'
        self.enterContext(patch.object(garden, 'GardenReader', return_value=self.reader))
        self.keyboard = self.enterContext(patch.object(garden, 'GardenShortcut'))

    def run_pages(self, pages):
        with patch.object(garden, 'observe', side_effect=pages):
            return garden.run('game.exe', 2, self.reader.stop, Mock())

    def submitted(self):
        return [(call.args[0]['buttons'][call.args[1]]['id'], call.kwargs['quantity'])
                for call in self.reader.submit_button.call_args_list]

    def test_system_shortcut_retries_only_unpublished_position_failure(self):
        shortcut = self.keyboard.return_value.__enter__.return_value
        shortcut.key.side_effect = [garden.MovementPositionUnknown('坐标正在更新'), None, None]
        with patch.object(garden, 'observe', return_value=SYSTEM):
            self.assertIs(garden.open_system(self.reader, None), SYSTEM)
        self.assertEqual(self.keyboard.call_count, 2)
        self.assertEqual(shortcut.key.call_args_list, [call(0xC0, True), call(0xC0, True), call(0xC0, False)])

    def test_system_shortcut_logs_final_key_diagnostic_without_sending(self):
        error = garden.MovementKeysBusy('按键状态尚未清零', diagnostic='keys=0100 flags=00000000')
        self.keyboard.return_value.__enter__.side_effect = error
        with patch.object(garden.time, 'monotonic', side_effect=[0, 3]), self.assertLogs(garden.__name__, 'ERROR') as logs:
            with self.assertRaises(garden.MovementKeysBusy):
                garden.open_system(self.reader, None)
        self.assertIn(error.diagnostic, logs.output[0])
        self.keyboard.return_value.__enter__.return_value.key.assert_not_called()

    def test_return_menu_retries_when_no_dialog_opened(self):
        self.reader.base = 0x100000
        self.reader.qword.return_value = 0
        self.reader.position.return_value = {'map_id': 940205800}
        with (patch.object(self.reader.stop, 'wait', return_value=False),
              patch.object(garden, 'observe', side_effect=[None, SYSTEM])):
            self.assertIs(garden.open_system(self.reader, None, retry_map=940205800), SYSTEM)
        self.assertEqual(self.keyboard.call_count, 2)

    def test_return_menu_waits_for_transient_map_updates_before_sending_key(self):
        self.reader.base = 0x100000
        self.reader.qword.return_value = 0
        def position():
            self.keyboard.assert_not_called()
            if self.reader.position.call_count == 1:
                raise garden.SnapshotChanged('地图或坐标正在更新')
            return {'map_id': 940205800}
        self.reader.position.side_effect = position
        with (patch.object(self.reader.stop, 'wait', return_value=False),
              patch.object(garden, 'observe', return_value=SYSTEM)):
            self.assertIs(garden.open_system(self.reader, None, retry_map=940205800), SYSTEM)
        self.assertEqual(self.reader.position.call_count, 2)
        self.keyboard.assert_called_once()

    def test_return_menu_stops_on_map_change_or_unexpected_dialog(self):
        self.reader.base = 0x100000
        self.reader.qword.return_value = 0
        self.reader.position.side_effect = [{'map_id': 940205800}, {'map_id': 100000000}]
        with (patch.object(self.reader.stop, 'wait', return_value=False),
              patch.object(garden, 'observe', return_value=None)):
            with self.assertRaisesRegex(garden.Changed, '地图已更换'):
                garden.open_system(self.reader, None, retry_map=940205800)
        self.assertEqual(self.keyboard.call_count, 1)
        self.keyboard.reset_mock()
        self.reader.position.side_effect = None
        self.reader.position.return_value = {'map_id': 940205800}
        unexpected = {'menu': {'dialog_type': 6, 'options': ((1, '其他选项'),)}}
        with (patch.object(self.reader.stop, 'wait', return_value=False),
              patch.object(garden, 'observe', return_value=unexpected)):
            with self.assertRaisesRegex(garden.Changed, r'实际对话类型 6，选项编号 \[1\]'):
                garden.open_system(self.reader, None, retry_map=940205800)
        self.assertEqual(self.keyboard.call_count, 1)

    def test_observe_preserves_read_failure_instead_of_claiming_dialog_closed(self):
        error = garden.SnapshotChanged('当前对话结构尚未适配')
        self.reader.base = 0x100000
        self.reader.read_buttons.side_effect = error
        self.reader.qword.return_value = 123
        with patch.object(garden.time, 'monotonic', side_effect=[0, 0, 6]):
            with self.assertRaisesRegex(TimeoutError, '最后读取原因：当前对话结构尚未适配') as caught:
                garden.observe(self.reader)
        self.assertIs(caught.exception.__cause__, error)
        self.reader.submit_button.assert_not_called()

    def test_harvests_with_one_mature_crop_then_buys_for_empty_pots_and_plants(self):
        mature = page(6, garden.POTS, [*garden.BULK, (10, '作物已經成熟'), (20, '生長中'), (30, garden.EMPTY)])
        harvest_offer = page(1, '一鍵收菜將採摘 1 個成熟作物', YES_NO)
        harvest_result = page(0, '一鍵收菜完成！', CONFIRM)
        no_seed = page(0, garden.NO_SEEDS, CONFIRM)
        result = self.run_pages([HOME, mature, harvest_offer, harvest_result, HOME, POTS, no_seed,
                                 HOME, SHOP, BUY_AMOUNT, BOUGHT, HOME, POTS, stock_list(2), *planting_pages(2)])
        self.assertEqual(result, (f'已种植 2 盆「{SEED}」', 180, ((123, 456), '花園角色')))
        self.assertEqual(self.submitted(), [(0,None),(999004,None),(6,None),(1,None),(0,None),(999001,None),
                                           (1,None),(2,None),(2,None),(1,2),(1,None),(0,None),(999001,None),
                                           (SEED_ITEM,None),(1,2),(6,None),(1,None),(0,None)])
        self.reader.close.assert_called_once()

    def test_missing_or_short_configured_stock_closes_reopens_and_buys_exact_difference(self):
        for stock in (0, 1):
            with self.subTest(stock=stock):
                self.reader.reset_mock()
                self.keyboard.reset_mock()
                original = stock_list(stock)
                self.run_pages([HOME, POTS, original, None, SYSTEM, WELFARE, HOME,
                                SHOP, BUY_AMOUNT, BOUGHT, HOME, POTS, stock_list(2), *planting_pages(2)])
                self.assertEqual([call.args[0] for call in self.reader.dismiss_list.call_args_list], [original, GROWING])
                self.keyboard.assert_called_once_with(self.reader)
                self.assertEqual(self.submitted()[2:7], [(6,None),(0,None),(2,None),(2,None),(1,2-stock)])
                self.assertEqual(self.submitted()[-5:], [(SEED_ITEM,None),(1,2),(6,None),(1,None),(0,None)])

    def test_sufficient_configured_stock_uses_its_list_id_and_fills_all_pots(self):
        self.run_pages([HOME, POTS, stock_list(7), *planting_pages(7, default=1)])
        self.reader.dismiss_list.assert_called_once_with(GROWING)
        self.assertEqual(self.submitted(), [(0,None),(999001,None),(SEED_ITEM,None),(1,2),(6,None),(1,None),(0,None)])

    def test_growing_garden_closes_and_schedules_earliest_crop_plus_one_minute(self):
        message, delay, _ = self.run_pages([HOME, GROWING, None])
        self.assertEqual((message, delay), ('等待作物成熟', 180))
        self.reader.dismiss_list.assert_called_once_with(GROWING)
        self.assertEqual(self.submitted(), [(0, None)])

    def test_unknown_maturity_is_not_scheduled(self):
        pots = page(6, garden.POTS, [*garden.BULK, (10, '[星星碎片] 剩餘 未知')])
        with self.assertRaisesRegex(Changed, '无法定时'):
            self.run_pages([HOME, pots, None])
        self.reader.dismiss_list.assert_called_once_with(pots)

    def test_refuses_changed_character_before_touching_menus(self):
        with self.assertRaisesRegex(Changed, '游戏进程或角色已更换'):
            garden.run('game.exe', 2, self.reader.stop, Mock(), expected_character=((123, 456), '另一个角色'))
        self.reader.read_buttons.assert_not_called()

    def test_mismatched_planting_confirmation_is_not_submitted(self):
        with self.assertRaisesRegex(Changed, '种植确认页'):
            self.run_pages([HOME, POTS, stock_list(2), *planting_pages(2, confirmed=1)])
        self.assertEqual(self.submitted()[-1], (1, 2))

    def test_remaining_shortage_after_purchase_never_repeats_it(self):
        no_seed = page(0, garden.NO_SEEDS, CONFIRM)
        with self.assertRaisesRegex(Changed, '补购后配置种子仍不足'):
            self.run_pages([HOME, POTS, no_seed, HOME, SHOP, BUY_AMOUNT, BOUGHT, HOME, POTS, stock_list(1)])
        self.assertEqual([quantity for _, quantity in self.submitted() if quantity is not None], [2])

    def test_seed_catalog_and_config_validation(self):
        self.assertEqual(len(garden.SEEDS), 10)
        self.assertEqual(garden.validate(dict(version=1, seed_id=0))['seed_id'], 0)
        for invalid in (True, -1, 10, '2'):
            with self.assertRaises(ValueError):
                garden.validate(dict(version=1, seed_id=invalid))


class GardenScheduleTests(unittest.TestCase):
    def setUp(self):
        data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        gate = InputGate()
        self.service = AutomationService(data, ActionService(data, gate), AttributeService(data), gate)
        self.addCleanup(self.service.close)
        self.service.garden_store.save(dict(version=1, seed_id=2), '')
        self.timers = []

        def timer(delay, callback):
            result = Mock(delay=delay, fire=callback)
            self.timers.append(result)
            return result

        self.enterContext(patch('maomao.automation.service.threading.Timer', side_effect=timer))
        self.cycle = self.enterContext(patch.object(garden, 'run', return_value=('本轮完成', 180, ((123, 456), '花園角色'))))

    def wait_scheduled(self, count):
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            with self.service.lock:
                if len(self.timers) >= count:
                    return self.timers[-1]
            time.sleep(.01)
        self.fail('种菜定时器未注册')

    def test_start_runs_now_due_runs_again_and_stop_rejects_stale_callback(self):
        self.service.start_garden(__file__)
        first = self.wait_scheduled(1)
        self.assertEqual(first.delay, 180)
        self.assertIsNotNone(self.service.garden_status()['next_run'])
        self.assertFalse(self.service.status()['active'])
        first.fire()
        second = self.wait_scheduled(2)
        self.assertEqual(self.cycle.call_count, 2)
        self.assertEqual(self.cycle.call_args.kwargs['expected_character'], ((123, 456), '花園角色'))
        self.service.stop_garden()
        second.cancel.assert_called_once()
        second.fire()
        self.assertFalse(self.service.garden_status()['active'])
        self.assertEqual(self.cycle.call_count, 2)

    def test_due_defers_without_stopping_another_task_and_global_stop_cancels(self):
        self.service.start_garden(__file__)
        first = self.wait_scheduled(1)
        self.service.report('action', '其他脚本正在运行')
        first.fire()
        retry = self.wait_scheduled(2)
        self.assertEqual(retry.delay, 60)
        self.assertEqual(self.service.status()['phase'], 'action')
        self.assertEqual(self.cycle.call_count, 1)
        self.service.stop(include_garden=True)
        retry.cancel.assert_called_once()
        retry.fire()
        self.assertIsNone(self.service.garden_status()['next_run'])
        self.assertEqual(self.cycle.call_count, 1)
