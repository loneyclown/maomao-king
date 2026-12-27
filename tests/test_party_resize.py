"""Real input guards with a simulated map-driven resize; no game or screenshots."""
import unittest
from unittest.mock import Mock, patch

from maomao.actions.native import Executor
from maomao.party.moo_map1 import MooMap1
from maomao.party.movement import enter_portal
from maomao.windows.desktop import Desktop, Changed, Frame
from tests.test_actions import FakeStop


class PartyResizeTests(unittest.TestCase):
    def setup_route(self, allow=True, lose_focus=False):
        self.clock=[0.]
        self.identity=(7,99,1.2)
        self.bounds=(0,0,1920,1080)
        self.current=867155900
        self.desktop=Mock(identity=self.identity)
        self.desktop.valid.return_value=True
        self.desktop.foreground.return_value=True
        self.desktop.bounds.side_effect=lambda:self.bounds
        self.desktop.check.side_effect=lambda frame,**kwargs:Desktop.check(self.desktop,frame,**kwargs)
        self.native=Mock()
        self.executor=Executor(self.desktop,FakeStop(self.clock),native=self.native,
                               expected=self.identity,clock=lambda:self.clock[0])
        self.executor.frame=Frame(None,self.identity,self.bounds,True)
        self.executor.allow_window_resize=allow
        self.reader=Mock(process_identity=self.identity[1:])
        self.reader.location.side_effect=lambda:dict(map_id=self.current,x=6387,y=72)
        self.reader.flight_state.return_value=dict(value=0,source=0,active=False)
        def key(vk,down,scan=0,extended=False):
            if vk==38 and down:
                self.current=867156000
                self.bounds=(0,0,1366,768)
                if lose_focus:self.desktop.foreground.return_value=False
        self.native.key.side_effect=key
        return MooMap1(self.reader,self.executor,Mock(),clock=lambda:self.clock[0])

    def test_map1_to_map2_resize_is_confirmed_from_memory_without_capture(self):
        route=self.setup_route()
        self.assertIn('867156000',enter_portal(route,6387,72,lambda flight:True))
        self.assertEqual(self.executor.client_bounds(),(0,0,1366,768))
        self.assertEqual(self.executor.expected,self.identity)
        self.assertEqual(self.executor.held,[])
        self.desktop.frame.assert_not_called()
        self.desktop.activate.assert_not_called()

    def test_default_strict_actions_still_stop_on_resize(self):
        route=self.setup_route(allow=False)
        with self.assertRaises(Changed):enter_portal(route,6387,72,lambda flight:True)
        self.assertEqual(self.executor.held,[])

    def test_true_focus_loss_still_stops_even_during_resize(self):
        route=self.setup_route(lose_focus=True)
        with self.assertRaises(Changed):enter_portal(route,6387,72,lambda flight:True)
        self.assertEqual(self.executor.held,[])
        self.desktop.activate.assert_not_called()

    def test_new_process_or_window_is_never_accepted(self):
        self.setup_route()
        for attr,value in [('identity',(8,99,1.2)),('identity',(7,100,2.3))]:
            setattr(self.desktop,attr,value)
            with self.assertRaises(Changed):self.executor.check()

    def test_calibrated_mouse_action_keeps_strict_size_and_dpi_baseline(self):
        self.setup_route()
        self.bounds=(0,0,1366,768)
        self.desktop.frame.return_value=Frame(None,self.identity,self.bounds,True)
        action=dict(id='npc',name='NPC',kind='fixed',baseline=dict(width=1920,height=1080,dpi=96),
                    steps=[dict(kind='click',x=541,y=582,hold_ms=80)])
        with patch('maomao.actions.native.geometry',return_value=dict(width=1366,height=768,dpi=96)):
            with self.assertRaisesRegex(ValueError,'基准'):self.executor.play(action)
        self.native.mouse.assert_not_called()
        self.native.move.assert_not_called()


if __name__=='__main__':unittest.main()
