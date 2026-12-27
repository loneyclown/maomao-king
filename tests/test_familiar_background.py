"""Native dispatch ownership and restoration checks without a running client."""
from contextlib import nullcontext
from copy import deepcopy
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from maomao.chat.native import SnapshotChanged
from maomao.familiar.background import FamiliarExecutor, confirmation
from maomao.familiar.input import INPUT, POOL, NativeDispatch, QUEUE, QUEUE_STATE, nodes, key_nodes, input_queue_empty
from maomao.familiar.native import WINDOW
from maomao.windows.desktop import Changed


class Memory:
    def __init__(self):
        self.data = {}
        self.base = 0x140000000

    def write(self, address, data):
        self.data.update({address + i: value for i, value in enumerate(data)})

    def read(self, address, size):
        return bytes(self.data.get(address + i, 0) for i in range(size))

    def qword(self, address):
        return struct.unpack('<Q', self.read(address, 8))[0]

    def put(self, address, value):
        self.write(address, struct.pack('<Q', value))


def dispatch(memory):
    value = object.__new__(NativeDispatch)
    value.r, value.handle, value.suspend_handle = memory, 1, 2
    value.write = memory.write
    value.api = Mock()
    value.nt = SimpleNamespace(NtSuspendProcess=Mock(return_value=0), NtResumeProcess=Mock(return_value=0))
    value.pauses = []
    value.published_nodes = set()
    return value


class DispatchTests(unittest.TestCase):
    def test_queue_empty_ignores_adjacent_bytes_but_checks_all_queue_fields(self):
        r,root=Memory(),0x10000
        r.write(root+QUEUE,bytes.fromhex('10010201'))
        self.assertTrue(input_queue_empty(r,root))
        for offset in (4,8,16):
            r.write(root+QUEUE_STATE,bytes(20))
            r.write(root+QUEUE+offset,b'\x01')
            self.assertFalse(input_queue_empty(r,root))
    def test_native_space_pair_matches_sampled_producer_encoding(self):
        raw = key_nodes(0x10000, 0x140000000, 0x20, 0x39)
        self.assertEqual(len(raw), 128)
        self.assertEqual(struct.unpack_from('<I4xQQ', raw, 0x28), (0x100, 0x20, 0x00390000))
        self.assertEqual(struct.unpack_from('<I4xQQ', raw, 0x68), (0x100, 0x20, 0x80390000))
        self.assertEqual(struct.unpack_from('<Q', raw)[0], 0x140000000 + 0x82C79D0)

    def test_extended_scan_preserves_native_extended_bit(self):
        raw = key_nodes(0x10000, 0x140000000, 0x26, 0xC8)
        self.assertEqual(struct.unpack_from('<Q', raw, 0x38)[0], 0x01480000)
        self.assertEqual(struct.unpack_from('<Q', raw, 0x78)[0], 0x81480000)

    def test_invalid_native_key_encoding_is_rejected(self):
        for key, scan in ((0, 57), (256, 57), (True, 57), (32, 0), (32, 256), (32, 57.0)):
            with self.assertRaises(ValueError):
                key_nodes(0x10000, 0x140000000, key, scan)

    def test_resume_even_when_critical_section_raises(self):
        value = dispatch(Memory())
        with self.assertRaisesRegex(RuntimeError, 'cancelled'):
            with value.paused():
                raise RuntimeError('cancelled')
        value.nt.NtResumeProcess.assert_called_once_with(2)

    def test_refuses_changed_code_before_patch(self):
        value = dispatch(Memory())
        value.replace_code = Mock()
        with self.assertRaisesRegex(RuntimeError, 'differs'):
            value.patch_dispatch()
        value.replace_code.assert_not_called()

    def test_failed_hook_restore_still_restores_input_and_resumes(self):
        memory = Memory()
        memory.process_identity = (99, 1)
        value = dispatch(memory)
        value.code_patch = (123, b'original')
        value.replace_code = Mock(side_effect=OSError('page failure'))
        value.restore_input = [(500, b'cursor'), (600, b'mouse')]
        value.restore_active = 700
        with patch('maomao.familiar.input.foreground_pid', return_value=100):
            with self.assertRaisesRegex(RuntimeError, '重启游戏'):
                value.restore_activity()
        self.assertEqual(memory.read(500, 6), b'cursor')
        self.assertEqual(memory.read(600, 5), b'mouse')
        self.assertEqual(memory.read(700, 4), bytes(4))
        value.nt.NtResumeProcess.assert_called_once()

    def test_restore_marks_game_inactive_when_windows_has_no_foreground_window(self):
        memory = Memory()
        memory.process_identity = (99, 1)
        value = dispatch(memory)
        value.code_patch, value.restore_input, value.restore_active = None, [], 700
        memory.write(700, struct.pack('<i', 1))
        api = Mock()
        api.GetForegroundWindow.return_value = None
        with patch('maomao.familiar.input.ctypes.WinDLL', return_value=api):
            value.restore_activity()
        self.assertEqual(memory.read(700, 4), bytes(4))
        api.GetWindowThreadProcessId.assert_not_called()
        value.nt.NtResumeProcess.assert_called_once()

    def test_cleanup_unlinks_owned_nodes_and_preserves_native_free_pool(self):
        memory = Memory()
        value = dispatch(memory)
        root, pool, allocation, native = 0x10000, 0x20000, 0x30000, 0x40000
        owned = [allocation + i*64 for i in range(3)]
        value.published_nodes = set(owned)
        memory.write(allocation, nodes(allocation, memory.base, 960, 672))
        prefix = 4026593280
        memory.write(root + QUEUE, struct.pack('<IIQQ', prefix, 1, owned[2]+40, owned[2]+40))
        memory.put(pool + 0x28, owned[0])
        memory.put(owned[0], native)
        memory.put(native, owned[1])
        memory.put(owned[1], 0)

        def release(*args):
            self.assertEqual(memory.qword(pool + 0x28), native)
            self.assertEqual(memory.qword(native), 0)
            self.assertEqual(memory.read(root + QUEUE, 24), struct.pack('<I', prefix)+bytes(20))
            return True
        value.api.VirtualFreeEx.side_effect = release
        self.assertEqual(value.cleanup(root, pool, allocation), dict(cleaned=True, withdrawn=1))

    def test_unknown_node_ownership_keeps_allocation_mapped(self):
        memory = Memory()
        value = dispatch(memory)
        value.published_nodes = {0x30000}
        with patch('maomao.familiar.input.time.sleep'):
            result = value.cleanup(0x10000, 0x20000, 0x30000)
        self.assertFalse(result['cleaned'])
        value.api.VirtualFreeEx.assert_not_called()


class ConfirmationTests(unittest.TestCase):
    def reader(self):
        reader = Memory()
        manager, modal = 0x20000, 0x30000
        reader.put(reader.base + 0x95D4098, manager)
        reader.put(manager + 0x280, modal + 8)
        # Active UI may point at the manager while keyboard focus holds the real modal.
        reader.put(manager + 0x288, manager + 8)
        reader.put(modal, reader.base + 0x853E8E8)
        reader.put(modal + 0x250, reader.base + 0x853EBD0)
        reader.write(modal + 0x260, struct.pack('<2i', -1, 0))
        reader.write(modal + 0x294, b'\x40')
        reader.write(modal + 0x908, struct.pack('<2i', 6, 7))
        reader.poll = Mock(return_value={'remaining': 100})
        return reader, manager, modal

    def test_finds_focused_modal_even_when_active_ui_is_manager(self):
        reader, manager, modal = self.reader()
        state = confirmation(reader)
        self.assertEqual((state['address'], state['locator']), (modal, 0x280))

    def test_refuses_callback_ended_wrong_ids_and_wrong_interface(self):
        for offset, data in [(0x298, struct.pack('<Q', 123)), (0x264, struct.pack('<i', 1)),
                             (0x908, struct.pack('<2i', 1, 7)), (0x250, bytes(8))]:
            reader, _, modal = self.reader()
            reader.write(modal + offset, data)
            with self.assertRaises(SnapshotChanged):
                confirmation(reader)

    def test_refuses_confirmation_not_opened_by_this_task(self):
        executor = object.__new__(FamiliarExecutor)
        executor.check, executor.pending = Mock(), None
        with self.assertRaises(Changed):
            executor.submit('disassemble_confirm', {}, Mock())

    def test_changed_modal_does_not_write(self):
        executor = object.__new__(FamiliarExecutor)
        executor.check = Mock()
        executor.pending = ('disassemble', dict(result={'remaining': 100}))
        executor.reader = Mock()
        with patch('maomao.familiar.background.confirmation', return_value={}), patch(
                'maomao.familiar.background.DialogClient._write_handle') as handle:
            with self.assertRaises(Changed):
                executor.submit('disassemble_confirm', {'remaining': 100}, Mock())
            handle.assert_not_called()

    def test_exact_modal_publishes_result_then_completion_once(self):
        reader, _, modal = self.reader()
        expected = confirmation(reader)
        executor = object.__new__(FamiliarExecutor)
        executor.check, executor.reader = Mock(), reader
        executor.pending = ('disassemble', deepcopy(expected))
        writes = []

        def write(r, handle, address, number):
            writes.append((address, number))
            r.write(address, struct.pack('<i', number))
        with patch('maomao.familiar.background.DialogClient._write_handle', return_value=nullcontext(1)), patch(
                'maomao.familiar.background.DialogClient._write_int', side_effect=write):
            executor.submit('disassemble_confirm', expected['result'], Mock())
        self.assertEqual(writes, [(modal + 0x260, 6), (modal + 0x264, 1)])
        self.assertIsNone(executor.pending)


class MainDispatchTests(unittest.TestCase):
    def environment(self):
        reader = Memory()
        manager, window, app, root, pool, keyboard, allocation = range(0x20000, 0x90000, 0x10000)
        reader.process_identity = (99, 1)
        reader.api = Mock()
        reader.api.VirtualAllocEx.return_value = allocation
        reader.poll = Mock(return_value={'remaining': 100})
        reader.put(reader.base + WINDOW, window)
        reader.put(reader.base + 0x95D4098, manager)
        reader.put(reader.base + INPUT, root)
        reader.put(reader.base + POOL, pool)
        reader.put(manager + 0x288, window + 8)
        reader.put(root + 0x28, keyboard)
        reader.put(keyboard, 0xA0000)
        events = struct.pack('<3Q', 7, 8, 9)
        reader.write(app + 0xE0, events)
        reader.write(root + 0x48, events)
        reader.write(root + 0x1298, struct.pack('<I', 1))
        reader.write(reader.base + 0x610331A, bytes.fromhex('0f84b1000000'))
        executor = object.__new__(FamiliarExecutor)
        executor.reader, executor.window, executor.app = reader, window, app
        executor.check = Mock()
        native = dispatch(reader)
        native.api = reader.api
        native.code_patch, native.restore_active, native.restore_input = None, None, []
        native.local_event = 10
        native.prepare_event = Mock()
        native.replace_code = reader.write
        native.cleanup = Mock(return_value={'cleaned': True})
        foreground, stages = {'pid': 100}, []

        def wake(event):
            stages.append(struct.unpack('<I', reader.read(app + 0x130, 4))[0])
            reader.write(root + QUEUE_STATE, bytes(20))
            return True

        def wait(seconds):
            # Other apps change foreground between down/up; game deactivation can reset +130.
            if seconds == .12:
                foreground['pid'] += 1
                reader.write(app + 0x130, bytes(4))
        reader.api.SetEvent.side_effect = wake
        executor.wait = Mock(side_effect=wait)
        return executor, native, foreground, stages

    def test_switching_desktop_apps_does_not_abort_or_duplicate_stages(self):
        executor, native, foreground, stages = self.environment()
        original = executor.reader.poll()
        expected = {'result': original}
        with patch('maomao.familiar.background.DialogClient._write_handle', return_value=nullcontext(1)), patch(
                'maomao.familiar.background.NativeDispatch', return_value=native), patch(
                'maomao.familiar.background.confirmation', return_value=expected), patch(
                'maomao.familiar.input.foreground_pid', side_effect=lambda **_: foreground['pid']):
            self.assertEqual(executor.open_main({'x': 960, 'y': 672}, original, Mock()), expected)
        reader = executor.reader
        self.assertEqual(foreground['pid'], 103)
        self.assertEqual(stages, [1, 1, 1])
        self.assertEqual(len(native.published_nodes), 3)
        self.assertEqual(reader.read(reader.base + 0x610331A, 6), bytes.fromhex('0f84b1000000'))
        self.assertEqual(reader.read(reader.qword(reader.base + INPUT) + 0x38, 16), bytes(16))
        self.assertEqual(reader.read(executor.app + 0x130, 4), bytes(4))
        native.cleanup.assert_called_once()

    def test_mouse_dispatch_preserves_nonzero_bytes_before_queue(self):
        executor,native,foreground,stages=self.environment()
        r=executor.reader
        root=r.qword(r.base+INPUT)
        prefix=bytes.fromhex('10010201')
        r.write(root+QUEUE,prefix)
        original=r.poll()
        with patch('maomao.familiar.background.DialogClient._write_handle',return_value=nullcontext(1)), patch(
                'maomao.familiar.background.NativeDispatch',return_value=native), patch(
                'maomao.familiar.background.confirmation',return_value={'result':original}), patch(
                'maomao.familiar.input.foreground_pid',return_value=100):
            executor.open_main({'x':960,'y':672},original,Mock())
        self.assertEqual(stages,[1,1,1])
        self.assertEqual(r.read(root+QUEUE,4),prefix)
        self.assertTrue(input_queue_empty(r,root))

    def test_mouse_publication_failure_preserves_adjacent_bytes(self):
        executor,native,foreground,stages=self.environment()
        r=executor.reader
        root=r.qword(r.base+INPUT)
        prefix=bytes.fromhex('10010201')
        r.write(root+QUEUE,prefix)
        def write(address,data):
            if address==root+QUEUE+4 and data==struct.pack('<I',1):
                raise OSError('publication failed')
            r.write(address,data)
        native.write=write
        with patch('maomao.familiar.background.DialogClient._write_handle',return_value=nullcontext(1)), patch(
                'maomao.familiar.background.NativeDispatch',return_value=native), patch(
                'maomao.familiar.input.foreground_pid',return_value=100):
            with self.assertRaisesRegex(OSError,'publication failed'):
                executor.open_main({'x':960,'y':672},r.poll(),Mock())
        self.assertEqual(stages,[])
        self.assertEqual(r.read(root+QUEUE,4),prefix)
        self.assertTrue(input_queue_empty(r,root))

    def test_real_device_change_stops_before_next_stage_and_restores(self):
        executor, native, foreground, stages = self.environment()
        reader = executor.reader
        def change_device(seconds):
            reader.put(reader.qword(reader.base + INPUT) + 0x38, 0xDEADBEEF)
        executor.wait.side_effect = change_device
        with patch('maomao.familiar.background.DialogClient._write_handle', return_value=nullcontext(1)), patch(
                'maomao.familiar.background.NativeDispatch', return_value=native), patch(
                'maomao.familiar.input.foreground_pid', return_value=100):
            with self.assertRaisesRegex(Changed, '输入设备或缓存变化'):
                executor.open_main({'x': 960, 'y': 672}, reader.poll(), Mock())
        self.assertEqual(len(stages), 1)
        self.assertEqual(reader.read(reader.base + 0x610331A, 6), bytes.fromhex('0f84b1000000'))
        self.assertEqual(reader.read(reader.qword(reader.base + INPUT) + 0x38, 16), bytes(16))
        native.cleanup.assert_called_once()


if __name__ == '__main__':
    unittest.main()
