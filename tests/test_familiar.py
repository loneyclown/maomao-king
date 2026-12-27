from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import MagicMock, Mock, patch

from maomao.chat.native import GameUnavailable, SnapshotChanged
from maomao.familiar.native import CARD_TABLE, WINDOW, WINDOW_VTABLE, FamiliarReader
from maomao.familiar.service import FamiliarService
from maomao.familiar.widget import register_widgets
from maomao.widgets import WidgetRegistry
from maomao.ui.familiar_bridge import FamiliarBridge
from maomao.ui.bridge import Bridge


CARDS = [(9970469, '赫麗娜', 1), (9970411, '幽靈雪吉拉', 2), (9970417, '新復古巫婆', 1),
         (9970537, '朱鷺', 1), (9970522, '花花蝶', 1), (9970518, '受選的賽蓮', 1),
         (9970529, '尋找陰影的圓球', 1), (9970593, '無名的魔獸', 1),
         (9970510, '嚴格的站務員', 2), (9970710, '改造過的虛張聲勢機器人', 1)]


class FamiliarModuleTests(unittest.TestCase):
    def test_screenshot_fullscreen_cannot_hide_module_until_picker_exits(self):
        module=FamiliarBridge(Mock(_closing=False),Mock())
        module._window=Mock()
        self.assertTrue(module.fullscreen(True)['ok'])
        self.assertFalse(module.close()['ok'])
        self.assertFalse(module._on_closing())
        module._window.hide.assert_not_called()
        self.assertTrue(module.fullscreen(False)['ok'])
        self.assertTrue(module.close()['ok'])
        self.assertEqual(module._window.toggle_fullscreen.call_count,2)
        self.assertFalse(module.fullscreen('true')['ok'])

    def test_module_entry_works_without_widgets_and_reuses_window(self):
        host=Bridge.__new__(Bridge)
        host._closing=False
        host._familiar=Mock()
        host._familiar_settings=FamiliarBridge(host,Mock())
        webview=Mock()
        webview.create_window.return_value=MagicMock()
        with patch.dict('sys.modules',webview=webview):
            self.assertTrue(host.open_familiar()['ok'])
            self.assertTrue(host.open_familiar()['ok'])
        webview.create_window.assert_called_once()
        window=host._familiar_settings._window
        window.show.assert_called_once()
        self.assertFalse(host._familiar_settings._on_closing())
        window.hide.assert_called_once()
        host._familiar.stop.assert_not_called()

    def test_module_reading_commands_use_shared_service(self):
        host=Mock()
        host._familiar.status.return_value=dict(active=True,message='读取中',result=None)
        module=FamiliarBridge(host,Mock())
        self.assertTrue(module.start_reading()['ok'])
        self.assertEqual(module.reading_status()['data'],host._familiar.status.return_value)
        self.assertTrue(module.stop_reading()['ok'])
        host._familiar.start.assert_called_once()
        host._familiar.stop.assert_called_once()


class FamiliarReaderTests(unittest.TestCase):
    def setUp(self):
        self.reader = FamiliarReader.__new__(FamiliarReader)
        self.reader.base = 0x140000000
        self.reader.checkpoint = Mock()
        self.memory = {}
        self.reader.read = self.read
        self.window, self.rows = 0x20000, 0x30000
        self.memory[self.reader.base+WINDOW] = struct.pack('<Q', self.window)
        self.memory[self.window] = struct.pack('<Q', self.reader.base+WINDOW_VTABLE)
        self.memory[self.window+0xA58] = bytes(2)
        self.memory[self.window+0xA60] = struct.pack('<2I', 5537001, 912608)
        self.records(CARDS)
        self.table, self.head, self.buckets = 0x40000, 0x41000, 0x42000
        self.memory[self.reader.base+CARD_TABLE] = struct.pack('<Q', self.table)
        header = bytearray(64)
        struct.pack_into('<Q', header, 8, self.head)
        struct.pack_into('<Q', header, 24, self.buckets)
        # One bucket intentionally exercises hash collisions.
        struct.pack_into('<Q', header, 48, 0)
        self.memory[self.table] = header
        self.memory[self.buckets] = struct.pack('<2Q', 0x50000, 0x59000)
        for i, (card_id, name, _) in enumerate(CARDS):
            address = 0x50000+i*0x1000
            raw = bytearray(0xE4)
            struct.pack_into('<Q', raw, 8, address-0x1000 if i else self.head)
            struct.pack_into('<I', raw, 16, card_id)
            struct.pack_into('<Q', raw, 40, address+0x100)
            self.memory[address] = raw
            data = name.encode('cp950')
            self.memory[address+0x100-16] = struct.pack('<4I', 1, len(data), len(data), 0)+data+b'\0'

    def records(self, cards):
        self.memory[self.rows] = b''.join(struct.pack('<QIIQ', 13325010+i, card_id, grade, 0)
                                          for i, (card_id, _, grade) in enumerate(cards))
        end = self.rows+len(self.memory[self.rows])
        self.memory[self.window+0x908] = struct.pack('<3Q', self.rows, end, end)

    def read(self, address, size):
        if not size:
            return b''
        for start, data in self.memory.items():
            if start <= address and address+size <= start+len(data):
                return bytes(data[address-start:address-start+size])
        raise SnapshotChanged('unreadable')

    def test_real_sample_names_order_ids_grades_and_quantity(self):
        result = self.reader.poll()
        self.assertEqual((result['remaining'], result['item_id']), (912608, 5537001))
        self.assertEqual([(c['card_id'], c['name'], c['grade_code']) for c in result['cards']], CARDS)
        self.assertEqual([c['serial'] for c in result['cards']], list(range(13325010, 13325020)))
        self.memory[self.window+0xA60] = struct.pack('<2I', 5537001, 912598)
        self.records(CARDS[::-1])
        updated = self.reader.poll()
        self.assertEqual(updated['remaining'], 912598)
        self.assertEqual(updated['cards'][0]['name'], CARDS[-1][1])

    def test_closed_window_is_empty_and_reopened_window_is_rebound(self):
        self.assertIsNotNone(self.reader.poll())
        self.memory[self.reader.base+WINDOW] = struct.pack('<Q', 0)
        self.assertIsNone(self.reader.poll())
        old = self.window
        self.window = 0x90000
        for offset in (0, 0x908, 0xA58, 0xA60):
            self.memory[self.window+offset] = self.memory[old+offset]
        self.memory[self.reader.base+WINDOW] = struct.pack('<Q', self.window)
        self.assertEqual(len(self.reader.poll()['cards']), 10)

    def test_empty_or_single_draw_is_valid(self):
        self.memory[self.window+0x908] = bytes(24)
        self.assertEqual(self.reader.poll()['cards'], [])
        self.records(CARDS[:1])
        self.assertEqual(len(self.reader.poll()['cards']), 1)

    def test_invalid_vectors_and_wrong_window_are_rejected(self):
        for vector in [(0, 24, 24), (0x30000, 0x30001, 0x30018),
                       (0x30000, 0x30108, 0x30108), (0x30000, 0x30018, 0x90000)]:
            self.memory[self.window+0x908] = struct.pack('<3Q', *vector)
            with self.assertRaises(SnapshotChanged):
                self.reader.poll()
        self.records(CARDS)
        self.memory[self.window] = bytes(8)
        with self.assertRaises(SnapshotChanged):
            self.reader.poll()

    def test_quantity_change_or_window_replacement_during_read_is_rejected(self):
        original = self.reader.card_info
        def change(card_id):
            self.memory[self.window+0xA60] = struct.pack('<2I', 5537001, 912598)
            return original(card_id)
        self.reader.card_info = change
        with self.assertRaises(SnapshotChanged):
            self.reader.poll()
        self.reader.card_info = original
        def replace(card_id):
            self.memory[self.reader.base+WINDOW] = struct.pack('<Q', 0)
            return original(card_id)
        self.reader.card_info = replace
        with self.assertRaises(SnapshotChanged):
            self.reader.poll()

    def test_missing_name_and_cycles_are_rejected(self):
        with self.assertRaises(SnapshotChanged):
            self.reader.card_info(1)
        self.memory[0x59000][8:16] = struct.pack('<Q', 0x59000)
        with self.assertRaises(SnapshotChanged):
            self.reader.card_info(CARDS[0][0])

    def test_duplicate_result_serials_are_rejected(self):
        self.memory[self.rows] = self.memory[self.rows][:24]*10
        with self.assertRaises(SnapshotChanged):
            self.reader.poll()

    def test_special_flag_is_independent_of_grade_and_any_nonzero_value_is_special(self):
        struct.pack_into('<I', self.memory[0x50000], 24+0xC8, 1)
        struct.pack_into('<I', self.memory[0x51000], 24+0xC8, 3)
        cards = self.reader.poll()['cards']
        self.assertEqual([(c['special_flag'], c['grade_code']) for c in cards[:3]], [(1, 1), (3, 2), (0, 1)])

    def test_disassembly_completion_keeps_original_cards_but_marks_them_done(self):
        for raw, expected in [(b'\0\0', 'ready'), (b'\1\0', 'pending'), (b'\1\1', 'done')]:
            self.memory[self.window+0xA58] = raw
            result = self.reader.poll()
            self.assertEqual(len(result['cards']), 10)
            self.assertEqual({c['disassembly_state'] for c in result['cards']}, {expected})
        self.records(CARDS[::-1])
        self.memory[self.window+0xA58] = bytes(2)
        self.assertEqual(self.reader.poll()['cards'][0]['disassembly_state'], 'ready')

    def test_disassembly_state_change_mid_read_is_rejected(self):
        original = self.reader.card_info
        def change(card_id):
            self.memory[self.window+0xA58] = b'\1\1'
            return original(card_id)
        self.reader.card_info = change
        with self.assertRaises(SnapshotChanged):
            self.reader.poll()

    def test_special_flag_change_mid_read_is_rejected(self):
        original = self.reader.read
        def change(address, size):
            value = original(address, size)
            if address == 0x50100:
                struct.pack_into('<I', self.memory[0x50000], 24+0xC8, 1)
            return value
        self.reader.read = change
        with self.assertRaises(SnapshotChanged):
            self.reader.poll()


class FamiliarServiceTests(unittest.TestCase):
    def setUp(self):
        self.service = FamiliarService(lambda: __file__)
        self.addCleanup(self.service.close)
        self.result = dict(item_id=5537001, remaining=912608, cards=[dict(
            index=i, serial=13325009+i, card_id=card_id, name=name, grade_code=grade, special_flag=int(i == 2), disassembly_state='ready')
            for i, (card_id, name, grade) in enumerate(CARDS, 1)])

    def test_window_close_unstable_snapshot_and_game_restart_clear_old_result(self):
        reader, replacement = Mock(), Mock()
        reader.poll.side_effect = [self.result, None, SnapshotChanged('结果变化'), GameUnavailable('游戏退出')]
        replacement.poll.return_value = self.result
        states = []
        publish = self.service._publish
        def capture(message, result=None):
            publish(message, result)
            states.append(self.service.status())
        self.service._publish = capture
        # Exercise the worker without wall-clock waits.
        self.service._stop = Mock()
        self.service._stop.is_set.return_value = False
        self.service._stop.wait.side_effect = [False]*4+[True]
        with patch('maomao.familiar.service.FamiliarReader', side_effect=[reader, replacement]):
            self.service._run(__file__)
        self.assertEqual([s['result'] is not None for s in states], [True, False, False, False, True])
        reader.close.assert_called_once()
        replacement.close.assert_called_once()

    def test_stop_during_poll_never_republishes_old_cards(self):
        reader = Mock()
        def poll():
            self.service.stop()
            return self.result
        reader.poll.side_effect = poll
        with patch('maomao.familiar.service.FamiliarReader', return_value=reader):
            self.service.start()
            self.service._worker.join(2)
        state = self.service.status()
        self.assertFalse(state['active'])
        self.assertIsNone(state['result'])
        reader.close.assert_called_once()

    def test_status_isolated_and_stop_clears_current_result(self):
        self.service._publish('读取中', self.result)
        self.service.status()['result']['cards'][0]['name'] = 'changed'
        self.assertEqual(self.service.status()['result']['cards'][0]['name'], '赫麗娜')
        self.service.stop()
        self.assertIsNone(self.service.status()['result'])

    def test_permission_and_invalid_executable_are_visible(self):
        with patch('maomao.familiar.service.FamiliarReader', side_effect=OSError('权限不足')):
            self.service.start()
            self.service._worker.join(2)
        self.assertIn('权限不足', self.service.status()['message'])
        self.assertIsNone(self.service.status()['result'])
        self.service.game_exe = lambda: ''
        with self.assertRaises(ValueError):
            self.service.start()

    def test_widget_shows_progress_without_card_details_and_keeps_module_entry(self):
        with tempfile.TemporaryDirectory() as directory:
            registry = WidgetRegistry(Path(directory))
            task=dict(active=True,script=dict(id='familiar/cards',maximum=100),rounds=20,message='等待新结果',logs=[])
            bridge=Mock()
            register_widgets(registry,self.service,bridge)
            self.service._publish('读取中',self.result)
            state=registry.snapshots()['widgets']['familiar.results']
            self.assertIsNone(state['error'])
            self.assertEqual(len(state['metrics']),2)
            self.assertEqual(state['metrics'][0]['value'],912608)
            self.assertEqual(state['metrics'][1]['value'],10)
            self.assertEqual(state['message'],'读取中')
            self.assertEqual([row['id'] for row in state['actions']],['start','stop','settings'])
            self.assertNotIn('赫麗娜',str(state))
            self.assertEqual(len(self.service.status()['result']['cards']),10)
            registry.invoke('familiar.results','settings')
            bridge.open_familiar.assert_called_once()
            self.assertEqual(registry.catalog()[0]['default_size'],'2x2')
            for old,new in [('1x2','2x2'),('2x2','4x2')]:
                migrated=registry.validate(dict(version=1,widgets=[dict(type='familiar.results',size=old)]))
                self.assertEqual(migrated['widgets'][0]['size'],new)
            task.update(active=False,message='达到设定数量',rounds=100)
            self.assertEqual(registry.snapshots()['widgets']['familiar.results']['metrics'][1]['value'],10)
            task.update(script=None)
            self.assertEqual(registry.snapshots()['widgets']['familiar.results']['metrics'][1]['value'],10)
            self.service._worker=Mock()
            self.service._worker.is_alive.return_value=True
            registry.invoke('familiar.results','stop')
            self.assertEqual(registry.snapshots()['widgets']['familiar.results']['metrics'][0]['value'],'—')
