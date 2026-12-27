"""Use desktop input only while the verified Dragon Rider game window owns focus."""
from contextlib import contextmanager

import win32api
import win32gui

from ..actions.background import (
    MovementBusy, MovementFocusBusy, MovementModalBusy, MovementPositionUnknown, MovementSceneChanged, directional_teleport,
)
from ..actions.background_mouse import BackgroundModalBusy, geometry
from ..actions.native import Executor, NativeInput
from ..chat.native import SnapshotChanged
from ..familiar.input import ForegroundUnavailable, foreground_pid
from ..menu_pointer import MODAL_STACK
from ..windows.desktop import Cancelled, Changed
from ..windows.keyboard import virtual_key
from .pirate import PirateIO


SWITCH_MODIFIERS = (0x12, 0x5B, 0x5C)


def check_physical_keys(*keys):
    if any(win32api.GetAsyncKeyState(key) & 0x8000 for key in SWITCH_MODIFIERS):
        raise ForegroundUnavailable('正在切换窗口，暂缓御龙魔前台输入')
    if any(win32api.GetAsyncKeyState(key) & 0x8000 for key in (0x10, 0x11, *keys)):
        raise MovementBusy('等待松开正在使用的键鼠')


class DragonForegroundKeys(Executor):
    def check(self):
        self.desktop.check_position()
        if self.desktop.modal():
            raise MovementModalBusy('游戏对话尚未关闭')
        check_physical_keys()
        self.desktop.check_focus()

    def key(self, vk, down, scan=0, extended=False):
        held = ('key', vk, scan, extended) in self.held
        if held == down:
            return
        if down:
            self.check()
            check_physical_keys(vk)
            self.desktop.check_focus()
        super().key(vk, down, scan, extended)

    def teleport(self, direction):
        directional_teleport(self, virtual_key(direction))


class DragonForegroundIO(PirateIO):
    def __init__(self, reader, map_id, stop, report):
        super().__init__(reader, reader, map_id, stop, report)
        self.hwnd = geometry(reader)['hwnd']

    def check_focus(self):
        if win32gui.GetForegroundWindow() != self.hwnd:
            if foreground_pid(allow_empty=True) == self.reader.process_identity[0]:
                raise MovementFocusBusy('游戏主窗口尚未获得焦点')
            raise ForegroundUnavailable('御龙魔游戏窗口焦点已变化')

    def check(self):
        if self.stop.is_set():
            raise Cancelled()
        if geometry(self.reader)['hwnd'] != self.hwnd:
            raise Changed('御龙魔游戏窗口已更换')
        self.check_focus()

    def check_position(self):
        self.check()
        try:
            current = self.reader.position()['map_id']
        except SnapshotChanged as error:
            raise MovementPositionUnknown(str(error)) from error
        if current != self.map_id:
            raise MovementSceneChanged('御龙魔前台输入前地图已更换')

    def modal(self):
        return self.reader.qword(self.reader.base+MODAL_STACK)

    @contextmanager
    def motion(self):
        keys = DragonForegroundKeys(self, self.stop, native=NativeInput(), clock=self.clock)
        keys.check()
        try:
            yield keys
        finally:
            keys.release_all()

    def click_entry(self, x, y, size):
        self.check_position()
        if self.modal():
            raise BackgroundModalBusy('游戏对话已打开，未发送点击按下')
        if self.calibrated_size() != size:
            raise Changed('大厅窗口规格已变化')
        point = win32gui.ClientToScreen(self.hwnd, (x, y))
        if win32gui.GetAncestor(win32gui.WindowFromPoint(point), 2) != self.hwnd:
            raise Changed('拉克里斯标定点被其他窗口遮挡')
        check_physical_keys(0x01)
        native = NativeInput()
        self.check_focus()
        native.move(*point)
        self.check_position()
        if self.modal():
            raise BackgroundModalBusy('游戏对话已打开，未发送点击按下')
        if (win32gui.ClientToScreen(self.hwnd, (x, y)) != point
                or win32gui.GetAncestor(win32gui.WindowFromPoint(point), 2) != self.hwnd):
            raise Changed('大厅窗口或点击点已变化')
        if win32gui.GetCursorPos() != point:
            raise MovementBusy('鼠标已离开拉克里斯准心')
        check_physical_keys(0x01)
        self.check_focus()
        native.mouse('left', True)
        try:
            if self.stop.wait(.05):
                raise Cancelled()
        finally:
            native.mouse('left', False)
