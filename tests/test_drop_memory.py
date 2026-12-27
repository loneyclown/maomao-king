"""Live captured drop pool and mutation guards; all reads are offline."""
import json
from pathlib import Path
import struct
import unittest
from unittest.mock import Mock

from maomao.chat.native import SnapshotChanged
from maomao.guard.native import LocationReader, DROP_POOL, CURRENT_STAGE


class DropMemoryTests(unittest.TestCase):
    def setUp(self):
        self.fixture = json.loads(Path('tests/fixtures/moo2-drop-memory.json').read_text(encoding='utf-8'))
        self.reader = LocationReader.__new__(LocationReader)
        self.reader.base = self.fixture['base']
        self.reader.checkpoint = Mock()
        self.memory = {int(a, 16): bytes.fromhex(raw) for a, raw in self.fixture['memory'].items()}
        self.reader.read = self.read
        self.pool = self.fixture['pool']
        self.table = self.reader.qword(self.pool + 0x10)

    def read(self, address, size):
        for start, raw in self.memory.items():
            if start <= address and address + size <= start + len(raw):
                return raw[address-start:address-start+size]
        raise SnapshotChanged('unreadable')

    def test_real_two_drop_capture(self):
        drops = self.reader.drops()
        self.assertEqual(len(drops), 2)
        self.assertEqual([d['id'] for d in drops], [500020, 500021])
        self.assertTrue(all((d['item_id'], d['x'], d['y']) == (4000545, 679, -145) for d in drops))

    def load_empty_capture(self):
        sample = self.fixture['empty_before_first_drop']
        self.memory = {int(a, 16): bytes.fromhex(raw) for a, raw in sample['memory'].items()}

    def test_real_fresh_map_null_bucket_pointer_is_confirmed_empty(self):
        self.load_empty_capture()
        self.assertEqual(self.reader.qword(self.pool+0x10), 0)
        self.assertEqual(self.reader.drops(), [])

    def test_null_buckets_with_nonzero_counters_are_unknown(self):
        self.load_empty_capture()
        original = self.memory[self.pool]
        for offset in (0x1C, 0x2C):
            raw = bytearray(original)
            struct.pack_into('<I', raw, offset, 1)
            self.memory[self.pool] = bytes(raw)
            with self.assertRaisesRegex(SnapshotChanged, '计数不一致'):
                self.reader.drops()

    def test_null_bucket_state_still_rechecks_pool_and_scene(self):
        for target in (self.reader.base+DROP_POOL, self.reader.base+CURRENT_STAGE, self.pool):
            self.setUp()
            self.load_empty_capture()
            reads = 0
            def changing(address, size):
                nonlocal reads
                raw = self.read(address, size)
                if address == self.pool:
                    reads += 1
                    if reads == 1:
                        self.memory[target] = bytes(len(self.memory[target]))
                return raw
            self.reader.read = changing
            with self.assertRaises(SnapshotChanged):
                self.reader.drops()

    def test_empty_buckets_are_empty_even_if_old_objects_remain_in_memory(self):
        self.memory[self.table] = bytes(len(self.memory[self.table]))
        self.assertEqual(self.reader.drops(), [])

    def test_bad_pool_node_object_or_capacity_is_unknown(self):
        targets = [(self.reader.base+DROP_POOL, bytes(8)), (self.pool, bytes(0x30))]
        targets += [(int(o['node'], 16), bytes(0x28)) for o in self.fixture['objects']]
        targets += [(int(o['object'], 16), bytes(0x290)) for o in self.fixture['objects']]
        for address, replacement in targets:
            with self.subTest(address=address):
                original = self.memory[address]
                self.memory[address] = replacement
                with self.assertRaises(SnapshotChanged):
                    self.reader.drops()
                self.memory[address] = original

    def test_corrupt_protected_payload_never_becomes_empty(self):
        obj = int(self.fixture['objects'][0]['object'], 16)
        payload = self.reader.qword(obj+0x98)
        raw = bytearray(self.memory[payload]); raw[8] ^= 1
        self.memory[payload] = bytes(raw)
        with self.assertRaises(SnapshotChanged):
            self.reader.drops()

    def test_cycle_or_wrong_bucket_is_unknown(self):
        node = int(self.fixture['objects'][0]['node'], 16)
        for offset, raw in [(8, struct.pack('<Q', node)), (16, struct.pack('<I', 1))]:
            original = self.memory[node]
            changed = bytearray(original); changed[offset:offset+len(raw)] = raw
            self.memory[node] = bytes(changed)
            with self.assertRaises(SnapshotChanged):
                self.reader.drops()
            self.memory[node] = original

    def test_pool_or_scene_mutation_during_snapshot_is_unknown(self):
        for target in (self.reader.base+CURRENT_STAGE, self.reader.base+DROP_POOL, self.table):
            self.setUp()
            node = int(self.fixture['objects'][0]['node'], 16)
            def changing(address, size):
                raw = self.read(address, size)
                if address == node:
                    self.memory[target] = bytes(len(self.memory[target]))
                return raw
            self.reader.read = changing
            with self.assertRaises(SnapshotChanged):
                self.reader.drops()


if __name__ == '__main__':
    unittest.main()
