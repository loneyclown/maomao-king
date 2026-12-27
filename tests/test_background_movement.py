"""Movement ownership, cancellation and instruction restoration without a game."""
from contextlib import nullcontext
import itertools
import json
from pathlib import Path
import struct
import threading
import unittest
from unittest.mock import Mock, patch

from maomao.actions.background import BackgroundMovement, KEYBOARD_LOCK_FLAGS, MovementBusy, MovementKeysBusy, MovementPositionUnknown, POLL_BRANCHES, SCANS
from maomao.arcane_park import ParkMovement
from maomao.chat.native import SnapshotChanged
from maomao.familiar.input import INPUT, POOL, QUEUE, QUEUE_STATE, GameForeground
from maomao.garden import GardenShortcut
from maomao.party.dragon_rider import DragonFlightMovement
from maomao.party.moo_direct_circuit import MooMovement
from maomao.trade.circuit import SealMovement
from maomao.windows.desktop import Cancelled, Changed
from maomao.guard.native import CURRENT_STAGE, LOCAL_USER
from tests.test_familiar_background import Memory, dispatch


class BackgroundMovementTests(unittest.TestCase):
    def environment(self):
        r = Memory()
        r.stop = threading.Event()
        r.process_identity = (99, 1.0)
        def checkpoint():
            if r.stop.is_set():
                raise Cancelled()
        r.checkpoint = checkpoint
        r.location = Mock(return_value=dict(map_id=410004100, x=0, y=738))
        r.position = r.location
        r.api = Mock()
        r.api.VirtualAllocEx.return_value = 0x90000
        r.api.VirtualFreeEx.return_value = True
        root, pool, app, manager = 0x10000, 0x20000, 0x30000, 0x40000
        for offset, value in ((INPUT, root), (POOL, pool), (0x9863A00, app), (0x95D4098, manager)):
            r.put(r.base+offset, value)
        r.put(app+0x18, 7)
        r.put(manager+0x280, manager+8)
        r.write(root+0x28, struct.pack('<3Q', 123, 0, 0))
        events = struct.pack('<3Q', 5, 6, 7)
        r.write(root+0x48, events)
        r.write(app+0xE0, events)
        for vk, scan in SCANS.items():
            r.write(root+0x64+vk*4, struct.pack('<I', scan))
        for rva, raw in POLL_BRANCHES:
            r.write(r.base+rva, raw)
        r.write(r.base+0x610331A, bytes.fromhex('0f84b1000000'))
        native = dispatch(r)
        native.api = r.api
        native.code_patch = native.restore_active = native.local_event = None
        native.restore_input = []
        native.replace_code = r.write
        native.prepare_event = Mock()
        user = Mock()
        user.IsWindow.return_value = True
        user.IsIconic.return_value = False
        user.GetAsyncKeyState.return_value = 0
        def window_pid(hwnd, pid):
            pid._obj.value = 99
            return 1
        user.GetWindowThreadProcessId.side_effect = window_pid
        sent = []
        def consume(event):
            node = r.qword(root+QUEUE+8)-0x28
            sent.append(struct.unpack_from('<I4xQQ', r.read(node, 64), 0x28))
            r.write(root+QUEUE_STATE, bytes(20))
            r.put(node, r.qword(pool+0x28))
            r.put(pool+0x28, node)
            return 1
        r.api.SetEvent.side_effect = consume
        self.enterContext(patch('maomao.actions.background.ctypes.WinDLL', return_value=user))
        self.enterContext(patch('maomao.actions.background.DialogClient._write_handle', return_value=nullcontext(1)))
        self.enterContext(patch('maomao.actions.background.NativeDispatch', return_value=native))
        self.enterContext(patch('maomao.familiar.input.foreground_pid', return_value=100))
        self.enterContext(patch('maomao.actions.background.foreground_pid', return_value=100))
        return BackgroundMovement(r), r, native, user, sent

    def assert_restored(self, e, r):
        self.assertEqual(r.read(e.root+0x864, 256), bytes(256))
        self.assertEqual(r.read(e.root+QUEUE, 24), bytes(24))
        self.assertEqual(r.read(r.base+0x610331A, 6), bytes.fromhex('0f84b1000000'))
        for rva, raw in POLL_BRANCHES:
            self.assertEqual(r.read(r.base+rva, len(raw)), raw)

    def test_dragon_j_and_down_are_paired_and_only_down_updates_direction_state(self):
        base, reader, _, _, sent = self.environment()
        for key, scan in ((0x28, 0xD0), (0x4A, 0x24)):
            reader.write(base.root+0x64+key*4, struct.pack('<I', scan))
        with DragonFlightMovement(reader) as keys:
            keys.key(0x4A, True)
            self.assertEqual(reader.read(keys.root+0x864+0x4A, 1), b'\x00')
            keys.key(0x4A, False)
            keys.key(0x28, True)
            self.assertEqual(reader.read(keys.root+0x864+0x28, 1), b'\xD0')
        self.assertEqual([key for _, key, _ in sent], [0x4A, 0x4A, 0x28, 0x28])
        self.assert_restored(base, reader)

    def test_dragon_releases_held_key_and_restores_73_entry_sample_on_foreground_switch(self):
        base, reader, _, _, sent = self.environment()
        sample = json.loads((Path(__file__).parent/'fixtures/dragon-rider-inactive-keyboard.json').read_text(encoding='utf-8'))
        reader.position.return_value = dict(map_id=sample['map_id'], x=-506, y=214)
        for vk, scan in DragonFlightMovement.scans.items():
            reader.write(base.root+0x64+vk*4, struct.pack('<I', scan))
        original = bytes.fromhex(sample['keys']) + struct.pack('<4I', *sample['repeat_fields'])
        reader.write(base.root+0x864, original)
        with (self.assertRaises(GameForeground),
              DragonFlightMovement(reader) as movement):
            self.assertEqual(reader.read(base.root+0x864, len(original)), bytes(len(original)))
            movement.key(0x4A, True)
            movement.key(0x4A, False)
            movement.key(0x27, True)
            with patch('maomao.actions.background.foreground_pid', return_value=99):
                movement.wait(.01)
        self.assertEqual([key for _, key, _ in sent], [0x4A, 0x4A, 0x27, 0x27])
        self.assertEqual(reader.read(base.root+0x864, len(original)), original)
        self.assertEqual(reader.read(base.root+QUEUE, 24), bytes(24))
        for rva, raw in POLL_BRANCHES:
            self.assertEqual(reader.read(reader.base+rva, len(raw)), raw)

    def test_moo_sends_f4_and_restores_the_128_entry_map1_snapshot(self):
        base, reader, _, _, sent = self.environment()
        reader.position.return_value = dict(map_id=867155900, x=55, y=72)
        reader.write(base.root+0x64+0x73*4, struct.pack('<I', 0x3E))
        # Map 1 diagnostic at 13:40:58 on 2026-11-29.
        original = bytes.fromhex('00f0') * 128 + struct.pack('<4I', 0xF000F000, 0xF000F000, 0, 0xF000F000)
        reader.write(base.root+0x864, original)
        with MooMovement(reader) as movement:
            self.assertEqual(reader.read(base.root+0x864, len(original)), bytes(len(original)))
            movement.key(0x73, True)
            movement.key(0x73, False)
        self.assertEqual([key for _, key, _ in sent], [0x73, 0x73])
        self.assertEqual(reader.read(base.root+0x864, len(original)), original)

    def test_unfocused_interface_allows_focus_check_but_not_movement(self):
        e, r, _, _, sent = self.environment()
        r.put(e.manager+0x280, 0)
        e.check(for_focus=True)
        with self.assertRaisesRegex(MovementBusy, '游戏界面'):
            e.check()
        r.put(r.base+0x9A03F60, 0x1234)
        with self.assertRaisesRegex(MovementBusy, '游戏对话'):
            e.check(for_focus=True)
        self.assertEqual(sent, [])

    def test_garden_shortcut_accepts_empty_focus_after_dialog_closes(self):
        movement, reader, _, _, sent = self.environment()
        reader.put(movement.manager+0x280, 0)
        with GardenShortcut(reader) as shortcut:
            shortcut.key(0xC0, True)
            shortcut.key(0xC0, False)
        self.assertEqual([key for _, key, _ in sent], [0xC0, 0xC0])
        reader.put(movement.manager+0x280, 0x46000)
        with self.assertRaises(MovementBusy):
            GardenShortcut(reader).check()

    def test_garden_shortcut_preserves_inactive_keyboard_memory_and_polling_code(self):
        movement, reader, _, _, sent = self.environment()
        sample = json.loads((Path(__file__).parent/'fixtures/inactive-keyboard-20261119.json').read_text(encoding='utf-8'))
        inactive = bytes.fromhex(sample['keys'])
        self.assertEqual(len(inactive), 256)
        reader.write(movement.root+0x864, inactive)
        repeat = struct.pack('<4I', *sample['repeat_fields'])
        reader.write(movement.root+0x964, repeat)
        with self.assertRaises(MovementKeysBusy):
            movement.check()
        with GardenShortcut(reader) as shortcut:
            for rva, raw in POLL_BRANCHES:
                self.assertEqual(reader.read(reader.base+rva, len(raw)), raw)
            shortcut.key(0xC0, True)
            shortcut.key(0xC0, False)
        self.assertEqual(reader.read(movement.root+0x864, 256), bytes(inactive))
        self.assertEqual(reader.read(movement.root+0x964, 16), repeat)
        self.assertEqual([key for _, key, _ in sent], [0xC0, 0xC0])
        for rva, raw in POLL_BRANCHES:
            self.assertEqual(reader.read(reader.base+rva, len(raw)), raw)

    def test_movement_still_rejects_unknown_keys_and_repeat_flags(self):
        movement, reader, _, _, sent = self.environment()
        reader.write(movement.root+0x864+0x41, b'\x01')
        with self.assertRaisesRegex(MovementKeysBusy, '41=01/00') as caught:
            movement.check()
        self.assertIn('keys=', caught.exception.diagnostic)
        self.assertIn('flags=00000000', caught.exception.diagnostic)
        reader.write(movement.root+0x864+0x41, b'\0')
        reader.write(movement.root+0x96c, struct.pack('<I', KEYBOARD_LOCK_FLAGS | 1))
        with self.assertRaisesRegex(MovementKeysBusy, '连发或输入标志'):
            movement.check()

    def test_seal_movement_uses_and_restores_a_dormant_keyboard_workspace(self):
        base, reader, _, _, sent = self.environment()
        reader.write(base.root+0x64+0x73*4, struct.pack('<I', 0x3E))
        sample = json.loads((Path(__file__).parent/'fixtures/inactive-keyboard-20261119.json').read_text(encoding='utf-8'))
        original = bytes.fromhex(sample['keys']) + struct.pack('<4I', *sample['repeat_fields'])
        reader.write(base.root+0x864, original)
        with self.assertRaises(Cancelled):
            with SealMovement(reader) as movement:
                self.assertEqual(reader.read(base.root+0x864, len(original)), bytes(len(original)))
                movement.key(0x27, True)
                self.assertEqual(reader.read(base.root+0x864+0x27,1), b'\xcd')
                reader.stop.set()
                movement.wait(.02)
        self.assertEqual(reader.read(base.root+0x864, len(original)), original)
        self.assertEqual([key for _, key, _ in sent], [0x27,0x27])
        self.assertEqual(reader.read(base.root+QUEUE, 24), bytes(24))
        for rva, raw in POLL_BRANCHES:
            self.assertEqual(reader.read(reader.base+rva, len(raw)), raw)

    def test_seal_movement_does_not_replace_state_with_a_recognized_key_held(self):
        base, reader, _, _, sent = self.environment()
        stored = bytearray(272)
        for vk, value in ((4,1),(8,7),(13,6),(16,96),(17,3),(20,113),
                          (0x24,0xFF),(0x25,0xFE),(0x27,0xCD)):
            stored[vk] = value
        reader.write(base.root+0x864, bytes(stored))
        with self.assertRaises(MovementKeysBusy):
            with SealMovement(reader):
                self.fail('Unexpected input was replaced')
        self.assertEqual(reader.read(base.root+0x864, len(stored)), bytes(stored))
        self.assertEqual(sent, [])

    def test_seal_movement_distinguishes_nonrepeating_residue_from_a_held_key(self):
        base, reader, _, user, sent = self.environment()
        reader.write(base.root+0x64+0x73*4, struct.pack('<I', 0x3E))
        reader.write(base.root+0x64+0x08*4, struct.pack('<I', 0x0E))
        # The log showed only the first six entries. The remaining seven are synthetic.
        stored = bytes.fromhex('0c82650010d31c000e915a005357601b') + bytes(256)
        reader.write(base.root+0x864, stored)
        user.GetAsyncKeyState.return_value = 0x8000
        with self.assertRaisesRegex(MovementKeysBusy, '疑似有残值.*共13项') as caught:
            with SealMovement(reader):
                self.fail('A physically held key must block workspace reuse')
        self.assertIn('invalid_scans=12 matched_keys=08', caught.exception.diagnostic)
        self.assertEqual(sent, [])
        self.assertEqual(reader.read(base.root+0x864, len(stored)), stored)

        user.GetAsyncKeyState.return_value = 0
        with SealMovement(reader) as movement:
            self.assertEqual(reader.read(base.root+0x864, len(stored)), bytes(len(stored)))
            movement.key(0x27, True)
        self.assertEqual([key for _, key, _ in sent], [0x27, 0x27])
        self.assertEqual(reader.read(base.root+0x864, len(stored)), stored)

    def test_seal_movement_accepts_backspace_residue_copied_to_an_invalid_key(self):
        base, reader, _, user, sent = self.environment()
        for key, scan in ((0x08, 0x0E), (0x10, 0x2A), (0x73, 0x3E)):
            reader.write(base.root+0x64+key*4, struct.pack('<I', scan))
        # The 2026-11-25 11:42:04 seal-leather log, padded with its trailing zero bytes.
        stored = bytes.fromhex('0c82650010d31cfe0e000000a0a75ffe0e000000').ljust(272, b'\0')
        without_copy = stored[:0x10] + b'\x0f' + stored[0x11:]
        reader.write(base.root+0x864, without_copy)
        with self.assertRaisesRegex(MovementKeysBusy, '仍有可能的按键占用'):
            SealMovement(reader).check()

        reader.write(base.root+0x864, stored)
        user.GetAsyncKeyState.return_value = 0x8000
        with self.assertRaisesRegex(MovementKeysBusy, 'Windows 检测到按键仍按下') as caught:
            SealMovement(reader).check()
        self.assertIn('invalid_scans=12 matched_keys=08 pressed_keys=08', caught.exception.diagnostic)
        self.assertEqual(sent, [])
        self.assertEqual(reader.read(base.root+0x864, len(stored)), stored)

        user.GetAsyncKeyState.return_value = 0
        with SealMovement(reader) as movement:
            self.assertEqual(reader.read(base.root+0x864, len(stored)), bytes(len(stored)))
            movement.key(0x27, True)
        self.assertEqual([key for _, key, _ in sent], [0x27, 0x27])
        self.assertEqual(reader.read(base.root+0x864, len(stored)), stored)

    def test_park_f1_and_movement_restore_a_dormant_keyboard_workspace(self):
        base, reader, _, _, sent = self.environment()
        for key, scan in ParkMovement.scans.items():
            reader.write(base.root+0x64+key*4, struct.pack('<I', scan))
        sample = json.loads((Path(__file__).parent/'fixtures/inactive-keyboard-20261119.json').read_text(encoding='utf-8'))
        original = bytes.fromhex(sample['keys']) + struct.pack('<4I', *sample['repeat_fields'])
        reader.write(base.root+0x864, original)
        with ParkMovement(reader) as movement:
            self.assertEqual(reader.read(base.root+0x864, len(original)), bytes(len(original)))
            movement.key(0x70, True)
            movement.key(0x70, False)
            movement.key(0x27, True)
        self.assertEqual([key for _, key, _ in sent], [0x70, 0x70, 0x27, 0x27])
        self.assertEqual(reader.read(base.root+0x864, len(original)), original)
        self.assertEqual(reader.read(base.root+QUEUE, 24), bytes(24))
        for rva, raw in POLL_BRANCHES:
            self.assertEqual(reader.read(reader.base+rva, len(raw)), raw)

    def test_park_only_accepts_repeated_backspace_residue_after_key_release(self):
        base, reader, _, user, sent = self.environment()
        for key, scan in {**ParkMovement.scans, 0x08: 0x0E}.items():
            reader.write(base.root+0x64+key*4, struct.pack('<I', scan))
        # Live read-only sample from the 2026-11-24 failure.
        original = bytes.fromhex(
            '0e000000c0e60bf70e000000b0f80bf70e00000050c00bf70e00000090f30bf7'
            '0e000000e0c20bf70e00000050e90bf70e00000000f10bf70e00000020f60bf7'
            '0e00000070c50bf70e00000040fb0bf70e00000000c80bf70e000000c0bd0bf7'
            '0e000000e0eb0bf70e000000d0d40bf70e000000f0d90bf70e00000070ee0bf7'
            '0e000000b0cf0bf70e00000060d70bf70e000000d0fd0bf70e00000030e40bf7'
            '0e00000060000cf70e00000080dc0bf70e000000f0020cf70e00000080050cf7'
            '0e00000010080cf70e000000a00a0cf70e000000300d0cf70e000000c00f0cf7'
            '0e00000040d20bf70e00000050120cf70e000000e0140cf70e00000040400cf7'
            '0e00000010240cf70000000050570cf7')
        reader.write(base.root+0x864, original)
        movement = ParkMovement(reader)
        user.GetAsyncKeyState.return_value = 0
        movement.check()
        user.GetAsyncKeyState.return_value = 0x8000
        with self.assertRaisesRegex(MovementKeysBusy, '共157项'):
            movement.check()
        self.assertEqual(reader.read(base.root+0x864, len(original)), original)
        self.assertEqual(sent, [])
        user.GetAsyncKeyState.return_value = 0
        with movement:
            movement.key(0x70, True)
            movement.key(0x70, False)
        self.assertEqual([key for _, key, _ in sent], [0x70, 0x70])
        self.assertEqual(reader.read(base.root+0x864, len(original)), original)

    def test_garden_shortcut_rejects_active_device_and_unknown_keys(self):
        movement, reader, _, _, sent = self.environment()
        reader.put(movement.root+0x30, 123)
        with self.assertRaisesRegex(MovementBusy, '键盘设备'):
            GardenShortcut(reader).check()
        reader.put(movement.root+0x30, 0)
        with GardenShortcut(reader) as shortcut:
            with self.assertRaises(ValueError):
                shortcut.key(0x27, True)
        self.assertEqual(sent, [])

    def test_garden_shortcut_still_rejects_occupied_queue(self):
        movement, reader, _, _, sent = self.environment()
        reader.write(movement.root+QUEUE+4, struct.pack('<I', 1))
        with self.assertRaisesRegex(Changed, '输入队列正在使用'):
            with GardenShortcut(reader):
                self.fail('Must not publish a shortcut into an occupied queue')
        self.assertEqual(sent, [])

    def test_movement_cleanup_only_clears_its_owned_direction(self):
        movement, reader, _, _, sent = self.environment()
        with movement:
            movement.key(0x27, True)
            reader.write(movement.root+0x864+0x41, b'\x01')
        self.assertEqual(reader.read(movement.root+0x864+0x27, 1), b'\0')
        self.assertEqual(reader.read(movement.root+0x864+0x41, 1), b'\x01')

    def test_movement_ignores_but_preserves_the_nonqueue_prefix(self):
        e, r, _, _, sent = self.environment()
        prefix = struct.pack('<I', 4026593280)
        r.write(e.root+QUEUE, prefix)
        with e:
            e.key(0x27, True)
        self.assertEqual(len(sent), 2)
        self.assertEqual(r.read(e.root+QUEUE, 24), prefix+bytes(20))

    def test_direction_survives_space_and_release_does_not_repeat_down(self):
        e, r, native, user, sent = self.environment()
        with e:
            e.key(0x27, True)
            e.key(0x27, True)
            e.key(0x20, True)
            e.key(0x20, False)
            self.assertEqual(r.read(e.root+0x864+0x27, 1), b'\xcd')
            self.assertEqual(r.read(e.root+0x864+0x20, 1), b'\0')
            e.check()
        self.assertEqual([(key, bool(param & 0x80000000)) for _, key, param in sent],
                         [(0x27, False), (0x20, False), (0x20, True), (0x27, True)])
        self.assert_restored(e, r)

    def test_repeated_hold_does_not_reread_coordinates_or_send_another_key(self):
        movement, reader, _, _, sent = self.environment()
        with movement:
            movement.key(0x27, True)
            reader.position.side_effect = SnapshotChanged('坐标正在更新')
            movement.key(0x27, True)
            self.assertEqual(reader.read(movement.root+0x864+0x27, 1), b'\xcd')
        self.assertEqual([bool(param & 0x80000000) for _, _, param in sent], [False, True])

    def test_cancel_after_down_releases_before_raising(self):
        e, r, native, user, sent = self.environment()
        consume = r.api.SetEvent.side_effect
        def cancel(event):
            result = consume(event)
            r.stop.set()
            return result
        r.api.SetEvent.side_effect = cancel
        stop = r.stop
        with self.assertRaises(Cancelled), e:
            e.key(0x27, True)
        self.assertEqual(len(sent), 2)
        self.assertTrue(sent[-1][2] & 0x80000000)
        self.assertIs(r.stop, stop)
        self.assertTrue(stop.is_set())
        self.assert_restored(e, r)

    def test_unknown_location_releases_existing_direction(self):
        e, r, native, user, sent = self.environment()
        with self.assertRaises(MovementPositionUnknown), e:
            e.key(0x25, True)
            r.location.side_effect = SnapshotChanged('位置正在更新')
            e.key(0x20, True)
        self.assertEqual(len(sent), 2)
        self.assert_restored(e, r)

    def test_changed_second_instruction_never_changes_first(self):
        branches = POLL_BRANCHES+((0x610331A, bytes.fromhex('0f84b1000000')),)
        for index in range(1, len(branches)):
            with self.subTest(index=index):
                e, r, native, user, sent = self.environment()
                native.replace_code = Mock(wraps=r.write)
                r.write(r.base+branches[index][0], b'\xcc\xcc')
                with self.assertRaises(Changed), e:
                    pass
                self.assertEqual(r.read(r.base+POLL_BRANCHES[0][0], 2), POLL_BRANCHES[0][1])
                self.assertEqual(sent, [])
                native.replace_code.assert_not_called()
                r.api.VirtualAllocEx.assert_not_called()

    def test_modal_and_map_changes_stop_without_second_press(self):
        for change in ('modal', 'map', 'device'):
            with self.subTest(change=change):
                e, r, native, user, sent = self.environment()
                with self.assertRaises(RuntimeError if change == 'device' else Changed), e:
                    e.key(0x27, True)
                    if change == 'modal':
                        r.put(r.base+0x9A03F60, 1234)
                    elif change == 'map':
                        r.location.return_value = dict(map_id=410004101)
                    else:
                        r.put(e.root+0x30, 1234)
                    if change == 'map':
                        e.key(0x20, True)
                    else:
                        e.wait(.1)
                self.assertLessEqual(len(sent), 2)
                self.assert_restored(e, r)

    def test_invalid_key_never_allocates(self):
        e, r, native, user, sent = self.environment()
        with e:
            with self.assertRaises(ValueError):
                e.key(0x73, True)
        self.assertEqual(sent, [])
        r.api.VirtualAllocEx.assert_not_called()

    def test_rollover_reclaims_nodes_only_after_batch_and_stays_bounded(self):
        e, r, native, user, sent = self.environment()
        with e:
            for _ in range(33):
                e.key(0x27, True)
                e.key(0x27, False)
            self.assertEqual(e.node_count, 2)
            self.assertEqual(r.api.VirtualAllocEx.call_count, 2)
        self.assertEqual(len(sent), 66)
        self.assertEqual(r.api.VirtualFreeEx.call_count, 2)
        self.assert_restored(e, r)

    def test_teleport_keeps_direction_during_space_and_releases_at_end(self):
        e, r, native, user, sent = self.environment()
        observed = []
        def waiting(seconds):
            e.check()
            observed.append((seconds, set(e.held)))
        with e:
            e.wait = waiting
            e.teleport('right')
        self.assertEqual(observed, [(.12, {0x27}), (.15, {0x27, 0x20}), (.1, {0x27})])
        self.assertEqual(len(sent), 4)
        self.assert_restored(e, r)

    def test_timeout_is_not_resent_and_restores_polling(self):
        e, r, native, user, sent = self.environment()
        r.api.SetEvent.side_effect = None
        r.api.SetEvent.return_value = True
        with patch('maomao.actions.background.time.monotonic', side_effect=itertools.count(0, 2)):
            with self.assertRaises(RuntimeError), e:
                e.key(0x27, True)
        self.assertEqual(r.api.SetEvent.call_count, 2)  # One down, one cleanup release; no repeated down.
        self.assert_restored(e, r)

    def test_up_teleport_holds_up_through_space_and_restores(self):
        e, r, native, user, sent = self.environment()
        observed = []
        def waiting(seconds):
            e.check()
            observed.append((set(e.held), r.read(e.root+0x864+0x26, 1)))
        with e:
            e.wait = waiting
            e.teleport('up')
        self.assertEqual(observed, [({0x26}, b'\xc8'), ({0x26, 0x20}, b'\xc8'), ({0x26}, b'\xc8')])
        self.assertEqual([(vk, bool(param & 0x80000000)) for _, vk, param in sent],
                         [(0x26, False), (0x20, False), (0x20, True), (0x26, True)])
        self.assert_restored(e, r)

    def test_up_is_not_a_horizontal_walk_direction(self):
        e, r, native, user, sent = self.environment()
        with e:
            with self.assertRaises(ValueError):
                e.walk('up', .1)
        self.assertEqual(sent, [])
        self.assert_restored(e, r)

    def test_portal_change_can_release_up_on_same_input_owner(self):
        e, r, native, user, sent = self.environment()
        with e:
            e.key(0x26, True)
            r.put(r.base+CURRENT_STAGE, 0x50000)
            r.put(r.base+LOCAL_USER, 0x60000)
        self.assertEqual([(vk, bool(param & 0x80000000)) for _, vk, param in sent],
                         [(0x26, False), (0x26, True)])
        self.assert_restored(e, r)

    def test_f1_tap_does_not_hold_a_direction_state(self):
        e, r, native, user, sent = self.environment()
        with e:
            e.key(0x70, True)
            self.assertEqual(r.read(e.root+0x864, 256), bytes(256))
            e.key(0x70, False)
        self.assertEqual([(vk, bool(param & 0x80000000)) for _, vk, param in sent],
                         [(0x70, False), (0x70, True)])
        self.assert_restored(e, r)

    def test_pickup_z_keeps_held_direction_and_restores(self):
        e, r, native, user, sent = self.environment()
        with e:
            e.key(0x27, True)
            e.key(0x5A, True)
            e.check()
            self.assertEqual(r.read(e.root+0x864+0x27, 1), b'\xcd')
            self.assertEqual(r.read(e.root+0x864+0x5A, 1), b'\0')
            e.key(0x5A, False)
        self.assertEqual([(vk, bool(param & 0x80000000)) for _, vk, param in sent],
                         [(0x27, False), (0x5A, False), (0x5A, True), (0x27, True)])
        self.assert_restored(e, r)

    def test_walk_to_continuous_approach_then_stable_fine_adjustment(self):
        e, r, native, user, sent = self.environment()
        location = dict(map_id=e.map_id, x=0, y=738)
        r.location.side_effect = lambda: dict(location)
        clock, held_waits = [0.], []
        def step(seconds):
            e.check()
            clock[0] += seconds
            held_waits.append(bool(e.held))
            location['x'] += 20 if 0x27 in e.held else -20 if 0x25 in e.held else 0
        with patch('maomao.actions.background.time.monotonic', side_effect=lambda: clock[0]), e:
            e.wait = step
            result = e.walk_to(300)
            self.assertEqual(result['x'], 300)
            self.assertFalse(e.held)
        self.assertTrue(all(held_waits[:10]))
        self.assertTrue(all(vk == 0x27 for _, vk, _ in sent))
        self.assertEqual([bool(parameter & 0x80000000) for _, _, parameter in sent], [False, True]*3)
        self.assert_restored(e, r)

    def test_walk_to_releases_before_reversing_after_overshoot(self):
        e, r, native, user, sent = self.environment()
        location = dict(map_id=e.map_id, x=0, y=738)
        r.location.side_effect = lambda: dict(location)
        def step(seconds):
            location['x'] += 130 if 0x27 in e.held else -20 if 0x25 in e.held else 0
        with e:
            e.wait = step
            self.assertLessEqual(abs(e.walk_to(100)['x']-100), 10)
        self.assertEqual([(vk, bool(parameter & 0x80000000)) for _, vk, parameter in sent],
                         [(0x27, False), (0x27, True), (0x25, False), (0x25, True)])
        self.assert_restored(e, r)

    def test_walk_to_timeout_releases_a_stuck_direction(self):
        e, r, native, user, sent = self.environment()
        clock = [0.]
        with patch('maomao.actions.background.time.monotonic', side_effect=lambda: clock[0]):
            with self.assertRaises(TimeoutError), e:
                e.wait = lambda seconds: clock.__setitem__(0, clock[0]+seconds)
                e.walk_to(100, timeout=.1)
        self.assertEqual(len(sent), 2)
        self.assert_restored(e, r)

    def test_walk_to_unknown_position_releases_then_confirms_before_resuming(self):
        e, r, native, user, sent = self.environment()
        location = dict(map_id=e.map_id, x=0, y=738)
        fail = [False]
        failed = [False]
        def read():
            if fail[0]:
                fail[0] = False
                failed[0] = True
                raise SnapshotChanged('位置正在更新')
            return dict(location)
        r.location.side_effect = read
        def step(seconds):
            if e.held:
                location['x'] += 20
                if not failed[0]:
                    fail[0] = True
        with e:
            e.wait = step
            self.assertEqual(e.walk_to(60)['x'], 60)
        self.assertGreaterEqual(len(sent), 4)
        self.assert_restored(e, r)

    def test_walk_to_platform_change_stops_and_releases(self):
        e, r, native, user, sent = self.environment()
        location = dict(map_id=e.map_id, x=0, y=738)
        r.location.side_effect = lambda: dict(location)
        with self.assertRaises(Changed), e:
            e.wait = lambda seconds: location.update(y=750)
            e.walk_to(100)
        self.assertEqual(len(sent), 2)
        self.assert_restored(e, r)

    def test_walk_to_persistent_unknown_never_sends_a_direction(self):
        e, r, native, user, sent = self.environment()
        clock = [0.]
        with patch('maomao.actions.background.time.monotonic', side_effect=lambda: clock[0]):
            with self.assertRaises(SnapshotChanged), e:
                r.location.side_effect = SnapshotChanged('无法确认坐标')
                e.wait = lambda seconds: clock.__setitem__(0, clock[0]+seconds)
                e.walk_to(100)
        self.assertEqual(sent, [])
        self.assertGreaterEqual(clock[0], 1)
        self.assert_restored(e, r)

    def test_walk_to_rejects_invalid_target_before_input(self):
        e, r, native, user, sent = self.environment()
        with e:
            for args in ((float('nan'), {}), (True, {}), (100, {'tolerance': 0}), (100, {'timeout': float('inf')})):
                with self.assertRaises(ValueError):
                    e.walk_to(args[0], **args[1])
        self.assertEqual(sent, [])


if __name__ == '__main__':
    unittest.main()
