import json
from pathlib import Path
import struct
import unittest
from unittest.mock import Mock

from maomao.chat.native import SnapshotChanged
from maomao.guard.native import (LocationReader, LOCAL_USER, USER_VTABLE, FLIGHT_CONTEXT,
                                FLIGHT_CONTEXT_VTABLE, FLIGHT_STATS, NEW_FLYING, DRAGON_FLYING)


SAMPLES = json.loads((Path(__file__).parent/'fixtures/free-flight-memory.json').read_text(encoding='utf-8'))['samples']


class FlightMemoryTests(unittest.TestCase):
    def setUp(self):
        self.reader = LocationReader.__new__(LocationReader)
        self.reader.base = 0x140000000
        self.reader.checkpoint = Mock()
        self.user, self.context, self.stats = 0x20000, 0x30000, 0x40000
        self.memory = {address: struct.pack('<Q', value) for address, value in (
            (self.reader.base+LOCAL_USER, self.user),
            (self.user, self.reader.base+USER_VTABLE),
            (self.reader.base+FLIGHT_CONTEXT, self.context),
            (self.context, self.reader.base+FLIGHT_CONTEXT_VTABLE),
            (self.context+FLIGHT_STATS, self.stats))}
        self.field = self.stats+NEW_FLYING
        self.memory[self.field] = bytes.fromhex(SAMPLES[1]['raw'])
        self.reader.read = self.read

    def read(self, address, size):
        for start, data in self.memory.items():
            if start <= address and address+size <= start+len(data):
                return data[address-start:address-start+size]
        raise SnapshotChanged('unreadable')

    def test_recorded_off_on_expired_samples(self):
        for sample in SAMPLES:
            with self.subTest(sample=sample['time']):
                self.memory[self.field] = bytes.fromhex(sample['raw'])
                self.assertEqual(self.reader.flight_state(), dict(
                    value=sample['value'], source=sample['source'], active=sample['value'] == 1))

    def test_active_value_with_another_source_is_not_backpack(self):
        self.memory[self.field] = bytes.fromhex(SAMPLES[1]['raw'])[:12]+bytes.fromhex(SAMPLES[0]['raw'])[12:]
        self.assertEqual(self.reader.flight_state(), dict(value=1, source=0, active=False))

    def test_dragon_skill_and_backpack_use_separate_protected_fields(self):
        # Map 240080100 with J active in the 2026-11-19 capture.
        self.memory[self.stats+DRAGON_FLYING] = bytes.fromhex('fc132a389f50c1e9be8fd575080237f35ca9c8d7ec801502')
        self.memory[self.field] = bytes.fromhex(SAMPLES[0]['raw'])
        self.assertEqual(self.reader.flight_state(dragon_rider=True), dict(value=1, source=170011026, active=True))
        self.assertEqual(self.reader.flight_state(), dict(value=0, source=0, active=False))

    def test_dragon_accepts_logged_alternate_source_and_rejects_backpack_source(self):
        # Synthetic encoded fields for the logged source and the unrelated backpack source.
        flying = bytes.fromhex('fc132a389f50c1e9be8fd575')
        for source, raw, active in (
            (20021026, '00000000f98b091079fbde7d', True),
            (30021237, '00000000b3500ea833c0e315', False),
        ):
            with self.subTest(source=source):
                self.memory[self.stats+DRAGON_FLYING] = flying+bytes.fromhex(raw)
                self.assertEqual(self.reader.flight_state(dragon_rider=True),
                                 dict(value=1, source=source, active=active))

    def test_checksum_failure_in_either_field_is_unknown(self):
        for offset in (8, 20):
            raw = bytearray.fromhex(SAMPLES[1]['raw'])
            raw[offset] ^= 1
            self.memory[self.field] = bytes(raw)
            with self.assertRaises(SnapshotChanged):
                self.reader.flight_state()

    def test_unavailable_or_wrong_objects_are_unknown(self):
        for address in (self.reader.base+LOCAL_USER, self.user,
                        self.reader.base+FLIGHT_CONTEXT, self.context, self.context+FLIGHT_STATS):
            before = self.memory[address]
            self.memory[address] = bytes(8)
            with self.assertRaises(SnapshotChanged):
                self.reader.flight_state()
            self.memory[address] = before
        del self.memory[self.field]
        with self.assertRaises(SnapshotChanged):
            self.reader.flight_state()

    def test_state_or_pointer_replacement_during_read_is_unknown(self):
        for target, replacement in (
                (self.field, bytes.fromhex(SAMPLES[2]['raw'])),
                (self.context+FLIGHT_STATS, struct.pack('<Q', 0x50000))):
            self.setUp()
            def changing(address, size):
                raw = self.read(address, size)
                if address == self.field:
                    self.memory[target] = replacement
                return raw
            self.reader.read = changing
            with self.assertRaises(SnapshotChanged):
                self.reader.flight_state()


if __name__ == '__main__':
    unittest.main()
