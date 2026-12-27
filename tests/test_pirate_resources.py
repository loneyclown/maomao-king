import struct
import unittest
from unittest.mock import Mock
from maomao.party.resources import FieldResources
from maomao.guard.native import CURRENT_STAGE
from maomao.chat.native import SnapshotChanged
from tests.test_familiar_background import Memory

class PirateResourcesTests(unittest.TestCase):
    def setUp(self):
        self.r=Memory()
        self.r.checkpoint=Mock()
        self.r.position=Mock(return_value=dict(map_id=925100600,x=0,y=238))
        self.next_address=0x10000

    def allocate(self):
        self.next_address+=0x200
        return self.next_address

    def string(self, text):
        pointer=self.allocate()
        data=text.encode('utf-16-le')
        self.r.write(pointer-4,struct.pack('<I',len(data)))
        self.r.write(pointer,data)
        return pointer

    def variant(self, value):
        address=self.allocate()
        raw=bytearray(64)
        if isinstance(value,dict):
            struct.pack_into('<H',raw,0x30,13)
            struct.pack_into('<Q',raw,0x38,self.prop(value))
        elif isinstance(value,str):
            struct.pack_into('<H',raw,0x30,8)
            struct.pack_into('<Q',raw,0x38,self.string(value))
        else:
            struct.pack_into('<H',raw,0x30,3)
            struct.pack_into('<i',raw,0x38,value)
        self.r.write(address,raw)
        return address

    def prop(self, values):
        address,head=self.allocate(),self.allocate()
        nodes=[self.allocate() for _ in values]
        self.r.put(address+0x98,head)
        self.r.put(head,nodes[0] if nodes else head)
        for i,((key,value),node) in enumerate(zip(values.items(),nodes)):
            wrapper=self.allocate()
            self.r.put(wrapper+8,self.variant(value))
            self.r.write(node,struct.pack('<5Q',nodes[i+1] if i+1<len(nodes) else head,0,self.string(key),0,wrapper))
        return address

    def field(self, life):
        stage=self.allocate()
        self.r.put(self.r.base+CURRENT_STAGE,stage)
        self.r.put(stage+0xA0,self.prop(dict(life=life)))

    def test_reads_unique_current_npc_and_rechecks_scene(self):
        self.field({'0':dict(type='n',id='2094002',x=1,cy=-39),
                    '1':dict(type='m',id='9300120',x=10,cy=238)})
        self.assertEqual(FieldResources(self.r).npc(925100600,None),dict(id=2094002,x=1,y=-39))

    def test_missing_duplicate_or_wrong_map_is_unknown(self):
        self.field({'0':dict(type='n',id='2094002',x=1,cy=-39),
                    '1':dict(type='n',id='2094002',x=2,cy=-39)})
        with self.assertRaises(SnapshotChanged): FieldResources(self.r).npc(925100600)
        with self.assertRaises(SnapshotChanged): FieldResources(self.r).npc(925100500)

    def test_unknown_variant_and_cyclic_resource_are_not_empty(self):
        address=self.allocate()
        with self.assertRaises(SnapshotChanged): FieldResources(self.r).value(address)
        prop,head,node=self.allocate(),self.allocate(),self.allocate()
        self.r.put(prop+0x98,head)
        self.r.put(head,node)
        self.r.write(node,struct.pack('<5Q',node,0,self.string('loop'),0,self.allocate()))
        with self.assertRaises(SnapshotChanged): FieldResources(self.r).entries(prop)
