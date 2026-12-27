import json
from pathlib import Path
import struct
import unittest
from unittest.mock import Mock, patch

from maomao.chat.native import SnapshotChanged
from maomao.guard.mobs import (
    BOSS_HUD_HP, FIELD_BOSS_HP_HANDLER, FIELD_BOSS_HUD, LIMBO_MOB_VTABLE, MOB_NODE_VTABLE, TEMPLATE_HP_INDEX,
)
from maomao.guard.native import LocationReader, CURRENT_STAGE, MOB_POOL, MOB_POOL_VTABLE, MOB_COUNT

SAMPLE = json.loads((Path(__file__).parent/'fixtures/mob-count-memory.json').read_text(encoding='utf-8'))


class MobCountMemoryTests(unittest.TestCase):
    def setUp(self):
        self.reader = LocationReader.__new__(LocationReader)
        self.reader.base = 0x140000000
        self.reader.checkpoint = Mock()
        self.pool, self.stage = 0x20000, 0x30000
        self.field = self.pool+MOB_COUNT
        header = bytes.fromhex(SAMPLE['header'])
        self.payload = struct.unpack_from('<Q', header, 8)[0]
        self.memory = {self.reader.base+CURRENT_STAGE: struct.pack('<Q', self.stage),
                       self.reader.base+MOB_POOL: struct.pack('<Q', self.pool),
                       self.pool: struct.pack('<Q', self.reader.base+MOB_POOL_VTABLE),
                       self.field: header, self.payload: bytes.fromhex(SAMPLE['payload'])}
        self.reader.read = self.read

    def read(self, address, size):
        for start, raw in self.memory.items():
            if start <= address and address+size <= start+len(raw):
                return raw[address-start:address-start+size]
        raise SnapshotChanged('unreadable')

    def test_real_post_clear_sample_is_zero(self):
        self.assertEqual(self.reader.mob_count(), 0)

    def test_live_mobs_distinguishes_zero_report_and_unknown_without_rounding_template_hp(self):
        reader = self.reader
        reader.position = Mock(return_value=dict(map_id=410009100))
        reader.mob_count = Mock(return_value=1)
        table, node, entry, mob, template, name = range(0x40000, 0xA0000, 0x10000)
        identity = 500123
        maximum = 10000000000000001
        label = '幽靈 A'.encode('cp950')
        obj = bytearray(0xA70)
        struct.pack_into('<Q', obj, 0, reader.base + LIMBO_MOB_VTABLE)
        struct.pack_into('<I', obj, 0x518, identity)
        struct.pack_into('<Q', obj, 0x520, template)
        self.memory.update({
            self.pool + 0x68: struct.pack('<QQ', table, 2),
            table: struct.pack('<2Q', node, 0),
            node: struct.pack('<QQIIQ', reader.base + MOB_NODE_VTABLE, 0, identity, 0xDEADBEEF, entry),
            entry + 8: struct.pack('<Q', mob),
            mob: obj,
            template + 0x80: struct.pack('<IIQ', 8880860, 0, name),
            template + 0x120: struct.pack('<i', 1000),
            template + 0x40: struct.pack('<Q', maximum),
            reader.base + TEMPLATE_HP_INDEX: bytes(8),
            name - 16: struct.pack('<4I', 1, len(label), len(label), 0) + label + b'\0',
        })
        with patch('maomao.guard.mobs.protected_int', side_effect=lambda _, address, label:
                   -29 if address == mob + 0x9E0 else 3):
            for raw, percent in ((1, 0.1), (0, 0.0), (-1, None)):
                with self.subTest(raw=raw):
                    struct.pack_into('<i', obj, 0xA6C, raw)
                    sample = reader.mobs(expected_map_id=410009100)
                    self.assertEqual(sample['count'], 1)
                    self.assertEqual(sample['monsters'][0], dict(
                        object_id=identity, mob_id=8880860, name='幽靈 A', x=-29, y=3,
                        hp_gauge=None if percent is None else dict(value=raw, maximum=1000),
                        hp_percent=percent, template_max_hp=str(maximum), current_hp=None, max_hp=None))
            tracked = dict(mob_id=8880860, current_hp='1', max_hp=str(maximum), hp_percent=0.000001)
            with patch('maomao.guard.mobs.read_boss_hud', return_value=tracked):
                sample = reader.mobs()
            self.assertEqual(sample['boss_hp']['object_id'], identity)
            self.assertEqual(sample['monsters'][0]['current_hp'], '1')
            self.assertIsNone(sample['monsters'][0]['hp_percent'])
            reader.position.side_effect = [dict(map_id=410009100), dict(map_id=410009200)]
            with self.assertRaises(SnapshotChanged):
                reader.mobs()

    def test_limbo_top_bar_preserves_exact_hp_and_rejects_mixed_updates(self):
        reader = self.reader
        reader.position = Mock(return_value=dict(map_id=410009300))
        field, hud, vtable = 0x40000, 0x50000, reader.base + 0x82750C0
        current, maximum = 500000000000000001, 1000000000000000000
        self.memory.update({
            self.pool + 0x68: bytes(16),
            self.stage: struct.pack('<Q', vtable),
            vtable + 0x240: struct.pack('<Q', reader.base + FIELD_BOSS_HP_HANDLER),
            self.stage + 0x1C8: struct.pack('<Q', field),
            field + FIELD_BOSS_HUD: struct.pack('<Q', hud),
            hud + BOSS_HUD_HP: struct.pack('<qq8xI', current, maximum, 8881335),
        })
        self.assertEqual(reader.mobs()['boss_hp'], dict(
            mob_id=8881335, current_hp=str(current), max_hp=str(maximum), hp_percent=50.0))

        def change_hp(address, size):
            raw = self.read(address, size)
            if address == hud + BOSS_HUD_HP:
                self.memory[address] = struct.pack('<qq8xI', current - 1, maximum, 8881335)
            return raw

        reader.read = change_hp
        self.assertIsNone(reader.mobs()['boss_hp'])

    def test_empty_live_table_includes_no_stale_objects(self):
        self.reader.position = Mock(return_value=dict(map_id=410004100))
        self.memory[self.pool + 0x68] = bytes(16)
        self.assertEqual(self.reader.mobs(), dict(map_id=410004100, count=0, boss_hp=None, monsters=[]))
        with self.assertRaises(SnapshotChanged):
            self.reader.mobs(expected_map_id=410009100)

    def test_real_map4_sample_has_eight_live_monsters(self):
        sample=SAMPLE['positive']
        header=bytes.fromhex(sample['header'])
        pointer=struct.unpack_from('<Q',header,8)[0]
        self.memory[self.field]=header
        self.memory[pointer]=bytes.fromhex(sample['payload'])
        self.assertEqual(self.reader.mob_count(),8)

    def test_nonzero_count_is_returned_and_impossible_counts_are_unknown(self):
        with patch('maomao.guard.native.protected_int', return_value=12):
            self.assertEqual(self.reader.mob_count(), 12)
        for count in (-1, 100001):
            with patch('maomao.guard.native.protected_int', return_value=count), self.assertRaises(SnapshotChanged):
                self.reader.mob_count()

    def test_real_map5_same_room_before_and_after_f1(self):
        samples=SAMPLE['map5_transition']
        self.assertEqual([sample['count'] for sample in samples],[1,0])
        for sample in samples:
            with self.subTest(count=sample['count']):
                header=bytes.fromhex(sample['header'])
                pointer=struct.unpack_from('<Q',header,8)[0]
                self.memory[self.field]=header
                self.memory[pointer]=bytes.fromhex(sample['payload'])
                self.assertEqual(self.reader.mob_count(),sample['count'])

    def test_bad_checksum_or_unreadable_payload_never_becomes_zero(self):
        raw = bytearray(self.memory[self.payload])
        raw[8] ^= 1
        self.memory[self.payload] = bytes(raw)
        with self.assertRaises(SnapshotChanged):
            self.reader.mob_count()
        del self.memory[self.payload]
        with self.assertRaises(SnapshotChanged):
            self.reader.mob_count()

    def test_missing_stage_pool_or_wrong_vtable_is_unknown(self):
        for address in (self.reader.base+CURRENT_STAGE, self.reader.base+MOB_POOL, self.pool):
            original = self.memory[address]
            self.memory[address] = bytes(8)
            with self.assertRaises(SnapshotChanged):
                self.reader.mob_count()
            self.memory[address] = original

    def test_scene_or_pool_change_during_read_is_unknown(self):
        for target in (self.reader.base+CURRENT_STAGE, self.reader.base+MOB_POOL, self.pool):
            self.setUp()
            def changed(address, size):
                raw = self.read(address, size)
                if address == self.field:
                    self.memory[target] = bytes(8)
                return raw
            self.reader.read = changed
            with self.assertRaises(SnapshotChanged):
                self.reader.mob_count()

    def test_count_change_between_valid_reads_is_unknown(self):
        with patch('maomao.guard.native.protected_int', side_effect=[0, 1]), self.assertRaises(SnapshotChanged):
            self.reader.mob_count()


if __name__ == '__main__':
    unittest.main()
