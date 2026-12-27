"""Read the verified x64 client's chat vectors without injection."""
import ctypes
from ctypes import wintypes
import hashlib
from pathlib import Path
import struct
import time

import numpy as np
import psutil

from ..windows.desktop import Cancelled
from ..windows.process import running_processes


# shortcut: 仅适配已验证的客户端，更新游戏后须重新定位结构并更新签名。
CLIENT_SHA256 = "4362d987983cdb1867fdef5eddb652fab73d6b258b77b17b835f404ffa9d5e1f"
MESSAGE_VTABLE = 0x8240558
MANAGER_VTABLE = 0x8240BA8
CANVAS_SHA256 = "aeec105e1c996b193673b871aaa3aafa1dd8ea964dcad98b08632a9ac7a1ddfc"


class GameUnavailable(RuntimeError):
    pass


class SnapshotChanged(RuntimeError):
    pass


class MemoryInfo(ctypes.Structure):
    _fields_ = [("base", ctypes.c_void_p), ("allocation", ctypes.c_void_p),
                ("allocation_protect", wintypes.DWORD), ("partition", wintypes.WORD),
                ("size", ctypes.c_size_t), ("state", wintypes.DWORD),
                ("protect", wintypes.DWORD), ("kind", wintypes.DWORD)]


def vector_bounds(raw):
    begin, end, capacity = struct.unpack("<QQQ", raw)
    if not begin and not end and not capacity:
        return begin, end
    if (not 0x10000 <= begin <= end <= capacity < 0x800000000000
            or begin % 8 or (end - begin) % 16 or (capacity - begin) % 16
            or capacity - begin > 320000):
        raise SnapshotChanged("聊天数组正在更新")
    return begin, end


class ChatReader:
    def __init__(self, game_exe, stop):
        self.stop = stop
        self.handle = None
        self._font_vtable = None
        self.managers = {}
        self.next_discovery = 0
        matches = running_processes(game_exe)
        if not matches:
            raise GameUnavailable("等待所选游戏启动")
        if len(matches) != 1:
            raise ValueError("找到多个游戏进程，请只保留一个客户端")
        self.process_identity = matches[0].pid, matches[0].create_time()
        self._next_liveness = 0
        with Path(game_exe).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != CLIENT_SHA256:
                raise ValueError("聊天读取尚未适配此客户端版本，请重新定位后更新模块")
        if ctypes.sizeof(ctypes.c_void_p) != 8:
            raise RuntimeError("聊天读取需要 64 位 Python")
        self.api = ctypes.WinDLL("kernel32", use_last_error=True)
        self.api.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        self.api.OpenProcess.restype = ctypes.c_void_p
        self.api.CloseHandle.argtypes = [ctypes.c_void_p]
        self.api.ReadProcessMemory.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                               ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
        self.api.VirtualQueryEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                            ctypes.POINTER(MemoryInfo), ctypes.c_size_t]
        self.api.VirtualQueryEx.restype = ctypes.c_size_t
        self.api.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)]
        self.api.K32EnumProcessModules.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
                                                   wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        self.handle = self.api.OpenProcess(0x410, False, matches[0].pid)
        if not self.handle:
            raise OSError(ctypes.get_last_error(), "无法只读访问游戏进程；请确认助手与游戏权限一致，必要时以管理员启动助手")
        try:
            modules = (ctypes.c_void_p * 1024)()
            needed = wintypes.DWORD()
            if not self.api.K32EnumProcessModules(self.handle, modules, ctypes.sizeof(modules), ctypes.byref(needed)):
                raise OSError(ctypes.get_last_error(), "无法取得游戏模块信息")
            self.base = modules[0]
            self.message_vtable = self.base + MESSAGE_VTABLE
            self.manager_vtable = self.base + MANAGER_VTABLE
            functions = struct.unpack("<3Q", self.read(self.message_vtable, 24))
            if tuple(value - self.base for value in functions) != (0x36CADC0, 0x36CAE00, 0x36CAD10):
                raise ValueError("游戏内存结构与已验证版本不同，停止聊天读取")
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.handle:
            self.api.CloseHandle(self.handle)
            self.handle = None

    def checkpoint(self):
        if self.stop.is_set():
            raise Cancelled()
        code = wintypes.DWORD()
        if not self.api.GetExitCodeProcess(self.handle, ctypes.byref(code)) or code.value != 259:
            self.close()
            raise GameUnavailable("游戏已退出，等待重新启动")
        if time.monotonic() >= self._next_liveness:
            try:
                alive = psutil.Process(self.process_identity[0]).num_threads() > 0
            except psutil.NoSuchProcess:
                alive = False
            if not alive:
                self.close()
                raise GameUnavailable("游戏已退出，已释放旧进程句柄，等待重新启动")
            self._next_liveness = time.monotonic() + 1

    def read(self, address, size):
        if not size:
            return b""
        buffer = ctypes.create_string_buffer(size)
        received = ctypes.c_size_t()
        if not self.api.ReadProcessMemory(self.handle, address, buffer, size, ctypes.byref(received)) or received.value != size:
            self.checkpoint()
            raise SnapshotChanged("聊天内存正在更新")
        return buffer.raw

    def vector(self, manager):
        if struct.unpack("<Q", self.read(manager, 8))[0] != self.manager_vtable:
            raise SnapshotChanged("聊天容器已更换")
        raw = self.read(manager + 0x60, 24)
        return raw, vector_bounds(raw)

    def memory_chunks(self):
        """Yield readable private-memory chunks, honouring cancellation."""
        address = 0
        while True:
            self.checkpoint()
            info = MemoryInfo()
            if not self.api.VirtualQueryEx(self.handle, address, ctypes.byref(info), ctypes.sizeof(info)):
                break
            begin = info.base or 0
            end = begin + info.size
            if end <= address:
                break
            address = end
            if (info.state != 0x1000 or info.kind != 0x20000 or info.protect & 0x100
                    or info.protect & 255 not in (2, 4, 8, 32, 64, 128)):
                continue
            for position in range(begin, end, 4 * 1024 * 1024):
                self.checkpoint()
                try:
                    data = self.read(position, min(4 * 1024 * 1024, end - position))
                except SnapshotChanged:
                    continue
                yield position, data

    def discover(self):
        found = {}
        for position, data in self.memory_chunks():
            words = np.frombuffer(data, dtype="<u8", count=len(data)//8)
            for index in np.flatnonzero(words == self.manager_vtable):
                manager = position + int(index) * 8
                try:
                    self.vector(manager)
                except SnapshotChanged:
                    continue
                found[manager] = self.managers.get(manager, -1)
        self.managers = found
        self.next_discovery = time.monotonic() + (30 if found else 3)

    def online(self):
        """True for valid messages, False for stable empty vectors, None if unconfirmed."""
        self.checkpoint()
        if time.monotonic() >= self.next_discovery:
            self.discover()
        valid = 0
        changed = False
        populated = False
        for manager in self.managers:
            try:
                raw, (begin, end) = self.vector(manager)
                if end > begin:
                    pointer = struct.unpack("<Q", self.read(end - 8, 8))[0]
                    header = self.read(pointer, 56)
                    vtable, references = struct.unpack_from("<QI", header)
                    if vtable != self.message_vtable or not 0 < references < 65536:
                        raise SnapshotChanged("聊天消息已更换")
                if raw != self.read(manager + 0x60, 24):
                    raise SnapshotChanged("聊天数组正在更新")
                valid += 1
                populated |= end > begin
            except SnapshotChanged:
                changed = True
        if changed or not populated:
            self.next_discovery = min(self.next_discovery, time.monotonic() + 3)
        if populated:
            return True
        return False if valid and not changed else None

    def message_colors(self, record):
        """Read the resolved font colour and this message's ARGB highlight."""
        try:
            pointer = struct.unpack_from("<Q", record, 72)[0]
            font = self.read(pointer, 96)
            vtable = struct.unpack_from("<Q", font)[0]
            if self._font_vtable is None:
                info = MemoryInfo()
                if not self.api.VirtualQueryEx(self.handle, vtable, ctypes.byref(info), ctypes.sizeof(info)):
                    raise SnapshotChanged("字体模块不可用")
                self.api.K32GetModuleFileNameExW.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                                            ctypes.c_wchar_p, wintypes.DWORD]
                name = ctypes.create_unicode_buffer(32768)
                if not self.api.K32GetModuleFileNameExW(self.handle, info.allocation, name, len(name)):
                    raise SnapshotChanged("字体模块不可用")
                path = Path(name.value)
                if path.name.lower() != "canvas.dll" or vtable != info.allocation + 0x21CB90:
                    raise SnapshotChanged("字体对象未确认")
                with path.open("rb") as stream:
                    if hashlib.file_digest(stream, "sha256").hexdigest() != CANVAS_SHA256:
                        raise SnapshotChanged("字体模块版本未适配")
                self._font_vtable = vtable
            if vtable != self._font_vtable:
                raise SnapshotChanged("字体对象已更换")
            foreground = struct.unpack_from("<I", font, 92)[0]
            background = struct.unpack_from("<I", record, 56)[0]
            return dict(foreground=f"#{foreground & 0xFFFFFF:06x}{foreground >> 24:02x}",
                        background=f"#{background & 0xFFFFFF:06x}{background >> 24:02x}")
        except (SnapshotChanged, OSError):
            return dict(foreground=None, background=None)

    def poll(self):
        self.checkpoint()
        if time.monotonic() >= self.next_discovery:
            self.discover()
        rows = {}
        stable = 0
        for manager, cursor in list(self.managers.items()):
            try:
                raw, (begin, end) = self.vector(manager)
                entries = self.read(begin, end - begin)
                pending = []
                latest = -1
                reset = False
                if entries:
                    last = struct.unpack_from("<Q", entries, len(entries) - 8)[0]
                    latest = struct.unpack("<I", self.read(last + 0x20, 4))[0]
                    reset = latest < cursor
                for offset in range(8, len(entries), 16):
                    self.checkpoint()
                    pointer = struct.unpack_from("<Q", entries, offset)[0]
                    record = self.read(pointer, 80)
                    vtable, references = struct.unpack_from("<QI", record)
                    sequence = struct.unpack_from("<I", record, 32)[0]
                    if vtable != self.message_vtable or not 0 < references < 65536:
                        raise SnapshotChanged("聊天消息已更换")
                    if sequence <= cursor and not reset:
                        continue
                    text_pointer, channel = struct.unpack_from("<QQ", record, 40)
                    refs, capacity, length = struct.unpack("<III", self.read(text_pointer - 16, 12))
                    if not 0 < refs < 65536 or not 0 <= length <= 16384 or length % 2 or not length // 2 <= capacity <= 65536:
                        raise SnapshotChanged("聊天文字正在更新")
                    try:
                        text = self.read(text_pointer, length).decode("utf-16-le")
                    except UnicodeDecodeError as error:
                        raise SnapshotChanged("聊天文字正在更新") from error
                    if "\0" in text or channel > 1024:
                        raise SnapshotChanged("聊天文字格式已变化")
                    colors = self.message_colors(record)
                    if self.read(pointer, 80) != record:
                        raise SnapshotChanged("聊天消息正在更新")
                    pending.append(dict(sequence=sequence, channel=channel, text=text, reset=reset, **colors))
                if self.read(manager + 0x60, 24) != raw:
                    raise SnapshotChanged("聊天数组正在更新")
                for row in pending:
                    rows[row["sequence"], row["text"]] = row
                self.managers[manager] = latest
                stable += 1
            except SnapshotChanged:
                self.next_discovery = min(self.next_discovery, time.monotonic() + 3)
        if self.managers and not stable:
            raise SnapshotChanged("等待稳定的聊天记录…")
        return sorted(rows.values(), key=lambda row: row["sequence"])
