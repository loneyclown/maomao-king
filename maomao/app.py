"""Compose the Windows desktop application."""
import ctypes
import multiprocessing
import os
from pathlib import Path

from .guard.service import GuardService
from .attributes.service import AttributeService
from .actions.service import ActionService
from .automation.service import AutomationService
from .memory.service import MemoryService
from .windows.control import DESKTOP_MUTEX, InputGate
from .windows.hotkeys import GlobalHotkey
from .ui.bridge import Bridge
from .event_log import configure_logging
from .updater import launch_installer


def main():
    multiprocessing.freeze_support()
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("MaoMaoKing.Desktop")
    import webview

    import win32api
    import win32event

    mutex = win32event.CreateMutex(None, False, DESKTOP_MUTEX)
    if win32api.GetLastError() == 183:
        mutex.Close()
        ctypes.windll.user32.MessageBoxW(0, "冒冒大王或 agent 前台任务正在运行。", "冒冒大王", 0)
        return
    data = Path(os.environ["LOCALAPPDATA"]) / "冒冒大王"
    log_handler = configure_logging(data)
    gate = InputGate()
    guard = GuardService(data,gate)
    attributes = AttributeService(data)
    actions = ActionService(data,gate)
    automation = AutomationService(data,actions,attributes,gate)
    memory = MemoryService(data, lambda: guard.get_config()["config"]["game_exe"])
    guard.on_login = automation.login_succeeded
    guard.notify = automation.notifications.guard
    bridge = Bridge(guard,attributes,actions,automation,memory)
    hotkeys = GlobalHotkey(bridge._stop_all, actions.recorder, bridge._clicker)
    try:
        try:
            hotkeys.start()
        except RuntimeError as error:
            ctypes.windll.user32.MessageBoxW(0, str(error), "冒冒大王", 0x10)
            return
        window = webview.create_window("冒冒大王", str(Path(__file__).parent / "ui" / "dashboard.html"),
                                       js_api=bridge, width=620, height=1100, min_size=(380, 500), text_select=True)
        window.events.closing += bridge._close_app
        bridge._character.start(bridge._chat.game_exe)
        bridge._chat.start(wait_for_config=True)
        bridge._updater.start()
        webview.start(gui="edgechromium", icon=str(Path(__file__).parent / "assets" / "maomao.ico"))
    finally:
        bridge._updater.close()
        hotkeys.close()
        bridge._clicker.close()
        guard.stop()
        memory.close()
        bridge._chat.close()
        bridge._character.close()
        bridge._familiar.close()
        bridge._boss_drops.close()
        automation.shutdown()
        guard.join()
        automation.close()
        if bridge._updater.pending:
            try:
                launch_installer(*bridge._updater.pending, data)
            except Exception as error:
                import logging
                logging.exception("无法启动更新安装程序")
                ctypes.windll.user32.MessageBoxW(0, "无法启动更新，请手动运行更新目录中的安装包：" + str(error), "冒冒大王", 0x10)
        log_handler.close()
        import logging
        logging.getLogger().removeHandler(log_handler)
        mutex.Close()
