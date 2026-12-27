"""Memory snapshots of the dragged familiar and its selected cash cube stack."""
import struct
import time

from ..chat.native import SnapshotChanged
from ..guard.native import protected_int, decode_flight_stat
from ..windows.desktop import Changed
from .native import FamiliarReader
from .background import FamiliarExecutor


# shortcut: layouts are calibrated only for FamiliarReader's signed client; updates need new samples.
CUBE_WINDOW = 0x99EFFC0
CUBE_VTABLE = 0x8487C60
ACTION_ID = 'builtin/familiar-cube'
ACTION = dict(id=ACTION_ID, name='后台洗怪怪方块（内置空格）', kind='builtin')
BASELINE = dict(width=1920, height=1080, dpi=96)
RESET_POINT = dict(x=1174, y=623)
TARGET_FIELDS = ('serial', 'card_id', 'grade_code', 'level', 'special_flag', 'cube_slot', 'cube_item_id')
RESULT_TIMEOUT = 10
REPEATED_RESULT_SAMPLES = 7


def input_config(script):
    # Legacy click coordinates are ignored; keyboard input has no pixel baseline.
    return dict(baseline=None, points=dict(open=None))


class CubeReader(FamiliarReader):
    def option(self, number, special):
        for rva in ((0x9A265A0, 0x9A26598) if special else (0x9A26598,)):
            table = self.qword(self.base + rva)
            header = self.read(table, 64)
            head, buckets, mask = (struct.unpack_from('<Q', header, offset)[0] for offset in (8, 24, 48))
            if not head or not buckets or mask > 1048575 or mask & (mask + 1):
                raise SnapshotChanged('怪怪词条表尚未确认')
            hashed = 0xCBF29CE484222325
            for byte in struct.pack('<I', number):
                hashed = ((hashed ^ byte) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
            slot = buckets + (hashed & mask)*16
            bounds = self.read(slot, 16)
            first, node = struct.unpack('<2Q', bounds)
            seen = set()
            while node != head:
                self.checkpoint()
                if not node or node in seen or len(seen) >= 4096:
                    raise SnapshotChanged('怪怪词条表链表异常')
                seen.add(node)
                raw = self.read(node, 0x50)
                if struct.unpack_from('<I', raw, 0x10)[0] == number:
                    wrapper = struct.unpack_from('<Q', raw, 0x38)[0]
                    pointer = self.qword(wrapper)
                    size = struct.unpack('<I', self.read(pointer - 4, 4))[0]
                    if not 0 < size <= 4096 or size % 2:
                        raise SnapshotChanged('怪怪词条文本长度异常')
                    text = self.read(pointer, size + 2)
                    if (text[-2:] != b'\0\0' or self.qword(wrapper) != pointer
                            or self.read(pointer - 4, 4) != struct.pack('<I', size)
                            or self.read(pointer, size + 2) != text or self.read(node, 0x50) != raw
                            or self.read(slot, 16) != bounds or self.read(table, 64) != header
                            or self.qword(self.base + rva) != table):
                        raise SnapshotChanged('怪怪词条资料正在变化')
                    return dict(id=number, text=text[:-2].decode('utf-16-le'),
                                stat_type=struct.unpack_from('<I', raw, 0x44)[0],
                                value=struct.unpack_from('<i', raw, 0x34)[0])
                if node == first:
                    break
                node = struct.unpack_from('<Q', raw, 8)[0]
            if self.read(table, 64) != header or self.read(slot, 16) != bounds:
                raise SnapshotChanged('怪怪词条索引正在变化')
        raise SnapshotChanged(f'尚未找到怪怪词条定义：{number}')

    def poll(self):
        self.checkpoint()
        window = self.qword(self.base + CUBE_WINDOW)
        if not window or self.qword(window) != self.base + CUBE_VTABLE:
            raise SnapshotChanged('请打开已适配的怪怪属性重设界面')
        target = self.qword(window + 0x13A8)
        if not target:
            raise SnapshotChanged('请将目标怪怪拖入属性重设面板')
        raw = self.read(target, 64)
        serial, card_id = struct.unpack_from('<Q', raw)[0], struct.unpack_from('<I', raw, 12)[0]
        grade, level = raw[0x35], raw[0x24]
        numbers = struct.unpack_from('<3H', raw, 0x2E)
        if not serial or grade != 4 or not 1 <= level <= 10 or not all(numbers):
            raise SnapshotChanged('怪怪身份、等级代码或三条属性尚未确认')
        info = self.card_info(card_id)
        options = [self.option(number, info['special_flag']) for number in numbers]
        context = self.qword(self.base + 0x95D34C0)
        if self.read(context + 0x25D0, 1) != b'\0':
            raise SnapshotChanged('当前角色背包来源尚未适配')
        player = self.qword(context + 0x2410)
        array = self.qword(player + 0x510)
        capacity = struct.unpack('<I', self.read(array - 8, 4))[0]
        slot = struct.unpack('<i', self.read(window + 0x1430, 4))[0]
        if not 1 <= slot < capacity <= 4096:
            raise SnapshotChanged('选中的现金栏方块格子尚未确认')
        item = self.qword(array + slot*16 + 8)
        if not item or self.qword(item) != self.base + 0x7E16978:
            raise SnapshotChanged('所选方块物品结构尚未适配')
        item_id = protected_int(self, item + 0x20, label='萌兽方块物品编号')
        quantity = self.read(item + 0x4D, 12)
        # The quantity getter uses the same verified ZtlSecure<int> layout as the shared decoder.
        remaining = decode_flight_stat(quantity, label='萌兽方块数量')
        if item_id != 5743003 or not 0 <= remaining <= 2147483647:
            raise SnapshotChanged('当前不是已校准的萌兽方块或数量异常')
        if (self.qword(self.base + CUBE_WINDOW) != window or self.qword(window) != self.base + CUBE_VTABLE
                or self.qword(window + 0x13A8) != target or self.read(target, 64) != raw
                or self.qword(self.base + 0x95D34C0) != context
                or self.read(context + 0x25D0, 1) != b'\0' or self.qword(context + 0x2410) != player
                or self.qword(player + 0x510) != array or self.qword(array + slot*16 + 8) != item
                or self.read(array - 8, 4) != struct.pack('<I', capacity)
                or self.read(window + 0x1430, 4) != struct.pack('<i', slot)
                or protected_int(self, item + 0x20, label='萌兽方块物品编号') != item_id or self.read(item + 0x4D, 12) != quantity):
            raise SnapshotChanged('读取期间怪怪或方块背包已变化')
        return dict(serial=serial, card_id=card_id, grade_code=grade, level=level,
                    **info, options=options, cube_slot=slot, cube_item_id=item_id, remaining=remaining)


class CubeExecutor(FamiliarExecutor):
    window_rva = CUBE_WINDOW
    result_offset = 0x250
    modal_size = 0x80

    def observe(self, read):
        """Retry observations only; callers must remain outside process suspension."""
        deadline = time.monotonic() + 1
        while True:
            try:
                return read()
            except SnapshotChanged as error:
                if time.monotonic() >= deadline:
                    raise SnapshotChanged('怪怪内存持续未稳定，已停止且不重发：' + str(error)) from error
                self.wait(.02)

    def open_main(self, point, original, guard):
        from .keyboard import open_space
        return open_space(self, original, guard)

    def run(self, stop_stock, matches, on_result, *, current=None, before_confirm=None):
        if type(stop_stock) is not int or stop_stock < 0:
            raise ValueError('方块停止库存必须为非负整数')
        if current is None:
            current = self.observe(self.reader.poll)
        while not matches(current) and current['remaining'] > stop_stock:
            original = current

            def guard():
                if self.observe(self.reader.poll) != original or matches(original) or original['remaining'] <= stop_stock:
                    raise Changed('方块结果或终止条件已变化，禁止继续')

            current = self.reroll(original, guard, before_confirm=before_confirm)
            on_result(current)
        return dict(matched=bool(matches(current)), result=current)

    def input_ready(self, manager):
        return self.input_blocker(manager) is None

    def input_blocker(self, manager):
        r = self.reader
        # Keyboard delivery follows focus, independently of mouse hover or coordinates.
        if r.qword(r.base + 0x9A03F60):
            return '游戏内仍有模态框'
        if r.qword(manager + 0x280) != self.window + 8:
            return '游戏内键盘焦点不在怪怪主面板'
        return None

    def stable_result(self):
        current = self.observe(self.reader.poll)
        self.wait(.1)
        if self.observe(self.reader.poll) != current:
            raise Changed('恢复失败：怪怪词条或库存正在变化，请稍后重试')
        return current

    def wait_for_old_confirmation(self, current, on_wait):
        try:
            confirmation = self.confirmation()
            self.wait(.1)
            if confirmation['result'] != current or self.confirmation() != confirmation:
                return None
        except SnapshotChanged:
            return None
        on_wait()
        deadline = time.monotonic() + 60
        while not self.input_ready(confirmation['manager']):
            if time.monotonic() >= deadline:
                raise Changed('恢复失败：旧确认框或主面板焦点仍未恢复，已保留批次进度')
            self.wait(.1)
        # A manual click could have confirmed instead of cancelling the old dialog.
        self.wait(RESULT_TIMEOUT)
        return self.stable_result()

    def reroll(self, original, guard, *, before_confirm=None):
        self.submit('open', original, guard)
        self.submit('open_confirm', original, guard,
                    before_commit=None if before_confirm is None else lambda: before_confirm(original))
        deadline, previous = time.monotonic() + RESULT_TIMEOUT, None
        stable_samples = 0
        reason = '尚未取得确认后的内存快照'
        while time.monotonic() < deadline:
            self.wait(.1)
            try:
                current = self.reader.poll()
            except SnapshotChanged as error:
                previous = None
                reason = '内存快照未稳定：' + str(error)
                continue
            if any(current[key] != original[key] for key in TARGET_FIELDS):
                raise Changed('方块目标或所选物品改变，已停止且不重试')
            used = original['remaining'] - current['remaining']
            if used not in (0, 1):
                raise Changed('方块扣除数量异常，已停止且不重试')
            counts = f"扣量={used}，原剩余={original['remaining']}，当前剩余={current['remaining']}"
            if used == 0:
                previous = None
                reason = f'{counts}，尚未确认实际扣除'
                continue
            stable_samples = stable_samples + 1 if current == previous else 1
            previous = current
            # The inventory can update before the client replaces the previous option lines.
            required = REPEATED_RESULT_SAMPLES if current['options'] == original['options'] else 2
            if stable_samples >= required:
                return current
            reason = f'{counts}，等待稳定词条（{stable_samples}/{required} 次同一快照）'
        raise TimeoutError('未确认扣除1个方块及稳定结果，已停止且不重试；' + reason)

    def confirmation(self):
        r = self.reader
        manager = r.qword(r.base + 0x95D4098)
        head = r.qword(r.base + 0x9A03F60)
        if not head:
            raise SnapshotChanged('等待方块确认框出现在模态栈顶')
        address = r.qword(head)
        raw = r.read(address, 0x3F8)
        if (struct.unpack_from('<Q', raw)[0] != r.base + 0x8420598
                or struct.unpack_from('<2i', raw, 0x250) != (0, 0)
                or struct.unpack_from('<Q', raw, 0x2B8)[0]
                or struct.unpack_from('<I', raw, 0x2C8)[0]
                or not struct.unpack_from('<I', raw, 0x3C)[0]
                or struct.unpack_from('<2i', raw, 0x3A8) != (1, 0)):
            raise SnapshotChanged('方块确认框类型、回调或提交状态不符')
        state = dict(manager=manager, locator=0x280, address=address, created=raw[0x3C:0x40],
                     modal=raw[0x250:0x2D0], result=r.poll())
        if (r.qword(manager + 0x280) != address + 8
                or r.qword(r.base + 0x9A03F60) != head or r.qword(head) != address
                or r.read(address + 0x250, self.modal_size) != state['modal']):
            raise SnapshotChanged('方块确认框不在模态栈顶或正在变化')
        return state
