"""Bound game window, validated screenshots and protected input."""
from dataclasses import dataclass
import time

from PIL import Image

from .capture import capture_background, pixels, is_dark
from .process import path_key, running_processes


class Cancelled(Exception):
    pass


class Changed(RuntimeError):
    pass


class ActivationFailed(RuntimeError):
    pass


@dataclass(frozen=True)
class Frame:
    image: Image.Image
    identity: tuple
    bounds: tuple
    foreground: bool


class Desktop:
    def __init__(self, game_exe, stop):
        import psutil
        import pyautogui
        import win32gui
        from pywinauto import Desktop as NativeDesktop

        self.stop = stop
        self.psutil, self.gui, self.win = psutil, pyautogui, win32gui
        self.windows = NativeDesktop(backend="win32")
        self.expected = path_key(game_exe)
        self.window, self.identity = None, None

    def checkpoint(self):
        if self.stop.is_set():
            raise Cancelled()

    def pause(self, seconds):
        if self.stop.wait(seconds):
            raise Cancelled()

    def processes(self, path):
        return running_processes(path)

    def bounds(self):
        _, _, width, height = self.win.GetClientRect(self.window.handle)
        left, top = self.win.ClientToScreen(self.window.handle, (0, 0))
        return left, top, left + width, top + height

    def valid(self):
        if self.identity is None:
            return False
        handle, pid, started = self.identity
        try:
            if not self.win.IsWindow(handle) or self.window.process_id() != pid:
                return False
            process = self.psutil.Process(pid)
            return process.create_time() == started and path_key(process.exe()) == self.expected
        except (self.psutil.Error, self.win.error, OSError, RuntimeError):
            return False

    def bind(self):
        if self.valid() and self.window.is_visible():
            return True
        self.window, self.identity = None, None
        candidates = []
        for process in self.processes(self.expected):
            try:
                started = process.create_time()
                for window in self.windows.windows(process=process.pid, visible_only=True):
                    rect = window.client_rect()
                    if rect.width() > 1 and rect.height() > 1:
                        candidates.append((window, (window.handle, process.pid, started)))
            except (self.psutil.Error, self.win.error, OSError, RuntimeError):
                continue
        if len(candidates) > 1:
            raise RuntimeError("找到多个游戏窗口，请只保留一个客户端")
        if not candidates:
            return False
        self.window, self.identity = candidates[0]
        return self.valid()

    def foreground(self):
        return self.win.GetForegroundWindow() == self.window.handle

    def activate(self):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            self.checkpoint()
            self.gui.failSafeCheck()
            if self.bind():
                if self.foreground() and not self.window.is_minimized():
                    return
                try:
                    if self.window.is_minimized():
                        self.window.restore()
                    self.window.set_focus()
                except (OSError, RuntimeError, self.win.error):
                    pass
            self.pause(.2)
        raise ActivationFailed("无法激活游戏窗口")

    def frame(self, allow_dark=False):
        self.checkpoint()
        if not self.bind():
            raise Changed("游戏窗口已退出或更换")
        if self.window.is_minimized():
            raise Changed("游戏窗口已最小化，请恢复后重试")
        identity, bounds, front = self.identity, self.bounds(), self.foreground()
        left, top, right, bottom = bounds
        width, height = right - left, bottom - top
        if width <= 1 or height <= 1:
            raise Changed("客户区不可用")
        screen_width, screen_height = self.gui.size()
        if front and 0 <= left < right <= screen_width and 0 <= top < bottom <= screen_height:
            image = self.gui.screenshot(region=(left, top, width, height)).convert("RGB")
        else:
            image = capture_background(self.window.handle, width, height, self.checkpoint, allow_dark=allow_dark)
        self.checkpoint()
        if not self.valid() or bounds != self.bounds() or front != self.foreground():
            raise Changed("截图期间窗口位置或焦点已变化")
        if image.size != (width, height) or (max(hi - lo for lo, hi in image.getextrema()) < 3 and not (allow_dark and is_dark(image))):
            raise Changed("截图尺寸异常或画面不可用")
        return Frame(image, identity, bounds, front)

    def check(self, frame, focus=None, *, allow_resize=False):
        self.checkpoint()
        self.gui.failSafeCheck()
        if (not frame.foreground or frame.identity != self.identity or not self.valid()
                or not self.foreground() or (not allow_resize and self.bounds() != frame.bounds)
                or (focus is not None and self.window.get_focus().handle != focus)):
            raise Changed("窗口或输入焦点已改变，已停止当前输入")

    def click(self, frame, box):
        left, top, right, bottom = pixels(box, frame.image.size)
        self.check(frame)
        self.gui.click(frame.bounds[0] + (left + right) // 2, frame.bounds[1] + (top + bottom) // 2)
