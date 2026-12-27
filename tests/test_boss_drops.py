from pathlib import Path
import json
import struct
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, Mock, patch

from maomao.boss_drops import (BossDropLedger, ITEM_NAME_VTABLE, item_nodes, parse_drop_elements, parse_list,
                              read_candidate, read_list, read_string, resolve_names)
from maomao.chat.native import SnapshotChanged
from maomao.ui.bridge import Bridge
from maomao.windows.control import InputGate


TEXT = ('#r#e2026-11-12:#n#k#k玩家#b【林雨霞】#k擊殺BOSS#r【敦凱爾★普通】'
        '#k獲得#d#v1662073#【#z1662073#】\r\n')
ELEMENTS = [
    dict(kind=0, text='2026-11-12:玩家【林雨霞】擊殺BOSS【敦凱爾★普通】獲', item_id=None, line_end=False),
    dict(kind=0, text='得', item_id=None, line_end=False),
    dict(kind=1, text='戰鬥機器人(男)', item_id=None, line_end=False),
    dict(kind=0, text='【', item_id=None, line_end=False),
    dict(kind=0, text='戰鬥機器人(男)', item_id=1662073, line_end=False),
    dict(kind=0, text='】', item_id=None, line_end=True),
]


class BossDropTests(unittest.TestCase):
    def test_independent_window_is_large_reused_and_closes_with_app(self):
        bridge = Bridge.__new__(Bridge)
        bridge._closing, bridge._drops_window = False, None
        bridge._widget_windows = {}
        bridge._widget_windows_lock = threading.Lock()
        webview = Mock()
        webview.create_window.return_value = MagicMock()
        with patch.dict('sys.modules', webview=webview):
            self.assertTrue(bridge.open_boss_drops()['ok'])
            options = webview.create_window.call_args.kwargs
            self.assertEqual((options['width'],options['height']), (1200,800))
            self.assertEqual(options['min_size'], (760,520))
            self.assertFalse(bridge._on_drops_closing())
            bridge._drops_window.hide.assert_called_once()
            self.assertTrue(bridge.open_boss_drops()['ok'])
            webview.create_window.assert_called_once()
            bridge._drops_window.show.assert_called_once()
            bridge._closing = True
            self.assertIsNone(bridge._on_drops_closing())
            self.assertFalse(bridge.open_boss_drops()['ok'])
            for field in ('_attributes','_actions','_trade','_familiar_settings','_chaos_settings'):
                setattr(bridge,field,Mock(_window=None))
            for field in ('_automation','_guard','_memory','_chat','_character','_boss_drops','_familiar','_clicker'):
                setattr(bridge,field,Mock())
            bridge._settings_window=None
            bridge._character_window=None
            bridge._party_window=None
            bridge._mystery_shop_window=None
            bridge._close_app()
            bridge._drops_window.destroy.assert_called_once()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        game_exe = Path(self.temp.name) / 'game.exe'
        game_exe.touch()
        self.ledger = BossDropLedger(game_exe.parent, lambda: str(game_exe))
        self.menu = self.enterContext(patch('maomao.menu_pointer.MenuReader')).return_value
        self.menu.read_menu.side_effect = SnapshotChanged('当前未打开可识别的NPC对话')

    def test_full_parse_rejects_fragments_bad_dates_and_mixed_players(self):
        self.assertEqual(parse_list(TEXT)[0]['item_id'], 1662073)
        for text in ('', TEXT[:-5], TEXT + 'fragment', TEXT.replace('2026-11-12', '2026-02-30'),
                     TEXT + TEXT.replace('林雨霞', '其他角色')):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_list(text)

    def test_repeated_capture_and_restart_preserve_duplicate_multiplicity(self):
        row, = parse_list(TEXT)
        self.assertEqual(self.ledger.append([row, row])['added'], 2)
        other = BossDropLedger(Path(self.temp.name), lambda: '')
        self.assertEqual(other.append([row, row])['added'], 0)
        self.assertEqual(other.append([row, row, row])['added'], 1)
        self.assertEqual(len(other.load()['records']), 3)
        self.assertTrue(all(r['captured_at'] for r in other.load()['records']))

    def test_direct_detail_matches_scan_rows_and_validates_every_record(self):
        self.assertEqual(parse_drop_elements(ELEMENTS * 2, '林雨霞'),
                         dict(rows=parse_list(TEXT * 2), names={1662073:'戰鬥機器人(男)'}))
        for elements, player in ((ELEMENTS, '其他角色'), (ELEMENTS * 2 + ELEMENTS[:1], '林雨霞'),
                                 ([*ELEMENTS[:4], dict(ELEMENTS[4], item_id=0), ELEMENTS[-1]], '林雨霞')):
            with self.subTest(player=player, elements=elements), self.assertRaises(ValueError):
                parse_drop_elements(elements, player)

    def test_failure_or_cancel_leaves_ledger_unchanged(self):
        self.ledger.append(parse_list(TEXT))
        original = self.ledger.store.path.read_bytes()
        with patch('maomao.boss_drops.read_list', side_effect=ValueError('no list')):
            with self.assertRaises(ValueError):
                self.ledger.capture()
        def cancel(*args, **kwargs):
            self.ledger.stop.set()
            return dict(rows=parse_list(TEXT), names={})
        with patch('maomao.boss_drops.read_list', side_effect=cancel):
            with self.assertRaises(RuntimeError):
                self.ledger.capture()
        self.assertEqual(self.ledger.store.path.read_bytes(), original)

    def test_single_capture_uses_active_details_and_rejects_dialog_switches(self):
        menu = dict(dialog_type=0, text='2026-11-12:玩家【林雨霞】擊殺BOSS')
        self.menu.read_menu.side_effect = None
        self.menu.read_menu.return_value = menu
        self.menu.read_menu_elements.return_value = ELEMENTS
        self.ledger.append(parse_list(TEXT))
        with patch('maomao.boss_drops.read_list') as scan:
            result = self.ledger.capture()
            self.assertEqual((result['read'], result['added'], result['total']), (1, 0, 1))
            self.assertEqual(result['records'][0]['item_name'], '戰鬥機器人(男)')
            self.menu.read_menu.side_effect = [menu, dict(menu, text='其它对话')]
            with self.assertRaises(SnapshotChanged):
                self.ledger.capture()
            scan.assert_not_called()

    def test_batch_reopens_ranking_and_rebinds_players_by_name(self):
        def page(kind, text, options=()):
            return {'menu': dict(dialog_type=kind, text=text, options=options)}

        rankings = page(6, '雲遊排行')
        reward = (99, '檢視 / 領取獎勵')
        first = page(6, '歐洲人排行  \n名次', ((0, '1  林雨霞  9 次'), (1, '2  其他角色  8 次'), reward))
        second = page(6, '歐洲人排行  \n名次', ((0, '1  其他角色  10 次'), (1, '2  林雨霞  9 次'), reward))
        details = [page(0, f'2026-11-12:玩家【{name}】擊殺BOSS') for name in ('林雨霞', '其他角色')]
        reader = Mock(base=0)
        reader.qword.return_value = 0
        reader.read_buttons.side_effect = details
        reader.read_menu_elements.side_effect = [ELEMENTS, []]
        system = Mock()
        saved, = parse_list(TEXT.replace('林雨霞', '旧角色'))
        self.ledger.append([saved], {1662073:'戰鬥機器人男'})
        fallback = dict(rows=parse_list(TEXT.replace('林雨霞', '其他角色')), names={})
        with patch('maomao.garden.GardenReader', return_value=reader), \
                patch('maomao.garden.open_system', return_value=system), \
                patch('maomao.garden.choose', side_effect=[rankings, first, details[0], None,
                                                          rankings, second, details[1], None]) as choose, \
                patch('maomao.windows.control.TaskStop.wait', return_value=False), \
                patch('maomao.boss_drops.read_list', return_value=fallback) as scan:
            result = self.ledger.capture_all(InputGate())
        self.assertEqual([call.args[2] for call in choose.call_args_list], [19, 15, 0, 1, 19, 15, 0, 1])
        scan.assert_called_once()
        self.assertEqual(scan.call_args.kwargs['player'], '其他角色')
        self.assertEqual((result['players'], result['added']), (2, 2))
        self.assertEqual(len(self.ledger.load()['records']), 3)
        self.assertEqual(result['records'][1]['item_name'], '戰鬥機器人男')
        self.assertIsNone(self.ledger.progress)
        reader.close.assert_called_once()

    def test_corrupt_existing_file_is_not_overwritten(self):
        self.ledger.store.path.write_text('{broken', encoding='utf-8')
        with self.assertRaises(ValueError):
            self.ledger.append(parse_list(TEXT))
        self.assertEqual(self.ledger.store.path.read_text(encoding='utf-8'), '{broken')

    def test_ranked_roster_reads_only_confirmed_players_and_rechecks_missing_names(self):
        roster = {'menu': dict(dialog_type=6, text='歐洲人排行', options=(
            (0, '1 林雨霞 9 次'), (1, '2 跳过角色 8 次'), (2, '3 其他角色 7 次'), (99, '檢視獎勵名單')))}
        details = [{'menu': dict(dialog_type=0, text=f'2026-11-12:玩家【{name}】擊殺BOSS')}
                   for name in ('林雨霞', '其他角色')]
        reader = Mock()
        reader.read_buttons.side_effect = details
        reader.read_menu_elements.side_effect = [ELEMENTS, [
            dict(row, text=row['text'].replace('林雨霞', '其他角色')) for row in ELEMENTS]]
        gate = InputGate()
        with patch('maomao.garden.GardenReader', return_value=reader), \
                patch('maomao.boss_drops.open_drop_ranking', return_value=roster), \
                patch('maomao.garden.choose', side_effect=[details[0], None, details[1], None]) as choose, \
                patch('maomao.windows.control.TaskStop.wait', return_value=False):
            self.assertEqual(self.ledger.ranked_roster(gate), ['林雨霞', '跳过角色', '其他角色'])
            with self.assertRaisesRegex(ValueError, '已不在排行榜'):
                self.ledger.capture_selected(gate, ['林雨霞', '已离榜'])
            with self.assertRaises(ValueError):
                self.ledger.capture_selected(gate, [])
            choose.assert_not_called()
            result = self.ledger.capture_selected(gate, ['其他角色', '林雨霞', '林雨霞'])
        self.assertEqual([call.args[2] for call in choose.call_args_list], [0, 1, 2, 1])
        self.assertEqual((result['players'], result['added']), (2, 2))
        self.assertEqual({row['player'] for row in result['records']}, {'林雨霞', '其他角色'})

    def test_candidate_checks_header_complete_text_and_stability(self):
        raw = TEXT.encode('cp950') + b'\0'
        header = struct.pack('<4I', 0, len(raw)-1, len(raw)-1, 1)
        reader = Mock()
        reader.read.side_effect = [header, raw, header + raw, struct.pack('<I', 1)]
        self.assertEqual(read_candidate(reader, 0x10000)[1], parse_list(TEXT))
        reader.read.side_effect = [header, raw, b'\0'*16]
        with self.assertRaises(SnapshotChanged):
            read_candidate(reader, 0x10000)
        reader.read.side_effect = [struct.pack('<4I', 1, 2, 3, 1)]
        with self.assertRaises(ValueError):
            read_candidate(reader, 0x10000)

    def test_string_uses_three_reads_and_rejects_changed_payload_or_header(self):
        raw = b'abc\0'
        header = struct.pack('<4I', 1, 3, 3, 0)
        reader = Mock()
        reader.read.side_effect = [header, raw, header + raw]
        self.assertEqual(read_string(reader, 0x10000, 100), raw)
        self.assertEqual(reader.read.call_count, 3)
        for final in (header + b'abd\0', struct.pack('<4I', 2, 3, 3, 0) + raw):
            reader.read.side_effect = [header, raw, final]
            with self.assertRaises(SnapshotChanged):
                read_string(reader, 0x10000, 100)

    def test_other_character_string_padding_is_not_a_fixed_flag(self):
        text = TEXT.replace('林雨霞', '大小姐駕到')
        raw = text.encode('cp950') + b'\0'
        header = struct.pack('<4I', 1, len(raw)-1, len(raw)-1, 0x3F200000)
        changed_padding = header[:12] + b'\xff'*4
        reader = Mock()
        reader.read.side_effect = [header, raw, changed_padding + raw, struct.pack('<I', 1)]
        self.assertEqual(read_candidate(reader, 0x10000)[1][0]['player'], '大小姐駕到')

    def test_names_backfill_existing_records_without_new_entries_or_changed_timestamps(self):
        rows = parse_list(TEXT)*2
        self.ledger.append(rows)
        stamp = self.ledger.load()['records'][0]['captured_at']
        result = self.ledger.append(rows, {1662073: '戰鬥機器人男'})
        self.assertEqual((result['added'], result['total']), (0, 2))
        self.assertTrue(all(r['item_name']=='戰鬥機器人男' and r['captured_at']==stamp
                            for r in self.ledger.load()['records']))
        self.assertEqual(self.ledger.append(rows)['records'][0]['item_name'], '戰鬥機器人男')

    def test_capture_resolves_old_ids_and_keeps_characters_separate(self):
        self.ledger.append(parse_list(TEXT))
        other = parse_list(TEXT.replace('林雨霞', '大小姐駕到'))
        with patch('maomao.boss_drops.read_list', return_value=dict(rows=other, names={1662073:'戰鬥機器人男'})) as read:
            result = self.ledger.capture()
        self.assertEqual(read.call_args.args[2], {1662073})
        self.assertEqual((result['added'], result['total']), (1, 2))
        self.assertEqual({r['player'] for r in result['records']}, {'林雨霞','大小姐駕到'})
        self.assertTrue(all(r['item_name']=='戰鬥機器人男' for r in result['records']))

    def test_name_nodes_validate_id_pointer_and_refuse_conflicting_names(self):
        reader = Mock(base=0x140000000)
        vtable = reader.base + ITEM_NAME_VTABLE
        raw = struct.pack('<4Q', vtable, 0, 2435715, 0x20000)
        self.assertEqual(list(item_nodes(raw+b'\xff', 0x10000, vtable)), [(2435715,0x10000,0x20000)])
        self.assertEqual(list(item_nodes(struct.pack('<4Q',vtable,0,0,0x20000),0,vtable)), [])
        reader.read.return_value = raw
        with patch('maomao.boss_drops.read_string', return_value='埃蘇防具隨機箱子'.encode('cp950')+b'\0'):
            self.assertEqual(resolve_names(reader, {2435715:{(0x10000,0x20000)}}, {2435715}), {2435715:'埃蘇防具隨機箱子'})
            self.assertEqual(resolve_names(reader, {2435715:{(0x10000,0x30000)}}, {2435715}), {})
        with patch('maomao.boss_drops.read_string', side_effect=[b'Name A\0',b'Name B\0']):
            self.assertEqual(resolve_names(reader, {2435715:{(0x10000,0x20000),(0x11000,0x20000)}}, {2435715}), {})

    def test_failed_save_does_not_claim_success_or_destroy_old_records(self):
        self.ledger.append(parse_list(TEXT))
        original = self.ledger.store.path.read_bytes()
        with patch.object(Path, 'replace', side_effect=OSError('disk error')):
            with self.assertRaises(OSError):
                self.ledger.append(parse_list(TEXT)*2)
        self.assertEqual(self.ledger.store.path.read_bytes(), original)
        self.assertFalse(self.ledger.store.path.with_suffix('.tmp').exists())

    def test_scan_rejects_different_complete_lists_but_accepts_identical_copies(self):
        import threading
        reader = Mock(base=0x140000000)
        def query(handle, address, pointer, size):
            if address:
                return 0
            info = pointer._obj
            info.base, info.size = 0x10000, 128
            info.state, info.kind, info.protect = 0x1000, 0x20000, 4
            return size
        reader.api.VirtualQueryEx.side_effect = query
        reader.read.return_value = b'#r#e20' + b' '*20 + b'#r#e20'
        row = parse_list(TEXT)
        with patch('maomao.boss_drops.ChatReader', return_value=reader), \
                patch('maomao.boss_drops.Path.is_file', return_value=True), \
                patch('maomao.boss_drops.read_candidate', side_effect=[(b'a',row),(b'a',row),(b'a',row),(b'a',row)]):
            self.assertEqual(read_list('game.exe', threading.Event()), dict(rows=row, names={}))
        with patch('maomao.boss_drops.ChatReader', return_value=reader), \
                patch('maomao.boss_drops.Path.is_file', return_value=True), \
                patch('maomao.boss_drops.read_candidate', side_effect=[(b'a',row),(b'b',row),(b'a',row),(b'b',row)]):
            with self.assertRaisesRegex(ValueError, '多个仍被引用'):
                read_list('game.exe', threading.Event())
        self.assertEqual(reader.close.call_count, 2)

    def test_real_released_fragment_does_not_conflict_with_live_list(self):
        import threading
        fixture = json.loads((Path(__file__).parent/'fixtures/boss-drop-released-memory.json').read_text(encoding='utf-8'))
        memory = bytearray(16384)
        for index, sample in enumerate(fixture['samples']):
            block = bytes.fromhex(sample['header']) + sample['text'].encode('cp950') + b'\0'
            memory[index*8192:index*8192+len(block)] = block
        reader = Mock(base=0x140000000)
        def query(handle,address,pointer,size):
            if address:
                return 0
            info=pointer._obj
            info.base,info.size=0x10000,len(memory)
            info.state,info.kind,info.protect=0x1000,0x20000,4
            return size
        def read(address,size):
            start=address-0x10000
            if start<0 or start+size>len(memory):
                raise SnapshotChanged('outside sample')
            return bytes(memory[start:start+size])
        reader.api.VirtualQueryEx.side_effect=query
        reader.read.side_effect=read
        with self.assertRaisesRegex(ValueError,'已释放'):
            read_candidate(reader,0x10010)
        with patch('maomao.boss_drops.ChatReader',return_value=reader), \
                patch('maomao.boss_drops.Path.is_file',return_value=True):
            result=read_list('game.exe',threading.Event())
        self.assertEqual(len(result['rows']),40)
        self.assertEqual(result['rows'][0]['player'],'林雨霞')
        reader.close.assert_called_once()


if __name__ == '__main__':
    unittest.main()
