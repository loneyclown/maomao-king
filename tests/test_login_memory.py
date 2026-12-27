import struct
import unittest
from unittest.mock import Mock

from maomao.chat.native import SnapshotChanged
from maomao.guard.native import (CURRENT_STAGE, LOGIN_WINDOW, LOGIN_WINDOW_VTABLE,
                                LOGIN_STAGE_VTABLE, LOGIN_EDIT_VTABLE, LocationReader)


class LoginMemoryTests(unittest.TestCase):
    def setUp(self):
        self.reader = LocationReader.__new__(LocationReader)
        self.reader.base = 0x140000000
        self.reader.checkpoint = Mock()
        self.window, self.stage, self.edit, self.text = 0x20000, 0x30000, 0x40000, 0x50000
        self.memory = {}
        for address, value in (
                (self.reader.base + LOGIN_WINDOW, self.window),
                (self.reader.base + CURRENT_STAGE, self.stage),
                (self.window, self.reader.base + LOGIN_WINDOW_VTABLE),
                (self.stage, self.reader.base + LOGIN_STAGE_VTABLE),
                (self.window + 0x308, self.stage),
                (self.window + 0x3C8, self.edit),
                (self.edit, self.reader.base + LOGIN_EDIT_VTABLE),
                (self.edit + 0xE8, self.text)):
            self.memory[address] = struct.pack('<Q', value)
        self.set_text(b'account')
        self.reader.read = self.read

    def set_text(self, value):
        self.memory[self.text - 16] = struct.pack('<4I', 1, len(value), len(value), 0) + value + b'\0'

    def read(self, address, size):
        for start, data in self.memory.items():
            if start <= address and address + size <= start + len(data):
                return data[address-start:address-start+size]
        raise SnapshotChanged('unreadable')

    def test_reads_exact_account_and_accepts_empty_field(self):
        self.assertEqual(self.reader.login_username(), 'account')
        self.set_text(b'')
        self.assertEqual(self.reader.login_username(), '')
        self.memory[self.edit + 0xE8] = struct.pack('<Q', 0)
        self.assertEqual(self.reader.login_username(), '')

    def test_wrong_window_stage_or_edit_is_rejected(self):
        for address in (self.window, self.stage, self.window + 0x308, self.edit):
            original = self.memory[address]
            self.memory[address] = struct.pack('<Q', 0)
            with self.assertRaises(SnapshotChanged):
                self.reader.login_username()
            self.memory[address] = original

    def test_stale_account_string_elsewhere_is_not_used(self):
        self.memory[self.text + 0x100] = b'account\0'
        self.set_text(b'other')
        self.assertEqual(self.reader.login_username(), 'other')

    def test_corrupt_header_and_non_ascii_are_rejected(self):
        for payload in (struct.pack('<4I', 1, 2000, 7, 0) + b'account\0',
                        struct.pack('<4I', 1, 1, 1, 0) + b'\xff\0'):
            self.memory[self.text - 16] = payload
            with self.assertRaises(SnapshotChanged):
                self.reader.login_username()

    def test_window_replacement_during_read_is_rejected(self):
        def read(address, size):
            result = self.read(address, size)
            if address == self.text:
                self.memory[self.reader.base + LOGIN_WINDOW] = struct.pack('<Q', 0x60000)
            return result
        self.reader.read = read
        with self.assertRaises(SnapshotChanged):
            self.reader.login_username()


if __name__ == '__main__':
    unittest.main()
