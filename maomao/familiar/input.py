"""Verified client's bounded native mouse dispatch, restored after every button."""
import ctypes
from ctypes import wintypes
from contextlib import contextmanager
import struct
import time

from ..windows.desktop import Changed

# shortcut: these data layouts and six instruction bytes are specific to the verified client.
INPUT = 0x98E4A30
POOL = 0x9A0ACF0
QUEUE = 0x9E8
QUEUE_STATE = QUEUE + 4  # Count, head, and tail; the preceding four bytes are not queue state.
NODE_SIZE = 0x40


def input_queue_empty(reader, root):
    return reader.read(root + QUEUE_STATE, 20) == bytes(20)


class ForegroundUnavailable(Changed):
    """The requested foreground/background relationship cannot be confirmed."""


class GameForeground(ForegroundUnavailable):
    def __init__(self, pid, message='游戏当前位于前台'):
        super().__init__(message)
        self.pid = pid


def foreground_pid(*, allow_empty=False):
    api = ctypes.WinDLL('user32', use_last_error=True)
    api.GetForegroundWindow.restype = wintypes.HWND
    api.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    pid = wintypes.DWORD()
    hwnd = api.GetForegroundWindow()
    if not hwnd and allow_empty:
        return 0
    if not hwnd or not api.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)) or not pid.value:
        raise ForegroundUnavailable('暂时无法核对前台进程，已暂停输入')
    return pid.value


def nodes(base, module, x, y):
    if not 0 <= x <= 32767 or not 0 <= y <= 32767:
        raise ValueError('Invalid client coordinates')
    raw = bytearray(NODE_SIZE * 3)
    for i, (message, keys) in enumerate(((0x200, 0), (0x201, 1), (0x202, 0))):
        offset = i * NODE_SIZE
        struct.pack_into('<5Q', raw, offset, module + 0x82C79D0,
                         0, 0,
                         0, module + 0x82C79D8)
        struct.pack_into('<I4xQQ', raw, offset + 0x28, message, keys, x | (y << 16))
    return bytes(raw)


def key_nodes(base, module, key, scan):
    """Two internal 0x100 events; release is encoded in bit31, not message 0x101."""
    if type(key) is not int or type(scan) is not int or not 1 <= key <= 255 or not 1 <= scan <= 255:
        raise ValueError('Invalid native key or scan code')
    # shortcut: unmodified taps only; combinations and held-key state need separate calibration.
    parameter = ((scan | ((scan & 0x80) << 1)) & 0xFF7F) << 16
    raw = bytearray(nodes(base, module, 0, 0)[:NODE_SIZE * 2])
    for stage in range(2):
        struct.pack_into('<I4xQQ', raw, stage * NODE_SIZE + 0x28,
                         0x100, key, parameter | (stage << 31))
    return bytes(raw)


class NativeDispatch:
    def __init__(self, reader, write_handle):
        self.r, self.handle = reader, write_handle
        self.api = reader.api
        self.api.VirtualAllocEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD, wintypes.DWORD]
        self.api.VirtualAllocEx.restype = ctypes.c_void_p
        self.api.VirtualFreeEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD]
        self.nt = ctypes.WinDLL('ntdll')
        for name in ('NtSuspendProcess', 'NtResumeProcess'):
            function = getattr(self.nt, name)
            function.argtypes = [ctypes.c_void_p]
            function.restype = wintypes.LONG
        self.suspend_handle = self.api.OpenProcess(0x1840, False, reader.process_identity[0])
        if not self.suspend_handle:
            raise OSError('Cannot open process suspend/query handle')
        creation = []
        for handle in (reader.handle, self.suspend_handle):
            values = [wintypes.FILETIME() for _ in range(4)]
            if not self.api.GetProcessTimes(handle, *(ctypes.byref(v) for v in values)):
                self.api.CloseHandle(self.suspend_handle)
                raise OSError('Cannot validate suspension handle identity')
            creation.append((values[0].dwHighDateTime, values[0].dwLowDateTime))
        if creation[0] != creation[1]:
            self.api.CloseHandle(self.suspend_handle)
            raise RuntimeError('Suspension handle process changed')
        self.pauses = []
        self.local_event = None
        self.restore_active = None
        self.restore_input = []
        self.published_nodes = set()
        self.code_patch = None

    def patch_dispatch(self):
        address = self.r.base + 0x610331A
        original = bytes.fromhex('0f84b1000000')
        if self.r.read(address, 6) != original:
            raise RuntimeError('Dispatch branch differs from calibrated instruction')
        self.code_patch = (address, original)
        self.replace_code(address, bytes.fromhex('909090909090'))

    def replace_code(self, address, raw):
        self.api.VirtualProtectEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                                              wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        self.api.FlushInstructionCache.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
        previous = wintypes.DWORD()
        if not self.api.VirtualProtectEx(self.handle, address, len(raw), 0x40, ctypes.byref(previous)):
            raise OSError('Cannot temporarily unlock dispatch instruction')
        try:
            self.write(address, raw)
            if self.r.read(address, len(raw)) != raw:
                raise RuntimeError('Dispatch instruction verification failed')
            if not self.api.FlushInstructionCache(self.handle, address, len(raw)):
                raise OSError('Cannot flush dispatch instruction cache')
        finally:
            ignored = wintypes.DWORD()
            if not self.api.VirtualProtectEx(self.handle, address, len(raw), previous.value, ctypes.byref(ignored)):
                raise OSError('Cannot restore dispatch page protection')

    def prepare_event(self, remote_event):
        self.api.GetCurrentProcess.restype = ctypes.c_void_p
        self.api.DuplicateHandle.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                            ctypes.POINTER(ctypes.c_void_p), wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        self.api.SetEvent.argtypes = [ctypes.c_void_p]
        duplicate = ctypes.c_void_p()
        if not self.api.DuplicateHandle(self.suspend_handle, remote_event, self.api.GetCurrentProcess(),
                                        ctypes.byref(duplicate), 0, False, 2):
            raise OSError('Cannot duplicate native input event')
        self.local_event = duplicate.value

    def restore_activity(self):
        if self.restore_active is not None or self.restore_input or self.code_patch:
            errors = []
            with self.paused():
                if self.code_patch:
                    try:
                        self.replace_code(*self.code_patch)
                        self.code_patch = None
                    except Exception as error:
                        errors.append(error)
                for address, raw in reversed(self.restore_input):
                    try:
                        self.write(address, raw)
                    except Exception as error:
                        errors.append(error)
                if self.restore_active is not None:
                    try:
                        active = foreground_pid(allow_empty=True) == self.r.process_identity[0]
                        self.write(self.restore_active, struct.pack('<i', active))
                    except Exception as error:
                        errors.append(error)
            self.restore_input = []
            self.restore_active = None
            if errors:
                raise RuntimeError('怪怪临时输入状态未完全恢复，请重启游戏：' + str(errors[0])) from errors[0]

    @contextmanager
    def paused(self):
        start = time.monotonic()
        status = self.nt.NtSuspendProcess(self.suspend_handle)
        if status < 0:
            raise OSError('Cannot suspend process: ' + hex(status & 0xFFFFFFFF))
        try:
            yield
        finally:
            status = self.nt.NtResumeProcess(self.suspend_handle)
            self.pauses.append(time.monotonic() - start)
            if status < 0:
                raise OSError('PROCESS RESUME FAILED: ' + hex(status & 0xFFFFFFFF))

    def write(self, address, raw):
        buffer = ctypes.create_string_buffer(raw, len(raw))
        count = ctypes.c_size_t()
        if (not self.api.WriteProcessMemory(self.handle, address, buffer, len(raw), ctypes.byref(count))
                or count.value != len(raw)):
            raise OSError('Incomplete write; no retry')

    def cleanup(self, input_root, pool, allocation):
        owned = self.published_nodes
        for attempt in range(30):
            if attempt:
                time.sleep(.01)
            with self.paused():
                if self.r.read(pool + 0x18, 12) != bytes(12):
                    continue
                count, head, tail = struct.unpack('<IQQ', self.r.read(input_root + QUEUE_STATE, 20))
                pending, cursor = [], head
                while cursor and len(pending) < 100:
                    pending.append(cursor - 0x28)
                    next_node = self.r.qword(cursor - 0x20)
                    cursor = next_node + 0x28 if next_node else 0
                if len(pending) != count or cursor or any(n not in owned for n in pending):
                    continue
                free, cursor = [], self.r.qword(pool + 0x28)
                while cursor and cursor not in free and len(free) < 4096:
                    free.append(cursor)
                    cursor = self.r.qword(cursor)
                if cursor or owned - (set(pending) | set(free)):
                    continue
                retained = [node for node in free if node not in owned]
                links = [(pool + 0x28, retained[0] if retained else 0)]
                links += [(node, retained[i + 1] if i + 1 < len(retained) else 0)
                          for i, node in enumerate(retained)]
                for address, value in links:
                    if self.r.qword(address) != value:
                        self.write(address, struct.pack('<Q', value))
                if pending:
                    self.write(input_root + QUEUE_STATE, bytes(20))
                if not self.api.VirtualFreeEx(self.handle, allocation, 0, 0x8000):
                    raise OSError('Could not release detached data allocation')
                return dict(cleaned=True, withdrawn=len(pending))
        return dict(cleaned=False, retained_data_allocation=hex(allocation), reason='Node ownership not fully recovered; allocation left mapped')

