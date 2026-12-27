"""Read memory via psutil; trim only handles verified as MapleStory.exe."""
import ctypes
from ctypes import wintypes
from pathlib import PureWindowsPath

import psutil


def sample():
    memory = psutil.virtual_memory()
    processes = []
    for process in psutil.process_iter(["pid", "name"]):
        if (process.info["name"] or "").lower() != "maplestory.exe":
            continue
        try:
            info = process.memory_info()
            processes.append({"pid": process.pid, "working_set": info.rss,
                              "private": info.private, "started_at": process.create_time(), "error": ""})
        except psutil.Error as error:
            processes.append({"pid": process.pid, "working_set": 0, "private": 0,
                              "error": str(error)})
    return {"available": memory.available, "total": memory.total, "processes": processes}


def trim(pid):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                                wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    psapi.EmptyWorkingSet.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(0x1000 | 0x0100, False, pid)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        path = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(path))
        if not kernel.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        if PureWindowsPath(path.value).name.lower() != "maplestory.exe":
            raise ValueError("进程已变化，取消释放")
        if not psapi.EmptyWorkingSet(handle):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel.CloseHandle(handle)
