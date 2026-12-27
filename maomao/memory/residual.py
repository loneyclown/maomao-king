"""Confirm a windowless game process before ending it."""
import os
from pathlib import PureWindowsPath
import time

import psutil

from ..windows.process import path_key, running_processes, terminate_process


CONFIRM_SECONDS = 60
STARTUP_SECONDS = 120
ACTIVE_TCP = {psutil.CONN_ESTABLISHED, psutil.CONN_SYN_SENT, psutil.CONN_SYN_RECV}


def window_pids():
    import win32gui
    import win32process

    owners = set()

    def add_owner(hwnd, _):
        owners.add(win32process.GetWindowThreadProcessId(hwnd)[1])

    # Include minimized, hidden and untitled windows.
    win32gui.EnumWindows(add_owner, None)
    return owners


def is_residual(process, had_window):
    if process.num_threads() == 0 or time.time() - process.create_time() < STARTUP_SECONDS:
        return False
    if not had_window and process.parent() is not None:
        return False
    return not any(connection.status in ACTIVE_TCP for connection in process.net_connections(kind="tcp"))


def terminate(identity, expected, session, had_window):
    return terminate_process(identity, expected, session, timeout_ms=1000,
                             eligible=lambda process: is_residual(process, had_window) and identity[0] not in window_pids())


class ResidualMonitor:
    def __init__(self):
        self.reset()

    def reset(self):
        self.expected = None
        self.seen = set()
        self.pending = {}
        self.checked_at = float("-inf")
        self.scan_error = ""

    def check(self, game_exe, log):
        import pywintypes
        import win32ts

        expected = path_key(game_exe) if game_exe else None
        if expected != self.expected:
            self.reset()
            self.expected = expected
        if not expected or PureWindowsPath(expected).name.lower() != "maplestory.exe":
            return False

        now = time.monotonic()
        previous = self.pending if now - self.checked_at <= 15 else {}
        self.pending = {}
        self.checked_at = now
        seen = set()
        cleaned = False
        try:
            session = win32ts.ProcessIdToSessionId(os.getpid())
            if not session:
                return False
            owners = window_pids()
            processes = running_processes(expected)
        except (OSError, psutil.Error, pywintypes.error) as error:
            message = f"残留进程检查失败：{error}"
            if message != self.scan_error:
                log(message)
                self.scan_error = message
            return False
        self.scan_error = ""
        for process in processes:
            pid = process.pid
            try:
                if win32ts.ProcessIdToSessionId(pid) != session:
                    continue
                process = psutil.Process(pid)
                if path_key(process.exe()) != expected:
                    continue
                identity = (pid, process.create_time())
                if pid in owners:
                    seen.add(identity)
                    continue
                had_window = identity in self.seen
                if had_window:
                    seen.add(identity)
                if not is_residual(process, had_window):
                    continue
            except (OSError, psutil.Error, pywintypes.error):
                continue
            since = previous.get(identity)
            if since is None:
                self.pending[identity] = now
                log(f"PID {pid}：发现无窗口残留候选，开始连续确认")
            elif now - since < CONFIRM_SECONDS:
                self.pending[identity] = since
            else:
                try:
                    if terminate(identity, expected, session, had_window):
                        log(f"PID {pid}：已结束残留游戏进程")
                        cleaned = True
                except psutil.NoSuchProcess:
                    pass
                except (OSError, psutil.Error, pywintypes.error) as error:
                    log(f"PID {pid}：残留进程清理失败：{error}")
        self.seen = seen
        return cleaned
