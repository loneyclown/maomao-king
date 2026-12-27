from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import Mock, patch

from maomao.chat.native import SnapshotChanged
from maomao.guard.native import (CURRENT_STAGE, LOCAL_USER, NAME_MANAGER, MAP_NAME_NODE, NAME_PROPERTY_NODE, USER_VTABLE,
                                LocationReader, protected_int)
from maomao.guard.service import GuardService
from maomao.guard.widget import register_widgets
from maomao.widgets import WidgetRegistry


class LocationTests(unittest.TestCase):
    def setUp(self):
        self.reader = LocationReader.__new__(LocationReader)
        self.reader.base = 0x140000000
        self.reader.checkpoint = Mock()
        self.memory = {}
        self.reader.read = self.read

    def read(self, address, size):
        for start, data in self.memory.items():
            if start <= address and address + size <= start + len(data):
                return bytes(data[address-start:address-start+size])
        raise SnapshotChanged('unreadable')

    def secret(self, address, header, payload):
        self.memory[address] = bytes.fromhex(header)
        self.memory[struct.unpack_from('<Q', self.memory[address], 8)[0]] = bytes.fromhex(payload)

    def location_memory(self):
        user, stage, field = 0x20000, 0x30000, 0x40000
        for address, value in [(self.reader.base+LOCAL_USER, user),
                               (self.reader.base+CURRENT_STAGE, stage),
                               (user, self.reader.base+USER_VTABLE), (stage+0x1C8, field)]:
            self.memory[address] = struct.pack('<Q', value)
        # Real read-only samples, independently decoded from the verified client.
        self.secret(field+0x80, '9c75b6012dec1e4ec81209690f000000ca351f4e55555540',
                    '9dcaa4ba192dca00bdff')
        self.secret(user+0x15E0, '1d5d3a0017a1340180833d1f0f000000c3583401ff2fff3f',
                    '7fadd8d6a717c3006ffb')
        self.secret(user+0x15C8, '1e5d3a004da53401f8218b280f0000002e9c3401ff5fff5f',
                    'e30c44b2014d2e00b477')
        return user, stage

    def names(self, address=0x60000, region='格蘭蒂斯', name='瓦洛拉', map_id=410004100):
        manager, buckets = 0x50000, 0x51000
        self.memory[self.reader.base+NAME_MANAGER] = struct.pack('<Q', manager)
        if manager+0xE8 not in self.memory:
            self.memory[manager+0xE8] = struct.pack('<QIIII', buckets, 31, 2, 100, 24)
            self.memory[buckets] = bytearray(31*8)
        slot = (map_id % 31)*8
        previous = struct.unpack_from('<Q', self.memory[buckets], slot)[0]
        raw = bytearray(56)
        struct.pack_into('<QQI', raw, 0, self.reader.base+MAP_NAME_NODE, previous, map_id)
        struct.pack_into('<QIIII', raw, 24, address+0x100, 31, 2, 100, 24)
        self.memory[address] = raw
        struct.pack_into('<Q', self.memory[buckets], slot, address)
        self.memory[address+0x100] = struct.pack('<31Q', address+0x1000, *([0]*30))
        for i, (key, text) in enumerate([('streetName', region), ('mapName', name)]):
            entry = address+0x1000+i*0x400
            following = address+0x1400 if i == 0 else 0
            self.memory[entry] = struct.pack('<4Q', self.reader.base+NAME_PROPERTY_NODE,
                                              following, entry+0x100, entry+0x200)
            for pointer, value in [(entry+0x100, key), (entry+0x200, text)]:
                data = value.encode('cp950')
                self.memory[pointer-16] = struct.pack('<4I', 1, len(data), len(data), 0)+data+b'\0'

    def test_live_coordinates_and_complete_map_names(self):
        self.location_memory()
        self.names()
        self.assertEqual(self.reader.location(), dict(map_id=410004100, region='格蘭蒂斯',
                         map_name='瓦洛拉', x=-552, y=738))

    def test_numeric_position_retains_validation_without_name_dictionary(self):
        self.location_memory()
        self.assertEqual(self.reader.position(), dict(map_id=410004100, x=-552, y=738))
        with self.assertRaises(SnapshotChanged):
            self.reader.location()
        pointer = struct.unpack_from('<Q', self.memory[0x40080], 8)[0]
        self.memory[pointer] = self.memory[pointer][:-1]+b'\0'
        with self.assertRaises(SnapshotChanged):
            self.reader.position()

    def test_coordinate_update_gets_one_fresh_read_before_reporting_unknown(self):
        user, _ = self.location_memory()
        for failures in (1, 2):
            with self.subTest(failures=failures):
                count = 0
                def updating(address, size):
                    nonlocal count
                    if address == user+0x15E0:
                        count += 1
                        if count <= failures:
                            raise SnapshotChanged('坐标正在更新')
                    return self.read(address, size)
                self.reader.read = updating
                if failures == 1:
                    self.assertEqual(self.reader.position()['x'], -552)
                else:
                    with self.assertRaises(SnapshotChanged):
                        self.reader.position()
                self.assertEqual(count, 2)

    def test_corrupt_protection_and_torn_reads_are_rejected(self):
        self.location_memory()
        self.names()
        pointer = struct.unpack_from('<Q', self.memory[0x40080], 8)[0]
        self.memory[pointer] = self.memory[pointer][:-1]+b'\0'
        with self.assertRaises(SnapshotChanged):
            self.reader.location()
        self.location_memory()
        original = self.read
        def torn(address, size):
            raw = original(address, size)
            return b'\0'*size if address == 0x40084 else raw
        self.reader.read = torn
        with self.assertRaises(SnapshotChanged):
            protected_int(self.reader, 0x40080)

    def test_transition_rejects_result_from_previous_stage(self):
        self.location_memory()
        def change_map(_):
            self.memory[self.reader.base+CURRENT_STAGE] = struct.pack('<Q', 0x90000)
            return '瓦洛拉', '瓦洛拉'
        self.reader.map_names = change_map
        with self.assertRaisesRegex(SnapshotChanged, '地图已更换'):
            self.reader.location()

    def test_instance_map_and_normal_map_resolve_without_heap_scan(self):
        self.names()
        self.names(0x70000, '世界綜合Boss模式', '次元的戰場', 993267201)
        self.reader.memory_chunks = Mock(side_effect=AssertionError('No heap scan'))
        self.assertEqual(self.reader.map_names(993267201), ('世界綜合Boss模式', '次元的戰場'))
        self.assertEqual(self.reader.map_names(410004100), ('格蘭蒂斯', '瓦洛拉'))
        with self.assertRaises(SnapshotChanged):
            self.reader.map_names(0)

    def test_title_changes_are_read_on_the_next_poll(self):
        self.names()
        self.assertEqual(self.reader.map_names(410004100)[1], '瓦洛拉')
        pointer = 0x60000+0x1400+0x200
        text = '次元的戰場'.encode('cp950')
        self.memory[pointer-16] = struct.pack('<4I', 1, len(text), len(text), 0)+text+b'\0'
        self.assertEqual(self.reader.map_names(410004100)[1], '次元的戰場')

    def test_collision_chain_cycles_and_missing_title_are_rejected(self):
        self.names()
        self.names(0x70000, map_id=410004131)
        self.assertEqual(self.reader.map_names(410004100)[1], '瓦洛拉')
        struct.pack_into('<Q', self.memory[0x70000], 8, 0x70000)
        with self.assertRaises(SnapshotChanged):
            self.reader.map_names(410004100)
        self.memory[0x70000] = self.memory[0x70000][:8]+struct.pack('<Q', 0x60000)+self.memory[0x70000][16:]
        self.memory[0x60000+0x1400] = struct.pack('<4Q', self.reader.base+NAME_PROPERTY_NODE,
                                             0x61000, 0x61500, 0x61600)
        with self.assertRaises(SnapshotChanged):
            self.reader.map_names(410004100)

    def test_name_dictionary_replaced_during_read_is_rejected(self):
        self.names()
        original = self.read
        def changing(address, size):
            raw = original(address, size)
            if address == 0x61600:
                self.memory[self.reader.base+NAME_MANAGER] = struct.pack('<Q', 0x90000)
            return raw
        self.reader.read = changing
        with self.assertRaises(SnapshotChanged):
            self.reader.map_names(410004100)

    def test_status_clears_previous_location_and_guard_widget_omits_it(self):
        with tempfile.TemporaryDirectory() as directory:
            service = GuardService(Path(directory))
            registry = WidgetRegistry(Path(directory))
            register_widgets(registry, service, Mock(_settings_open=False))
            location = dict(map_id=410004100, region='瓦洛拉', map_name='瓦洛拉', x=-552, y=738)
            service._report('online', '游戏在线', location)
            state = registry.snapshots()['widgets']['guard.overview']
            self.assertEqual([m['label'] for m in state['metrics']], ['守护状态', '当前角色'])
            service.status()['location']['x'] = 0
            self.assertEqual(service.status()['location']['x'], -552)
            service._report('online', '游戏在线', location_error='正在切图')
            state = registry.snapshots()['widgets']['guard.overview']
            self.assertIsNone(service.status()['location'])
            self.assertEqual(service.status()['location_error'], '正在切图')
            self.assertEqual(state['message'], '游戏在线')
            for phase in ('unknown', 'disconnected', 'stopped', 'error'):
                service._report('online', '游戏在线', location)
                service._report(phase, '状态变化')
                self.assertIsNone(service.status()['location'])


if __name__ == '__main__':
    unittest.main()
