"""Calibrated background walking, C jump and directional space teleport."""
from collections import Counter
import ctypes
from ctypes import wintypes
import math
import struct
import threading
import time

from ..dialog import DialogClient
from ..chat.native import SnapshotChanged
from ..familiar.input import INPUT, POOL, QUEUE, GameForeground, NativeDispatch, foreground_pid, key_nodes, input_queue_empty
from ..guard.native import CURRENT_STAGE, LOCAL_USER
from ..menu_pointer import MODAL_STACK
from ..windows.desktop import Cancelled, Changed
from ..windows.keyboard import virtual_key

# shortcut: this polling path requires the signed client's absent DirectInput keyboard.
POLL_BRANCHES = ((0x3DD46C8, b'\x74\x42'), (0x3DD46CE, b'\x74\x3c'),
                 (0x155185E, b'\x75\x20'), (0x1551869, b'\x75\x15'))
SCANS = {0x25: 0xCB, 0x26: 0xC8, 0x27: 0xCD, 0x43: 0x2E, 0x20: 0x39, 0x46: 0x21, 0x70: 0x3B, 0x5A: 0x2C, 0xC0: 0x29}


class MovementPositionUnknown(SnapshotChanged):
    """The coordinate check failed before publishing a new key-down."""


class MovementSceneChanged(Changed):
    """The bound scene changed before the next input could be sent."""


class MovementBusy(Changed):
    """Current input state is not ready for background movement."""


class MovementModalBusy(MovementBusy):
    """A modal blocked a keyboard input before its key-down was published."""


class MovementFocusBusy(MovementBusy):
    """The scene has not acquired the game's internal keyboard focus."""


class MovementKeysBusy(MovementBusy):
    """Unexpected key or repeat state detected before a key-down is published."""

    def __init__(self, message, *, diagnostic=''):
        super().__init__(message)
        self.diagnostic = diagnostic


KEY_PREFLIGHT_ERRORS = (MovementBusy, MovementPositionUnknown, MovementSceneChanged)


# The verified DirectInput producer toggles these bits for Caps, Num and Scroll Lock.
KEYBOARD_LOCK_FLAGS = 0x70000000
KEY_STATE = 0x864
KEY_STATE_SIZE = 256 + 16


def directional_teleport(keys, vk):
    keys.release_all()
    try:
        keys.key(vk, True)
        keys.wait(.12)
        keys.key(0x20, True)
        keys.wait(.15)
        keys.key(0x20, False)
        keys.wait(.1)
    finally:
        keys.release_all()


class BackgroundMovement:
    """Own inside a with block; the caller owns and closes the read-only reader."""
    allow_no_focus = False
    allowed_lock_flags = 0
    allow_inactive_key_workspace = False
    scans = SCANS
    direction_keys = (0x25, 0x26, 0x27)
    poll_branches = POLL_BRANCHES

    def __init__(self, reader):
        self.reader, self.stop = reader, reader.stop
        self.dispatch = self.handle_scope = None
        self.patches, self.held = [], set()
        self.allocation = None
        self.node_count, self.pending = 0, False
        self.closed = False
        self.inactive_key_snapshot = None
        self.owns_key_workspace = False
        self.root, self.pool = reader.qword(reader.base+INPUT), reader.qword(reader.base+POOL)
        self.app = reader.qword(reader.base+0x9863A00)
        self.manager = reader.qword(reader.base+0x95D4098)
        self.hwnd = reader.qword(self.app+0x18)
        self.expected = (self.hwnd, *reader.process_identity)
        self.devices = reader.read(self.root+0x28, 24)
        self.events = reader.read(self.app+0xE0, 24)
        self.user = ctypes.WinDLL('user32', use_last_error=True)
        self.user.IsWindow.argtypes = self.user.IsIconic.argtypes = [wintypes.HWND]
        self.user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        self.user.GetAsyncKeyState.argtypes = [ctypes.c_int]
        self.user.GetAsyncKeyState.restype = ctypes.c_short
        self.map_id = self._read_map()
        self.stage = reader.qword(reader.base+CURRENT_STAGE)
        self.field = reader.qword(self.stage+0x1C8)
        self.local_user = reader.qword(reader.base+LOCAL_USER)

    def _read_map(self):
        try:
            return self.reader.position()['map_id']
        except SnapshotChanged as error:
            raise MovementPositionUnknown(str(error)) from error

    def _identity(self, *, releasing=False):
        r = self.reader
        r.checkpoint()
        pid = wintypes.DWORD()
        if (not self.user.IsWindow(self.hwnd) or self.user.IsIconic(self.hwnd)
                or not self.user.GetWindowThreadProcessId(self.hwnd, ctypes.byref(pid))
                or pid.value != self.expected[1] or r.process_identity != self.expected[1:]
                or r.qword(r.base+0x9863A00) != self.app or r.qword(self.app+0x18) != self.hwnd
                or r.qword(r.base+INPUT) != self.root or r.qword(r.base+POOL) != self.pool
                or r.read(self.root+0x28, 24) != self.devices
                or r.read(self.root+0x48, 24) != self.events
                or r.read(self.app+0xE0, 24) != self.events):
            raise Changed('后台移动窗口、进程或输入设备变化，已停止')
        if not releasing and (r.qword(r.base+CURRENT_STAGE) != self.stage
                              or r.qword(self.stage+0x1C8) != self.field
                              or r.qword(r.base+LOCAL_USER) != self.local_user):
            raise MovementSceneChanged('后台移动场景已变化，须重新确认地图')

    def check(self, *, for_focus=False):
        if self.closed or self.stop.is_set():
            raise Cancelled()
        self._identity()
        r = self.reader
        if self.allow_inactive_key_workspace and foreground_pid() == r.process_identity[0]:
            raise GameForeground(r.process_identity[0], '后台移动要求游戏保持在后台')
        state = bytearray(256)
        for vk in self.held:
            if vk in self.direction_keys:
                state[vk] = self.scans[vk]
        if r.qword(r.base+MODAL_STACK):
            raise MovementModalBusy('游戏对话尚未关闭')
        if not for_focus:
            focus = r.qword(self.manager+0x280)
            if focus != self.manager+8 and (focus or not self.allow_no_focus):
                raise MovementFocusBusy('游戏界面尚未释放输入')
        if r.qword(self.root+0x30) or r.read(self.root+0x60, 4) != bytes(4):
            raise MovementBusy('游戏键盘设备或输入标记尚未空闲')
        # Without polling patches, the absent DirectInput device never updates this table.
        if not self.poll_branches:
            return
        keyboard = r.read(self.root+KEY_STATE, KEY_STATE_SIZE)
        stored = keyboard[:256]
        repeat, timestamp, flags, reserved = struct.unpack_from('<4I', keyboard, 256)
        diagnostic = (f'keys={stored.hex()} expected={bytes(state).hex()} '
                      f'repeat={repeat:08X} timestamp={timestamp:08X} '
                      f'flags={flags:08X} reserved={reserved:08X}')
        if stored != state:
            reason = '游戏内键表与预期不符'
            if (self.allow_inactive_key_workspace and not self.owns_key_workspace and not self.held
                    and (self.inactive_key_snapshot == keyboard
                         or (self.inactive_key_snapshot is None and self.dispatch is None))):
                scans = struct.unpack('<256I', r.read(self.root+0x64, 256*4))
                invalid = [vk for vk, (value, scan) in enumerate(zip(stored, scans))
                           if value and value != scan]
                matched = [vk for vk, (value, scan) in enumerate(zip(stored, scans))
                           if value and value == scan]
                diagnostic += f' invalid_scans={len(invalid)} matched_keys={bytes(matched).hex()}'
                if len(invalid) >= 4:
                    # A copied word can match a scan code at one address and fail at another.
                    words = struct.unpack('<64I', stored)
                    copies = Counter(words)
                    invalid_by_word = Counter(vk//4 for vk in invalid)
                    invalid_word_bytes = {(words[vk//4], vk%4) for vk in invalid}
                    pressed = [vk for vk in matched if self.user.GetAsyncKeyState(vk) & 0x8000]
                    diagnostic += f' pressed_keys={bytes(pressed).hex()}'
                    if not pressed and all(
                            vk not in self.scans
                            and (copies[words[vk//4]] >= 4 or invalid_by_word[vk//4] >= 2
                                 or (words[vk//4], vk%4) in invalid_word_bytes)
                            for vk in matched):
                        self.inactive_key_snapshot = keyboard
                        return
                    reason = ('游戏内键表疑似有残值，Windows 检测到按键仍按下' if pressed
                              else '游戏内键表疑似有残值，仍有可能的按键占用')
            keys = [f'{vk:02X}={actual:02X}/{expected:02X}'
                    for vk, (actual, expected) in enumerate(zip(stored, state)) if actual != expected]
            raise MovementKeysBusy(reason+'（键码=读值/预期值 '
                                   + '、'.join(keys[:6]) + f'；共{len(keys)}项）', diagnostic=diagnostic)
        if repeat or timestamp or reserved or flags & ~self.allowed_lock_flags:
            raise MovementKeysBusy('游戏内按键状态尚未清零（按键连发或输入标志未释放）',
                                   diagnostic=diagnostic)

    def __enter__(self):
        if self.closed or self.dispatch is not None:
            raise RuntimeError('后台移动执行器不能重复进入')
        try:
            self.check()
            r = self.reader
            for vk, scan in self.scans.items():
                if r.read(self.root+0x64+vk*4, 4) != struct.pack('<I', scan):
                    raise Changed('后台移动按键映射与校准样本不符')
            self.handle_scope = DialogClient._write_handle(r)
            handle = self.handle_scope.__enter__()
            self.dispatch = NativeDispatch(r, handle)
            d = self.dispatch
            d.prepare_event(struct.unpack_from('<Q', self.events, 16)[0])
            with d.paused():
                self.check()
                if not input_queue_empty(r, self.root) or r.read(self.pool+0x18, 12) != bytes(12):
                    raise Changed('后台移动输入队列正在使用')
                # Validate every instruction before changing any of them.
                if (any(r.read(r.base+rva, len(raw)) != raw for rva, raw in self.poll_branches)
                        or r.read(r.base+0x610331A, 6) != bytes.fromhex('0f84b1000000')):
                    raise Changed('后台移动方向查询代码与校准样本不符')
                if self.inactive_key_snapshot is not None:
                    if r.read(self.root+KEY_STATE, KEY_STATE_SIZE) != self.inactive_key_snapshot:
                        raise MovementKeysBusy('未启用的键盘状态在启动前变化，未发送输入')
                    self.owns_key_workspace = True
                    d.write(self.root+KEY_STATE, bytes(KEY_STATE_SIZE))
                for rva, raw in self.poll_branches:
                    self.patches.append((r.base+rva, raw))
                    d.replace_code(r.base+rva, b'\x90\x90')
                d.patch_dispatch()
                d.restore_active = self.app+0x130
            return self
        except BaseException:
            self.close()
            raise

    def _send(self, vk, down):
        r, d = self.reader, self.dispatch
        if d is None or self.closed:
            raise RuntimeError('后台移动须在with作用域内使用')
        if self.pending:
            raise RuntimeError('上一次按键尚未确认消费，禁止重发')
        if self.node_count == 64:
            self._cleanup_node()
        if self.allocation is None:
            self.allocation = r.api.VirtualAllocEx(d.handle, None, 4096, 0x3000, 4)
            if not self.allocation:
                self.allocation = None
                raise OSError('无法分配后台移动消息')
        node = self.allocation+self.node_count*64
        self.node_count += 1
        raw = key_nodes(node, r.base, vk, self.scans[vk])
        d.write(node, raw[:64] if down else raw[64:])
        with d.paused():
            if down:
                self.check()
            else:
                self._identity(releasing=True)
            if not input_queue_empty(r, self.root) or r.read(self.pool+0x18, 12) != bytes(12):
                raise Changed('后台移动队列不为空，未重发')
            if down:
                self.held.add(vk)
            if vk in self.direction_keys:
                d.write(self.root+0x864+vk, bytes([self.scans[vk] if down else 0]))
            d.write(self.app+0x130, struct.pack('<I', 1))
            self.pending = True
            d.published_nodes.add(node)
            d.write(self.root+QUEUE+8, struct.pack('<2Q', node+0x28, node+0x28))
            d.write(self.root+QUEUE+4, struct.pack('<I', 1))
        if not r.api.SetEvent(d.local_event):
            raise OSError('无法唤醒后台移动事件，未重发')
        deadline = time.monotonic()+1
        while r.read(self.root+QUEUE+4, 4) != bytes(4):
            if time.monotonic() >= deadline:
                raise TimeoutError('后台移动消息未消费，停止且不重发')
            time.sleep(.005)
        if not down:
            self.held.discard(vk)
        self.pending = False

    def _cleanup_node(self):
        if self.allocation is None:
            return
        r, d = self.reader, self.dispatch
        if d.published_nodes:
            # Keep payloads alive beyond queue removal, as in the calibrated space path.
            time.sleep(.12)
            if not d.cleanup(self.root, self.pool, self.allocation)['cleaned']:
                raise RuntimeError('后台移动节点归属未恢复，请重启游戏')
            d.published_nodes.clear()
        elif not r.api.VirtualFreeEx(d.handle, self.allocation, 0, 0x8000):
            raise OSError('后台移动消息无法释放')
        self.allocation = None
        self.node_count, self.pending = 0, False

    def key(self, vk, down, scan=0, extended=False):
        if type(vk) is not int or vk not in self.scans or type(down) is not bool or scan:
            raise ValueError('后台移动按键没有校准映射，或使用了自定义扫描码')
        try:
            if down:
                self.check()
            if down == (vk in self.held):
                return
            if down and self._read_map() != self.map_id:
                raise MovementSceneChanged('后台移动地图已变化，须重新确认地图')
            self._send(vk, down)
            if down and self.stop.is_set():
                raise Cancelled()
        except BaseException:
            self.close()
            raise

    def wait(self, seconds):
        deadline = time.monotonic()+max(0, seconds)
        try:
            while True:
                self.check()
                remaining = deadline-time.monotonic()
                if remaining <= 0:
                    return
                if self.stop.wait(min(.02, remaining)):
                    raise Cancelled()
        except BaseException:
            self.close()
            raise

    def walk(self, direction, seconds):
        vk = self._direction(direction)
        self.release_all()
        try:
            self.key(vk, True)
            self.wait(seconds)
        finally:
            self.release_all()

    def walk_to(self, target_x, *, tolerance=10, timeout=10):
        if (not all(type(value) in (int, float) and math.isfinite(value)
                    for value in (target_x, tolerance, timeout))
                or abs(target_x) > 10000000 or tolerance <= 0 or timeout <= 0):
            raise ValueError('目标坐标须有效，容差和时限须大于0')
        self.release_all()
        deadline, stable, platform_y, unknown_since = time.monotonic()+timeout, 0, None, None
        stable_since, previous_x = None, None
        try:
            while time.monotonic() < deadline:
                self.check()
                try:
                    location = self.reader.position()
                except SnapshotChanged:
                    self.release_all()
                    stable = 0
                    stable_since, previous_x = None, None
                    unknown_since = unknown_since or time.monotonic()
                    if time.monotonic()-unknown_since >= 1:
                        raise
                    self.wait(.03)
                    continue
                unknown_since = None
                if location['map_id'] != self.map_id:
                    raise Changed('走向目标时地图已变化')
                if platform_y is None:
                    platform_y = location['y']
                if abs(location['y']-platform_y) > 8:
                    raise Changed('走向目标时离开原平台，已停止')
                error = target_x-location['x']
                if abs(error) <= tolerance:
                    self.release_all()
                    stable_since = time.monotonic() if stable_since is None else stable_since
                    stable = stable+1 if previous_x is not None and abs(location['x']-previous_x) <= 1 else 0
                    if stable >= 3 and time.monotonic()-stable_since >= .3:
                        return location
                else:
                    stable = 0
                    stable_since = None
                    vk = 0x27 if error > 0 else 0x25
                    if abs(error) <= max(40, tolerance*2):
                        if self.held:
                            self.release_all()
                        else:
                            self.key(vk, True)
                            self.wait(.03)
                            self.release_all()
                        self.wait(.2)
                        continue
                    if vk not in self.held:
                        self.release_all()
                        self.key(vk, True)
                previous_x = location['x']
                self.wait(.03)
            raise TimeoutError('限时内未走到目标坐标，已松键停止')
        except BaseException:
            self.close()
            raise
        finally:
            self.release_all()

    @staticmethod
    def _direction(direction):
        if direction not in ('left', 'right'):
            raise ValueError('后台移动方向仅支持left或right')
        return virtual_key(direction)

    def jump(self):
        try:
            self.key(0x43, True)
            self.wait(.08)
        finally:
            if not self.closed:
                self.key(0x43, False)

    def teleport(self, direction):
        vk = virtual_key('up') if direction == 'up' else self._direction(direction)
        directional_teleport(self, vk)

    def release_all(self):
        if self.closed:
            return
        for vk in list(self.held):
            self._send(vk, False)

    def _restore_key_workspace(self):
        r, d = self.reader, self.dispatch
        with d.paused():
            if (r.qword(r.base+INPUT) != self.root or r.read(self.root+0x28, 24) != self.devices
                    or r.read(self.root+0x60, 4) != bytes(4)
                    or any(r.read(r.base+rva, len(raw)) != raw for rva, raw in self.poll_branches)):
                raise Changed('键盘对象、设备或查询代码已变化，未恢复旧键表')
            current = r.read(self.root+KEY_STATE, KEY_STATE_SIZE)
            if current == self.inactive_key_snapshot:
                return
            if current != bytes(KEY_STATE_SIZE):
                raise Changed('临时键表已出现其他输入，未覆盖当前状态')
            d.write(self.root+KEY_STATE, self.inactive_key_snapshot)

    def close(self):
        if self.closed:
            return
        r, d = self.reader, self.dispatch
        original_stop = r.stop
        errors = []
        r.stop = threading.Event()
        try:
            if d is not None:
                directions = self.held.intersection(self.direction_keys)
                if directions:
                    try:
                        with d.paused():
                            if r.qword(r.base+INPUT) != self.root:
                                raise Changed('输入对象已更换，禁止写入旧方向表')
                            for vk in directions:
                                d.write(self.root+0x864+vk, b'\0')
                    except BaseException as error:
                        errors.append(error)
                try:
                    self._cleanup_node()
                    self.release_all()
                except BaseException as error:
                    errors.append(error)
                for address, raw in reversed(self.patches):
                    try:
                        with d.paused():
                            d.replace_code(address, raw)
                    except BaseException as error:
                        errors.append(error)
                if self.owns_key_workspace:
                    try:
                        self._restore_key_workspace()
                    except BaseException as error:
                        errors.append(error)
                try:
                    d.restore_activity()
                except BaseException as error:
                    errors.append(error)
                try:
                    self._cleanup_node()
                except BaseException as error:
                    errors.append(error)
                if d.local_event:
                    r.api.CloseHandle(d.local_event)
                r.api.CloseHandle(d.suspend_handle)
            if self.handle_scope is not None:
                self.handle_scope.__exit__(None, None, None)
        finally:
            self.closed = True
            r.stop = original_stop
        if errors:
            raise RuntimeError('后台移动恢复遇到异常，请停止其他任务并检查游戏：'+str(errors[0])) from errors[0]

    def __exit__(self, *_):
        self.close()
