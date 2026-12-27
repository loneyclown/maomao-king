import struct
import json
from pathlib import Path
import threading
import tempfile
import unittest
from unittest.mock import Mock, patch

from maomao.chat.native import ChatReader, GameUnavailable, SnapshotChanged, vector_bounds
from maomao.chat.service import ChatService


class ChatReaderTests(unittest.TestCase):
    def test_checkpoint_releases_zero_thread_process_even_if_exit_code_is_still_active(self):
        reader = ChatReader.__new__(ChatReader)
        reader.stop = threading.Event()
        reader.handle = 123
        reader.process_identity = (77,1)
        reader._next_liveness = 0
        reader.api = Mock()
        def exit_code(handle, output):
            output._obj.value = 259
            return True
        reader.api.GetExitCodeProcess.side_effect = exit_code
        process = Mock()
        process.num_threads.return_value = 0
        with patch('maomao.chat.native.psutil.Process', return_value=process):
            with self.assertRaises(GameUnavailable):
                reader.checkpoint()
        self.assertIsNone(reader.handle)
        reader.close()
        reader.api.CloseHandle.assert_called_once_with(123)

    def test_two_live_clients_still_refuse_to_bind_arbitrarily(self):
        with patch('maomao.chat.native.running_processes',return_value=[Mock(),Mock()]):
            with self.assertRaisesRegex(ValueError,'多个游戏进程'):
                ChatReader('game.exe',threading.Event())

    def setUp(self):
        self.reader = ChatReader.__new__(ChatReader)
        self.reader.message_vtable = 0x123456
        self.reader.manager_vtable = 0x234567
        self.reader.managers = {0x20000: -1}
        self.reader.next_discovery = float("inf")
        self.reader._font_vtable = 0x345678
        self.reader.checkpoint = Mock()
        self.memory = {}
        self.reader.read = self.read

    def read(self, address, size):
        if not size:
            return b""
        for start, data in self.memory.items():
            if start <= address and address + size <= start + len(data):
                return bytes(data[address - start:address - start + size])
        raise SnapshotChanged("unreadable")

    def records(self, rows, manager=0x20000):
        entries = bytearray()
        for index, (sequence, text, channel) in enumerate(rows):
            obj = 0x30000 + index * 0x100
            string = 0x40000 + index * 0x1000
            data = text.encode("utf-16-le")
            self.memory[string] = struct.pack("<4I", 1, len(data) // 2, len(data), 0) + data
            header = bytearray(80)
            struct.pack_into("<QI", header, 0, self.reader.message_vtable, 3)
            struct.pack_into("<IQQ", header, 32, sequence, 0, 0)
            struct.pack_into("<QQ", header, 40, string + 16, channel)
            self.memory[obj] = header
            entries.extend(struct.pack("<QQ", 0, obj))
        self.memory[0x50000] = entries
        header = bytearray(120)
        struct.pack_into("<Q", header, 0, self.reader.manager_vtable)
        struct.pack_into("<QQQ", header, 96, 0x50000, 0x50000 + len(entries), 0x50000 + len(entries))
        self.memory[manager] = header

    def test_all_channels_order_incremental_and_repeated_text(self):
        self.records([(10, "普通聊天", 0), (11, "獲得道具", 6), (12, "公告", 21)])
        self.assertEqual([r["channel"] for r in self.reader.poll()], [0, 6, 21])
        self.assertEqual(self.reader.poll(), [])
        self.records([(10, "普通聊天", 0), (11, "獲得道具", 6), (12, "公告", 21), (13, "公告", 21)])
        self.assertEqual([r["sequence"] for r in self.reader.poll()], [13])

    def test_live_font_and_background_samples_decode_without_type_palette(self):
        cases = json.loads((Path(__file__).parent / "fixtures/chat-colors-memory.json").read_text(encoding="utf-8"))["cases"]
        for case in cases:
            with self.subTest(channel=case["channel"]):
                self.reader.managers[0x20000] = -1
                self.records([(1, "彩色消息", case["channel"])])
                struct.pack_into("<I", self.memory[0x30000], 56, int(case["background_argb"],16))
                struct.pack_into("<Q", self.memory[0x30000], 72, 0x60000)
                font = bytearray(96)
                struct.pack_into("<Q", font, 0, self.reader._font_vtable)
                struct.pack_into("<I", font, 92, int(case["font_argb"],16))
                self.memory[0x60000] = font
                row = self.reader.poll()[0]
                self.assertEqual((row["foreground"], row["background"]), (case["foreground"], case["background"]))

    def test_unknown_font_does_not_drop_chat_text_or_guess_a_colour(self):
        self.records([(1, "原文保留", 21)])
        row = self.reader.poll()[0]
        self.assertEqual(row["text"], "原文保留")
        self.assertIsNone(row["foreground"])
        self.assertIsNone(row["background"])

    def test_same_message_in_multiple_containers_is_emitted_once(self):
        self.records([(5, "公告", 21)])
        self.memory[0x21000] = self.memory[0x20000][:]
        self.reader.managers[0x21000] = -1
        self.assertEqual(len(self.reader.poll()), 1)

    def test_torn_or_invalid_string_does_not_advance_cursor(self):
        self.records([(5, "公告", 21)])
        original = self.memory[0x40000]
        self.memory[0x40000] = struct.pack("<4I", 1, 1, 1000000, 0)
        with self.assertRaises(SnapshotChanged):
            self.reader.poll()
        self.assertEqual(self.reader.managers[0x20000], -1)
        self.memory[0x40000] = original
        self.assertEqual(self.reader.poll()[0]["text"], "公告")

    def test_sequence_reset_is_reported(self):
        self.records([(100, "旧会话", 0)])
        self.reader.poll()
        self.records([(0, "新会话", 0)])
        row = self.reader.poll()[0]
        self.assertEqual(row["sequence"], 0)
        self.assertTrue(row["reset"])

    def test_invalid_vector_bounds_are_rejected(self):
        for bounds in [(0, 16, 32), (0x50000, 0x4FFF0, 0x60000),
                       (0x50000, 0x50001, 0x60000), (0x50000, 0x50010, 0x1000000)]:
            with self.assertRaises(SnapshotChanged):
                vector_bounds(struct.pack("<QQQ", *bounds))

    def test_online_uses_object_metadata_without_reading_message_text(self):
        self.records([(5, "公告", 21)])
        del self.memory[0x40000]
        self.assertIs(self.reader.online(), True)

    def test_stable_empty_containers_are_not_online(self):
        self.records([])
        self.assertIs(self.reader.online(), False)

    def test_missing_or_invalid_container_is_unknown_not_offline(self):
        self.reader.managers = {}
        self.assertIsNone(self.reader.online())
        self.reader.managers = {0x20000:-1}
        self.assertIsNone(self.reader.online())

    def test_empty_and_unreadable_containers_do_not_confirm_offline(self):
        self.records([])
        self.reader.managers[0x21000] = -1
        self.assertIsNone(self.reader.online())


class ChatServiceTests(unittest.TestCase):
    def setUp(self):
        self.service = ChatService(lambda: __file__)
        self.addCleanup(self.service.close)

    def test_log_is_flushed_deduplicated_and_preserved_after_clear_and_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'logs'/'chat.log'
            self.service.log_file = path
            rows = [dict(sequence=i, text="中文聊天", channel=6) for i in range(501)]
            self.service._append(rows, history=True)
            first = path.read_text(encoding='utf-8')
            self.assertEqual(len(first.splitlines()), 501)
            self.assertIn('[历史 #0] [道具／收益提示] 中文聊天', first)
            self.assertEqual(len(self.service.status()['logs']), 500)
            self.assertTrue(first.endswith(self.service.status()['logs'][-1]+'\n'))
            self.service.clear()
            self.service._append(rows)
            self.assertEqual(path.read_text(encoding='utf-8'), first)
            restarted = ChatService(lambda: __file__, log_file=path)
            restarted._append([dict(sequence=502, text='新消息', channel=999)])
            text = path.read_text(encoding='utf-8')
            self.assertTrue(text.startswith(first))
            self.assertIn('[采集 #502] [类型 999] 新消息', text)

    def test_log_write_failure_stops_worker_with_visible_error(self):
        with tempfile.TemporaryDirectory() as directory:
            self.service.log_file = Path(directory)
            reader = Mock(managers={1: 0})
            reader.poll.return_value = [dict(sequence=1, text='消息', channel=6)]
            with patch('maomao.chat.service.ChatReader', return_value=reader):
                self.service.start()
                self.service._worker.join(2)
            self.assertFalse(self.service.status()['active'])
            self.assertIn('无法写入聊天日志', self.service.status()['message'])
            reader.close.assert_called_once()

    def test_open_log_folder_creates_directory_without_starting_capture(self):
        from maomao.ui.bridge import Bridge
        with tempfile.TemporaryDirectory() as directory:
            bridge = Bridge.__new__(Bridge)
            bridge._chat = self.service
            self.service.log_file = Path(directory)/'logs'/'chat.log'
            with patch('os.startfile') as startfile:
                self.assertTrue(bridge.chat_open_folder()['ok'])
                startfile.assert_called_once_with(self.service.log_file.parent)
            self.assertTrue(self.service.log_file.parent.is_dir())
            self.assertFalse(self.service.status()['active'])
            with patch('os.startfile', side_effect=OSError('打开失败')):
                self.assertFalse(bridge.chat_open_folder()['ok'])

    def test_deduplication_clear_retention_and_same_text_new_sequence(self):
        rows = [dict(sequence=i, text="相同文字", channel=6) for i in range(600)]
        self.service._append(rows, history=True)
        self.service._append(rows)
        status = self.service.status()
        self.assertEqual((status["count"], len(status["logs"])), (600, 500))
        self.assertIn("[历史 #100]",status["logs"][0])
        self.service.clear()
        self.service._append(rows)
        self.assertEqual(self.service.status()["logs"], [])
        self.service._append([dict(sequence=600, text="相同文字", channel=6)])
        self.assertEqual(self.service.status()["count"], 1)

    def test_worker_stop_releases_reader(self):
        captured = threading.Event()
        reader = Mock(managers={1: 0})
        def poll():
            captured.set()
            return [dict(sequence=1, text="实时聊天", channel=21)]
        reader.poll.side_effect = poll
        with patch("maomao.chat.service.ChatReader", return_value=reader):
            self.service.start()
            self.assertTrue(captured.wait(2))
            self.service.close()
        reader.close.assert_called_once()
        self.assertFalse(self.service.status()["active"])
        self.assertIn("已停止", self.service.status()["message"])

    def test_startup_waits_for_game_exe_then_listens_without_a_button(self):
        found = threading.Event()
        checked = threading.Event()
        def configured_path():
            path = __file__ if found.is_set() else ""
            checked.set()
            return path
        self.service.game_exe = configured_path
        reader = Mock(managers={1: 0})
        attached = threading.Event()
        def poll():
            attached.set()
            return []
        reader.poll.side_effect = poll
        with patch("maomao.chat.service.ChatReader", return_value=reader):
            self.service.start(wait_for_config=True)
            self.assertTrue(checked.wait(2))
            self.assertTrue(self.service.status()["active"])
            found.set()
            self.assertTrue(attached.wait(2))
            self.service.close()
        reader.close.assert_called_once()

    def test_live_rows_keep_capture_character_on_disk_and_in_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            self.service.log_file = Path(directory) / 'chat.log'
            text = '已獲得高級挑戰者硬幣 道具1 個。'
            self.service._append([dict(sequence=1, channel=6, text=text)], history=True, character='角色甲')
            self.service._append([dict(sequence=2, channel=6, text=text),
                                  dict(sequence=3, channel=56, text='角色乙 : {獎勵}是我從[BOSS-希拉]中獲得！')],
                                 character='角色甲')
            history, live, broadcast = self.service.log_file.read_text(encoding='utf-8').splitlines()
            self.assertNotIn('[角色=角色甲]', history)
            self.assertIn('[角色=角色甲] ' + text, live)
            self.assertIn('[角色=角色甲] 角色乙 :', broadcast)
            self.assertNotIn('[角色=角色甲]', self.service.status()['logs'][-1])
            self.assertEqual([row['character'] for row in self.service.status()['entries']],
                             [None, '角色甲', '角色甲'])

    def test_same_role_on_new_map_keeps_live_capture(self):
        before = ((1, 1.0), 101, '角色甲')
        after = ((1, 1.0), 102, '角色甲')
        reader = Mock(managers={1: 0}, process_identity=(1, 1.0))
        reader.poll.side_effect = [[dict(sequence=seq, channel=6, text=str(seq))] for seq in range(1, 5)]
        self.service.profile = Mock(reader_type=Mock(return_value=reader))
        self.service.profile.identity.side_effect = [before, before, before, after, None, None, after, after]
        with tempfile.TemporaryDirectory() as directory:
            self.service.log_file = Path(directory) / 'chat.log'
            with patch.object(self.service._stop, 'wait', side_effect=[False] * 3 + [True]):
                self.service._run(__file__)
            lines = self.service.log_file.read_text(encoding='utf-8').splitlines()
        self.assertIn('[采集 #2] [道具／收益提示] [角色=角色甲]', lines[1])
        self.assertIn('[历史 #3]', lines[2])
        self.assertIn('[采集 #4] [道具／收益提示] [角色=角色甲]', lines[3])

    def test_switch_does_not_attribute_transition_chat_to_either_character(self):
        before = ((1, 1.0), 101, '角色甲')
        after = ((1, 1.0), 102, '角色乙')
        reader = Mock(managers={1: 0}, process_identity=(1, 1.0))
        reader.poll.side_effect = [[dict(sequence=seq, channel=6, text=str(seq))] for seq in range(1, 6)]
        self.service.profile = Mock(reader_type=Mock(return_value=reader))
        self.service.profile.identity.side_effect = [before, before, before, before, before, after, after, after, after, after]
        with tempfile.TemporaryDirectory() as directory:
            self.service.log_file = Path(directory) / 'chat.log'
            with patch.object(self.service._stop, 'wait', side_effect=[False] * 4 + [True]):
                self.service._run(__file__)
            lines = self.service.log_file.read_text(encoding='utf-8').splitlines()
        self.assertIn('[采集 #2] [道具／收益提示] [角色=角色甲]', lines[1])
        self.assertIn('[历史 #3]', lines[2])
        self.assertIn('[历史 #4]', lines[3])
        self.assertIn('[采集 #5] [道具／收益提示] [角色=角色乙]', lines[4])

    def test_chat_recovers_after_more_than_ten_seconds_of_unstable_snapshots(self):
        reader = Mock(managers={1: 0})
        reader.poll.side_effect = [SnapshotChanged('等待稳定的聊天记录…')] * 21 + [
            [], [dict(sequence=1, channel=21, text='恢复后的消息')],
        ]
        self.service.on_live = Mock()
        with patch("maomao.chat.service.ChatReader", return_value=reader), \
                patch.object(self.service._stop, 'wait', side_effect=[False] * 22 + [True]):
            self.service._run(__file__)
        self.service.on_live.assert_called_once_with('恢复后的消息', reader.process_identity)
        self.assertEqual(self.service.status()['count'], 1)

    def test_permission_error_is_visible_and_worker_stops(self):
        with patch("maomao.chat.service.ChatReader", side_effect=OSError(5, "权限不足")):
            self.service.start()
            self.service._worker.join(2)
        self.assertFalse(self.service.status()["active"])
        self.assertIn("权限不足", self.service.status()["message"])

    def test_original_channels_unknown_types_and_snapshot_isolation(self):
        self.service._append([dict(sequence=1, text="普通提示", channel=6),
                              dict(sequence=2, text="未确认用途", channel=999),
                              dict(sequence=3, text="普通聊天", channel=0)])
        status = self.service.status()
        self.assertEqual([r["channel"] for r in status["entries"]], [6,999,0])
        self.assertEqual([c["id"] for c in status["channels"]], [0,6,999])
        self.assertEqual(status["channels"][-1]["label"], "类型 999")
        self.assertIn("[类型 999] 未确认用途", status["logs"][1])
        self.assertIn("[道具／收益提示] 普通提示", status["logs"][0])
        status["entries"][0]["channel"] = 99
        self.assertEqual(self.service.status()["entries"][0]["channel"], 6)
        self.service.clear()
        self.assertEqual(self.service.status()["channels"], [])

    def test_colours_survive_service_snapshot_and_keep_event_timestamp(self):
        self.service._append([dict(sequence=1,text="高亮消息",channel=13,foreground="#770042ff",background="#ffbfddcc")])
        first = self.service.status()["entries"][0]
        self.assertEqual((first["foreground"],first["background"]),("#770042ff","#ffbfddcc"))
        self.assertEqual(self.service.status()["entries"][0],first)

    def test_invalid_exe_does_not_start_worker(self):
        self.service.game_exe = lambda: ""
        with self.assertRaises(ValueError):
            self.service.start()
        self.assertFalse(self.service.status()["active"])


if __name__ == "__main__":
    unittest.main()
