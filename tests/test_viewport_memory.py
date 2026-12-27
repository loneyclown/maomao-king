"""Read-only renderer samples; no screenshots or game calls."""
import json
from pathlib import Path
import struct
import unittest
from unittest.mock import Mock, patch

from maomao.chat.native import SnapshotChanged
from maomao.guard.native import LocationReader
from maomao.guard.viewport import WORLD_RECT


class ViewportMemoryTests(unittest.TestCase):
    def setUp(self):
        self.fixture=json.loads(Path('tests/fixtures/viewport-memory.json').read_text(encoding='utf-8'))
        self.reader=LocationReader.__new__(LocationReader)
        self.reader.checkpoint=Mock()
        self.reader._viewport_vtable=self.fixture['renderer_vtable']
        self.obj=self.fixture['object']
        self.raw=bytes.fromhex(self.fixture['memory'][hex(self.obj)])
        self.reader.read=self.read
        self.reader.memory_chunks=Mock(return_value=iter([(self.obj,self.raw)]))

    def read(self,address,size):
        if self.obj <= address and address+size <= self.obj+len(self.raw):
            return self.raw[address-self.obj:address-self.obj+size]
        raise SnapshotChanged('unreadable')

    def test_real_renderer_rectangle_after_player_move(self):
        self.assertEqual(self.reader.viewport(1366,768),(337,-635,1703,133))
        self.assertEqual(self.reader._viewport_object,self.obj)
        self.assertEqual(self.reader.viewport(1366,768),(337,-635,1703,133))
        self.reader.memory_chunks.assert_called_once()

    def test_real_before_and_after_move_translate_same_target(self):
        for rectangle in (self.fixture['earlier']['rect'],self.fixture['rect']):
            raw=bytearray(self.raw)
            struct.pack_into('<4i',raw,WORLD_RECT,*rectangle)
            self.raw=bytes(raw)
            viewport=self.reader.viewport(1366,768)
            self.assertEqual((1103-viewport[0],-263-viewport[1]),
                             (705,372) if rectangle[0]==398 else (766,372))

    def test_wrong_render_size_and_released_object_are_unknown(self):
        self.reader._viewport_object=self.obj
        with self.assertRaises(SnapshotChanged):
            self.reader.viewport(1000,700)
        self.raw=bytes(8)+self.raw[8:]
        with self.assertRaises(SnapshotChanged):
            self.reader.viewport(1366,768)

    def test_ambiguous_or_missing_renderer_is_unknown(self):
        for chunks in ([],[(self.obj,self.raw),(self.obj,self.raw)]):
            self.reader.memory_chunks=Mock(return_value=iter(chunks))
            with self.assertRaisesRegex(SnapshotChanged,'未唯一确认'):
                self.reader.viewport(1366,768)

    def test_changing_rectangle_is_not_used(self):
        self.reader._viewport_object=self.obj
        count=0
        def changing(address,size):
            nonlocal count
            raw=self.read(address,size)
            if address==self.obj+WORLD_RECT:
                count+=1
                if count==2:
                    return struct.pack('<4i',338,-635,1704,133)
            return raw
        self.reader.read=changing
        with self.assertRaises(SnapshotChanged):
            self.reader.viewport(1366,768)

    def test_anchor_filters_wrong_projection_but_rejects_two_plausible_objects(self):
        rect = (337,-635,1703,133)
        other = self.obj+0x1000
        anchor = (1103,-263,(750,350,780,390))
        for alternate, accepted in [((500,-635,1866,133), True), ((340,-635,1706,133), False)]:
            self.reader._viewport_object = None
            raw = bytearray(self.raw)
            struct.pack_into('<4i',raw,WORLD_RECT,*alternate)
            self.reader.read = lambda address,size: (raw[address-other:address-other+size]
                                                     if other <= address < other+len(raw)
                                                     else self.read(address,size))
            self.reader.memory_chunks = Mock(return_value=iter([(self.obj,self.raw),(other,bytes(raw))]))
            if accepted:
                self.assertEqual(self.reader.viewport(1366,768,anchor=anchor),rect)
            else:
                with self.assertRaisesRegex(SnapshotChanged,'候选数：2'):
                    self.reader.viewport(1366,768,anchor=anchor)

    def test_unverified_renderer_never_starts_heap_discovery(self):
        del self.reader._viewport_vtable
        with patch('maomao.guard.viewport.renderer_vtable',side_effect=SnapshotChanged('version')):
            with self.assertRaises(SnapshotChanged):
                self.reader.viewport(1366,768)
        self.reader.memory_chunks.assert_not_called()

    @patch('maomao.party.resources.FieldResources')
    def test_npc_projection_uses_view_zoom_offset_and_desktop_origin(self, resources):
        self.reader.position = Mock(return_value=dict(map_id=993000814, x=-992, y=275))
        self.reader.viewport = Mock(return_value=(-1528, -448, 392, 632))
        resources.return_value.npc.return_value = dict(id=9001087, x=103, y=95)
        bounds = (631, 37, 2551, 1117)
        anchor = (103, 95, (1628, 540, 1634, 546))

        point = self.reader.npc_screen_position(
            993000814, 9001087, bounds, zoom=1.4, offset=(0, -65), anchor=anchor)

        self.assertEqual(point, dict(map_id=993000814, npc_id=9001087, world=(103, 95),
                                     client=(1899, 479), screen=(2530, 516)))
        resources.return_value.npc.assert_called_once_with(993000814, 9001087)
        self.assertEqual(self.reader.viewport.call_count, 2)
        self.reader.viewport.assert_called_with(1920, 1080, anchor=anchor)

    @patch('maomao.party.resources.FieldResources')
    def test_npc_projection_rejects_map_viewport_changes_and_offscreen_points(self, resources):
        self.reader.position = Mock(return_value=dict(map_id=993000814, x=-992, y=275))
        self.reader.viewport = Mock(return_value=(-1528, -448, 392, 632))
        resources.return_value.npc.return_value = dict(id=9001087, x=103, y=95)
        bounds = (0, 0, 1920, 1080)

        with self.assertRaisesRegex(SnapshotChanged, '地图不符'):
            self.reader.npc_screen_position(993000811, 9001087, bounds)
        with self.assertRaisesRegex(SnapshotChanged, '不在当前客户区'):
            self.reader.npc_screen_position(993000814, 9001087, bounds, zoom=1.5)
        self.reader.viewport.side_effect = [(-1528, -448, 392, 632), (-1527, -448, 393, 632)]
        with self.assertRaisesRegex(SnapshotChanged, '视口变化'):
            self.reader.npc_screen_position(993000814, 9001087, bounds)
        self.reader.viewport.side_effect = None
        self.reader.position.side_effect = [dict(map_id=993000814, x=-992, y=275),
                                            dict(map_id=993000814, x=-991, y=275)]
        with self.assertRaisesRegex(SnapshotChanged, '角色'):
            self.reader.npc_screen_position(993000814, 9001087, bounds)


if __name__=='__main__':
    unittest.main()
