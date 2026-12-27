"""Launcher control and login input for the guard."""
from contextlib import contextmanager, nullcontext
from pathlib import Path
import struct
import subprocess
import time

from ..windows.capture import pixels
from ..windows.desktop import Cancelled, Changed, Desktop, Frame, path_key
from ..chat.native import GameUnavailable, SnapshotChanged
from .native import LocationReader
from ..windows.keyboard import WindowsKeyboard
from ..windows.process import external_process_environment


class ServerUnavailable(RuntimeError):
    pass


class GuardDesktop(Desktop):
    def __init__(self, config, stop, credentials):
        super().__init__(config["game_exe"], stop)
        from pywinauto import Desktop as NativeDesktop

        self.config = config
        self.credentials = credentials
        self.uia = NativeDesktop(backend="uia")
        self.keyboard = WindowsKeyboard()
        self._chat_reader = None

    def close(self):
        if self._chat_reader is not None:
            self._chat_reader.close()
            self._chat_reader = None

    def memory_online(self):
        self.checkpoint()
        if not self.bind():
            self.close()
            raise Changed("游戏窗口已退出或更换")
        identity = self.identity
        if self._chat_reader is not None and self._chat_reader.process_identity != identity[1:]:
            self.close()
        try:
            if self._chat_reader is None:
                self._chat_reader = LocationReader(self.config["game_exe"], self.stop)
            if self._chat_reader.process_identity != identity[1:]:
                self.close()
                raise Changed("内存与游戏窗口身份不一致，等待重新检查")
            online = self._chat_reader.online()
        except GameUnavailable as error:
            self.close()
            raise Changed(str(error)) from error
        except SnapshotChanged:
            online = None
        except (OSError, ValueError) as error:
            self.close()
            raise RuntimeError(f"内存在线判断失败：{error}；可在守护设置切换图像／OCR 备用模式") from error
        if not self.valid() or self.identity != identity:
            self.close()
            raise Changed("内存读取期间游戏窗口已更换")
        return online, Frame(None, identity, self.bounds(), self.foreground())

    def memory_character_name(self):
        self.checkpoint()
        identity = self.identity
        reader = self._chat_reader
        if not self.valid() or reader is None or reader.process_identity != identity[1:]:
            raise Changed("尚未确认角色内存与游戏窗口身份")
        name = reader.character_name()
        if not self.valid() or self.identity != identity:
            raise Changed("读取角色名称期间游戏窗口已更换")
        return name

    def memory_location(self):
        self.checkpoint()
        identity = self.identity
        if not self.valid():
            raise Changed("游戏窗口已退出或更换")
        if self._chat_reader is not None and self._chat_reader.process_identity != identity[1:]:
            self.close()
        if self._chat_reader is None:
            self._chat_reader = LocationReader(self.config["game_exe"], self.stop)
        if self._chat_reader.process_identity != identity[1:]:
            self.close()
            raise Changed("内存与游戏窗口身份不一致")
        location = self._chat_reader.location()
        if not self.valid() or self.identity != identity:
            self.close()
            raise Changed("读取位置期间游戏窗口已更换")
        return location

    def memory_username(self):
        self.checkpoint()
        identity = self.identity
        if not self.valid():
            raise Changed("游戏窗口已退出或更换")
        if self._chat_reader is not None and self._chat_reader.process_identity != identity[1:]:
            self.close()
        if self._chat_reader is None:
            self._chat_reader = LocationReader(self.config["game_exe"], self.stop)
        if self._chat_reader.process_identity != identity[1:]:
            self.close()
            raise Changed("内存与游戏窗口身份不一致")
        value = self._chat_reader.login_username()
        if not self.valid() or self.identity != identity:
            self.close()
            raise Changed("读取账号期间游戏窗口已更换")
        return value

    def check_server_unavailable(self, recovery=nullcontext):
        self.checkpoint()
        try:
            for expected in {self.expected, path_key(self.config["launcher_exe"])}:
                for process in self.processes(expected):
                    started = process.create_time()
                    for window in self.windows.windows(process=process.pid, class_name="#32770"):
                        text = "".join("".join(item.window_text().split())
                                       for item in window.children(class_name="Static"))
                        if "無法登入伺服器。詳情查看官方網站。" not in text:
                            continue
                        buttons = [item for item in window.children(class_name="Button")
                                   if item.control_id() == 7 and item.window_text().replace("&", "").strip().upper() == "NO"
                                   and item.is_visible() and item.is_enabled()]
                        if len(buttons) != 1:
                            continue
                        with recovery():
                            self.checkpoint()
                            self.gui.failSafeCheck()
                            window.set_focus()
                            self.checkpoint()
                            if (not process.is_running() or process.create_time() != started
                                    or path_key(process.exe()) != expected or not window.is_visible()
                                    or self.win.GetForegroundWindow() != window.handle):
                                raise Changed("服务器提示窗口已变化，等待重新检查")
                            self.win.PostMessage(buttons[0].handle, 0x00F5, 0, 0)  # BM_CLICK: IDNO
                        raise ServerUnavailable("无法登入伺服器，已点击 NO")
        except (self.psutil.NoSuchProcess, self.win.error) as error:
            raise Changed("检查服务器提示时窗口或进程已退出") from error

    def launch(self):
        self.checkpoint()
        launcher_path = self.config["launcher_exe"]
        running = self.processes(path_key(launcher_path))
        if len(running) > 1:
            raise RuntimeError("找到多个启动器，请只保留一个后重试")
        launcher = running[0] if running else None
        spawned = None
        if launcher is None:
            with external_process_environment() as environment:
                spawned = subprocess.Popen([launcher_path, *self.config["launcher_args"]],
                                            cwd=str(Path(launcher_path).parent), shell=False, env=environment)
            try:
                launcher = self.psutil.Process(spawned.pid)
            except self.psutil.NoSuchProcess:
                pass
        caption = self.config["launcher_button"]
        clicked = not caption
        deadline = time.monotonic() + 180
        try:
            while time.monotonic() < deadline:
                self.checkpoint()
                self.check_server_unavailable()
                if self.bind():
                    identity = self.identity
                    self.pause(.5)
                    if self.bind() and self.identity == identity and not self.window.is_minimized():
                        if launcher is not None:
                            self.close_launcher(launcher, path_key(launcher_path))
                        return
                if not clicked and launcher is not None and launcher.is_running():
                    for window in self.uia.windows(process=launcher.pid):
                        buttons = [item for item in window.descendants()
                                   if item.window_text() == caption and item.is_visible() and item.is_enabled()]
                        if len(buttons) == 1:
                            self.gui.failSafeCheck()
                            window.set_focus()
                            self.checkpoint()
                            root = self.win.GetForegroundWindow()
                            if root != window.handle or not launcher.is_running():
                                raise Changed("启动器焦点已改变，已取消点击")
                            buttons[0].click_input()
                            clicked = True
                            break
                self.pause(1)
        except Cancelled:
            # End a launcher already in use before the caller scans for game processes.
            pending = spawned
            if pending is None and caption and clicked:
                pending = launcher
            if pending is not None:
                try:
                    pending.kill()
                    pending.wait(3)
                except self.psutil.NoSuchProcess:
                    pass
                except (subprocess.TimeoutExpired, self.psutil.TimeoutExpired) as error:
                    raise RuntimeError("取消启动后，未确认启动器退出") from error
            raise
        raise TimeoutError("等待游戏窗口超时" if clicked else "未找到可用的启动游戏按钮")

    def close_launcher(self, launcher, expected):
        def same_process():
            try:
                return launcher.is_running() and path_key(launcher.exe()) == expected
            except self.psutil.NoSuchProcess:
                return False

        if not same_process():
            return
        for window in self.windows.windows(process=launcher.pid):
            if same_process():
                try:
                    self.win.PostMessage(window.handle, 0x0010, 0, 0)  # WM_CLOSE
                except self.win.error:
                    continue
        for _ in range(20):
            if not same_process():
                return
            self.pause(.1)
        if same_process():
            launcher.terminate()
            try:
                launcher.wait(3)
            except self.psutil.TimeoutExpired as error:
                raise RuntimeError("游戏已启动，但启动器未退出") from error

    def fill(self, frame, box, name, mode):
        import numpy as np

        value = self.credentials["MAPLE_USERNAME" if name == "username" else "MAPLE_PASSWORD"]
        if name == "username":
            self.check(frame)
            current = self.memory_username()
            self.check(frame)
            if current == value:
                return True
        self.click(frame, box)
        self.check(frame)
        focus = self.window.get_focus().handle
        # shortcut: preserve the client's end/backspace clearing path for fields up to 256 characters.
        for key in ("end",) + ("backspace",) * max(256, len(value)):
            self.check(frame, focus)
            try:
                self.keyboard.send(key)
            finally:
                self.keyboard.send(key, released=True)
            self.pause(.005)
        before = self.frame()
        self.check(frame, focus)
        if mode == "clipboard":
            with clipboard_text(self.win, value) as owns_clipboard:
                self.check(frame, focus)
                if not owns_clipboard():
                    raise Changed("剪贴板已被其他程序更改，已取消粘贴")
                self.gui.hotkey("ctrl", "v")
                self.pause(.5)
                if not owns_clipboard():
                    raise Changed("粘贴期间剪贴板已变化，已取消提交")
        else:
            for character in value:
                self.check(frame, focus)
                self.gui.write(character)
                self.pause(.08)
            self.pause(.5)
        after = self.frame()
        self.check(frame, focus)
        region = pixels(box, before.image.size)
        blank = np.asarray(before.image.crop(region).convert("L"), dtype=np.int16)
        filled = np.asarray(after.image.crop(region).convert("L"), dtype=np.int16)
        columns = (np.abs(filled - blank) >= 22).sum(axis=0)
        if (columns >= 2).sum() < 3:
            field = "账号" if name == "username" else "密码"
            raise RuntimeError(f"未确认{field}输入框收到内容，已取消提交")


@contextmanager
def clipboard_text(win, value):
    import win32clipboard as clip
    import win32con

    @contextmanager
    def opened():
        for _ in range(20):
            try:
                clip.OpenClipboard(owner)
                break
            except win.error:
                time.sleep(.05)
        else:
            raise RuntimeError("剪贴板被其他程序占用")
        try:
            yield
        finally:
            clip.CloseClipboard()

    owner = win.CreateWindow("Static", "", 0, 0, 0, 1, 1, 0, 0, 0, None)
    sequence, previous = None, None
    try:
        with opened():
            plain = {win32con.CF_UNICODETEXT, win32con.CF_TEXT, win32con.CF_OEMTEXT, win32con.CF_LOCALE}
            current = clip.EnumClipboardFormats(0)
            while current:
                if current not in plain:
                    raise RuntimeError("剪贴板包含图片或其他富格式内容，请先保存该内容或使用键盘输入")
                current = clip.EnumClipboardFormats(current)
            if clip.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
                previous = clip.GetClipboardData(win32con.CF_UNICODETEXT)
            clip.EmptyClipboard()
            try:
                for flag in ("CanIncludeInClipboardHistory", "CanUploadToCloudClipboard"):
                    clip.SetClipboardData(clip.RegisterClipboardFormat(flag), struct.pack("<I", 0))
                clip.SetClipboardText(value, win32con.CF_UNICODETEXT)
            finally:
                sequence = clip.GetClipboardSequenceNumber()
        yield lambda: clip.GetClipboardSequenceNumber() == sequence
    finally:
        try:
            if sequence is not None:
                with opened():
                    if clip.GetClipboardSequenceNumber() == sequence:
                        clip.EmptyClipboard()
                        if previous is not None:
                            clip.SetClipboardText(previous, win32con.CF_UNICODETEXT)
        finally:
            win.DestroyWindow(owner)
