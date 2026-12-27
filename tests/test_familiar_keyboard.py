"""Background space delivery, bounded cancellation and restoration without a client."""
from contextlib import nullcontext
import struct
import threading
import unittest
from unittest.mock import Mock, patch

from maomao.familiar.input import INPUT, QUEUE, input_queue_empty
from maomao.familiar.keyboard import open_space
from maomao.windows.desktop import Cancelled, Changed
from maomao.chat.native import SnapshotChanged
from tests import test_familiar_background as background_fixture


class KeyboardTests(unittest.TestCase):
    def test_keyboard_dispatch_preserves_nonzero_bytes_before_queue(self):
        executor,native,foreground,stages=self.environment()
        r=executor.reader
        root=r.qword(r.base+INPUT)
        prefix=bytes.fromhex('10010201')
        r.write(root+QUEUE,prefix)
        self.execute(executor,native,foreground,Mock())
        self.assertEqual(stages,[1,1])
        self.assertEqual(r.read(root+QUEUE,4),prefix)
        self.assertTrue(input_queue_empty(r,root))

    def test_keyboard_publication_failure_preserves_adjacent_bytes(self):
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
        with self.assertRaisesRegex(OSError,'publication failed'):
            self.execute(executor,native,foreground,Mock())
        self.assertEqual(stages,[])
        self.assertEqual(r.read(root+QUEUE,4),prefix)
        self.assertTrue(input_queue_empty(r,root))
    def test_snapshot_race_resumes_before_read_retry_and_never_resends_key(self):
        for fail_at in (4,5):
            with self.subTest(fail_at=fail_at):
                executor,native,foreground,stages=self.environment()
                r=executor.reader
                original=r.poll.return_value
                calls={'count':0,'paused':False}
                def sample():
                    calls['count']+=1
                    if calls['count']==fail_at:
                        raise SnapshotChanged('萌兽方块物品编号正在更新')
                    return original
                r.poll.side_effect=sample
                native.nt.NtSuspendProcess.side_effect=lambda _:calls.update(paused=True) or 0
                native.nt.NtResumeProcess.side_effect=lambda _:calls.update(paused=False) or 0
                wait=executor.wait.side_effect
                def waiting(seconds):
                    self.assertFalse(calls['paused'],'读取重试不能睡眠时仍暂停游戏')
                    wait(seconds)
                executor.wait.side_effect=waiting
                self.execute(executor,native,foreground,Mock())
                self.assertEqual(stages,[1,1])
                self.assertIn((.02,),[c.args for c in executor.wait.call_args_list])
                self.assertEqual(r.read(r.base+0x610331A,6),bytes.fromhex('0f84b1000000'))

    def environment(self):
        executor, native, foreground, stages = background_fixture.MainDispatchTests().environment()
        reader = executor.reader
        reader.stop = threading.Event()
        def checkpoint():
            if reader.stop.is_set():
                raise Cancelled()
        reader.checkpoint = checkpoint
        root = reader.qword(reader.base + INPUT)
        reader.write(root + 0xE4, struct.pack('<I', 0x39))
        executor.input_ready = Mock(return_value=True)
        executor.input_blocker = Mock(return_value=None)
        executor.confirmation = Mock(return_value={'result': reader.poll()})
        return executor, native, foreground, stages

    def execute(self, executor, native, foreground, guard):
        with patch('maomao.familiar.keyboard.DialogClient._write_handle', return_value=nullcontext(1)), patch(
                'maomao.familiar.keyboard.NativeDispatch', return_value=native), patch(
                'maomao.familiar.input.foreground_pid', side_effect=lambda **_: foreground['pid']):
            return open_space(executor, executor.reader.poll(), guard)

    def test_space_uses_two_key_events_and_does_not_change_mouse_or_stop(self):
        executor, native, foreground, stages = self.environment()
        r = executor.reader
        root = r.qword(r.base + INPUT)
        before = (r.read(root + 0x28, 24), r.read(root + 0x978, 8))
        stop = r.stop
        result = self.execute(executor, native, foreground, Mock())
        allocation = r.api.VirtualAllocEx.return_value
        self.assertEqual(struct.unpack_from('<I4xQQ', r.read(allocation,128),0x28),(0x100,0x20,0x390000))
        self.assertEqual(struct.unpack_from('<I4xQQ', r.read(allocation,128),0x68),(0x100,0x20,0x80390000))
        self.assertEqual(result['result'],r.poll())
        self.assertEqual(stages,[1,1])
        self.assertIs(r.stop,stop)
        self.assertEqual((r.read(root+0x28,24),r.read(root+0x978,8)),before)
        self.assertEqual(r.read(r.base+0x610331A,6),bytes.fromhex('0f84b1000000'))
        native.cleanup.assert_called_once()

    def test_cancel_after_down_finishes_release_then_raises_before_confirmation(self):
        executor, native, foreground, stages = self.environment()
        r = executor.reader
        original_stop = r.stop
        wake = r.api.SetEvent.side_effect
        def cancel(event):
            result = wake(event)
            if len(stages)==1:
                original_stop.set()
            return result
        r.api.SetEvent.side_effect = cancel
        with self.assertRaises(Cancelled):
            self.execute(executor,native,foreground,Mock())
        self.assertEqual(stages,[1,1])
        self.assertIs(r.stop,original_stop)
        self.assertTrue(r.stop.is_set())
        executor.confirmation.assert_not_called()
        native.cleanup.assert_called_once()
        self.assertEqual(r.read(r.base+0x610331A,6),bytes.fromhex('0f84b1000000'))

    def test_real_device_change_restores_and_never_resends_down(self):
        executor,native,foreground,stages=self.environment()
        r=executor.reader
        original_stop=r.stop
        root=r.qword(r.base+INPUT)
        executor.wait.side_effect=lambda seconds:r.put(root+0x38,0xDEADBEEF)
        with self.assertRaises(Changed):
            self.execute(executor,native,foreground,Mock())
        self.assertEqual(len(stages),1)
        self.assertIs(r.stop,original_stop)
        native.cleanup.assert_called_once()
        self.assertEqual(r.read(r.base+0x610331A,6),bytes.fromhex('0f84b1000000'))

    def test_space_that_never_releases_times_out_before_allocating(self):
        executor,native,foreground,stages=self.environment()
        r=executor.reader
        r.write(r.qword(r.base+INPUT)+0x884,b'\x40')
        with patch('maomao.familiar.keyboard.time.monotonic', side_effect=[0, 59, 60]), patch(
                'maomao.familiar.keyboard.event'):
            with self.assertRaisesRegex(Changed, '60秒超时.*空格状态未释放.*40.*尚未发送下一次空格'):
                self.execute(executor,native,foreground,Mock())
        executor.wait.assert_called_once_with(.05)
        self.assertEqual(stages,[])
        r.api.VirtualAllocEx.assert_not_called()

    def test_transient_unreleased_space_waits_and_sends_only_once(self):
        executor, native, foreground, stages = self.environment()
        r = executor.reader
        space = r.qword(r.base + INPUT) + 0x884
        r.write(space, b'\x40')
        elapsed = 0
        wait = executor.wait.side_effect

        def waiting(seconds):
            nonlocal elapsed
            if seconds == .05:
                r.api.VirtualAllocEx.assert_not_called()
                self.assertEqual(stages, [])
                elapsed += 4
                if elapsed == 8:
                    r.write(space, b'\0')
            wait(seconds)

        executor.wait.side_effect = waiting
        guard = Mock()
        with patch('maomao.familiar.keyboard.time.monotonic', side_effect=lambda: elapsed), patch(
                'maomao.familiar.keyboard.event') as log:
            self.execute(executor, native, foreground, guard)
        self.assertEqual(stages, [1, 1])
        r.api.VirtualAllocEx.assert_called_once()
        self.assertEqual(guard.call_count, 6)
        self.assertIn('空格状态未释放（读值 40）', log.call_args_list[0].args[0])
        self.assertIn('已恢复', log.call_args_list[1].args[0])

    def test_can_cancel_while_waiting_for_space_release(self):
        executor, native, foreground, stages = self.environment()
        r = executor.reader
        r.write(r.qword(r.base + INPUT) + 0x884, b'\x39')
        executor.wait.side_effect = Cancelled
        with self.assertRaises(Cancelled):
            self.execute(executor, native, foreground, Mock())
        executor.wait.assert_called_once_with(.05)
        self.assertEqual(stages, [])
        r.api.VirtualAllocEx.assert_not_called()

    def test_space_residue_is_preserved_and_active_or_held_space_is_rejected(self):
        for device, pressed in ((0, False), (1, False), (0, True)):
            with self.subTest(device=device, pressed=pressed):
                executor, native, foreground, stages = self.environment()
                r = executor.reader
                root = r.qword(r.base + INPUT)
                r.put(root + 0x30, device)
                table = bytes.fromhex('0e000000c0e60bf7') * 32
                r.write(root + 0x864, table)
                executor.user = Mock()
                executor.user.GetAsyncKeyState.return_value = 0x8000 if pressed else 0
                if device or pressed:
                    with patch('maomao.familiar.keyboard.time.monotonic', side_effect=[0, 60]):
                        with self.assertRaisesRegex(Changed, '空格状态未释放'):
                            self.execute(executor, native, foreground, Mock())
                    self.assertEqual(stages, [])
                    r.api.VirtualAllocEx.assert_not_called()
                else:
                    self.execute(executor, native, foreground, Mock())
                    self.assertEqual(stages, [1, 1])
                self.assertEqual(r.read(root + 0x864, 256), table)

    def test_transient_focus_is_waited_out_before_any_input(self):
        executor,native,foreground,stages=self.environment()
        executor.input_blocker.side_effect=['游戏内键盘焦点不在怪怪主面板'] * 2 + [None]
        elapsed = 0
        wait = executor.wait.side_effect

        def waiting(seconds):
            nonlocal elapsed
            if elapsed < 20:
                executor.reader.api.VirtualAllocEx.assert_not_called()
                elapsed += 10
            wait(seconds)

        executor.wait.side_effect = waiting
        with patch('maomao.familiar.keyboard.time.monotonic', side_effect=lambda: elapsed), patch(
                'maomao.familiar.keyboard.event') as log:
            self.execute(executor,native,foreground,Mock())
        self.assertEqual(stages,[1,1])
        self.assertEqual(executor.wait.call_args_list[0].args,(.05,))
        self.assertIn('游戏内键盘焦点', log.call_args_list[0].args[0])
        self.assertIn('已恢复', log.call_args_list[1].args[0])

    def test_modal_timeout_never_allocates_or_sends(self):
        executor,native,foreground,stages=self.environment()
        executor.input_blocker.return_value='游戏内仍有模态框'
        with patch('maomao.familiar.keyboard.time.monotonic',side_effect=[0,59,60]):
            with self.assertRaisesRegex(Changed,'60秒超时.*模态框.*尚未发送下一次空格'):
                self.execute(executor,native,foreground,Mock())
        executor.wait.assert_called_once_with(.05)
        self.assertEqual(stages,[])
        executor.reader.api.VirtualAllocEx.assert_not_called()

    def test_cube_executor_routes_main_to_space_without_point(self):
        from maomao.familiar.cube import CubeExecutor
        e=object.__new__(CubeExecutor)
        original={'remaining':100}
        guard=Mock()
        with patch('maomao.familiar.keyboard.open_space',return_value={'result':original}) as tap:
            self.assertEqual(e.open_main(None,original,guard),{'result':original})
        tap.assert_called_once_with(e,original,guard)
