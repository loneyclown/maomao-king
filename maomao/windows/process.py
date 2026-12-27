"""Identify, terminate and launch external Windows processes."""
from contextlib import contextmanager
import os
from pathlib import Path
import sys
import threading
import psutil


_launch_lock = threading.Lock()


def path_key(value):
    return os.path.normcase(os.path.realpath(value))


def running_processes(path):
    result = []
    expected = path_key(path)
    for process in psutil.process_iter(["exe"]):
        try:
            exe = process.info["exe"]
            # Windows may retain an exited process object while another process holds its handle.
            if exe and path_key(exe) == expected and process.num_threads() > 0:
                result.append(process)
        except psutil.Error:
            continue
    return result


def terminate_process(identity, expected, session, *, eligible=None, timeout_ms=5000):
    import pywintypes
    import win32api
    import win32con
    import win32event
    import win32ts

    pid, started = identity
    rights = win32con.PROCESS_QUERY_LIMITED_INFORMATION | win32con.PROCESS_TERMINATE | win32con.SYNCHRONIZE
    try:
        handle = win32api.OpenProcess(rights, False, pid)
    except pywintypes.error:
        if not psutil.pid_exists(pid):
            return False
        raise
    try:
        # Keep the handle pinned from identity verification through the exit wait.
        if win32event.WaitForSingleObject(handle, 0) == win32event.WAIT_OBJECT_0:
            return False
        process = psutil.Process(pid)
        if (process.create_time() != started or path_key(process.exe()) != expected
                or win32ts.ProcessIdToSessionId(pid) != session
                or (eligible is not None and not eligible(process))):
            return False
        try:
            win32api.TerminateProcess(handle, 0)
        except pywintypes.error:
            if win32event.WaitForSingleObject(handle, 0) == win32event.WAIT_OBJECT_0:
                return False
            raise
        if win32event.WaitForSingleObject(handle, timeout_ms) != win32event.WAIT_OBJECT_0:
            raise TimeoutError("未确认进程退出")
        return True
    finally:
        handle.Close()


def terminate_processes(path):
    import pywintypes
    import win32ts

    expected = path_key(path)
    name = Path(expected).name.casefold()
    own_pid = os.getpid()
    session = win32ts.ProcessIdToSessionId(own_pid)
    count = 0
    failures = []
    for pid in psutil.pids():
        if pid in (0, own_pid):
            continue
        try:
            process = psutil.Process(pid)
            if process.name().casefold() != name:
                continue
        except psutil.Error:
            continue
        try:
            if win32ts.ProcessIdToSessionId(pid) != session or path_key(process.exe()) != expected:
                continue
            count += terminate_process((pid, process.create_time()), expected, session)
        except psutil.NoSuchProcess:
            continue
        except (OSError, RuntimeError, psutil.Error, pywintypes.error) as error:
            if psutil.pid_exists(pid):
                failures.append(f"PID {pid}：{error}")
    if failures:
        raise RuntimeError(f"已结束 {count} 个游戏进程，部分进程未确认退出：" + "；".join(failures))
    return count


@contextmanager
def external_process_environment():
    bundle = getattr(sys, "_MEIPASS", None)
    if not getattr(sys, "frozen", False) or not bundle:
        yield None
        return
    import win32api

    root = Path(bundle).resolve()
    environment = os.environ.copy()
    if "PATH" in environment:
        environment["PATH"] = os.pathsep.join(
            entry for entry in environment["PATH"].split(os.pathsep)
            if not entry or not Path(entry.strip('"')).resolve().is_relative_to(root))
    # SetDllDirectory affects the process globally; serialize external launches and restore on failure.
    with _launch_lock:
        original = win32api.GetDllDirectory()
        win32api.SetDllDirectory(None)
        try:
            yield environment
        finally:
            win32api.SetDllDirectory(original or None)
