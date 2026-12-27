"""Receive the global emergency chord without sharing the recording shortcut."""
import ctypes
from ctypes import wintypes
import logging
import threading


class GlobalHotkey:
    def __init__(self, stop_all, recorder, clicker=None):
        self.stop_all, self.recorder = stop_all, recorder
        self.clicker = clicker
        self.stop = threading.Event()
        self.ready = threading.Event()
        self.error = None
        self.worker = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self.worker.start()
        self.ready.wait()
        if self.error is not None:
            raise self.error

    def _run(self):
        registered = False
        click_registered = False
        try:
            user = ctypes.WinDLL("user32", use_last_error=True)
            user.PeekMessageW.argtypes = (ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                                         wintypes.UINT, wintypes.UINT, wintypes.UINT)
            # MOD_NOREPEAT prevents holding the chord from repeatedly stopping tasks.
            if not user.RegisterHotKey(None, 1, 0x4000 | 0x0002 | 0x0001, 0x79):
                raise RuntimeError("无法注册全局急停 Ctrl+Alt+F10，请检查是否被其他程序占用")
            registered = True
            self.ready.set()
            message = wintypes.MSG()
            while not self.stop.wait(.02):
                enabled = self.clicker is not None and self.clicker.status()["enabled"]
                if enabled and not click_registered:
                    if user.RegisterHotKey(None, 2, 0x4000, 0x75):
                        click_registered = True
                    else:
                        self.clicker.configure(False)
                        with self.clicker.lock:
                            self.clicker.message = "无法注册 F6，请检查是否被其他程序占用"
                elif click_registered and not enabled:
                    user.UnregisterHotKey(None, 2)
                    click_registered = False
                while user.PeekMessageW(ctypes.byref(message), None, 0x312, 0x312, 1):
                    if message.wParam == 2 and self.clicker is not None:
                        if self.recorder.state not in ("countdown", "recording"):
                            self.clicker.toggle()
                    if message.wParam == 1:
                        try:
                            self.stop_all()
                        except Exception:
                            logging.exception("全局急停失败")
                if self.recorder.state == "countdown" and user.GetAsyncKeyState(119) & 0x8000:
                    self.recorder.finish()
        except Exception as error:
            self.error = error
            logging.exception("全局急停监听失败")
        finally:
            if click_registered:
                user.UnregisterHotKey(None, 2)
            if registered:
                user.UnregisterHotKey(None, 1)
            self.ready.set()

    def close(self):
        self.stop.set()
        self.worker.join()
