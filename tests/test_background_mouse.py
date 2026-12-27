from contextlib import nullcontext
import struct
import threading
import unittest
from unittest.mock import Mock, patch
from maomao.actions.background_mouse import click
from maomao.chat.native import SnapshotChanged
from maomao.familiar.input import INPUT, POOL, QUEUE, QUEUE_STATE
from maomao.windows.desktop import Changed, Cancelled
from tests.test_familiar_background import Memory, dispatch

class BackgroundMouseTests(unittest.TestCase):
    def setup_memory(self):
        r = Memory()
        r.stop, r.process_identity, r.checkpoint = threading.Event(), (99, 1.0), Mock()
        r.position = Mock(return_value=dict(map_id=925100500, x=0, y=238))
        root, pool, app, keyboard = 0x10000, 0x20000, 0x30000, 0x40000
        for offset, value in ((INPUT, root), (POOL, pool), (0x9863A00, app)):
            r.put(r.base+offset, value)
        r.put(app+0x18, 7)
        r.put(root+0x28, keyboard)
        event = struct.pack('<3Q', 1, 2, 3)
        r.write(app+0xE0, event)
        r.write(root+0x48, event)
        r.write(r.base+0x610331A, bytes.fromhex('0f84b1000000'))
        r.api = Mock()
        r.api.VirtualAllocEx.return_value = 0x90000
        r.api.VirtualFreeEx.return_value = True
        d = dispatch(r)
        d.api, d.restore_active, d.local_event = r.api, None, None
        d.restore_input, d.code_patch = [], None
        d.replace_code = r.write
        d.prepare_event = Mock()
        sent = []
        def consume(_):
            node = r.qword(root+QUEUE+8)-0x28
            sent.append(struct.unpack_from('<I', r.read(node, 64), 0x28)[0])
            r.write(root+QUEUE_STATE, bytes(20))
            r.put(node, r.qword(pool+0x28))
            r.put(pool+0x28, node)
            return 1
        r.api.SetEvent.side_effect = consume
        self.enterContext(patch('maomao.actions.background_mouse.NativeDispatch', return_value=d))
        self.enterContext(patch('maomao.actions.background_mouse.DialogClient._write_handle', return_value=nullcontext(1)))
        self.enterContext(patch('maomao.actions.background_mouse.geometry', return_value=dict(hwnd=7,width=1920,height=1080,dpi=96)))
        self.enterContext(patch('maomao.actions.background_mouse.foreground_pid', return_value=100))
        self.enterContext(patch('maomao.familiar.input.foreground_pid', return_value=100))
        self.enterContext(patch('maomao.actions.background_mouse.time.sleep'))
        return r, root, app, sent

    def restored(self, r, root):
        self.assertEqual(r.read(root+0x38, 16), bytes(16))
        self.assertEqual(r.read(root+0x978, 8), bytes(8))
        self.assertEqual(r.read(root+QUEUE, 24), bytes(24))
        self.assertEqual(r.read(r.base+0x610331A, 6), bytes.fromhex('0f84b1000000'))

    def test_world_click_posts_one_gesture_and_restores_devices(self):
        r, root, app, sent = self.setup_memory()
        click(r, 484, 360, 925100500)
        self.assertEqual(sent, [0x200, 0x201, 0x202])
        self.restored(r, root)

    def test_transient_initial_position_read_publishes_only_one_gesture(self):
        r, root, _, sent = self.setup_memory()
        from itertools import chain, repeat
        r.position.side_effect = chain([SnapshotChanged("map updating")], repeat(r.position.return_value))
        click(r, 484, 360, 925100500)
        self.assertEqual(sent, [0x200, 0x201, 0x202])
        self.restored(r, root)

    def test_focus_click_uses_current_client_dimensions(self):
        reader, root, _, sent = self.setup_memory()
        consume = reader.api.SetEvent.side_effect
        points = []
        def record(event):
            points.append(struct.unpack('<2i', reader.read(root+0x978, 8)))
            return consume(event)
        reader.api.SetEvent.side_effect = record
        with patch('maomao.actions.background_mouse.geometry',
                   return_value=dict(hwnd=7, width=1280, height=720, dpi=120)):
            click(reader, 960, 200, 925100500, no_modal=True, reference_size=(1920, 1080))
        self.assertEqual(points, [(640, 133)]*3)
        self.assertEqual(sent, [0x200, 0x201, 0x202])
        self.restored(reader, root)

    def test_lobby_click_preserves_nonqueue_prefix_and_rejects_real_queue_occupancy(self):
        r, root, _, sent = self.setup_memory()
        r.position.return_value['map_id'] = 100030301
        prefix = struct.pack('<I', 4026593280)
        r.write(root+QUEUE, prefix)
        r.write(root+QUEUE+8, struct.pack('<Q', 0x12340))
        with self.assertRaisesRegex(Changed, '队列正在使用'):
            click(r, 541, 582, 100030301)
        self.assertEqual(sent, [])
        r.api.VirtualAllocEx.assert_not_called()
        r.write(root+QUEUE_STATE, bytes(20))
        click(r, 541, 582, 100030301)
        self.assertEqual(sent, [0x200, 0x201, 0x202])
        self.assertEqual(r.read(root+QUEUE, 24), prefix+bytes(20))

    def test_npc_transition_after_down_still_releases_once(self):
        r, root, app, sent = self.setup_memory()
        consume = r.api.SetEvent.side_effect
        def transition(event):
            result = consume(event)
            if len(sent) == 2: r.position.return_value['map_id'] = 925100600
            return result
        r.api.SetEvent.side_effect = transition
        click(r, 484, 360, 925100500, destination=925100600)
        self.assertEqual(sent, [0x200, 0x201, 0x202])
        self.restored(r, root)

    def test_cancel_after_down_finishes_up_and_preserves_original_cancel(self):
        r, root, app, sent = self.setup_memory()
        stop, consume = r.stop, r.api.SetEvent.side_effect
        def cancel(event):
            result = consume(event)
            if len(sent) == 2: stop.set()
            return result
        r.api.SetEvent.side_effect = cancel
        with self.assertRaises(Cancelled): click(r, 484, 360, 925100500)
        self.assertEqual(sent[-1], 0x202)
        self.assertIs(r.stop, stop)
        self.assertTrue(stop.is_set())
        self.restored(r, root)

    def test_wrong_map_bounds_or_foreground_never_publishes(self):
        r, root, app, sent = self.setup_memory()
        with self.assertRaises(ValueError): click(r, 3000, 10, 925100500)
        with self.assertRaises(Changed): click(r, 484, 360, 925100600)
        with patch('maomao.actions.background_mouse.foreground_pid', return_value=99), self.assertRaises(Changed):
            click(r, 484, 360, 925100500)
        self.assertEqual(sent, [])

    def test_replaced_input_owner_never_writes_old_device_during_cleanup(self):
        r, root, app, sent = self.setup_memory()
        consume = r.api.SetEvent.side_effect
        def replace_owner(event):
            value = consume(event)
            r.put(r.base+INPUT, 0xB0000)
            return value
        r.api.SetEvent.side_effect = replace_owner
        with self.assertRaises(Changed): click(r, 484, 360, 925100500)
        self.assertEqual(sent, [0x200])
        self.assertNotEqual(r.read(root+0x38, 8), bytes(8))
        r.api.VirtualFreeEx.assert_not_called()
        self.assertEqual(r.read(r.base+0x610331A, 6), bytes.fromhex('0f84b1000000'))
