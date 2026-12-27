from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
import tempfile,threading,unittest
from PIL import Image
from maomao.windows.capture import is_dark,_background
from maomao.windows.desktop import Desktop,Changed
from maomao.trade.desktop import TradeDesktop,CountdownUnreadable
from maomao.trade.engine import DesertTrade
from maomao.trade.service import TradeService
from maomao.trade.countdown import seven_segment

class TradeTransitionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.service=TradeService(Path(self.temp.name));self.profile=self.service.presets()[1]
        self.profile['end']=dict(mode='countdown',seconds=60,region=[10,10,100,30])
    def adapter(self,images):
        desktop=Mock();desktop.frame.side_effect=[SimpleNamespace(image=im,identity=(1,2,3),bounds=(0,0,100,80))for im in images]
        executor=Mock(expected=None)
        adapter=TradeDesktop(desktop,threading.Event(),self.profile,Mock(),Mock(),Mock(),executor)
        return adapter,desktop,executor
    def test_black_transition_releases_and_waits_without_reading_timer(self):
        black=Image.new('RGB',(100,80),'black');visible=Image.new('RGB',(100,80),'gray')
        adapter,desktop,executor=self.adapter([black,black,visible]);adapter.read_time=Mock(return_value=120)
        with adapter.map_transition():result=adapter.capture_frame()
        adapter.read_time.assert_called_once()
        self.assertEqual(executor.release_all.call_count,2)
        self.assertEqual(desktop.pause.call_count,2)
        self.assertTrue(adapter.transition_resumed);self.assertIsNone(adapter.transition_deadline)
        self.assertEqual(result['context'][0],(1,2,3))
        self.assertTrue(all(call.kwargs.get('allow_dark')for call in desktop.frame.call_args_list))
    def test_unreadable_timer_in_transition_waits_but_normal_operation_stops(self):
        visible=Image.new('RGB',(100,80),'gray')
        adapter,desktop,executor=self.adapter([visible,visible]);adapter.read_time=Mock(side_effect=[CountdownUnreadable('fade'),120])
        with adapter.map_transition():adapter.capture_frame()
        executor.release_all.assert_called_once()
        adapter,desktop,executor=self.adapter([visible]);adapter.read_time=Mock(side_effect=RuntimeError('bad region'))
        with self.assertRaisesRegex(RuntimeError,'bad region'):adapter.capture_frame()
        executor.release_all.assert_called_once();desktop.pause.assert_not_called()
    def test_transition_wait_is_bounded_and_focus_errors_are_not_swallowed(self):
        black=Image.new('RGB',(100,80),'black')
        adapter,desktop,executor=self.adapter([black]);adapter.read_time=Mock()
        with patch('maomao.trade.desktop.time.monotonic',side_effect=[0,2]):
            with self.assertRaises(TimeoutError):
                with adapter.map_transition(timeout=1):adapter.capture_frame()
        executor.release_all.assert_called_once();adapter.read_time.assert_not_called()
        adapter,desktop,executor=self.adapter([black,black]);desktop.pause.side_effect=Changed('lost focus')
        with self.assertRaises(Changed):
            with adapter.map_transition():adapter.capture_frame()
        executor.release_all.assert_called_once()
    def test_blank_frames_remain_invalid_outside_explicit_transition_capture(self):
        d=object.__new__(Desktop);d.checkpoint=Mock();d.bind=Mock(return_value=True)
        d.window=Mock();d.window.is_minimized.return_value=False
        d.identity=(1,2,3);d.bounds=Mock(return_value=(0,0,100,80));d.foreground=Mock(return_value=True);d.valid=Mock(return_value=True)
        d.gui=Mock();d.gui.size.return_value=(100,80);d.gui.screenshot.return_value=Image.new('RGB',(100,80),'black')
        with self.assertRaises(Changed):d.frame()
        self.assertTrue(is_dark(d.frame(allow_dark=True).image))
        d.gui.screenshot.return_value=Image.new('RGB',(100,80),'white')
        with self.assertRaises(Changed):d.frame(allow_dark=True)
    def test_background_capture_passes_dark_permission_only_when_explicit(self):
        pipe=Mock()
        with patch('maomao.windows.capture.capture_client',return_value=Image.new('RGB',(10,10),'black'))as capture:
            _background(pipe,123,10,10,True)
        capture.assert_called_once_with(123,10,10,allow_dark=True)
        self.assertTrue(pipe.send.call_args.args[0][0])
    def test_the_two_reported_readable_screenshots_are_supported(self):
        for filename,expected in [('timer-1813.png','18:13'),('timer-1721.png','17:21')]:
            with Image.open(Path(__file__).parent/'fixtures/trade'/filename)as image:
                self.assertEqual(seven_segment(image)['text'],expected)
    def run_confirmation(self,side,coins,before_weight,before_owned,state):
        task=DesertTrade(Mock(),self.profile['script'],Mock())
        task.shop_state=Mock(return_value=state);task.click=Mock();task.tap=Mock()
        def observe(description,read,*_):
            if description.endswith('数量和单价'):return (coins,before_weight,before_owned,38,155,(883,538)),'context'
            if description in ('数量输入框','已输入的数量'):return (100,100,78,22),'context'
            if description=='二次确认按钮':return ('confirm',(100,100)),'context'
            if description.endswith('重试前状态'):raise TimeoutError('transaction unconfirmed')
            if description=='交易后货舱和金币变化':
                first,second=read(None),read(None)
                if first is None or second!=first:raise TimeoutError('transaction unconfirmed')
                return first,'context'
            raise AssertionError(description)
        task.observe=Mock(side_effect=observe)
        return task.trade(side),task
    def test_capped_coins_accept_exact_cargo_changes_for_buy_and_sell(self):
        for side,before,after in [('buy',0,155),('sell',155,0)]:
            balance,task=self.run_confirmation(side,99999,before,before,(99999,after,after))
            self.assertEqual(balance,99999)
            self.assertTrue(any('99999 上限'in c.kwargs.get('task','')for c in task.report.call_args_list))
            events=[c.kwargs['transaction']for c in task.report.call_args_list if 'transaction'in c.kwargs]
            self.assertEqual(events,[dict(side=side,quantity=155,price=38,owned_before=before)])
    def test_unchanged_non_capped_coins_or_wrong_cargo_are_rejected(self):
        for coins,state in [(5000,(5000,155,155)),(99999,(99999,0,0)),(99999,(99999,155,149))]:
            with self.assertRaises(TimeoutError):self.run_confirmation('buy',coins,0,0,state)
    def test_normal_transactions_still_require_money_to_move_in_correct_direction(self):
        self.assertEqual(self.run_confirmation('buy',10000,0,0,(4110,155,155))[0],4110)
        with self.assertRaises(TimeoutError):self.run_confirmation('buy',10000,0,0,(12000,155,155))

    def test_gate_waits_through_black_frame_and_confirms_next_map_without_extra_keys(self):
        source=Image.new('RGB',(100,80),(128,128,128));black=Image.new('RGB',(100,80),'black')
        target=Image.new('RGB',(100,80),(100,100,100))
        adapter,desktop,executor=self.adapter([source,black,target,target])
        adapter.profile['end']['mode']='coins'
        task=DesertTrade(adapter,self.profile['script'],Mock())
        task.on_map=Mock(side_effect=lambda image,side:int(image[0,0,0])==(128 if side=='buy'else 100))
        task.gate('buy','sell')
        self.assertEqual(executor.key.call_count,1)
        executor.key.assert_called_once_with(38,True)
        self.assertEqual(desktop.frame.call_count,4)
        self.assertIsNone(adapter.transition_deadline)
        self.assertFalse(adapter.transition_resumed)

    def test_ocr_model_errors_are_not_treated_as_loading(self):
        adapter,desktop,executor=self.adapter([Image.new('RGB',(100,80),'gray')])
        adapter.read_time=Mock(side_effect=RuntimeError('OCR model failure'))
        with self.assertRaisesRegex(RuntimeError,'OCR model failure'):
            with adapter.map_transition():adapter.capture_frame()
        desktop.pause.assert_not_called();executor.release_all.assert_called_once()
