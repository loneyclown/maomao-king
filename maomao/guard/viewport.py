"""Read the verified renderer's world-space viewport, without calling game code."""
import ctypes
from ctypes import wintypes
import hashlib
from pathlib import Path
import struct

import numpy as np

from ..chat.native import SnapshotChanged

RENDERER_SHA256 = '1b286d190d78dd35f896c21ab194e14cf3f16c87bd2e376cf19df5c15c837c6b'
# shortcut: verified Gr2D_DX11 build only; recalibrate both offsets after renderer updates.
RENDERER_VTABLE = 0x444D40
WORLD_RECT = 0xB4


def renderer_vtable(reader):
    modules = (ctypes.c_void_p * 1024)()
    needed = wintypes.DWORD()
    if not reader.api.K32EnumProcessModules(reader.handle, modules, ctypes.sizeof(modules), ctypes.byref(needed)):
        raise SnapshotChanged('无法枚举渲染模块')
    reader.api.K32GetModuleFileNameExW.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                                 wintypes.LPWSTR, wintypes.DWORD]
    for module in modules[:min(len(modules), needed.value//ctypes.sizeof(ctypes.c_void_p))]:
        name = ctypes.create_unicode_buffer(32768)
        if not reader.api.K32GetModuleFileNameExW(reader.handle, module, name, len(name)):
            continue
        path = Path(name.value)
        if path.name.lower() == 'gr2d_dx11.dll':
            with path.open('rb') as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != RENDERER_SHA256:
                    raise SnapshotChanged('镜头读取尚未适配此渲染模块版本')
            return module + RENDERER_VTABLE
    raise SnapshotChanged('未找到已适配的渲染模块')


def read_rect(reader, obj, vtable, width, height):
    if reader.qword(obj) != vtable:
        raise SnapshotChanged('镜头对象已变化')
    raw = reader.read(obj + WORLD_RECT, 16)
    left, top, right, bottom = struct.unpack('<4i', raw)
    if (right-left != width or bottom-top != height
            or not all(-1000000 <= value <= 1000000 for value in (left, top, right, bottom))
            or reader.read(obj + WORLD_RECT, 16) != raw or reader.qword(obj) != vtable):
        raise SnapshotChanged('镜头矩形变化或渲染尺寸不符')
    return left, top, right, bottom


def read_viewport(reader, width, height, *, anchor=None):
    reader.checkpoint()
    if not (100 <= width <= 16384 and 100 <= height <= 16384):
        raise SnapshotChanged('客户区尺寸无效')
    vtable = getattr(reader, '_viewport_vtable', None)
    if vtable is None:
        vtable = renderer_vtable(reader)
        reader._viewport_vtable = vtable
    def matches(rect):
        if anchor is None:
            return True
        x, y, (left, top, right, bottom) = anchor
        return left <= x-rect[0] <= right and top <= y-rect[1] <= bottom

    obj = getattr(reader, '_viewport_object', None)
    if obj is not None:
        rect = read_rect(reader, obj, vtable, width, height)
        if matches(rect):
            return rect
        reader._viewport_object = None
    found = []
    seen = set()
    for position, data in reader.memory_chunks():
        words = np.frombuffer(data, dtype='<u8', count=len(data)//8)
        for index in np.flatnonzero(words == vtable):
            candidate = position + int(index)*8
            if anchor is not None and candidate in seen:
                continue
            seen.add(candidate)
            try:
                rect = read_rect(reader, candidate, vtable, width, height)
            except SnapshotChanged:
                continue
            if matches(rect):
                found.append(candidate)
    if len(found) != 1:
        suffix = f'，符合箱子画面范围的候选数：{len(found)}' if anchor is not None else ''
        raise SnapshotChanged('未唯一确认当前渲染视口'+suffix)
    rect = read_rect(reader, found[0], vtable, width, height)
    if not matches(rect):
        raise SnapshotChanged('镜头已离开已校准的画面范围')
    reader._viewport_object = found[0]
    return rect
