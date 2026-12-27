"""Background familiar operations; observations remain in the read-only reader."""
import ctypes
from ctypes import wintypes
import struct
import time

from ..chat.native import SnapshotChanged
from ..dialog import DialogClient
from ..windows.desktop import Cancelled, Changed
from .input import INPUT, POOL, QUEUE, QUEUE_STATE, NativeDispatch, nodes, input_queue_empty
from .native import WINDOW


def confirmation(reader):
    manager = reader.qword(reader.base + 0x95D4098)
    candidates = {}
    for offset in (0x280, 0x288):
        pointer = reader.qword(manager + offset)
        if pointer >= 0x10008 and reader.qword(pointer - 8) == reader.base + 0x853E8E8:
            candidates.setdefault(pointer - 8, offset)
    if len(candidates) != 1:
        raise SnapshotChanged('等待唯一的怪怪确认框')
    address, locator = next(iter(candidates.items()))
    raw = reader.read(address, 0x928)
    if (struct.unpack_from('<Q', raw)[0] != reader.base + 0x853E8E8
            or struct.unpack_from('<Q', raw, 0x250)[0] != reader.base + 0x853EBD0
            or struct.unpack_from('<2i', raw, 0x260) != (-1, 0)
            or struct.unpack_from('<2i', raw, 0x908) != (6, 7)
            or not raw[0x294] & 0x40 or struct.unpack_from('<Q', raw, 0x298)[0]):
        raise SnapshotChanged('怪怪确认框结构、回调或提交状态不符，禁止提交')
    state = dict(manager=manager, locator=locator, address=address,
                 modal=raw[0x250:0x2A0], result=reader.poll())
    if reader.qword(manager + locator) != address + 8:
        raise SnapshotChanged('怪怪确认框已变化')
    return state


class FamiliarExecutor:
    window_rva = WINDOW
    result_offset = 0x260
    modal_size = 0x50

    def confirmation(self):
        return confirmation(self.reader)

    def observe(self, read):
        return read()

    def input_ready(self, manager):
        return self.reader.qword(manager + 0x288) == self.window + 8

    def __init__(self, reader, config):
        self.reader, self.config = reader, config
        self.window = reader.qword(reader.base + self.window_rva)
        self.app = reader.qword(reader.base + 0x9863A00)
        self.hwnd = reader.qword(self.app + 0x18)
        self.expected = (self.hwnd, *reader.process_identity)
        self.user = ctypes.WinDLL('user32', use_last_error=True)
        self.user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        self.user.IsWindow.argtypes = self.user.IsIconic.argtypes = [wintypes.HWND]
        self.user.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        self.user.GetDpiForWindow.argtypes = [wintypes.HWND]
        self.pending = None
        self.check()

    def check(self):
        r = self.reader
        r.checkpoint()
        pid = wintypes.DWORD()
        rect = wintypes.RECT()
        if (not self.user.IsWindow(self.hwnd) or self.user.IsIconic(self.hwnd)
                or not self.user.GetWindowThreadProcessId(self.hwnd, ctypes.byref(pid))
                or pid.value != r.process_identity[0]
                or not self.user.GetClientRect(self.hwnd, ctypes.byref(rect))
                or r.qword(r.base + self.window_rva) != self.window
                or r.qword(r.base + 0x9863A00) != self.app
                or r.qword(self.app + 0x18) != self.hwnd):
            raise Changed('怪怪窗口已关闭、更换或最小化，已停止')
        baseline = self.config['baseline']
        if baseline is not None and (rect.right - rect.left, rect.bottom - rect.top, self.user.GetDpiForWindow(self.hwnd)) != (
                baseline['width'], baseline['height'], baseline['dpi']):
            raise Changed('怪怪客户区尺寸或DPI改变，请重新校准两个主按钮')

    def wait(self, seconds):
        if self.reader.stop.wait(seconds):
            raise Cancelled()
        self.check()

    def submit(self, key, original, guard, *, before_commit=None):
        self.check()
        guard()
        if key in ('disassemble', 'open'):
            if self.pending is not None:
                raise Changed('上一次怪怪确认尚未处理，禁止再次触发')
            self.pending = (key, self.open_main(self.config['points'][key], original, guard))
            return
        if key not in ('disassemble_confirm', 'open_confirm') or not self.pending:
            raise Changed('没有由本任务打开的怪怪确认框，禁止提交')
        phase, expected = self.pending
        if key != phase + '_confirm' or expected['result'] != original or self.observe(self.confirmation) != expected:
            raise Changed('怪怪确认框或卡片结果已变化，禁止提交')
        guard()
        if before_commit is not None:
            before_commit()
        r = self.reader
        with DialogClient._write_handle(r) as handle:
            if self.observe(self.confirmation) != expected:
                raise Changed('写入前怪怪确认框已变化')
            DialogClient._write_int(r, handle, expected['address'] + self.result_offset, 6)
            # Only the calibrated return field may change before publishing completion.
            raw = bytearray(expected['modal'])
            struct.pack_into('<i', raw, self.result_offset - 0x250, 6)
            current_result = self.observe(r.poll)
            if (current_result != original
                    or r.read(expected['address'] + 0x250, self.modal_size) != bytes(raw)
                    or r.qword(expected['manager'] + expected['locator']) != expected['address'] + 8):
                raise Changed('怪怪确认状态变化；未提交结束标记，不自动重试')
            DialogClient._write_int(r, handle, expected['address'] + self.result_offset + 4, 1)
        self.pending = None

    def open_main(self, point, original, guard):
        r = self.reader
        manager = r.qword(r.base + 0x95D4098)
        input_root, pool = r.qword(r.base + INPUT), r.qword(r.base + POOL)
        events, active = r.read(self.app + 0xE0, 24), r.read(self.app + 0x130, 4)
        keyboard = r.qword(input_root + 0x28)
        device, cursor = r.read(input_root + 0x38, 16), r.read(input_root + 0x978, 8)
        joystick = r.read(input_root + 0x1298, 4)
        if (not self.input_ready(manager)
                or events != r.read(input_root + 0x48, 24)
                or struct.unpack('<I', active)[0] not in (0, 1)
                or not keyboard or device != bytes(16)
                or struct.unpack('<I', joystick)[0] not in (0, 1)
                or not input_queue_empty(r, input_root)):
            raise Changed('怪怪输入环境与已校准结构不同，未发送消息')
        r.read(r.qword(keyboard), 24)
        with DialogClient._write_handle(r) as handle:
            dispatch = NativeDispatch(r, handle)
            allocation = None
            try:
                dispatch.prepare_event(struct.unpack_from('<Q', events, 16)[0])
                allocation = r.api.VirtualAllocEx(handle, None, 4096, 0x3000, 4)
                if not allocation:
                    raise OSError('无法分配怪怪消息数据')
                dispatch.write(allocation, nodes(allocation, r.base, point['x'], point['y']))
                with dispatch.paused():
                    guard()
                    if (r.poll() != original or not self.input_ready(manager)
                            or not input_queue_empty(r, input_root)
                            or r.read(pool + 0x18, 12) != bytes(12)
                            or r.read(self.app + 0xE0, 24) != events
                            or struct.unpack('<I', r.read(self.app + 0x130, 4))[0] not in (0, 1)
                            or r.read(input_root + 0x38, 16) != device
                            or r.qword(input_root + 0x28) != keyboard
                            or r.read(input_root + 0x1298, 4) != joystick):
                        raise Changed('怪怪消息投递前环境变化，已停止')
                    dispatch.patch_dispatch()
                    dispatch.restore_input = [(input_root + 0x978, cursor), (input_root + 0x38, bytes(8))]
                    dispatch.write(input_root + 0x978, struct.pack('<2i', point['x'], point['y']))
                    dispatch.write(input_root + 0x38, struct.pack('<Q', keyboard))
                    dispatch.restore_active = self.app + 0x130
                    dispatch.write(dispatch.restore_active, struct.pack('<I', 1))
                for stage in range(3):
                    self.check()
                    node = allocation + stage * 64
                    with dispatch.paused():
                        guard()
                        if (not input_queue_empty(r, input_root)
                                or not self.input_ready(manager) or r.poll() != original):
                            raise Changed('怪怪消息队列或结果变化，已停止')
                        activity = r.read(self.app + 0x130, 4)
                        if (r.qword(r.base + INPUT) != input_root
                                or r.read(self.app + 0xE0, 24) != events
                                or r.read(input_root + 0x38, 16) != struct.pack('<2Q', keyboard, 0)
                                or r.qword(input_root + 0x28) != keyboard
                                or r.read(input_root + 0x978, 8) != struct.pack('<2i', point['x'], point['y'])
                                or r.read(input_root + 0x1298, 4) != joystick
                                or struct.unpack('<I', activity)[0] not in (0, 1)):
                            raise Changed('怪怪输入设备或缓存变化，已停止')
                        # Desktop focus is irrelevant; a deactivation may reset the native pump flag.
                        if activity == bytes(4):
                            dispatch.write(self.app + 0x130, struct.pack('<I', 1))
                        dispatch.published_nodes.add(node)
                        try:
                            dispatch.write(input_root + QUEUE + 8, struct.pack('<2Q', node + 0x28, node + 0x28))
                            dispatch.write(input_root + QUEUE + 4, struct.pack('<I', 1))
                        except BaseException:
                            dispatch.write(input_root + QUEUE_STATE, bytes(20))
                            dispatch.published_nodes.discard(node)
                            raise
                    if not r.api.SetEvent(dispatch.local_event):
                        raise OSError('无法唤醒怪怪输入事件')
                    deadline = time.monotonic() + 1
                    while r.read(input_root + QUEUE + 4, 4) != bytes(4):
                        if time.monotonic() >= deadline:
                            raise TimeoutError('怪怪消息未消费，停止且不重复发送')
                        self.wait(.005)
                    self.wait(.12)
            finally:
                try:
                    dispatch.restore_activity()
                finally:
                    try:
                        if allocation:
                            if dispatch.published_nodes:
                                if not dispatch.cleanup(input_root, pool, allocation)['cleaned']:
                                    raise RuntimeError('怪怪消息数据归属未恢复，已停止；请重启游戏后重试')
                            elif not r.api.VirtualFreeEx(handle, allocation, 0, 0x8000):
                                raise OSError('无法释放未投递的怪怪数据')
                    finally:
                        if dispatch.local_event:
                            r.api.CloseHandle(dispatch.local_event)
                        r.api.CloseHandle(dispatch.suspend_handle)
        deadline, previous = time.monotonic() + 3, None
        while time.monotonic() < deadline:
            guard()
            try:
                current = self.confirmation()
            except SnapshotChanged:
                previous = None
            else:
                if current == previous and current['result'] == original:
                    return current
                previous = current
            self.wait(.1)
        raise TimeoutError('主按钮未打开可验证的怪怪确认框，已停止且不重试')
