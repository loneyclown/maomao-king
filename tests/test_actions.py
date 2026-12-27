import ctypes
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from maomao.actions.model import validate_action
from maomao.actions.native import Executor
from maomao.actions.recording import RecordingBuffer, record
from maomao.windows.control import InputGate, Interrupted, TaskStop
from maomao.windows.desktop import Cancelled, Changed, Frame


SIZE=dict(width=200,height=100,dpi=96)
IDENTITY=(10,20,30)


def action(steps,kind="fixed"):
    return dict(id="test",name="测试动作",kind=kind,baseline=SIZE,steps=steps)


def desktop():
    value=Mock()
    value.frame.return_value=Frame(Image.new("RGB",(200,100)),IDENTITY,(10,20,210,120),True)
    return value


class FakeStop:
    def __init__(self,clock,cancel_at=None):
        self.clock=clock
        self.cancel_at=cancel_at

    def is_set(self):
        return self.cancel_at is not None and self.clock[0]>=self.cancel_at

    def wait(self,seconds):
        self.clock[0]+=seconds
        return self.is_set()


class ActionTests(unittest.TestCase):
    def executor(self,native=None,cancel_at=None):
        clock=[0.]
        return Executor(desktop(),FakeStop(clock,cancel_at),native=native or Mock(),clock=lambda:clock[0])

    def test_keyboard_capture_schema_reserves_f8_and_recording_must_balance(self):
        validate_action(action([dict(kind="keys",keys=[17,65],hold_ms=50)]))
        with self.assertRaisesRegex(ValueError,"F8"):
            validate_action(action([dict(kind="keys",keys=[119])]))
        with self.assertRaisesRegex(ValueError,"未松开"):
            validate_action(action([dict(kind="key",vk=65,scan=30,down=True,at_ms=0)],"recorded"))

    def test_raw_recording_preserves_overlap_drag_wheel_and_finish_releases(self):
        clock=[0.]
        buffer=RecordingBuffer(clock=lambda:clock[0])
        events=[
            dict(kind="key",vk=17,scan=29,extended=False,down=True),
            dict(kind="button",button="right",down=True,x=20,y=20),
            dict(kind="move",x=80,y=40),
            dict(kind="wheel",delta=-120,horizontal=False,x=80,y=40),
        ]
        for event in events:
            clock[0]+=.02
            buffer.append(event)
        result=buffer.finish()
        validate_action(action(result,"recorded"))
        self.assertEqual([e["kind"] for e in result],["key","button","move","wheel","button","key"])
        self.assertFalse(result[-1]["down"])
        self.assertEqual(result[2]["at_ms"],60)

    def test_global_emergency_chord_cannot_be_replayed(self):
        for ctrl,alt in ((17,18),(162,164),(163,165)):
            with self.assertRaisesRegex(ValueError,"全局急停"):
                validate_action(action([dict(kind="keys",keys=[ctrl,alt,121])]))
            with self.assertRaisesRegex(ValueError,"全局急停"):
                validate_action(action([dict(kind="key",vk=vk,down=True,at_ms=0)
                                        for vk in (ctrl,alt,121)],"recorded"))
        validate_action(action([dict(kind="keys",keys=[121])]))

    def test_recording_f8_stops_locally_and_emergency_chord_is_not_recorded(self):
        from pywinauto.win32_hooks import Hook
        from pywinauto.win32structures import KBDLLHOOKSTRUCT
        for vk,consumed in ((119,1),(121,0)):
            with self.subTest(vk=vk):
                event=threading.Event()
                stop=TaskStop(event,InputGate(),0)
                buffer=Mock()
                user=Mock()
                user.CallNextHookEx.return_value=0
                user.GetAsyncKeyState.return_value=0x8000
                item=KBDLLHOOKSTRUCT()
                item.vkCode=vk
                def feed(hook,**_):
                    self.assertEqual(hook._keyboard_ll_hdl(0,0x100,ctypes.addressof(item)),consumed)
                with patch("maomao.actions.recording.geometry",return_value=SIZE), \
                        patch("maomao.actions.recording.ctypes.windll",user32=user), \
                        patch.object(Hook,"hook",autospec=True,side_effect=feed):
                    record(desktop(),stop,buffer)
                self.assertEqual(event.is_set(),vk==119)
                buffer.append.assert_not_called()

    def test_fixed_right_double_and_unicode_use_release_pairs(self):
        native=Mock()
        executor=self.executor(native)
        with patch("maomao.actions.native.geometry",return_value=SIZE):
            executor.play(action([dict(kind="right",x=2,y=3),dict(kind="double",x=4,y=5),dict(kind="text",text="中🙂")]))
        self.assertEqual([c.args for c in native.mouse.call_args_list],
                         [("right",True),("right",False),("left",True),("left",False),("left",True),("left",False)])
        self.assertEqual(len(native.text_unit.call_args_list),6)
        self.assertEqual(native.move.call_args_list[0].args,(12,23))

    def test_cancel_during_held_chord_releases_all_keys(self):
        native=Mock()
        executor=self.executor(native,.02)
        with self.assertRaises(Cancelled):
            executor.play(action([dict(kind="keys",keys=[17,65],hold_ms=1000)]))
        self.assertEqual([c.args for c in native.key.call_args_list],
                         [(17,True,0,False),(65,True,0,False),(65,False,0,False),(17,False,0,False)])

    def test_window_or_baseline_change_sends_nothing(self):
        native=Mock()
        executor=self.executor(native)
        executor.expected=(11,21,31)
        with self.assertRaises(Changed):
            executor.play(action([dict(kind="keys",keys=[65])]))
        native.key.assert_not_called()
        executor.expected=None
        with patch("maomao.actions.native.geometry",return_value=dict(SIZE,dpi=144)):
            with self.assertRaises(ValueError):
                executor.play(action([dict(kind="click",x=4,y=4)]))
        native.mouse.assert_not_called()

    def test_guard_waits_for_releases_before_taking_input_ownership(self):
        gate=InputGate()
        cancel=threading.Event()
        stop=TaskStop(cancel,gate,0)
        pressed=threading.Event()
        recovered=threading.Event()
        native=Mock()
        def key(vk,down,*_):
            if down:
                pressed.set()
                self.assertTrue(gate.recovering.wait(2))
        native.key.side_effect=key
        executor=Executor(desktop(),stop,native=native)
        def guard():
            self.assertTrue(pressed.wait(2))
            with gate.recovery():
                self.assertIn(False,[c.args[1] for c in native.key.call_args_list])
                recovered.set()
        worker=threading.Thread(target=guard)
        with gate.lock:
            worker.start()
            with self.assertRaises(Interrupted):
                executor.play(action([dict(kind="keys",keys=[65],hold_ms=1000)]))
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertTrue(recovered.is_set())


if __name__=="__main__":
    unittest.main()
