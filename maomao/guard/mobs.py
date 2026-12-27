"""Read live monster instances and the client's last reported health bars."""
import struct

from ..boss_drops import read_string
from ..chat.native import SnapshotChanged
from .native import CURRENT_STAGE, MOB_POOL, protected_int


MOB_NODE_VTABLE = 0x82E60A8
MOB_VTABLE = 0x82E3D58
LIMBO_MOB_VTABLE = 0x8113870
MOB_IDENTITY = 0x518
MOB_TEMPLATE = 0x520
MOB_X = 0x9E0
MOB_Y = 0x9C8
# The client's HP packet writes A6C. The constructor resets it to -1.
MOB_HP_REPORT = 0xA6C
TEMPLATE_HP_INDEX = 0x9863850
FIELD_BOSS_HP_HANDLER = 0x39BDD40
FIELD_BOSS_HUD = 0x3518
BOSS_HUD_HP = 0x50


def read_mob_table(reader, describe):
    """Apply a reader to each live monster within one validated field snapshot."""
    count = reader.mob_count()
    pool = reader.qword(reader.base + MOB_POOL)
    header = reader.read(pool + 0x68, 16)
    table, capacity = struct.unpack('<QQ', header)
    if not (0 <= capacity <= 4096 and 0 <= count <= 4096
            and (table and capacity or not table and not count)):
        raise SnapshotChanged('当前地图怪物表尚未就绪')
    buckets = reader.read(table, capacity * 8) if table else b''
    seen, checks, rows = set(), [], []
    for (node,) in struct.iter_unpack('<Q', buckets):
        while node:
            if node in seen or len(seen) >= count:
                raise SnapshotChanged('怪物列表正在变化')
            seen.add(node)
            raw = reader.read(node, 32)
            vtable, following, object_id, entry = struct.unpack('<QQI4xQ', raw)
            if vtable != reader.base + MOB_NODE_VTABLE or not entry or not object_id:
                raise SnapshotChanged('怪物节点未确认')
            mob = reader.qword(entry + 8)
            if not mob:
                raise SnapshotChanged('怪物实体尚未就绪')
            mob_type = reader.qword(mob)
            if mob_type - reader.base not in (MOB_VTABLE, LIMBO_MOB_VTABLE):
                raise SnapshotChanged('当前怪物实体类型未适配')
            if reader.read(mob + MOB_IDENTITY, 4) != raw[16:20]:
                raise SnapshotChanged('怪物实例编号正在更新')
            checks.append((node, raw, entry, mob, mob_type))
            rows.append(describe(mob, object_id))
            node = following
    if (len(seen) != count or reader.qword(reader.base + MOB_POOL) != pool
            or reader.read(pool + 0x68, 16) != header
            or (table and reader.read(table, capacity * 8) != buckets)
            or reader.mob_count() != count):
        raise SnapshotChanged('读取期间怪物表正在变化')
    for node, raw, entry, mob, mob_type in checks:
        if (reader.read(node, 32) != raw or reader.qword(entry + 8) != mob
                or reader.qword(mob) != mob_type or reader.read(mob + MOB_IDENTITY, 4) != raw[16:20]):
            raise SnapshotChanged('读取期间怪物实体已变化')
    return rows


def read_boss_hud(reader, stage):
    """Read the exact pair cached by the field's top HP bar handler."""
    try:
        vtable = reader.qword(stage)
        if reader.qword(vtable + 0x240) != reader.base + FIELD_BOSS_HP_HANDLER:
            return None
        field = reader.qword(stage + 0x1C8)
        if not field:
            return None
        hud = reader.qword(field + FIELD_BOSS_HUD)
        if not hud:
            return None
        # Handler 8DA3C0 stores the two packet values after matching mobTemplateID.
        raw = reader.read(hud + BOSS_HUD_HP, 28)
        current, maximum, mob_id = struct.unpack('<qq8xI', raw)
        if (not 0 < mob_id < 100000000 or not 0 <= current <= maximum or not maximum
                or reader.read(hud + BOSS_HUD_HP, len(raw)) != raw
                or reader.qword(field + FIELD_BOSS_HUD) != hud
                or reader.qword(stage + 0x1C8) != field):
            return None
        return dict(mob_id=mob_id, current_hp=str(current), max_hp=str(maximum),
                    hp_percent=current * 100 / maximum)
    except SnapshotChanged:
        return None


def read_live_mobs(reader, *, expected_map_id=None):
    """Return current map and monsters, with missing HP represented as None."""
    stage = reader.qword(reader.base + CURRENT_STAGE)
    if not stage:
        raise SnapshotChanged('当前场景尚未就绪')
    map_id = reader.position()['map_id']
    if expected_map_id is not None and map_id != expected_map_id:
        raise SnapshotChanged('怪物表与角色地图不一致')
    hp_index = None
    templates = {}

    def describe(mob, object_id):
        nonlocal hp_index
        template = reader.qword(mob + MOB_TEMPLATE)
        if not template:
            raise SnapshotChanged('怪物模板未确认')
        if template not in templates:
            mob_id, _, name_ptr = struct.unpack('<IIQ', reader.read(template + 0x80, 16))
            scale = struct.unpack('<i', reader.read(template + 0x120, 4))[0] or 100
            if not 0 < mob_id < 100000000 or not 0 < scale:
                raise SnapshotChanged('怪物模板编号或血条量程未确认')
            name = None
            if name_ptr:
                try:
                    name = read_string(reader, name_ptr, 512)[:-1].decode('cp950')
                except (SnapshotChanged, ValueError):
                    pass
            if hp_index is None:
                hp_index = reader.qword(reader.base + TEMPLATE_HP_INDEX)
            template_max_hp = None
            if hp_index in (0, 1):
                value = reader.qword(template + 0x40 + hp_index * 8)
                if 0 < value < 1 << 63:
                    template_max_hp = str(value)
            templates[template] = mob_id, name, scale, template_max_hp
        mob_id, name, scale, template_max_hp = templates[template]
        x = protected_int(reader, mob + MOB_X, '怪物 X')
        y = protected_int(reader, mob + MOB_Y, '怪物 Y')
        hp_value = struct.unpack('<i', reader.read(mob + MOB_HP_REPORT, 4))[0]
        if not 0 <= hp_value <= scale:
            hp_value = None
        if reader.qword(mob + MOB_TEMPLATE) != template:
            raise SnapshotChanged('读取期间怪物模板已变化')
        return dict(object_id=object_id, mob_id=mob_id, name=name, x=x, y=y,
                    hp_gauge=None if hp_value is None else dict(value=hp_value, maximum=scale),
                    hp_percent=None if hp_value is None else hp_value * 100 / scale,
                    template_max_hp=template_max_hp, current_hp=None, max_hp=None)

    rows = read_mob_table(reader, describe)
    boss_hp = read_boss_hud(reader, stage)
    if boss_hp:
        matches = [row for row in rows if row['mob_id'] == boss_hp['mob_id']]
        if len(matches) == 1:
            matched = matches[0]
            boss_hp['name'] = matched['name']
            boss_hp['object_id'] = matched['object_id']
            matched.update(current_hp=boss_hp['current_hp'], max_hp=boss_hp['max_hp'])
    if (reader.qword(reader.base + CURRENT_STAGE) != stage
            or reader.position()['map_id'] != map_id
            or (hp_index is not None and reader.qword(reader.base + TEMPLATE_HP_INDEX) != hp_index)):
        raise SnapshotChanged('读取期间地图或怪物血量配置已变化')
    return dict(map_id=map_id, count=len(rows), boss_hp=boss_hp,
                monsters=sorted(rows, key=lambda row: row['object_id']))

