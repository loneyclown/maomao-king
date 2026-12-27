from datetime import datetime
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, Mock, patch

from maomao import mystery_shop as shop
from maomao.actions.service import ActionService
from maomao.attributes.service import AttributeService
from maomao.automation.service import AutomationService
from maomao.chat.service import ChatService
from maomao.storage import JsonStore
from maomao.ui.bridge import Bridge
from maomao.windows.control import InputGate
from maomao.windows.desktop import Changed
from tests.test_garden import page


FIRE, SCROLL = shop.ITEMS
FIRE_COIN = shop.product_key(FIRE, '金币')
SCROLL_COIN = shop.product_key(SCROLL, '金币')
SCROLL_CASH = shop.product_key(SCROLL, '现金')
WHEEL_CASH = shop.product_key('命運車輪', '现金')
PROCESS = (3000, 1.5)


def listing(remaining=10, price='1億'):
    return page(6, f'{shop.SHOP}（每4小時整點重新整理，每次出現 2~5個商品）\n'
                   '現價:4030.8萬 金幣(持有:3080.76億) 限購剩餘<500>份\n'
                   f'現價:{price} 金幣(持有:3080.76億) 限購剩餘<{remaining}>份',
                [(8, f'購買{FIRE}<1個>  區間:(1000萬~5000萬) 金幣'),
                 (3, f'購買{SCROLL}<1個>  區間:(5000萬~1.50億) 金幣'), (99, '離開')])


class MysteryShopTests(unittest.TestCase):
    def test_capture_uses_name_and_currency_even_when_price_body_has_no_values(self):
        menu = dict(listing()['menu'], text=shop.SHOP)
        first, second, leave = menu['options']
        menu['options'] = (first, second, (12, first[1]), (2, '購買命運車輪<1個>  區間:(15~30) 現金'), leave)
        reader = Mock()
        reader.read_menu.return_value = menu
        with patch.object(shop, 'MenuReader', return_value=reader):
            self.assertEqual(shop.capture_names('game.exe'), (FIRE_COIN, SCROLL_COIN, WHEEL_CASH))
        reader.close.assert_called_once()
        self.assertEqual([call[0] for call in reader.mock_calls], ['read_menu', 'close'])

    def test_cash_row_is_parsed_alongside_coin_offers(self):
        state = listing()
        menu = state['menu']
        menu['options'] = (*menu['options'][:-1], (2, '購買命運車輪<1個>  區間:(15~30) 現金'), menu['options'][-1])
        menu['text'] += '\n現價:27 現金(持有:720) 限購剩餘<1>份'
        offers = shop.read_offers(state)
        self.assertEqual(tuple(offers), (FIRE_COIN, SCROLL_COIN, WHEEL_CASH))
        cash = offers[WHEEL_CASH]
        self.assertEqual((cash.currency, cash.low, cash.price, cash.high, cash.remaining), ('现金', 15, 27, 30, 1))
        self.assertFalse(cash.affordable(20))
        self.assertTrue(cash.affordable(80))

    def test_purchase_checks_all_four_currencies_without_conversion(self):
        for label, canonical in (('金幣','金币'), ('點券','点券'), ('餘額','余额'), ('現金','现金')):
            with self.subTest(currency=label):
                def menu(remaining):
                    return page(6, f'{shop.SHOP}\n現價:27 {label}(持有:720) 限購剩餘<{remaining}>份',
                                [(2, f'購買命運車輪<1個>  區間:(15~30) {label}'), (99, '離開')])
                state = menu(2)
                offer = shop.read_offers(state)[shop.product_key('命運車輪', canonical)]
                self.assertEqual(offer.currency, canonical)
                detail = page(4, f'確認購買資訊：\n命運車輪\n<1個>\n當前單價為：27 {label}\n限購份數<2>次',
                              [(1,'确认')], numeric=dict(value=1, minimum=1, maximum=2))
                confirm = page(1, f'是否確認花費 27 {label} 購買\n命運車輪\n<1個？>', [(6,'是')])
                result = page(0, f'【限時商店】玩家 玩家甲 花費 27 {label} 購買了 1 個 命運車輪！', [(1,'确认')])
                final = menu(1)
                with patch.object(shop, 'choose', side_effect=[detail, confirm, result, final]):
                    self.assertEqual(shop.buy(self.reader, state, offer, 1, '玩家甲'), (final, 1))

    def test_changed_confirmation_currency_is_never_accepted(self):
        state = listing()
        detail = page(4, f'確認購買資訊：\n{SCROLL}\n<1個>\n當前單價為：1億 金幣\n限購份數<10>次',
                      [(1,'确认')], numeric=dict(value=1, minimum=1, maximum=10))
        confirm = page(1, f'是否確認花費 1億 點券 購買\n{SCROLL}\n<1個？>', [(6,'是')])
        with patch.object(shop,'choose',side_effect=[detail,confirm]) as choose:
            with self.assertRaisesRegex(Changed,'币种'):
                shop.buy(self.reader,state,shop.read_offers(state)[SCROLL_COIN],1,'玩家甲')
        self.assertEqual(choose.call_count,2)

    def test_capture_appends_disabled_rules_and_preserves_saved_settings(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        store = JsonStore(directory/'shop.json', shop.defaults, shop.validate)
        config = shop.defaults()
        config['items'][FIRE].update(enabled=True, quantity=3, threshold=20)
        first = store.save(config, '')
        bridge = Bridge.__new__(Bridge)
        bridge._automation = Mock(shop_store=store)
        bridge._guard = Mock()
        bridge._guard.get_config.return_value = {'config':{'game_exe':'game.exe'}}
        with patch('maomao.ui.bridge.capture_shop_names', return_value=(FIRE, '新商品')):
            result = bridge.capture_mystery_shop(first['revision'])['data']
            self.assertEqual(result['added'], ['新商品'])
            self.assertFalse(bridge.capture_mystery_shop(first['revision'])['ok'])
            duplicate = bridge.capture_mystery_shop(result['revision'])['data']
            self.assertEqual(duplicate['added'], [])
        self.assertEqual(store.read()['document']['items'][FIRE], config['items'][FIRE])
        self.assertEqual(store.read()['document']['items']['新商品'], dict(enabled=False,quantity=None,threshold=None))

    def test_share_product_names_without_importing_or_exporting_purchase_rules(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        store = JsonStore(directory/'shop.json', shop.defaults, shop.validate)
        local = shop.defaults()
        local['items'][FIRE].update(enabled=True, quantity=3, threshold=20)
        saved = store.save(local, '')
        outgoing, incoming = directory/'export.json', directory/'friend.json'
        shop.write_product_list(incoming, (FIRE, SCROLL_COIN, SCROLL_CASH, SCROLL_COIN))
        bridge = Bridge.__new__(Bridge)
        bridge._automation = Mock(shop_store=store)
        bridge._mystery_shop_window = Mock()
        dialog = bridge._mystery_shop_window.create_file_dialog
        dialog.side_effect = [(str(outgoing),), (str(incoming),), (str(store.path),), (str(store.path),), None]
        self.assertEqual(bridge.export_mystery_shop_products()['data'], 2)
        self.assertEqual(shop.read_product_list(outgoing), [FIRE, SCROLL])
        self.assertNotIn('threshold', outgoing.read_text(encoding='utf-8'))
        imported = bridge.import_mystery_shop_products(saved['revision'])['data']
        self.assertEqual(imported['added'], [SCROLL_COIN, SCROLL_CASH])
        self.assertEqual(imported['document']['items'][FIRE], local['items'][FIRE])
        self.assertEqual(imported['document']['items'][SCROLL_CASH], dict(enabled=False,quantity=None,threshold=None))
        self.assertFalse(bridge.export_mystery_shop_products()['ok'])
        self.assertFalse(bridge.import_mystery_shop_products(imported['revision'])['ok'])
        self.assertIsNone(bridge.import_mystery_shop_products(imported['revision'])['data'])
        self.assertEqual(store.read()['revision'], imported['revision'])

    def test_start_from_ui_starts_chat_before_the_initial_shop_task(self):
        bridge = Bridge.__new__(Bridge)
        bridge._guard = Mock()
        bridge._guard.get_config.return_value = {'config':{'game_exe':'game.exe'}}
        calls = Mock()
        bridge._chat, bridge._automation = calls.chat, calls.automation
        self.assertTrue(bridge.start_mystery_shop()['ok'])
        self.assertEqual([call[0] for call in calls.mock_calls],
                         ['automation.shop_store.read', 'chat.start', 'automation.start_mystery_shop'])

    def test_configuration_uses_its_own_window_and_closes_without_stopping(self):
        bridge = Bridge.__new__(Bridge)
        bridge._mystery_shop_window = None
        bridge._closing = False
        bridge._automation = Mock()
        window = MagicMock()
        view = Mock(create_window=Mock(return_value=window))
        with patch.dict('sys.modules', webview=view):
            self.assertTrue(bridge.open_mystery_shop()['ok'])
            self.assertTrue(bridge.open_mystery_shop()['ok'])
        view.create_window.assert_called_once()
        args, options = view.create_window.call_args
        self.assertEqual(Path(args[1]).name, 'mystery-shop.html')
        self.assertEqual((options['width'], options['height']), (1000, 720))
        window.show.assert_called_once()
        self.assertTrue(bridge.close_mystery_shop()['ok'])
        window.destroy.assert_called_once()
        bridge._mystery_shop_closing()
        self.assertIsNone(bridge._mystery_shop_window)
        bridge._automation.stop_mystery_shop.assert_not_called()

    def test_prices_and_threshold_boundary(self):
        offers = shop.read_offers(listing())
        self.assertEqual(offers[FIRE_COIN].price, 40_308_000)
        self.assertFalse(offers[SCROLL_COIN].affordable(20))
        self.assertTrue(shop.read_offers(listing(price='7000萬'))[SCROLL_COIN].affordable(20))
        self.assertFalse(shop.read_offers(listing(price='7000.1萬'))[SCROLL_COIN].affordable(20))

    def test_config_keeps_disabled_values_and_blank_quantity(self):
        document = shop.defaults()
        document['items'][FIRE].update(quantity=5, threshold=20)
        self.assertEqual(shop.validate(document), document)
        self.assertIsNone(document['items'][SCROLL]['quantity'])
        document['items'][SCROLL]['threshold'] = 101
        with self.assertRaises(ValueError):
            shop.validate(document)

    def test_next_refresh_uses_four_hour_slots_or_the_observed_refresh_hour(self):
        self.assertEqual(shop.next_refresh(datetime(2026, 11, 19, 23, 20), None), datetime(2026, 11, 20))
        observed = datetime(2026, 11, 19, 17, 0, 2)
        self.assertEqual(shop.next_refresh(datetime(2026, 11, 19, 18), observed), datetime(2026, 11, 19, 21))
        self.assertEqual(shop.next_refresh(datetime(2026, 11, 20, 0), observed), datetime(2026, 11, 20, 1))

    def setUp(self):
        self.reader = Mock(process_identity=PROCESS)
        self.reader.character_name.return_value = '玩家甲'
        self.enterContext(patch.object(shop, 'GardenReader', return_value=self.reader))
        self.open = self.enterContext(patch.object(shop, 'open_shop', return_value=listing()))
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = JsonStore(directory/'shop.json', shop.defaults, shop.validate)

    def test_unchecked_and_over_threshold_items_do_not_open_purchase(self):
        items = shop.defaults()['items']
        items[SCROLL].update(enabled=True, threshold=20)
        self.store.save(dict(version=1,items=items), '')
        market = self.open.return_value['menu']
        market['options'] = (*market['options'][:-1], (5, '購買新商品<1個>  區間:(1~5) 現金'), market['options'][-1])
        market['text'] += '\n現價:2 現金(持有:720) 限購剩餘<1>份'
        with patch.object(shop, 'observe', side_effect=[None, None]):
            message = shop.run('game.exe', items, PROCESS, threading.Event(), Mock(), store=self.store)
        self.assertIn('实购 0 份', message)
        self.reader.submit_button.assert_not_called()
        saved = self.store.read()['document']['items']
        self.assertEqual(saved[shop.product_key('新商品', '现金')], dict(enabled=False,quantity=None,threshold=None))
        self.assertEqual(saved[SCROLL], items[SCROLL])

    def test_same_product_uses_only_the_selected_currency(self):
        items = shop.defaults()['items']
        items[SCROLL]['enabled'] = True
        items[SCROLL_COIN] = dict(enabled=True, quantity=1, threshold=50)
        final = listing()
        menu = self.open.return_value['menu']
        fire, scroll, leave = menu['options']
        menu['options'] = (fire, scroll, (2, f'購買{SCROLL}<1個>  區間:(15~30) 現金'), leave)
        menu['text'] += '\n現價:16 現金(持有:720) 限購剩餘<1>份'
        # After the selected offer is sold out, the remaining currency must still be skipped.
        final['menu']['options'] = (fire, menu['options'][2], leave)
        final['menu']['text'] = '\n'.join(menu['text'].splitlines()[i] for i in (0, 1, 3))
        report = Mock()
        with patch.object(shop, 'observe', side_effect=[None, None]), patch.object(
                shop, 'buy', return_value=(final, 1)) as buy:
            message = shop.run('game.exe', items, PROCESS, threading.Event(), report, store=self.store)
        self.assertIn('实购 1 份', message)
        buy.assert_called_once()
        self.assertEqual((buy.call_args.args[2].number, buy.call_args.args[2].currency, buy.call_args.args[3]),
                         (3, '金币', 1))
        report.assert_any_call(f'「{SCROLL}」有多个币种，请勾选具体币种，跳过未指定币种的规则')
        saved = self.store.read()['document']['items']
        self.assertIn(SCROLL_COIN, saved)
        self.assertFalse(saved[SCROLL_CASH]['enabled'])

    def test_invalid_offer_closes_confirmed_shop_list(self):
        state = self.open.return_value
        state['menu']['text'] = shop.SHOP
        with patch.object(shop, 'observe', side_effect=[None, None]):
            with self.assertRaisesRegex(Changed, '商品和价格行数量不一致'):
                shop.run('game.exe', {}, PROCESS, threading.Event(), Mock(), store=self.store)
        self.reader.dismiss_list.assert_called_once_with(state)

    def test_blank_quantity_uses_dialog_max_and_checks_result(self):
        items = shop.defaults()['items']
        items[SCROLL]['enabled'] = True
        detail = page(4, f'確認購買資訊：\n購買\n{SCROLL}\n<1個>\n當前單價為：1億 金幣\n限購份數<10>次',
                      [(1,'确认')], numeric=dict(value=1, minimum=1, maximum=7))
        confirm = page(1, f'是否確認花費 7億 金幣 購買\n{SCROLL}\n<7個？>', [(6,'是')])
        result = page(0, '【限時商店】玩家 玩家甲 花費 7億 金幣 購買了 7 個 星彩\n卷軸自選！', [(1,'确认')])
        final = listing(remaining=3)
        market = final['menu']
        market['options'] = (*market['options'][:-1], (5, '購買命運車輪<1個>  區間:(15~30) 現金'), market['options'][-1])
        market['text'] += '\n現價:27 現金(持有:720) 限購剩餘<1>份'
        with patch.object(shop, 'observe', side_effect=[None, None]), patch.object(shop, 'choose',
                side_effect=[detail, confirm, result, final]) as choose:
            message = shop.run('game.exe', items, PROCESS, threading.Event(), Mock(), store=self.store)
        self.assertIn('实购 7 份', message)
        self.assertEqual(choose.call_args_list[0].args[2], 3)
        self.assertEqual(choose.call_args_list[1].kwargs['quantity'], 7)
        self.assertFalse(self.store.read()['document']['items'][WHEEL_CASH]['enabled'])

    def test_changed_final_cost_is_never_accepted(self):
        state = listing()
        detail = page(4, f'確認購買資訊：\n{SCROLL}\n<1個>\n當前單價為：1億 金幣\n限購份數<10>次',
                      [(1,'确认')], numeric=dict(value=1, minimum=1, maximum=10))
        confirm = page(1, f'是否確認花費 2億 金幣 購買\n{SCROLL}\n<1個？>', [(6,'是')])
        with patch.object(shop,'choose',side_effect=[detail,confirm]) as choose:
            with self.assertRaisesRegex(Changed,'总价'):
                shop.buy(self.reader,state,shop.read_offers(state)[SCROLL_COIN],1,'玩家甲')
        self.assertEqual(choose.call_count,2)


class ShopListenerTests(unittest.TestCase):
    def test_chat_ignores_history_and_only_forwards_new_rows_once(self):
        received = Mock()
        chat = ChatService(lambda: '', on_live=received)
        row = dict(sequence=1, text=shop.REFRESH_NOTICE, channel=7)
        chat._append([row], True, process=PROCESS)
        chat._append([row], process=PROCESS)
        received.assert_not_called()
        live = dict(row, sequence=2)
        chat._append([live], process=PROCESS)
        chat._append([live], process=PROCESS)
        received.assert_called_once_with(shop.REFRESH_NOTICE, PROCESS)

    def test_initial_scan_runs_once_and_refresh_waits_for_idle(self):
        data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        gate = InputGate()
        service = AutomationService(data, ActionService(data, gate), AttributeService(data), gate)
        self.addCleanup(service.close)
        settings = shop.defaults()
        settings['items'][SCROLL]['enabled'] = True
        service.shop_store.save(settings, '')
        self.assertEqual(service.mystery_shop_status()['watched_count'], 0)

        def wait_for(message):
            deadline = time.monotonic()+2
            while service.mystery_shop_status()['message'] != message and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertEqual(service.mystery_shop_status()['message'], message)

        with patch.object(shop, 'run', side_effect=['首次巡检完成', '刷新巡检完成']) as run:
            service.start_mystery_shop(__file__)
            service.start_mystery_shop(__file__)
            wait_for('首次巡检完成')
            self.assertEqual(run.call_count,1)
            self.assertIsNone(run.call_args.args[2])
            self.assertIsNone(service.status()['script'])
            armed = service.mystery_shop_status()
            self.assertEqual(armed['watched_count'], 1)
            self.assertIsNotNone(armed['next_purchase'])
            with service.lock:
                service._listener_kind = None
                service.report('action', '其他脚本运行中')
            service.on_mystery_shop_chat('其他系统提示：請前往檢視！', PROCESS)
            self.assertIsNone(service._shop_pending)
            service.on_mystery_shop_chat('【商店公告】' + shop.REFRESH_NOTICE + '（活動提醒）', PROCESS)
            service.on_mystery_shop_chat(shop.REFRESH_NOTICE, PROCESS)
            self.assertEqual(run.call_count,1)
            self.assertEqual(service.status()['phase'],'action')
            service.report('complete', '其他脚本完成')
            wait_for('刷新巡检完成')
            self.assertEqual(run.call_count,2)
            self.assertEqual(run.call_args.args[2],PROCESS)
            service.stop(include_shop=True)
            service.on_mystery_shop_chat(shop.REFRESH_NOTICE, PROCESS)
            self.assertFalse(service.mystery_shop_status()['active'])
            self.assertIsNone(service.mystery_shop_status()['next_purchase'])
            self.assertEqual(run.call_count,2)
