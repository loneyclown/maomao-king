"""One bounded native mouse gesture, with no desktop input or window activation."""
import ctypes
from ctypes import wintypes
import struct
import threading
import time

from ..dialog import DialogClient
from ..chat.native import SnapshotChanged
from ..menu_pointer import MODAL_STACK
from ..windows.desktop import Changed, Cancelled
from ..familiar.input import INPUT, POOL, QUEUE, GameForeground, NativeDispatch, nodes, foreground_pid, input_queue_empty


class BackgroundModalBusy(Changed):
    """A dialog blocked the gesture before any mouse down was sent."""


def geometry(reader):
    reader.checkpoint()
    app = reader.qword(reader.base+0x9863A00)
    hwnd = reader.qword(app+0x18)
    user = ctypes.WinDLL('user32', use_last_error=True)
    user.IsWindow.argtypes = user.IsIconic.argtypes = [wintypes.HWND]
    user.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.GetDpiForWindow.argtypes = [wintypes.HWND]
    rect, pid = wintypes.RECT(), wintypes.DWORD()
    if (not user.IsWindow(hwnd) or user.IsIconic(hwnd) or not user.GetClientRect(hwnd, ctypes.byref(rect))
            or not user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            or pid.value != reader.process_identity[0]):
        raise Changed('后台输入要求同一游戏窗口打开且未最小化')
    return dict(hwnd=hwnd, width=rect.right-rect.left, height=rect.bottom-rect.top,
                dpi=user.GetDpiForWindow(hwnd))

def click(reader, x, y, expected_map, *, destination=None, no_modal=False, reference_size=None):
    r = reader
    before = geometry(r)
    width, height = reference_size or (before['width'], before['height'])
    if type(x) is not int or type(y) is not int or not 0 <= x < width or not 0 <= y < height:
        raise ValueError('后台点击点必须在当前客户区内')
    if reference_size is not None:
        x, y = x*before['width']//width, y*before['height']//height
    root, pool = r.qword(r.base+INPUT), r.qword(r.base+POOL)
    app = r.qword(r.base+0x9863A00)
    devices, events = r.read(root+0x28, 24), r.read(app+0xE0, 24)
    keyboard = struct.unpack_from('<Q', devices)[0]
    cursor = r.read(root+0x978, 8)
    def guard(*, prepared=False, position=True, releasing=False):
        r.checkpoint()
        if not releasing and foreground_pid() == r.process_identity[0]:
            raise GameForeground(r.process_identity[0], '请先切换到其他软件，后台点击要求游戏位于后台')
        if ((not releasing and geometry(r) != before) or r.qword(r.base+0x9863A00) != app
                or r.qword(app+0x18) != before['hwnd']):
            raise Changed('后台点击期间窗口或尺寸变化')
        if (r.qword(r.base+INPUT) != root or r.qword(r.base+POOL) != pool
                or r.read(app+0xE0, 24) != events or r.read(root+0x48, 24) != events
                or r.read(root+0x28, 24) != (devices[:16]+struct.pack('<Q', keyboard) if prepared else devices)):
            raise Changed('后台点击输入对象或设备变化')
        if position and r.position()['map_id'] != expected_map:
            raise Changed('后台点击前地图不符')
        if no_modal and not releasing and r.qword(r.base+MODAL_STACK):
            raise BackgroundModalBusy('游戏对话已打开，未发送点击按下')
    deadline = time.monotonic()+1
    while True:
        try:
            guard()
            break
        except SnapshotChanged:
            if time.monotonic() >= deadline:
                raise
            time.sleep(.03)
    if not keyboard or devices[8:] != bytes(16):
        raise Changed('后台鼠标设备布局与已验证配置不符')
    if not input_queue_empty(r, root):
        raise Changed('后台鼠标队列正在使用，未发送点击')
    original_stop = r.stop
    try:
        with DialogClient._write_handle(r) as handle:
            d = NativeDispatch(r, handle)
            allocation = None
            try:
                d.prepare_event(struct.unpack_from('<Q', events, 16)[0])
                allocation = r.api.VirtualAllocEx(handle, None, 4096, 0x3000, 4)
                if not allocation:
                    raise OSError('无法分配后台鼠标消息')
                d.write(allocation, nodes(allocation, r.base, x, y))
                with d.paused():
                    guard()
                    if not input_queue_empty(r, root) or r.read(pool+0x18, 12) != bytes(12):
                        raise Changed('后台鼠标队列或节点池正在使用，未发送点击')
                    d.patch_dispatch()
                    d.restore_input = [(root+0x978, cursor), (root+0x38, bytes(8))]
                    d.write(root+0x978, struct.pack('<2i', x, y))
                    d.write(root+0x38, struct.pack('<Q', keyboard))
                    d.restore_active = app+0x130
                    d.write(app+0x130, struct.pack('<I', 1))
                # Complete this one gesture's release before honoring cancellation.
                r.stop = threading.Event()
                for stage in range(3):
                    with d.paused():
                        guard(prepared=True, position=stage < 2, releasing=stage == 2)
                        if not input_queue_empty(r, root) or r.read(pool+0x18, 12) != bytes(12):
                            raise Changed('后台鼠标队列未清空，不重发')
                        node = allocation+stage*64
                        d.published_nodes.add(node)
                        d.write(root+QUEUE+8, struct.pack('<2Q', node+0x28, node+0x28))
                        d.write(root+QUEUE+4, struct.pack('<I', 1))
                    if not r.api.SetEvent(d.local_event):
                        raise OSError('后台鼠标消息未唤醒，不重发')
                    deadline = time.monotonic()+1
                    while r.read(root+QUEUE+4, 4) != bytes(4):
                        if time.monotonic() >= deadline:
                            raise TimeoutError('后台鼠标消息未消费，不重发')
                        time.sleep(.005)
                    time.sleep(.12)
            finally:
                owner_changed = r.qword(r.base+INPUT) != root or r.qword(r.base+POOL) != pool
                app_changed = r.qword(r.base+0x9863A00) != app
                try:
                    if owner_changed or app_changed:
                        d.restore_input.clear()
                        if app_changed:
                            d.restore_active = None
                        raise Changed('输入对象已更换，禁止恢复旧鼠标设备')
                finally:
                    try:
                        d.restore_activity()
                    finally:
                        try:
                            if allocation and not owner_changed:
                                if d.published_nodes:
                                    if not d.cleanup(root, pool, allocation)['cleaned']:
                                        raise RuntimeError('后台鼠标节点未恢复，停止后续任务')
                                elif not r.api.VirtualFreeEx(handle, allocation, 0, 0x8000):
                                    raise OSError('后台鼠标数据未释放')
                        finally:
                            if d.local_event:
                                r.api.CloseHandle(d.local_event)
                            r.api.CloseHandle(d.suspend_handle)
    finally:
        r.stop = original_stop
    if original_stop.is_set():
        raise Cancelled()
    if foreground_pid() == r.process_identity[0]:
        raise GameForeground(r.process_identity[0], '游戏被切回前台，已完成本次鼠标抬起并停止后续输入')
    deadline = time.monotonic()+2
    while True:
        try:
            current = r.position()['map_id']
            break
        except SnapshotChanged:
            if time.monotonic() >= deadline:
                raise
            time.sleep(.03)
    if current not in (expected_map, destination):
        raise Changed(f'后台点击后出现非预期地图 {current}')
