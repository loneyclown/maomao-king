from copy import deepcopy
import ctypes
import json
from pathlib import Path
import struct
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from maomao.actions.service import ActionService
from maomao.attributes.service import AttributeService
from maomao.automation.service import AutomationService
from maomao.chat.native import SnapshotChanged
from maomao.menu_memory_test import MenuMemoryTestReader
from maomao.menu_pointer import MenuReader, YES_NO_SELECTION, MODAL_RESULT, MODAL_ENDED, MODAL_STACK, LIST_INDEX, LIST_SELECTION
from maomao.menu_pointer import EDIT_VTABLE, NUMBER_EDIT, NUMBER_LIMITS, NUMBER_RESULT
from maomao.ui.bridge import Bridge
from maomao.windows.control import InputGate
from maomao.windows.desktop import Cancelled


def memory_reader(kind=1):
    name='dialog-list-memory.json' if kind in (6,7,16) else 'dialog-confirm-memory.json' if kind in (0,4) else 'memory-demo-buttons.json'
    fixture=json.loads((Path(__file__).parent/'fixtures'/name).read_text(encoding='utf-8'))
    reader=MenuMemoryTestReader.__new__(MenuMemoryTestReader)
    reader.base=fixture['base']
    reader.process_identity=tuple(fixture['process_identity'])
    reader.handle=11
    reader.api=Mock()
    reader.api.OpenProcess.return_value=22
    reader.checkpoint=Mock()
    menu=fixture['menu']
    address=menu['identity'][0]
    header=bytearray.fromhex(fixture['header'])
    struct.pack_into('<i',header,0x2d0,kind)
    menu['dialog_type']=kind
    def current_menu():
        current=deepcopy(menu)
        if kind in (6,7,16):current['index']=struct.unpack_from('<i',header,LIST_INDEX)[0]
        return current
    reader.read_menu=Mock(side_effect=current_menu)
    reader.snapshot=Mock(side_effect=lambda _:current_menu())
    array=struct.unpack_from('<Q',header,0x790)[0]
    refs=bytes.fromhex(fixture['button_refs_raw'])
    memory={address:header}
    if array:memory.update({array-8:struct.pack('<I',len(refs)//16),array:refs})
    # Modal stack references are simulated; the older yes/no fixture also reconstructs button refs.
    memory[reader.base+MODAL_STACK]=struct.pack('<Q',0x333000)
    memory[0x333000]=struct.pack('<Q',address)
    memory.update({c['address']:bytearray.fromhex(c['raw']) for c in fixture['controls']})
    if kind == 4:
        button, edit, text = 0x440000, 0x450000, 0x460010
        confirm = next(iter(fixture['controls']))
        memory[button] = bytearray.fromhex(confirm['raw'])
        struct.pack_into('<I', memory[button], 0x38, 2)
        struct.pack_into('<Q', header, 0x6F8, button)
        struct.pack_into('<Q', header, NUMBER_EDIT, edit)
        struct.pack_into('<2q', header, NUMBER_LIMITS, 0, 999)
        memory[edit] = bytearray(0xF8)
        struct.pack_into('<Q', memory[edit], 0, reader.base + EDIT_VTABLE)
        struct.pack_into('<Q', memory[edit], 0xE8, text)
        memory[text-16] = struct.pack('<4I', 1, 1, 1, 0) + b'0\0'
    def read(at,size):
        for start,raw in memory.items():
            if start<=at and at+size<=start+len(raw):
                return bytes(raw[at-start:at-start+size])
        raise SnapshotChanged('outside simulated memory')
    reader.read=Mock(side_effect=read)
    def times(handle,created,*_):
        created._obj.dwLowDateTime=1234
        return 1
    reader.api.GetProcessTimes.side_effect=times
    def write(handle,at,value,size,written):
        offset=at-address
        assert ((offset in (YES_NO_SELECTION,MODAL_RESULT,MODAL_ENDED,LIST_INDEX,LIST_SELECTION) and size==4)
                or (offset == NUMBER_RESULT and size == 8))
        memory[address][offset:offset+size]=ctypes.string_at(value,size)
        written._obj.value=size
        return 1
    reader.api.WriteProcessMemory.side_effect=write
    return reader,memory,menu


class MemoryTestReaderTests(unittest.TestCase):
    def test_repeated_game_id_blocks_only_rows_with_that_id(self):
        reader, memory, menu = memory_reader(6)
        menu['options'] = [(10086, '簡單副本'), (0, '環球跑環'), (10086, '雲遊:返回主頁')]
        state = reader.read_buttons()
        self.assertEqual([(row['id'], row['label']) for row in state['buttons']], menu['options'])
        self.assertEqual([row['enabled'] for row in state['buttons']], [False, True, False])
        self.assertTrue(state['confirmable'])
        self.assertIn('编号重复', state['confirmation_reason'])
        for target in (0, 2):
            with self.assertRaises(ValueError):
                reader.submit_button(state, target)
        reader.api.WriteProcessMemory.assert_not_called()
        reader.submit_button(state, 1)
        header = memory[menu['identity'][0]]
        self.assertEqual(struct.unpack_from('<i', header, LIST_INDEX)[0], 1)
        self.assertEqual(struct.unpack_from('<i', header, LIST_SELECTION)[0], 0)
        self.assertEqual(struct.unpack_from('<2i', header, MODAL_RESULT), (0x2001, 1))

    def test_list_with_only_repeated_ids_stays_read_only(self):
        reader, _, menu = memory_reader(6)
        menu['options'] = [(10086, '簡單副本'), (10086, '雲遊:返回主頁')]
        state = reader.read_buttons()
        self.assertFalse(state['confirmable'])
        self.assertTrue(all(not row['enabled'] for row in state['buttons']))

    def test_numeric_input_reads_bounds_and_submits_exact_quantity(self):
        reader, memory, menu = memory_reader(4)
        state = reader.read_buttons()
        self.assertEqual(state['numeric'], dict(value=0, minimum=0, maximum=999))
        self.assertTrue(state['confirmable'])
        target = next(button['index'] for button in state['buttons'] if button['id'] == 1)
        for invalid in (None, -1, 1000, True, 6.5):
            with self.assertRaises(ValueError):
                reader.submit_button(state, target, quantity=invalid)
        reader.api.WriteProcessMemory.assert_not_called()
        reader.submit_button(state, target, quantity=6)
        header = memory[menu['identity'][0]]
        self.assertEqual(struct.unpack_from('<q', header, NUMBER_RESULT)[0], 6)
        self.assertEqual(struct.unpack_from('<2i', header, MODAL_RESULT), (1, 1))

    def test_numeric_cancel_does_not_write_quantity(self):
        reader, memory, menu = memory_reader(4)
        state = reader.read_buttons()
        target = next(button['index'] for button in state['buttons'] if button['id'] == 2)
        reader.submit_button(state, target)
        self.assertEqual(reader.api.WriteProcessMemory.call_count, 2)
        self.assertEqual(struct.unpack_from('<2i', memory[menu['identity'][0]], MODAL_RESULT), (2, 1))

    def test_submit_already_selected_yes_writes_return_and_end_not_focus_index(self):
        for target,code in ((0,6),(1,7)):
            reader,memory,menu=memory_reader()
            state=reader.read_buttons()
            self.assertTrue(state['confirmable'])
            reader.submit_button(state,target)
            calls=reader.api.WriteProcessMemory.call_args_list
            self.assertEqual([(c.args[1]-menu['identity'][0],struct.unpack('<i',c.args[2].raw)[0])
                              for c in calls],[(MODAL_RESULT,code),(MODAL_ENDED,1)])
            self.assertFalse(reader.read_buttons()['confirmable'])
            reader.api.CloseHandle.assert_called_once_with(22)

    def test_submit_refuses_callbacks_other_modes_and_non_top_dialog(self):
        for failure in ('callback','mode','ended','result','stack'):
            reader,memory,menu=memory_reader();address=menu['identity'][0]
            if failure=='callback':struct.pack_into('<Q',memory[address],0x2b8,0x111111)
            elif failure=='mode':struct.pack_into('<I',memory[address],0x2c8,1)
            elif failure=='ended':struct.pack_into('<I',memory[address],MODAL_ENDED,1)
            elif failure=='result':struct.pack_into('<I',memory[address],MODAL_RESULT,7)
            elif failure=='stack':memory[0x333000]=struct.pack('<Q',address+8)
            else:menu['text']='其他NPC是否提示'
            state=reader.read_buttons()
            with self.subTest(failure=failure),self.assertRaises(ValueError):reader.submit_button(state,0)
            reader.api.WriteProcessMemory.assert_not_called()

    def test_cancel_or_callback_change_after_preparation_never_publishes_end(self):
        for failure in ('cancel','callback','readback'):
            reader,memory,menu=memory_reader();state=reader.read_buttons();address=menu['identity'][0]
            write=reader.api.WriteProcessMemory.side_effect
            if failure=='cancel':reader.checkpoint.side_effect=[None,Cancelled()]
            else:
                def changed(handle,at,value,size,written):
                    result=write(handle,at,value,size,written)
                    if failure=='callback':struct.pack_into('<Q',memory[address],0x2b8,0x111111)
                    else:struct.pack_into('<I',memory[address],MODAL_RESULT,0)
                    return result
                reader.api.WriteProcessMemory.side_effect=changed
            with self.subTest(failure=failure),self.assertRaises((SnapshotChanged,Cancelled)):
                reader.submit_button(state,0)
            self.assertEqual(reader.api.WriteProcessMemory.call_count,1)
            self.assertEqual(struct.unpack_from('<I',memory[address],MODAL_ENDED)[0],0)
            reader.api.CloseHandle.assert_called_once_with(22)
    def test_reads_real_header_and_button_ids_with_simulated_ref_array(self):
        reader,_,_=memory_reader()
        state=reader.read_buttons()
        self.assertEqual(state['selected_index'],0)
        self.assertEqual([(b['id'],b['label']) for b in state['buttons']],[(6,'是'),(7,'否')])
        self.assertTrue(state['writable'])
        self.assertEqual([b['highlighted'] for b in state['buttons']],[True,False])
        self.assertFalse(hasattr(MenuReader,'write_selection'))

    def test_one_four_byte_write_readback_and_short_lived_handle(self):
        reader,_,menu=memory_reader()
        result,written=reader.write_selection(reader.read_buttons(),1)
        self.assertTrue(written)
        self.assertEqual(result['selected_index'],1)
        self.assertEqual([b['highlighted'] for b in result['buttons']],[True,False])
        reader.api.OpenProcess.assert_called_once_with(0x428,False,reader.process_identity[0])
        reader.api.WriteProcessMemory.assert_called_once()
        self.assertEqual(reader.api.WriteProcessMemory.call_args.args[1],menu['identity'][0]+YES_NO_SELECTION)
        reader.api.CloseHandle.assert_called_once_with(22)

    def test_already_selected_does_not_open_write_handle(self):
        reader,_,_=memory_reader()
        _,written=reader.write_selection(reader.read_buttons(),0)
        self.assertFalse(written)
        reader.api.OpenProcess.assert_not_called()

    def test_rejects_invalid_targets_and_unsupported_dialogs(self):
        reader,_,_=memory_reader()
        state=reader.read_buttons()
        for target in (True,-1,2,'0'):
            with self.assertRaises(ValueError):reader.write_selection(state,target)
        with self.assertRaises(ValueError):reader.write_selection(dict(state,writable=False),0)
        reader.api.WriteProcessMemory.assert_not_called()

    def test_unknown_structures_torn_samples_and_replaced_dialog_are_not_writable(self):
        for change in ('count','id','vtable','selection','refs','dialog'):
            reader,memory,menu=memory_reader()
            header=memory[menu['identity'][0]]
            array=struct.unpack_from('<Q',header,0x790)[0]
            pointer=struct.unpack_from('<Q',header,0x6f8)[0]
            if change=='count':memory[array-8]=struct.pack('<I',3)
            elif change=='selection':struct.pack_into('<i',header,YES_NO_SELECTION,2)
            elif change=='refs':memory[array]=bytes(32)
            elif change in ('id','vtable'):
                raw=bytearray(memory[pointer]);struct.pack_into('<I',raw,0x38 if change=='id' else 0,99)
                memory[pointer]=raw
            else:reader.snapshot.return_value={};reader.snapshot.side_effect=None
            with self.subTest(change=change),self.assertRaises(SnapshotChanged):MenuReader.read_buttons(reader)
            partial=reader.read_buttons()
            self.assertFalse(partial['writable'])
            self.assertTrue(partial['buttons_unknown'])
            self.assertEqual(partial['menu']['text'],menu['text'])
            reader.api.WriteProcessMemory.assert_not_called()

    def test_changed_dialog_process_or_cancel_before_write_closes_handle(self):
        for failure in ('dialog','process','cancel'):
            reader,_,_=memory_reader();state=reader.read_buttons()
            if failure=='dialog':
                reader.read_buttons=Mock(side_effect=[state,dict(state,selected_index=1)])
            elif failure=='process':
                def times(handle,created,*_):created._obj.dwLowDateTime=handle;return 1
                reader.api.GetProcessTimes.side_effect=times
            else:reader.checkpoint.side_effect=Cancelled()
            with self.subTest(failure=failure),self.assertRaises((SnapshotChanged,Cancelled)):
                reader.write_selection(state,1)
            reader.api.WriteProcessMemory.assert_not_called()
            reader.api.CloseHandle.assert_called_once_with(22)

    def test_failed_or_unconfirmed_write_is_not_retried(self):
        for success in (False,True):
            reader,_,_=memory_reader();state=reader.read_buttons()
            def write(handle,at,value,size,written):written._obj.value=4 if success else 0;return success
            reader.api.WriteProcessMemory.side_effect=write
            with self.assertRaises((OSError,SnapshotChanged)):reader.write_selection(state,1)
            reader.api.WriteProcessMemory.assert_called_once()
            reader.api.CloseHandle.assert_called_once_with(22)

    def test_list_submission_writes_index_game_id_and_native_return_code(self):
        for kind,code in ((6,0x2001),(7,0x2392),(16,0x2001)):
            reader,_,menu=memory_reader(kind)
            state=reader.read_buttons()
            self.assertTrue(state['confirmable'])
            self.assertEqual(state['buttons'][4]['id'],10086)
            reader.submit_button(state,4)
            self.assertEqual([(c.args[1]-menu['identity'][0],struct.unpack('<i',c.args[2].raw)[0])
                              for c in reader.api.WriteProcessMemory.call_args_list],
                             [(LIST_INDEX,4),(LIST_SELECTION,10086),(MODAL_RESULT,code),(MODAL_ENDED,1)])

    def test_submit_image_only_menu_by_game_id_without_moving_selection(self):
        reader, memory, menu = memory_reader(6)
        menu['options'] = [(number, '') for number, _ in menu['options']]
        state = reader.read_buttons()
        target = next(button for button in state['buttons'] if button['id'] == 10086)
        self.assertEqual(target['label'], '')
        self.assertNotEqual(state['selected_index'], target['index'])
        self.assertTrue(state['confirmable'])

        reader.submit_button(state, target['index'])

        header = memory[menu['identity'][0]]
        self.assertEqual(struct.unpack_from('<i', header, LIST_SELECTION)[0], 10086)
        self.assertEqual(struct.unpack_from('<i', header, LIST_INDEX)[0], target['index'])
        self.assertEqual(struct.unpack_from('<2i', header, MODAL_RESULT), (0x2001, 1))

    def test_dismiss_list_publishes_cancel_without_selecting_a_row(self):
        reader, memory, menu = memory_reader(6)
        address = menu['identity'][0]
        old_selection = memory[address][LIST_SELECTION:LIST_INDEX+4]
        reader.dismiss_list(reader.read_buttons())
        self.assertEqual(reader.api.WriteProcessMemory.call_count, 2)
        self.assertEqual(memory[address][LIST_SELECTION:LIST_INDEX+4], old_selection)
        self.assertEqual(struct.unpack_from('<2i', memory[address], MODAL_RESULT), (2, 1))

    def test_type0_confirm_uses_next_return_code_and_disabled_button_never_submits(self):
        for number in (1,0x2001,0x2000):
            reader,memory,menu=memory_reader(0)
            pointer=struct.unpack_from('<Q',memory[menu['identity'][0]],0x708)[0]
            struct.pack_into('<I',memory[pointer],0x38,number)
            state=reader.read_buttons()
            self.assertTrue(state['confirmable'])
            self.assertEqual(len(state['buttons']),1)
            reader.submit_button(state,0)
            code=0x2001 if number==1 else number
            self.assertEqual(struct.unpack('<i',reader.api.WriteProcessMemory.call_args_list[0].args[2].raw)[0],code)
        reader,memory,menu=memory_reader(0)
        pointer=struct.unpack_from('<Q',memory[menu['identity'][0]],0x708)[0]
        struct.pack_into('<I',memory[pointer],0x5c,0)
        state=reader.read_buttons()
        self.assertFalse(state['buttons'][0]['enabled'])
        with self.assertRaises(ValueError):reader.submit_button(state,0)
        reader.api.WriteProcessMemory.assert_not_called()

    def test_real_confirm_with_null_focus_array_reads_direct_control(self):
        reader,memory,menu=memory_reader(0)
        self.assertEqual(struct.unpack_from('<Q',memory[menu['identity'][0]],0x790)[0],0)
        state=reader.read_buttons()
        self.assertEqual([(b['id'],b['label']) for b in state['buttons']],[(1,'确认')])
        self.assertIsNone(state['selected_index'])
        self.assertTrue(state['confirmable'])
        self.assertFalse(any(call.args[0] < 0x10000 for call in reader.read.call_args_list))
        reader.api.WriteProcessMemory.assert_not_called()

    def test_yes_no_is_not_restricted_to_blessing_text(self):
        reader,_,menu=memory_reader()
        menu['text']='是否對神祕紋身進行還原？！'
        state=reader.read_buttons()
        self.assertTrue(state['confirmable'])
        reader.submit_button(state,1)

    def test_cancel_during_list_preparation_never_submits(self):
        reader,memory,menu=memory_reader(6)
        state=reader.read_buttons()
        reader.checkpoint.side_effect=[None,None,Cancelled()]
        with self.assertRaises(Cancelled):reader.submit_button(state,4)
        self.assertEqual(reader.api.WriteProcessMemory.call_count,2)
        self.assertEqual(struct.unpack_from('<I',memory[menu['identity'][0]],MODAL_ENDED)[0],0)

    def test_legacy_focus_write_never_writes_the_wrong_field_for_a_list(self):
        reader,_,_=memory_reader(6)
        with self.assertRaises(ValueError):reader.write_selection(reader.read_buttons(),0)
        reader.api.WriteProcessMemory.assert_not_called()



class MemoryTestServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();data=Path(self.temp.name);gate=InputGate()
        self.service=AutomationService(data,ActionService(data,gate),AttributeService(data),gate)
        self.service._loop=Mock()

    def tearDown(self):
        self.service.close();self.temp.cleanup()

    def worker_reader(self):
        map_id = 410004100
        return Mock(**{'location.return_value': dict(map_id=map_id),
                       'mobs.return_value': dict(map_id=map_id, count=0, monsters=[])})

    def cached(self):
        state=memory_reader()[0].read_buttons()
        self.service._phase='memory_test'
        self.service._script=dict(id='tools/memory-test')
        self.service._memory_test_snapshot=state
        self.service._memory_test_revision=10
        return state

    def test_uses_shared_serial_queue_stop_and_stale_revision_rejection(self):
        self.service.start_memory_test(__file__)
        _,cancel,kind,_=self.service._queue.get_nowait()
        self.assertEqual(kind,'memory_test');self.assertTrue(self.service.status()['active'])
        with self.assertRaises(ValueError):self.service.start_menu(__file__)
        self.cached()
        for target,revision in ((0,9),(True,10),(2,10),(0,True)):
            with self.assertRaises(ValueError):self.service.write_memory_test_selection(target,revision)
        self.service.write_memory_test_selection(1,10)
        with self.assertRaises(ValueError):self.service.write_memory_test_selection(0,10)
        self.service.stop_memory_test()
        self.assertTrue(cancel.is_set());self.assertFalse(self.service.memory_test_status()['writable'])
        self.assertIsNone(self.service._memory_test_request)

    def test_background_system_open_uses_memory_test_queue_and_keeps_reading(self):
        self.service.open_memory_test_system(__file__)
        generation, cancel, kind, config = self.service._queue.get_nowait()
        self.assertEqual(kind, 'memory_test')
        self.assertTrue(self.service.memory_test_status()['pending'])
        with self.assertRaises(ValueError):
            self.service.open_memory_test_system(__file__)
        state = memory_reader(6)[0].read_buttons()
        reader = self.worker_reader()
        reader.stop = cancel
        reader.window_geometry.return_value = dict(width=1920,height=1080,dpi=96)
        reader.character_name.return_value = '林雨霞'
        reader.location.return_value = {'map_id': 410004100, 'x': -545, 'y': 410}
        reader.position.return_value = {'map_id': 410004100}
        def read_buttons():
            self.assertEqual(self.service.memory_test_status()['buttons'], state['buttons'])
            self.assertFalse(self.service.memory_test_status()['pending'])
            cancel.set()
            return state
        reader.read_buttons.side_effect = read_buttons
        with (patch('maomao.automation.service.MenuMemoryTestReader', return_value=reader),
              patch('maomao.automation.service.garden.open_system', return_value=state) as open_system):
            with self.assertRaises(Cancelled):
                self.service._run_memory_test(config, cancel, generation)
        open_system.assert_called_once_with(reader, None, retry_map=410004100)
        reader.submit_button.assert_not_called()

    def test_worker_only_writes_explicit_request_and_closes_reader(self):
        state=self.cached();stop=threading.Event()
        result=dict(state,selected_index=1)
        reader=self.worker_reader();reader.read_buttons.return_value=state
        reader.write_selection.return_value=(result,True)
        self.service.write_memory_test_selection(1,10)
        class Stop:
            def is_set(inner):return stop.is_set()
            def wait(inner,seconds):stop.set();return True
        with patch('maomao.automation.service.MenuMemoryTestReader',return_value=reader):
            with self.assertRaises(Cancelled):self.service._run_memory_test(dict(game_exe=__file__),Stop(),0)
        reader.write_selection.assert_called_once_with(state,1)
        reader.close.assert_called_once()

    def test_character_refreshes_without_a_dialog_and_clears_unconfirmed_values(self):
        self.service.start_memory_test(__file__)
        generation, _, _, config = self.service._queue.get_nowait()
        position = dict(map_id=410004100, x=-545, y=410)
        location = dict(position, region='瓦洛拉', map_name='瓦洛拉')
        moved = dict(position, map_id=0, x=0)
        unavailable = SnapshotChanged('正在换图')
        reader = self.worker_reader()
        reader.character_name.side_effect = ['林雨霞', '林雨霞', unavailable]
        reader.location.side_effect = [location, unavailable, unavailable]
        reader.position.side_effect = [moved, unavailable]
        mobs = dict(map_id=location['map_id'], count=1, monsters=[dict(object_id=500001)])
        reader.mobs.side_effect = [mobs, unavailable]
        reader.window_geometry.side_effect = [
            dict(width=1920,height=1080,dpi=120),
            dict(width=1600,height=900,dpi=96),
            unavailable,
        ]
        reader.read_buttons.side_effect = SnapshotChanged('没有对话')
        states = []

        def wait(_):
            states.append(self.service.memory_test_status())
            return len(states) == 3

        stop = Mock()
        stop.is_set.return_value = False
        stop.wait.side_effect = wait
        with patch('maomao.automation.service.MenuMemoryTestReader', return_value=reader):
            with self.assertRaises(Cancelled):
                self.service._run_memory_test(config, stop, generation)

        self.assertEqual([state['character'] for state in states], [
            dict(name='林雨霞', location=location), dict(name='林雨霞', location=moved),
            dict(name=None, location=None),
        ])
        self.assertEqual([state['buttons'] for state in states], [[], [], []])
        self.assertEqual([state['mobs'] for state in states], [mobs, dict(error='正在换图'), None])
        self.assertEqual([call.kwargs['expected_map_id'] for call in reader.mobs.call_args_list],
                         [location['map_id'], moved['map_id']])
        self.assertIsNone(self.service.memory_test_status()['mobs'])
        self.assertEqual([state['window'] for state in states], [
            dict(width=1920,height=1080,dpi=120), dict(width=1600,height=900,dpi=96),
            dict(error='正在换图'),
        ])
        self.assertEqual(len({state['revision'] for state in states}), 1)
        self.assertIsNone(self.service.memory_test_status()['character'])
        self.assertIsNone(self.service.memory_test_status()['window'])

    def test_list_requests_accept_real_row_range_but_reject_disabled_rows(self):
        self.cached()
        state=memory_reader(6)[0].read_buttons()
        self.service._memory_test_snapshot=state
        self.service.write_memory_test_selection(4,10,confirm=True)
        self.assertEqual(self.service._memory_test_request[0],4)
        self.service._memory_test_request=None
        state['buttons'][4]['enabled']=False
        with self.assertRaises(ValueError):self.service.write_memory_test_selection(4,10,confirm=True)

    def test_submit_is_one_shot_but_read_only_monitoring_continues(self):
        state=self.cached()
        self.service.write_memory_test_selection(0,10,confirm=True)
        reader=self.worker_reader();reader.read_buttons.return_value=state
        stop=Mock();stop.is_set.return_value=False;stop.wait.side_effect=[False,True]
        with patch('maomao.automation.service.MenuMemoryTestReader',return_value=reader):
            with self.assertRaises(Cancelled):
                self.service._run_memory_test(dict(game_exe=__file__),stop,0)
        reader.submit_button.assert_called_once_with(state,0)
        self.assertEqual(reader.read_buttons.call_count,2)
        reader.write_selection.assert_not_called()
        reader.close.assert_called_once()
        self.assertIsNone(self.service._memory_test_snapshot)

    def test_unknown_clears_buttons_and_pending_write(self):
        self.cached();self.service.write_memory_test_selection(1,10)
        stop=Mock();stop.is_set.return_value=False;stop.wait.return_value=True
        reader=self.worker_reader();reader.read_buttons.side_effect=SnapshotChanged('unknown')
        with patch('maomao.automation.service.MenuMemoryTestReader',return_value=reader):
            with self.assertRaises(Cancelled):self.service._run_memory_test(dict(game_exe=__file__),stop,0)
        reader.write_selection.assert_not_called()
        self.assertIsNone(self.service._memory_test_snapshot)

    def test_changed_sample_or_old_generation_never_writes(self):
        state=self.cached();self.service.write_memory_test_selection(1,10)
        stop=Mock();stop.is_set.return_value=False;stop.wait.return_value=True
        reader=self.worker_reader();reader.read_buttons.return_value=dict(state,selected_index=1)
        with patch('maomao.automation.service.MenuMemoryTestReader',return_value=reader):
            with self.assertRaises(Cancelled):self.service._run_memory_test(dict(game_exe=__file__),stop,0)
        reader.write_selection.assert_not_called()
        self.cached();self.service._generation=1
        reader.reset_mock()
        with patch('maomao.automation.service.MenuMemoryTestReader',return_value=reader):
            with self.assertRaises(Cancelled):self.service._run_memory_test(dict(game_exe=__file__),stop,0)
        reader.read_buttons.assert_not_called()
        reader.write_selection.assert_not_called()
        self.assertIsNotNone(self.service._memory_test_snapshot)

    def test_demo_never_sends_qq_task_notifications(self):
        self.service.notifications=Mock()
        def run(*_):
            self.service._shutdown.set()
            raise RuntimeError('simulated test failure')
        self.service._run_memory_test=Mock(side_effect=run)
        self.service._queue.put((0,threading.Event(),'memory_test',{}))
        with patch.dict('sys.modules',pythoncom=Mock()):AutomationService._loop(self.service)
        self.service.notifications.result.assert_not_called()

    def test_bridge_routes_to_demo_without_starting_chaos(self):
        bridge=Bridge.__new__(Bridge);bridge._automation=Mock();bridge._guard=Mock()
        bridge._guard.get_config.return_value=dict(config=dict(game_exe=__file__))
        self.assertTrue(bridge.memory_test_start()['ok'])
        bridge._automation.start_memory_test.assert_called_once_with(__file__)
        self.assertTrue(bridge.memory_test_open_system()['ok'])
        bridge._automation.open_memory_test_system.assert_called_once_with(__file__)
        self.assertTrue(bridge.memory_test_write(0,10)['ok'])
        bridge._automation.write_memory_test_selection.assert_called_once_with(0,10)
        self.assertTrue(bridge.memory_test_confirm(0,10)['ok'])
        bridge._automation.write_memory_test_selection.assert_called_with(0,10,confirm=True)
        bridge._automation.start_chaos.assert_not_called()


if __name__=='__main__':unittest.main()
