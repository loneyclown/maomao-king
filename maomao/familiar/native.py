"""Read the active familiar card-pack window of the verified client."""
import struct

from ..boss_drops import read_string
from ..chat.native import ChatReader, SnapshotChanged


# shortcut: these offsets require recalibration when ChatReader's verified client changes.
WINDOW = 0x9A26388
WINDOW_VTABLE = 0x84864B8
CARD_TABLE = 0x9A26588


class FamiliarReader(ChatReader):
    def qword(self, address):
        return struct.unpack('<Q', self.read(address, 8))[0]

    def card_info(self, card_id):
        table = self.qword(self.base + CARD_TABLE)
        header = self.read(table, 64)
        head = struct.unpack_from('<Q', header, 8)[0]
        buckets = struct.unpack_from('<Q', header, 24)[0]
        mask = struct.unpack_from('<Q', header, 48)[0]
        if not head or not buckets or mask > 1048575 or mask & (mask + 1):
            raise SnapshotChanged('怪怪资料表尚未就绪')
        hashed = 0xCBF29CE484222325
        for byte in struct.pack('<I', card_id):
            hashed = ((hashed ^ byte) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
        slot = buckets + (hashed & mask)*16
        bounds = self.read(slot, 16)
        first, node = struct.unpack('<2Q', bounds)
        visited = set()
        while node != head:
            self.checkpoint()
            if not node or node in visited or len(visited) >= 4096:
                raise SnapshotChanged('怪怪资料索引正在更新')
            visited.add(node)
            before = self.read(node, 0xE4)
            if struct.unpack_from('<I', before, 16)[0] == card_id:
                pointer = struct.unpack_from('<Q', before, 40)[0]
                name = read_string(self, pointer, 2048)[:-1].decode('cp950')
                special_flag = struct.unpack_from('<I', before, 24 + 0xC8)[0]
                if (not name.strip() or len(name) > 200 or any(ord(c) < 32 for c in name)
                        or self.read(node, len(before)) != before or self.read(slot, 16) != bounds
                        or self.read(table, 64) != header
                        or self.qword(self.base + CARD_TABLE) != table):
                    raise SnapshotChanged('怪怪名称正在更新')
                return dict(name=name, special_flag=special_flag)
            if node == first:
                break
            node = struct.unpack_from('<Q', before, 8)[0]
        raise SnapshotChanged(f'等待怪怪资料载入（{card_id}）')

    def poll(self):
        self.checkpoint()
        window = self.qword(self.base + WINDOW)
        if not window:
            return None
        if self.qword(window) != self.base + WINDOW_VTABLE:
            raise SnapshotChanged('怪怪卡包窗口已变化')
        disassembly = self.read(window + 0xA58, 2)
        if any(flag not in (0, 1) for flag in disassembly):
            raise SnapshotChanged('怪怪分解状态正在更新')
        # The client uses +0xA59 to replace every card in this batch with an essence icon.
        disassembly_state = 'done' if disassembly[1] else 'pending' if disassembly[0] else 'ready'
        vector = self.read(window + 0x908, 24)
        begin, end, capacity = struct.unpack('<3Q', vector)
        if begin == end == capacity == 0:
            count = 0
        elif (not 0x10000 <= begin <= end <= capacity < 0x800000000000
                or (end-begin) % 24 or (capacity-begin) % 24 or capacity-begin > 24*100):
            raise SnapshotChanged('怪怪卡片结果正在更新')
        else:
            count = (end-begin)//24
        if count > 10:
            raise SnapshotChanged('怪怪卡片数量超出已验证范围')
        quantity = self.read(window + 0xA60, 8)
        item_id, remaining = struct.unpack('<2I', quantity)
        if not 1 <= item_id <= 99999999 or remaining > 2147483647:
            raise SnapshotChanged('怪怪卡包数量无效')
        raw = self.read(begin, count*24)
        cards = []
        for index, (serial, card_id, grade, flags) in enumerate(struct.iter_unpack('<QIIQ', raw), 1):
            if not serial or not 1 <= card_id <= 99999999 or grade > 255:
                raise SnapshotChanged('怪怪卡片记录无效')
            cards.append(dict(index=index, serial=serial, card_id=card_id,
                              **self.card_info(card_id), grade_code=grade,
                              disassembly_state=disassembly_state))
        if (len({c['serial'] for c in cards}) != count
                or self.read(window + 0x908, 24) != vector or self.read(begin, count*24) != raw
                or self.read(window + 0xA60, 8) != quantity
                or self.read(window + 0xA58, 2) != disassembly
                or self.qword(window) != self.base + WINDOW_VTABLE
                or self.qword(self.base + WINDOW) != window):
            raise SnapshotChanged('读取期间怪怪卡包窗口或结果已变化')
        self.checkpoint()
        return dict(item_id=item_id, remaining=remaining, cards=cards)
