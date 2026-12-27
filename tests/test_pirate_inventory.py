import struct
import unittest
from unittest.mock import Mock, patch
from maomao.guard.inventory import other_item_count, ITEM_VTABLE
from maomao.guard.native import FLIGHT_CONTEXT
from maomao.chat.native import SnapshotChanged
from tests.test_familiar_background import Memory

class PirateInventoryTests(unittest.TestCase):
    def setup_memory(self):
        r = Memory()
        r.checkpoint = Mock()
        context, player, array = 0x10000, 0x20000, 0x30000
        r.put(r.base+FLIGHT_CONTEXT, context)
        r.put(context+0x2410, player)
        r.put(player+0x508, array)
        r.write(array-8, struct.pack('<I', 4))
        for slot, quantity in ((1, 2), (2, 3)):
            item = 0x40000+slot*0x100
            r.put(array+slot*16+8, item)
            r.put(item, r.base+ITEM_VTABLE)
            r.write(item+0x4D, bytes([quantity])+bytes(11))
        self.enterContext(patch('maomao.guard.inventory.protected_int', return_value=4001260))
        self.enterContext(patch('maomao.guard.inventory.decode_flight_stat', side_effect=lambda raw, **_: raw[0]))
        return r, array

    def test_counts_all_stacks_and_confirms_stability(self):
        r, array = self.setup_memory()
        self.assertEqual(other_item_count(r, 4001260), 5)

    def test_empty_inventory_is_zero_but_unknown_item_type_is_not_zero(self):
        r, array = self.setup_memory()
        r.write(array, bytes(64))
        self.assertEqual(other_item_count(r, 4001260), 0)
        r.put(array+24, 0x80000)
        r.put(0x80000, 0xDEAD)
        with self.assertRaises(SnapshotChanged): other_item_count(r, 4001260)

    def test_changed_inventory_or_quantity_fails_closed(self):
        r, array = self.setup_memory()
        original = r.read
        calls = [0]
        def changing(address, size):
            result = original(address, size)
            if address == array and size == 64:
                calls[0] += 1
                if calls[0] == 2: return bytes(64)
            return result
        r.read = changing
        with self.assertRaises(SnapshotChanged): other_item_count(r, 4001260)

    def test_unverified_inventory_category_is_rejected(self):
        r, _ = self.setup_memory()
        with self.assertRaises(ValueError): other_item_count(r, 5743003)
