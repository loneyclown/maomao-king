"""Read the current field's loaded resources without calling game functions."""
import struct
from ..guard.native import CURRENT_STAGE
from ..chat.native import SnapshotChanged

class FieldResources:
    # shortcut: verified loaded-resource layout from read_current_map_portals.py; updates need recalibration.
    def __init__(self, reader):
        self.reader, self.checks = reader, {}

    def read(self, address, size):
        raw = self.reader.read(address, size)
        if self.checks.setdefault((address, size), raw) != raw:
            raise SnapshotChanged('场景资源正在变化')
        return raw

    def qword(self, address):
        return struct.unpack('<Q', self.read(address, 8))[0]

    def string(self, pointer):
        if not pointer:
            return ''
        size = struct.unpack('<I', self.read(pointer-4, 4))[0]
        if size > 65536 or size % 2:
            raise SnapshotChanged('场景资源字符串未确认')
        return self.read(pointer, size).decode('utf-16-le')

    def entries(self, prop):
        head = self.qword(prop+0x98)
        node, seen, result = self.qword(head), set(), {}
        while node != head:
            self.reader.checkpoint()
            if not node or node in seen or len(seen) >= 10000:
                raise SnapshotChanged('场景资源链表异常')
            seen.add(node)
            raw = self.read(node, 40)
            key = self.string(struct.unpack_from('<Q', raw, 16)[0])
            wrapper = struct.unpack_from('<Q', raw, 32)[0]
            if key in result:
                raise SnapshotChanged('场景资源键重复')
            result[key] = self.qword(wrapper+8)
            node = struct.unpack_from('<Q', raw)[0]
        return result

    def value(self, address, depth=0):
        if depth >= 10:
            raise SnapshotChanged('场景资源嵌套异常')
        raw = self.read(address, 64)
        kind = struct.unpack_from('<H', raw, 0x30)[0]
        if kind == 3:
            return struct.unpack_from('<i', raw, 0x38)[0]
        pointer = struct.unpack_from('<Q', raw, 0x38)[0]
        if kind == 8:
            return self.string(pointer)
        if kind == 13:
            return {key: self.value(child, depth+1) for key, child in self.entries(pointer).items()}
        raise SnapshotChanged(f'未适配的场景资源值类型 {kind}')

    def field_value(self, map_id, key):
        r = self.reader
        if r.position()['map_id'] != map_id:
            raise SnapshotChanged('读取场景资源前地图不符')
        stage = self.qword(r.base+CURRENT_STAGE)
        resource = self.qword(stage+0xA0)
        roots = self.entries(resource)
        if key not in roots:
            raise SnapshotChanged(f'当前地图缺少场景资源 {key}')
        value = self.value(roots[key])
        for (address, size), raw in self.checks.items():
            if r.read(address, size) != raw:
                raise SnapshotChanged('读取期间场景资源变化')
        if r.position()['map_id'] != map_id:
            raise SnapshotChanged('读取场景资源期间换图')
        return value

    def npc(self, map_id, npc_id=2094002):
        life = self.field_value(map_id, 'life')
        found = [item for item in life.values() if isinstance(item, dict) and item.get('type') == 'n'
                 and (npc_id is None or str(item.get('id')) == str(npc_id))]
        if len(found) != 1:
            raise SnapshotChanged('未找到唯一匹配的NPC')
        npc = found[0]
        if not all(type(npc.get(key)) is int and abs(npc[key]) < 10000000 for key in ('x', 'cy')):
            raise SnapshotChanged('NPC坐标未确认')
        return dict(x=npc['x'], y=npc['cy'], id=int(npc['id']))

    def level_platform(self, map_id, x, y):
        """Return the span of the connected horizontal floor under a known exit."""
        footholds = self.field_value(map_id, 'foothold')
        segments = {}
        try:
            for layer in footholds.values():
                for group in layer.values():
                    for key, row in group.items():
                        if row['y1'] == row['y2'] == y and row['x1'] < row['x2']:
                            index = int(key)
                            if index in segments:
                                raise ValueError('重复的平台段编号')
                            segments[index] = (row['x1'], row['x2'], row['prev'], row['next'])
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            raise SnapshotChanged('平台资源格式无法确认') from error
        anchors = {index for index, (left, right, _, _) in segments.items() if left <= x <= right}
        if not anchors:
            raise SnapshotChanged(f'出口 ({x}, {y}) 下方未找到水平平台')
        pending = [min(anchors)]
        connected = set()
        while pending:
            index = pending.pop()
            if index in connected:
                continue
            connected.add(index)
            left, right, prev, following = segments[index]
            if prev in segments and segments[prev][1] == left and segments[prev][3] == index:
                pending.append(prev)
            if following in segments and segments[following][0] == right and segments[following][2] == index:
                pending.append(following)
        if not anchors <= connected:
            raise SnapshotChanged(f'出口 ({x}, {y}) 下方有多个不连通的平台')
        return min(segments[index][0] for index in connected), max(segments[index][1] for index in connected)
