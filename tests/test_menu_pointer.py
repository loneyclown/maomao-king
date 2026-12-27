import struct
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from maomao.menu_pointer import DIALOG_VTABLE, ELEMENT_SIZE, MODAL_STACK
from maomao.chat.native import SnapshotChanged
from maomao.menu_pointer import MenuReader, select_option
from maomao.windows.desktop import Cancelled


OPTIONS = ((0, '照顧花朵'), (1, '擴建花園'), (2, '購買種子'),
           (4, '去幫別人澆水'), (10086, '返回上一頁'))


def memory_reader():
    reader = MenuReader.__new__(MenuReader)
    reader.base = 0x140000000
    reader.checkpoint = Mock()
    address, array, choices = 0x100000, 0x200000, 0x300000
    header = bytearray(0x7A0)
    struct.pack_into('<Q', header, 0, reader.base + DIALOG_VTABLE)
    struct.pack_into('<i', header, 0x2D0, 6)
    struct.pack_into('<i', header, 0x410, 1)
    struct.pack_into('<Q', header, 0x418, choices)
    struct.pack_into('<Q', header, 0x798, array)
    raw = bytearray(len(OPTIONS) * 2 * ELEMENT_SIZE)
    rows = []
    for i, (number, label) in enumerate(OPTIONS):
        for k in range(2):
            offset = (i * 2 + k) * ELEMENT_SIZE
            struct.pack_into('<I', raw, offset, 4 if k == 0 else 0)
            struct.pack_into('<i', raw, offset + 0x48, number)
            rows.append(dict(kind=4 if k == 0 else 0, text='' if k == 0 else label))
    memory = {address: header, array: raw, array - 8: struct.pack('<I', len(rows)),
              choices: struct.pack('<5Q', *(array + i * 2 * ELEMENT_SIZE for i in range(5))),
              choices - 8: struct.pack('<I', 5)}
    def read(at,size):
        for begin,data in memory.items():
            if begin<=at and at+size<=begin+len(data):
                return bytes(data[at-begin:at-begin+size])
        raise SnapshotChanged('模拟内存不可读')
    reader.read = read
    reader.decode_elements = Mock(return_value=rows)
    return reader, memory, address


class MenuPointerTests(unittest.TestCase):
    def test_invalid_client_string_during_menu_rebuild_is_snapshot_failure(self):
        reader = MenuReader.__new__(MenuReader)
        raw = bytearray(ELEMENT_SIZE)
        struct.pack_into('<Q', raw, 0x28, 0x10000)
        with patch('maomao.menu_pointer.read_string',
                   side_effect=ValueError('不是已验证的客户端字符串')):
            with self.assertRaisesRegex(SnapshotChanged, 'NPC菜单文字尚未稳定'):
                reader.decode_elements(raw)

    def test_modal_stack_tracks_new_dialog_and_never_scans_closed_old_objects(self):
        reader,memory,address=memory_reader()
        reader.memory_chunks=Mock(side_effect=AssertionError('must not scan'))
        head=0x900000
        memory[reader.base+MODAL_STACK]=struct.pack('<Q',head)
        memory[head]=struct.pack('<Q',address)
        self.assertEqual(reader.read_menu()['identity'][0],address)
        new_address=0x120000
        memory[new_address]=bytearray(memory[address])
        memory[head]=struct.pack('<Q',new_address)
        self.assertEqual(reader.read_menu()['identity'][0],new_address)
        memory[reader.base+MODAL_STACK]=bytes(8)
        with self.assertRaisesRegex(SnapshotChanged,'当前未打开'):
            reader.read_menu()
        self.assertIsNone(reader._menu_address)
        reader.memory_chunks.assert_not_called()

    def test_public_apis_read_all_options_and_fresh_keyboard_selection(self):
        reader, memory, address = memory_reader()
        reader.discover_menu = Mock(side_effect=lambda: reader.snapshot(address))
        options = reader.read_options()
        self.assertEqual(options, [dict(index=i, id=number, label=label)
                                   for i, (number, label) in enumerate(OPTIONS)])
        self.assertEqual(reader.read_selection(), dict(index=1, id=1, label='擴建花園'))
        struct.pack_into('<i', memory[address], 0x410, 4)
        self.assertEqual(reader.read_selection(), dict(index=4, id=10086, label='返回上一頁'))
        reader.discover_menu.assert_called_once()
        options[0]['label'] = 'caller modification'
        self.assertEqual(reader.read_options()[0]['label'], '照顧花朵')

    def test_selection_can_be_called_without_reading_options_first(self):
        reader, _, address = memory_reader()
        reader.discover_menu = Mock(side_effect=lambda: reader.snapshot(address))
        self.assertEqual(reader.read_selection(), dict(index=1, id=1, label='擴建花園'))
        reader.discover_menu.assert_called_once()

    def test_public_api_retries_cached_address_then_invalidates_and_throttles_scan(self):
        reader, memory, address = memory_reader()
        reader.discover_menu = Mock(side_effect=lambda: reader.snapshot(address))
        with patch('maomao.menu_pointer.time.monotonic', return_value=10):
            reader.read_options()
            struct.pack_into('<Q', memory[address], 0, 0)
            with self.assertRaises(SnapshotChanged):
                reader.read_selection()
            self.assertEqual(reader._menu_address, address)
            struct.pack_into('<Q', memory[address], 0, reader.base + DIALOG_VTABLE)
            self.assertEqual(len(reader.read_options()), 5)
        reader.discover_menu.assert_called_once()
        struct.pack_into('<Q', memory[address], 0, 0)
        with patch('maomao.menu_pointer.time.monotonic', return_value=13):
            with self.assertRaises(SnapshotChanged):
                reader.read_options()
            self.assertIsNone(reader._menu_address)
            reader.discover_menu.side_effect = SnapshotChanged('没有可确认的菜单')
            with self.assertRaisesRegex(SnapshotChanged, '没有可确认的菜单'):
                reader.read_options()
            with self.assertRaisesRegex(SnapshotChanged, '等待重新定位'):
                reader.read_options()
        self.assertEqual(reader.discover_menu.call_count, 2)

    def test_snapshot_reuses_element_buffer_and_rejects_changes(self):
        reader, memory, address = memory_reader()
        reader.read = Mock(wraps=reader.read)
        reader.snapshot(address)
        array_reads = [c for c in reader.read.call_args_list if c.args == (0x200000, len(memory[0x200000]))]
        self.assertEqual(len(array_reads), 2)
        def change(_):
            memory[0x200000][4] ^= 1
            return reader.decode_elements.return_value
        reader.decode_elements.side_effect = change
        with self.assertRaisesRegex(SnapshotChanged, '菜单正在更新'):
            reader.snapshot(address)

    def test_rendered_elements_require_the_same_active_dialog(self):
        reader, memory, address = memory_reader()
        head = 0x900000
        memory[reader.base+MODAL_STACK] = struct.pack('<Q', head)
        memory[head] = struct.pack('<Q', address)
        raw = memory[0x200000]
        struct.pack_into('<2I', raw, ELEMENT_SIZE+4, 1, 1662073)
        struct.pack_into('<I', raw, ELEMENT_SIZE+0x50, 1)
        menu = reader.read_menu()
        elements = reader.read_menu_elements(menu)
        self.assertEqual((elements[1]['item_id'], elements[1]['line_end']), (1662073, True))
        memory[head] = struct.pack('<Q', 0)
        with self.assertRaises(SnapshotChanged):
            reader.read_menu_elements(menu)

    def test_yes_no_dialog_reads_body_without_treating_it_as_option_array(self):
        reader, memory, address = memory_reader()
        struct.pack_into('<i', memory[address], 0x2D0, 1)
        struct.pack_into('<Q', memory[address], 0x418, 0)
        menu = reader.snapshot(address)
        self.assertEqual(menu['dialog_type'], 1)
        self.assertEqual(menu['options'], ())
        self.assertIsNone(menu['index'])

    def test_keyboard_index_maps_sparse_selection_ids_and_text(self):
        reader, memory, address = memory_reader()
        result = reader.snapshot(address)
        self.assertEqual(result['options'], OPTIONS)
        self.assertEqual(result['index'], 1)
        struct.pack_into('<i', memory[address], 0x410, 4)
        self.assertEqual(reader.snapshot(address)['options'][4], (10086, '返回上一頁'))

    def test_repeated_game_id_keeps_each_marker_and_its_label(self):
        reader, memory, address = memory_reader()
        array, choices = 0x200000, 0x300000
        for i in (0, 1):
            struct.pack_into('<i', memory[array], i * ELEMENT_SIZE + 0x48, 10086)
        reader.discover_menu = Mock(side_effect=lambda: reader.snapshot(address))
        struct.pack_into('<i', memory[address], 0x410, 4)
        menu = reader.read_menu()
        self.assertEqual(menu['options'][0], (10086, '照顧花朵'))
        self.assertEqual(menu['options'][4], (10086, '返回上一頁'))
        self.assertEqual(reader.read_selection(), dict(index=4, id=10086, label='返回上一頁'))
        executor = Mock()
        with self.assertRaisesRegex(ValueError, '重复编号'):
            select_option(reader, menu, 0, executor)
        executor.key.assert_not_called()

        memory[choices] = memory[choices][:8] + memory[choices][8:-8] + memory[choices][:8]
        with self.assertRaisesRegex(SnapshotChanged, '选项引用重复'):
            reader.read_menu()

    def test_image_option_keeps_its_id_and_is_available_for_direct_submission(self):
        reader, memory, address = memory_reader()
        reader.discover_menu = Mock(side_effect=lambda: reader.snapshot(address))
        rows = reader.decode_elements.return_value
        rows[3] = dict(kind=2, text='')
        struct.pack_into('<I', memory[0x200000], 3 * ELEMENT_SIZE, 2)

        self.assertEqual(reader.read_selection(), dict(index=1, id=1, label=''))
        self.assertEqual(reader.read_options()[-1], dict(index=4, id=10086, label='返回上一頁'))
        state = reader.read_buttons()
        self.assertEqual(state['buttons'][1]['id'], 1)
        self.assertEqual(state['selected_index'], 1)
        self.assertTrue(state['writable'])
        executor = Mock()
        with self.assertRaisesRegex(ValueError, '仅可读取'):
            select_option(reader, state['menu'], 1, executor)
        executor.key.assert_not_called()

        rows[3] = dict(kind=0, text='')
        struct.pack_into('<I', memory[0x200000], 3 * ELEMENT_SIZE, 0)
        with self.assertRaisesRegex(SnapshotChanged, '没有可识别文字'):
            reader.read_menu()

    def test_invalid_index_pointer_or_changing_selection_is_rejected(self):
        for field, value in ((0x410, 5), (0x2D0, 99)):
            reader, memory, address = memory_reader()
            struct.pack_into('<i', memory[address], field, value)
            with self.assertRaises(SnapshotChanged):
                reader.snapshot(address)
        reader, memory, address = memory_reader()
        memory[0x300000] = struct.pack('<5Q', 1, 2, 3, 4, 5)
        with self.assertRaises(SnapshotChanged):
            reader.snapshot(address)

    def test_live_plain_text_sample_uses_shared_chaos_decoder_without_choices(self):
        sample=json.loads((Path(__file__).parent/'fixtures/dialog-text-memory.json').read_text(encoding='utf-8'))
        reader,memory,address=memory_reader()
        struct.pack_into('<i',memory[address],0x2D0,sample['dialog_type'])
        struct.pack_into('<Q',memory[address],0x418,0)
        raw=bytearray(len(sample['rows'])*ELEMENT_SIZE)
        for i,row in enumerate(sample['rows']):
            offset=i*ELEMENT_SIZE
            pointer=0x400000+i*0x1000
            encoded=bytes.fromhex(row['text_cp950_hex'])
            memory[pointer-16]=struct.pack('<4I',1,len(encoded),len(encoded),0)+encoded+b'\0'
            memory[pointer]=encoded+b'\0'
            struct.pack_into('<I',raw,offset,row['kind'])
            struct.pack_into('<Q',raw,offset+0x28,pointer)
            struct.pack_into('<4i',raw,offset+0x38,*row['rect'])
            struct.pack_into('<i',raw,offset+0x48,row['selection_id'])
        memory[0x200000]=raw
        memory[0x200000-8]=struct.pack('<I',len(sample['rows']))
        del reader.decode_elements
        reader.discover_menu=Mock(side_effect=lambda:reader.snapshot(address))
        self.assertEqual(reader.read_text(),sample['expected_text'])
        self.assertEqual(reader.read_options(),[])
        self.assertIsNone(reader.read_menu()['index'])
        with self.assertRaisesRegex(SnapshotChanged,'没有可选项目'):
            reader.read_selection()
        self.assertEqual(reader.read_text(),sample['expected_text'])

    def test_plain_text_joins_same_line_fragments_and_excludes_option_labels(self):
        reader,memory,address=memory_reader()
        rows=reader.decode_elements.return_value
        extra=bytearray(3*ELEMENT_SIZE)
        for i,(text,y) in enumerate((('普通',12),('文本',12),('下一行',30))):
            struct.pack_into('<i',extra,i*ELEMENT_SIZE+0x48,-1)
            struct.pack_into('<i',extra,i*ELEMENT_SIZE+0x3C,y)
            rows.append(dict(kind=0,text=text))
        memory[0x200000].extend(extra)
        memory[0x200000-8]=struct.pack('<I',len(rows))
        result=reader.snapshot(address)
        self.assertEqual(result['text'],'普通文本\n下一行')
        self.assertEqual(result['options'],OPTIONS)

    def test_changing_selection_during_read_is_rejected(self):
        reader, memory, address = memory_reader()
        def change(_):
            struct.pack_into('<i', memory[address], 0x410, 2)
            return [dict(kind=4 if i % 2 == 0 else 0,
                         text='' if i % 2 == 0 else OPTIONS[i // 2][1]) for i in range(10)]
        reader.decode_elements.side_effect = change
        with self.assertRaises(SnapshotChanged):
            reader.snapshot(address)

    def run_selection(self, start, target, mode='normal'):
        state = dict(index=start)
        identity = (123, 456, 789, OPTIONS)
        def snapshot(_=None):
            return dict(identity=identity, index=state['index'], options=OPTIONS)
        reader = Mock(snapshot=Mock(side_effect=snapshot))
        executor = Mock()
        def key(vk, down):
            if down and mode != 'lost':
                state['index'] += (1 if vk == 0x28 else -1) * (2 if mode == 'jump' else 1)
        executor.key.side_effect = key
        return reader, executor, snapshot(), target

    def test_up_down_and_already_selected_never_press_enter(self):
        for start, target in ((1, 4), (4, 0), (1, 1)):
            reader, executor, initial, target = self.run_selection(start, target)
            result = select_option(reader, initial, target, executor)
            self.assertEqual(result['index'], target)
            downs = [call.args[0] for call in executor.key.call_args_list if call.args[1]]
            self.assertEqual(downs, [0x28 if target > start else 0x26] * abs(target - start))
            executor.release_all.assert_called_once()

    def test_lost_key_aborts_without_retry_and_unexpected_jump_stops(self):
        reader, executor, initial, target = self.run_selection(1, 4, 'lost')
        with patch('maomao.menu_pointer.time.monotonic', side_effect=(0, 2)):
            with self.assertRaisesRegex(RuntimeError, '未移动'):
                select_option(reader, initial, target, executor)
        self.assertEqual(executor.key.call_count, 2)
        reader, executor, initial, target = self.run_selection(1, 4, 'jump')
        with self.assertRaisesRegex(SnapshotChanged, '移动异常'):
            select_option(reader, initial, target, executor)
        executor.release_all.assert_called_once()

    def test_menu_change_and_cancellation_release_keys(self):
        reader, executor, initial, target = self.run_selection(1, 4)
        reader.snapshot.return_value = dict(initial, identity=('changed',))
        reader.snapshot.side_effect = None
        with self.assertRaises(SnapshotChanged):
            select_option(reader, initial, target, executor)
        executor.key.assert_not_called()
        reader, executor, initial, target = self.run_selection(1, 4)
        executor.wait.side_effect = Cancelled()
        with self.assertRaises(Cancelled):
            select_option(reader, initial, target, executor)
        self.assertFalse(executor.key.call_args.args[1])
        executor.release_all.assert_called_once()


if __name__ == '__main__':
    unittest.main()
