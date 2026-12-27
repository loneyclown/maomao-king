"""Read the verified client's current field and local character, without game calls."""
import math
import struct
from ..boss_drops import read_string
from ..chat.native import ChatReader, SnapshotChanged


# shortcut: offsets belong to ChatReader's SHA-256-verified client; recalibrate after updates.
LOCAL_USER = 0x95D3BC8
CHARACTER_NAME = 0x4EF
CHARACTER_NAME_SIZE = 13
CURRENT_STAGE = 0x9A0DBA0
USER_VTABLE = 0x8415C50
NAME_MANAGER = 0x95D35E0
MAP_NAME_NODE = 0x7E22630
NAME_PROPERTY_NODE = 0x7DD3478
LOGIN_WINDOW = 0x9A0B890
LOGIN_WINDOW_VTABLE = 0x82DC2D0
LOGIN_STAGE_VTABLE = 0x82CFB90
LOGIN_EDIT_VTABLE = 0x8247170
FLIGHT_CONTEXT = 0x95D34C0
FLIGHT_CONTEXT_VTABLE = 0x8435598
CHARACTER_STATS = 0x2418
CHARACTER_LEVEL = 0x0C
CACHED_CHARACTER_LEVEL = 0x98
FLIGHT_STATS = 0x2420
NEW_FLYING = 0x1598
DRAGON_FLYING = NEW_FLYING - 36
FREE_FLIGHT_SOURCE = 30021237
DRAGON_FLIGHT_SOURCES = (170011026, 20021026)
MOB_POOL = 0x95FDE30
MOB_POOL_VTABLE = 0x82E6000
MOB_COUNT = 0x78
DROP_POOL = 0x9A036A8
DROP_POOL_VTABLE = 0x8253188
DROP_NODE_VTABLE = 0x8253528
DROP_VTABLE = 0x8253168


def decode_flight_stat(raw, label='飞行状态'):
    key, encoded, checksum = struct.unpack('<III', raw)
    mask = 0xFFFFFFFF
    check_key = key ^ 0xBAADF00D
    if ((((check_key >> 5) | (check_key << 27)) + encoded) & mask) != checksum:
        raise SnapshotChanged(label + '校验失败')
    return (((encoded << 5) | (encoded >> 27)) & mask) ^ key


def protected_int(reader, address, label='地图或坐标'):
    header = reader.read(address, 24)
    pointer = struct.unpack_from('<Q', header, 8)[0]
    raw = reader.read(pointer, 10)
    key, checksum = raw[4], 0x9A65
    decoded = bytearray()
    for byte in raw[:4]:
        key = key or 0x2A
        decoded.append(byte ^ key)
        key = (byte + key + 0x2A) & 255
        checksum = (((checksum >> 13) + key) | (checksum << 3)) & 65535
    if (checksum != struct.unpack_from('<H', raw, 8)[0]
            or header[4] != raw[5] or header[16] != raw[6]
            or reader.read(address + 4, 20) != header[4:]
            or reader.read(pointer, 10) != raw):
        raise SnapshotChanged(label + '正在更新')
    return int.from_bytes(decoded, 'little', signed=True)


class LocationReader(ChatReader):
    def qword(self, address):
        return struct.unpack('<Q', self.read(address, 8))[0]

    def viewport(self, width, height, *, anchor=None):
        from .viewport import read_viewport
        return read_viewport(self, width, height, anchor=anchor)

    def npc_screen_position(self, map_id, npc_id, bounds, *, zoom=1.0, offset=(0, 0), anchor=None):
        """Project a unique NPC's resource position into client and desktop pixels."""
        from ..party.resources import FieldResources

        left, top, right, bottom = bounds
        dx, dy = offset
        if not all(type(value) is int for value in (left, top, right, bottom, dx, dy)):
            raise ValueError('客户区边界和点击偏移须为整数像素')
        if not math.isfinite(zoom) or zoom <= 0:
            raise ValueError('游戏视野缩放须为有限正数')
        width, height = right - left, bottom - top

        before = self.position()
        if before['map_id'] != map_id:
            raise SnapshotChanged('NPC定位前地图不符')
        npc = FieldResources(self).npc(map_id, npc_id)
        view = self.viewport(width, height, anchor=anchor)
        if self.viewport(width, height, anchor=anchor) != view or self.position() != before:
            raise SnapshotChanged('NPC定位期间角色、地图或视口变化')

        world = npc['x'], npc['y']
        center_x, center_y = width / 2, height / 2
        x = center_x + (world[0] - view[0] - center_x) * zoom + dx
        y = center_y + (world[1] - view[1] - center_y) * zoom + dy
        if not (0 <= x < width and 0 <= y < height):
            raise SnapshotChanged('NPC目标点不在当前客户区')
        client = round(x), round(y)
        if client[0] >= width or client[1] >= height:
            raise SnapshotChanged('NPC目标点不在当前客户区')
        return dict(map_id=map_id, npc_id=npc['id'], world=world, client=client,
                    screen=(left + client[0], top + client[1]))

    def drops(self):
        """Snapshot of the live field drop map; an unreadable pool is never empty."""
        self.checkpoint()
        stage = self.qword(self.base + CURRENT_STAGE)
        pool = self.qword(self.base + DROP_POOL)
        if not stage or not pool:
            raise SnapshotChanged('当前地图掉落池尚未就绪')
        field = self.qword(stage + 0x1C8)
        if not field:
            raise SnapshotChanged('当前场景尚未就绪')
        map_id = protected_int(self, field + 0x80)
        header = self.read(pool, 0x30)
        table = struct.unpack_from('<Q', header, 0x10)[0]
        capacity = struct.unpack_from('<I', header, 0x18)[0]
        if (struct.unpack_from('<Q', header)[0] != self.base + DROP_POOL_VTABLE
                or not 1 <= capacity <= 65536):
            raise SnapshotChanged('掉落池身份或容量校验失败')
        # The client allocates buckets lazily on the first drop after entering a field.
        if not table and (struct.unpack_from('<I', header, 0x1C)[0]
                          or struct.unpack_from('<I', header, 0x2C)[0]):
            raise SnapshotChanged('掉落池空指针与计数不一致')
        buckets = self.read(table, capacity * 8) if table else b''
        seen, result, snapshots = set(), [], []
        for bucket, node in enumerate(struct.unpack('<' + 'Q' * (len(buckets)//8), buckets)):
            while node:
                self.checkpoint()
                if node in seen or len(seen) >= 10000:
                    raise SnapshotChanged('掉落链表循环或数量异常')
                seen.add(node)
                raw = self.read(node, 0x28)
                vtable, following, drop_id = struct.unpack_from('<QQI', raw)
                obj = struct.unpack_from('<Q', raw, 0x20)[0]
                if (vtable != self.base + DROP_NODE_VTABLE or drop_id % capacity != bucket
                        or not obj or self.qword(obj) != self.base + DROP_VTABLE):
                    raise SnapshotChanged('掉落实体正在更新')
                refs = self.qword(obj + 8)
                if not 0 < refs < 65536:
                    raise SnapshotChanged('掉落实体已释放')
                item = protected_int(self, obj + 0x90)
                x, y = protected_int(self, obj + 0x148), protected_int(self, obj + 0x130)
                if not 1 <= item <= 9999999 or not (-1000000 <= x <= 1000000 and -1000000 <= y <= 1000000):
                    raise SnapshotChanged('掉落物编号或坐标异常')
                result.append(dict(id=drop_id, item_id=item, x=x, y=y))
                snapshots.append((node, raw, obj))
                node = following
        for node, raw, obj in snapshots:
            if self.read(node, 0x28) != raw or self.qword(obj) != self.base + DROP_VTABLE:
                raise SnapshotChanged('读取期间掉落物已变化')
        if (self.qword(self.base + CURRENT_STAGE) != stage
                or self.qword(stage + 0x1C8) != field or protected_int(self, field + 0x80) != map_id
                or self.qword(self.base + DROP_POOL) != pool
                or self.read(pool, 0x30) != header
                or (self.read(table, capacity * 8) if table else b'') != buckets):
            raise SnapshotChanged('读取期间地图或掉落池已变化')
        self.checkpoint()
        return result

    def character_name(self):
        return self.character_identity()[1]

    def character_identity(self):
        self.checkpoint()
        user = self.qword(self.base + LOCAL_USER)
        if not user or self.qword(user) != self.base + USER_VTABLE:
            raise SnapshotChanged('尚未确认当前角色')
        raw = self.read(user + CHARACTER_NAME, CHARACTER_NAME_SIZE)
        end = raw.find(b'\0')
        if end <= 0:
            raise SnapshotChanged('当前角色名称尚未就绪')
        try:
            name = raw[:end].decode('cp950')
        except UnicodeError:
            raise SnapshotChanged('当前角色名称编码无效') from None
        if (not name.isprintable() or any(c.isspace() for c in name)
                or self.read(user + CHARACTER_NAME, CHARACTER_NAME_SIZE) != raw
                or self.qword(self.base + LOCAL_USER) != user
                or self.qword(user) != self.base + USER_VTABLE):
            raise SnapshotChanged('读取期间角色名称已变化')
        self.checkpoint()
        return user, name

    def character_level(self):
        identity = self.character_identity()
        context = self.qword(self.base + FLIGHT_CONTEXT)
        if not context or self.qword(context) != self.base + FLIGHT_CONTEXT_VTABLE:
            raise SnapshotChanged('角色等级数据尚未就绪')
        stats = self.qword(context + CHARACTER_STATS)
        if not stats:
            raise SnapshotChanged('角色等级数据尚未就绪')
        address = stats + CHARACTER_LEVEL
        raw = self.read(address, 12)
        level = decode_flight_stat(raw, '角色等级')
        cached_level = struct.unpack('<I', self.read(context + CACHED_CHARACTER_LEVEL, 4))[0]
        if (not 1 <= level <= 10000
                or cached_level not in (0, level)
                or self.qword(context + CHARACTER_STATS) != stats
                or self.read(address, 12) != raw
                or self.qword(self.base + FLIGHT_CONTEXT) != context
                or self.qword(context) != self.base + FLIGHT_CONTEXT_VTABLE
                or self.character_identity() != identity):
            raise SnapshotChanged('读取期间角色等级已变化或未确认')
        return level

    def mobs(self, *, expected_map_id=None):
        from .mobs import read_live_mobs
        return read_live_mobs(self, expected_map_id=expected_map_id)

    def mob_count(self):
        """Current field's protected live count; unavailable is never zero."""
        self.checkpoint()
        stage = self.qword(self.base + CURRENT_STAGE)
        pool = self.qword(self.base + MOB_POOL)
        if not stage or not pool or self.qword(pool) != self.base + MOB_POOL_VTABLE:
            raise SnapshotChanged('当前地图怪物池尚未就绪')
        count = protected_int(self, pool + MOB_COUNT)
        if (not 0 <= count <= 100000
                or self.qword(self.base + CURRENT_STAGE) != stage
                or self.qword(self.base + MOB_POOL) != pool
                or self.qword(pool) != self.base + MOB_POOL_VTABLE
                or protected_int(self, pool + MOB_COUNT) != count):
            raise SnapshotChanged('读取期间地图或怪物数量已变化')
        self.checkpoint()
        return count

    def flight_state(self, *, dragon_rider=False):
        """Read the backpack or Dragon Rider skill. A failed read is unknown."""
        self.checkpoint()
        user = self.qword(self.base + LOCAL_USER)
        if not user or self.qword(user) != self.base + USER_VTABLE:
            raise SnapshotChanged('尚未确认当前角色')
        context = self.qword(self.base + FLIGHT_CONTEXT)
        if not context or self.qword(context) != self.base + FLIGHT_CONTEXT_VTABLE:
            raise SnapshotChanged('飞行状态上下文尚未就绪')
        stats = self.qword(context + FLIGHT_STATS)
        if not stats:
            raise SnapshotChanged('飞行状态对象尚未就绪')
        address = stats + (DRAGON_FLYING if dragon_rider else NEW_FLYING)
        raw = self.read(address, 24)
        value = decode_flight_stat(raw[:12])
        source = decode_flight_stat(raw[12:])
        if (self.read(address, 24) != raw
                or self.qword(context + FLIGHT_STATS) != stats
                or self.qword(context) != self.base + FLIGHT_CONTEXT_VTABLE
                or self.qword(self.base + FLIGHT_CONTEXT) != context
                or self.qword(self.base + LOCAL_USER) != user
                or self.qword(user) != self.base + USER_VTABLE):
            raise SnapshotChanged('读取期间飞行状态已变化')
        self.checkpoint()
        expected_sources = DRAGON_FLIGHT_SOURCES if dragon_rider else (FREE_FLIGHT_SOURCE,)
        return dict(value=value, source=source, active=value == 1 and source in expected_sources)

    def login_username(self):
        self.checkpoint()
        window = self.qword(self.base + LOGIN_WINDOW)
        stage = self.qword(self.base + CURRENT_STAGE)
        if (not window or not stage
                or self.qword(window) != self.base + LOGIN_WINDOW_VTABLE
                or self.qword(stage) != self.base + LOGIN_STAGE_VTABLE
                or self.qword(window + 0x308) != stage):
            raise SnapshotChanged('未确认当前登录窗口，已取消输入')
        edit = self.qword(window + 0x3C8)
        if not edit or self.qword(edit) != self.base + LOGIN_EDIT_VTABLE:
            raise SnapshotChanged('未确认账号编辑控件，已取消输入')
        pointer = self.qword(edit + 0xE8)
        value = ''
        if pointer:
            header = self.read(pointer - 16, 16)
            refs, capacity, length = struct.unpack_from('<III', header)
            if not (refs < 65536 and length <= capacity <= 1024):
                raise SnapshotChanged('账号字符串结构无效，已取消输入')
            if struct.unpack_from('<I', header, 8)[0] == 0:
                if self.read(pointer, 1) != b'\0':
                    raise SnapshotChanged('账号内容尚未稳定')
            else:
                try:
                    value = read_string(self, pointer, 1024)[:-1].decode('ascii')
                except (ValueError, UnicodeError) as error:
                    raise SnapshotChanged('账号内容无法确认，已取消输入') from error
            if self.read(pointer - 16, 16) != header:
                raise SnapshotChanged('读取期间账号已变化')
            if value and not value.isprintable():
                raise SnapshotChanged('账号包含无效字符，已取消输入')
        if (self.qword(self.base + LOGIN_WINDOW) != window
                or self.qword(self.base + CURRENT_STAGE) != stage
                or self.qword(window) != self.base + LOGIN_WINDOW_VTABLE
                or self.qword(window + 0x308) != stage
                or self.qword(window + 0x3C8) != edit
                or self.qword(edit) != self.base + LOGIN_EDIT_VTABLE
                or self.qword(edit + 0xE8) != pointer):
            raise SnapshotChanged('读取期间登录窗口已变化')
        if pointer and self.read(pointer, length + 1) != value.encode('ascii') + b'\0':
            raise SnapshotChanged('读取期间账号已变化')
        self.checkpoint()
        return value

    def map_names(self, map_id):
        # Same map-id -> streetName/mapName dictionaries used by the minimap title.
        manager = self.qword(self.base + NAME_MANAGER)
        root = manager + 0xE8
        header = self.read(root, 24)
        buckets, capacity, _ = struct.unpack_from('<QII', header)
        if not buckets or not 0 < capacity <= 1000000:
            raise SnapshotChanged('当前地图名称表尚未就绪')
        slot = buckets + (map_id % capacity)*8
        node = self.qword(slot)
        original_node = node
        visited = set()
        while node:
            self.checkpoint()
            if node in visited or len(visited) >= 4096:
                raise SnapshotChanged('地图名称索引不完整')
            visited.add(node)
            before = self.read(node, 56)
            vtable, following, key = struct.unpack_from('<QQI', before)
            if vtable != self.base + MAP_NAME_NODE:
                raise SnapshotChanged('地图名称索引已更换')
            if key == map_id:
                break
            node = following
        else:
            raise SnapshotChanged('等待客户端载入当前地图名称')
        table, capacity, count = struct.unpack_from('<QII', before, 24)
        if not table or not 0 < capacity <= 4096 or not 0 < count <= 4096:
            raise SnapshotChanged('当前地图名称属性无效')
        raw_buckets = self.read(table, capacity*8)
        properties, visited = {}, set()
        for entry in struct.unpack('<' + 'Q'*capacity, raw_buckets):
            while entry:
                self.checkpoint()
                if entry in visited or len(visited) >= count:
                    raise SnapshotChanged('地图名称属性正在更新')
                visited.add(entry)
                raw = self.read(entry, 32)
                vtable, following, key_ptr, value_ptr = struct.unpack('<4Q', raw)
                if vtable != self.base + NAME_PROPERTY_NODE:
                    raise SnapshotChanged('地图名称属性已更换')
                key = read_string(self, key_ptr, 2048)[:-1].decode('cp950')
                if key in ('streetName', 'mapName'):
                    if key in properties:
                        raise SnapshotChanged('地图名称属性重复')
                    properties[key] = read_string(self, value_ptr, 2048)[:-1].decode('cp950')
                if self.read(entry, 32) != raw:
                    raise SnapshotChanged('读取期间地图名称已变化')
                entry = following
        pair = tuple(properties.get(key, '') for key in ('streetName', 'mapName'))
        if (len(visited) != count or not all(s.strip() and len(s) <= 200
                and not any(ord(c) < 32 for c in s) for s in pair)
                or self.read(node, 56) != before or self.read(table, capacity*8) != raw_buckets
                or self.read(root, 24) != header or self.qword(slot) != original_node
                or self.qword(self.base + NAME_MANAGER) != manager):
            raise SnapshotChanged('当前地图名称尚未稳定')
        return pair

    def location(self):
        return self._location(with_names=True)

    def position(self):
        """Validated numeric position, independent of the optional map-name dictionary."""
        return self._location(with_names=False)

    def item_count(self, item_id):
        from .inventory import other_item_count
        return other_item_count(self, item_id)

    def _location(self, *, with_names):
        self.checkpoint()
        user = self.qword(self.base + LOCAL_USER)
        stage = self.qword(self.base + CURRENT_STAGE)
        if not user or not stage or self.qword(user) != self.base + USER_VTABLE:
            raise SnapshotChanged('尚未确认当前角色与地图')
        field = self.qword(stage + 0x1C8)
        map_id = protected_int(self, field + 0x80)
        if not 0 <= map_id < 999999999:
            raise SnapshotChanged('地图编号超出已验证范围')
        if with_names:
            region, name = self.map_names(map_id)
        for attempt in range(2):
            try:
                x = protected_int(self, user + 0x15E0)
                y = protected_int(self, user + 0x15C8)
                break
            except SnapshotChanged:
                if attempt:
                    raise
        if abs(x) > 10000000 or abs(y) > 10000000:
            raise SnapshotChanged('坐标超出已验证范围')
        if (self.qword(self.base + LOCAL_USER) != user
                or self.qword(self.base + CURRENT_STAGE) != stage
                or self.qword(stage + 0x1C8) != field
                or protected_int(self, field + 0x80) != map_id):
            raise SnapshotChanged('读取期间地图已更换')
        self.checkpoint()
        result = dict(map_id=map_id, x=x, y=y)
        if with_names:
            result.update(region=region, map_name=name)
        return result
