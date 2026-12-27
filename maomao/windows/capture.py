"""读取未激活窗口的客户区，不切换焦点。"""
import ctypes
from io import BytesIO
import math
import multiprocessing
import time
from ctypes import wintypes

from PIL import Image, ImageChops


def is_dark(image):
    sample=image.convert("RGB").resize((64,36))
    r,g,b=sample.split()
    maximum=ImageChops.lighter(ImageChops.lighter(r,g),b)
    return sum(maximum.histogram()[:25])>=64*36*.95


def capture_client(hwnd, width, height, allow_dark=False):
    import win32gui
    import win32ui

    api = ctypes.WinDLL("user32", use_last_error=True)
    api.PrintWindow.argtypes = (wintypes.HWND, wintypes.HDC, wintypes.UINT)
    api.PrintWindow.restype = wintypes.BOOL
    handle = win32gui.GetDC(hwnd)
    if not handle:
        raise RuntimeError("无法取得后台截图设备，请检查游戏窗口")
    source = target = bitmap = old = None
    try:
        source = win32ui.CreateDCFromHandle(handle)
        target = source.CreateCompatibleDC()
        bitmap = win32ui.CreateBitmap()
        bitmap.CreateCompatibleBitmap(source, width, height)
        old = target.SelectObject(bitmap)
        if not api.PrintWindow(hwnd, target.GetSafeHdc(), 3):
            raise RuntimeError("游戏窗口不支持后台截图；请将游戏切到前台后重试")
        image = Image.frombytes("RGB", (width, height), bitmap.GetBitmapBits(True), "raw", "BGRX")
        if max(high - low for low, high in image.getextrema()) < 3 and not (allow_dark and is_dark(image)):
            raise RuntimeError("后台截图为黑屏或纯色；请保持游戏未最小化，或切到前台后重试")
        return image
    finally:
        if old is not None:
            target.SelectObject(old)
        if bitmap is not None:
            win32gui.DeleteObject(bitmap.GetHandle())
        if target is not None:
            target.DeleteDC()
        if source is not None:
            source.DeleteDC()
        win32gui.ReleaseDC(hwnd, handle)


def pixels(box, size):
    if (not isinstance(box, list) or len(box) != 4
            or any(type(n) not in (int, float) or not 0 <= n <= 1 for n in box)
            or box[0] >= box[2] or box[1] >= box[3]):
        raise ValueError("请重新框选有效的客户区范围")
    w, h = size
    return (math.floor(box[0] * w), math.floor(box[1] * h),
            math.ceil(box[2] * w), math.ceil(box[3] * h))


def _background(pipe, handle, width, height, allow_dark=False):
    try:
        image = capture_client(handle, width, height, allow_dark=allow_dark)
        output = BytesIO()
        image.save(output, format="PNG")
        pipe.send((True, output.getvalue()))
    except (RuntimeError, OSError):
        pipe.send((False, "无法后台截图，请确认游戏窗口未最小化"))
    finally:
        pipe.close()


def capture_background(hwnd, width, height, checkpoint, allow_dark=False):
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe(False)
    worker = ctx.Process(target=_background, args=(child, hwnd, width, height, allow_dark))
    try:
        worker.start()
        child.close()
        deadline = time.monotonic() + 3
        while not parent.poll(.05):
            checkpoint()
            if time.monotonic() >= deadline:
                raise RuntimeError("后台截图超时，请切换到游戏窗口重试")
        try:
            success, data = parent.recv()
        except EOFError as error:
            raise RuntimeError("后台截图失败，请切换到游戏窗口重试") from error
        if not success:
            raise RuntimeError(data)
        with Image.open(BytesIO(data)) as image:
            return image.convert("RGB")
    finally:
        if worker.pid is not None:
            if worker.is_alive():
                worker.terminate()
            worker.join()
        parent.close()
        child.close()
