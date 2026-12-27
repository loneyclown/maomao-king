"""任务按键使用 Windows SendInput 扫描码；焦点与松键由调用者管理。"""
import ctypes
from ctypes import wintypes


NAVIGATION_KEYS = dict(insert=0x2D, home=0x24, pageup=0x21,
                       delete=0x2E, end=0x23, pagedown=0x22)
NAMED_KEYS = dict(NAVIGATION_KEYS, enter=0x0D, left=0x25, up=0x26, right=0x27, down=0x28,
                  escape=0x1B, tab=0x09, capslock=0x14, backspace=0x08, space=0x20,
                  shift=0x10, shiftleft=0xA0, shiftright=0xA1,
                  ctrl=0x11, ctrlleft=0xA2, ctrlright=0xA3,
                  alt=0x12, altleft=0xA4, altright=0xA5,
                  winleft=0x5B, winright=0x5C, apps=0x5D,
                  printscreen=0x2C, scrolllock=0x91, pause=0x13)
PUNCTUATION_KEYS = {"`": 0xC0, "-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD,
                    "\\": 0xDC, ";": 0xBA, "'": 0xDE, ",": 0xBC, ".": 0xBE, "/": 0xBF}
EXTENDED_KEYS = set(NAVIGATION_KEYS) | {
    "left", "up", "right", "down", "ctrlright", "altright", "winleft", "winright", "apps"}


class KeyboardInput(ctypes.Structure):
    _fields_ = [("vk", wintypes.WORD), ("scan", wintypes.WORD),
                ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("extra", ctypes.c_size_t)]


class InputData(ctypes.Union):
    # INPUT 联合体的最大成员为 MOUSEINPUT，64 位下是 32 字节。
    _fields_ = [("keyboard", KeyboardInput),
                ("mouse_storage", ctypes.c_byte * (32 if ctypes.sizeof(ctypes.c_void_p) == 8 else 24))]


class Input(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("data", InputData)]


def virtual_key(key):
    if len(key) == 1 and key.isascii() and key.isalnum():
        return ord(key.upper())
    if key.startswith("f") and key[1:].isdigit() and 1 <= int(key[1:]) <= 12:
        return 0x70 + int(key[1:]) - 1
    keys = dict(NAMED_KEYS, **PUNCTUATION_KEYS)
    if key not in keys:
        raise ValueError(f"任务不支持该按键：{key}")
    return keys[key]


class WindowsKeyboard:
    def __init__(self):
        self.api = ctypes.WinDLL("user32", use_last_error=True)
        self.api.MapVirtualKeyW.argtypes = (wintypes.UINT, wintypes.UINT)
        self.api.MapVirtualKeyW.restype = wintypes.UINT
        self.api.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(Input), ctypes.c_int)
        self.api.SendInput.restype = wintypes.UINT

    def send(self, key, released=False):
        if key in ("pause", "printscreen"):
            # Pause 是 E1 序列，PrtSc 的映射可能返回 SysRq；交由 Windows 按虚拟键生成。
            event = Input(type=1, data=InputData(keyboard=KeyboardInput(
                vk=virtual_key(key), flags=0x0002 if released else 0)))
        else:
            scan = self.api.MapVirtualKeyW(virtual_key(key), 4)
            if not scan:
                raise ValueError(f"无法映射按键：{key}")
            flags = 0x0008 | (0x0002 if released else 0)
            # 部分环境只返回低位码；独立扩展键仍必须带 E0 标志。
            if key in EXTENDED_KEYS or scan & 0xFF00:
                flags |= 0x0001
            event = Input(type=1, data=InputData(keyboard=KeyboardInput(
                scan=scan & 0xFF, flags=flags)))
        if self.api.SendInput(1, ctypes.byref(event), ctypes.sizeof(event)) != 1:
            raise RuntimeError("Windows 未接受模拟按键，停止任务；请检查游戏与助手的权限是否一致")
