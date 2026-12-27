"""Read ordinary quest-item stacks from the verified character's Other inventory."""
import struct
from .native import FLIGHT_CONTEXT, protected_int, decode_flight_stat
from ..chat.native import SnapshotChanged

# shortcut: same signed-client item layout as familiar/cube.py; updates require new samples.
ITEM_VTABLE = 0x7E16978

def other_item_count(reader, item_id):
    if type(item_id) is not int or not 4000000 <= item_id < 5000000:
        raise ValueError('仅支持已校准的其他栏任务物品编号')
    r = reader
    r.checkpoint()
    context = r.qword(r.base+FLIGHT_CONTEXT)
    if r.read(context+0x25D0, 1) != b'\0':
        raise SnapshotChanged('角色背包来源未适配')
    player = r.qword(context+0x2410)
    array = r.qword(player+0x508)
    header = r.read(array-8, 4)
    capacity = struct.unpack('<I', header)[0]
    if not 1 <= capacity <= 4096:
        raise SnapshotChanged('其他栏容量未确认')
    slots = r.read(array, capacity*16)
    total, matched = 0, []
    for slot in range(1, capacity):
        r.checkpoint()
        item = struct.unpack_from('<Q', slots, slot*16+8)[0]
        if not item:
            continue
        if r.qword(item) != r.base+ITEM_VTABLE:
            raise SnapshotChanged('其他栏存在未校准的物品结构')
        number = protected_int(r, item+0x20, label='任务物品编号')
        if number == item_id:
            raw = r.read(item+0x4D, 12)
            quantity = decode_flight_stat(raw, label='任务物品数量')
            if quantity > 2147483647:
                raise SnapshotChanged('任务物品数量异常')
            total += quantity
            matched.append((item, raw))
    for item, raw in matched:
        if (r.qword(item) != r.base+ITEM_VTABLE or protected_int(r, item+0x20) != item_id
                or r.read(item+0x4D, 12) != raw):
            raise SnapshotChanged('任务物品正在变化')
    if (r.qword(r.base+FLIGHT_CONTEXT) != context or r.read(context+0x25D0, 1) != b'\0'
            or r.qword(context+0x2410) != player or r.qword(player+0x508) != array
            or r.read(array-8, 4) != header or r.read(array, len(slots)) != slots):
        raise SnapshotChanged('读取期间角色背包发生变化')
    return total
