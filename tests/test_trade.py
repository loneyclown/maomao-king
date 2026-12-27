from copy import deepcopy
from pathlib import Path
import sys,tempfile,threading,unittest
from types import SimpleNamespace
from unittest.mock import Mock,MagicMock,patch
from PIL import Image
from maomao.trade.service import TradeService,validate,rectangle
from maomao.trade.desktop import TradeDesktop,TradeComplete,parse_countdown
from maomao.trade.engine import DesertTrade,trade_quantity
from maomao.vision import TextBox
from maomao.actions.service import ActionService
from maomao.attributes.service import AttributeService
from maomao.automation.service import AutomationService
from maomao.windows.control import InputGate
from maomao.windows.desktop import Changed

class TradeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.data=Path(self.temp.name);self.service=TradeService(self.data)
        self.profile=self.service.presets()[1]
    def test_presets_are_independent_and_save_has_revision_protection(self):
        doc=dict(version=1,game_exe=sys.executable,profiles=[self.profile])
        loaded=self.service.save(doc,"")
        self.assertEqual(loaded['document']['profiles'][0]['name'],'海豹皮革跑商')
        with self.assertRaises(ValueError):self.service.save(doc,"")
        self.assertEqual(self.service.profile(self.profile['id'])[1],sys.executable)
    def test_countdown_formats_and_invalid_text(self):
        for raw,seconds in [('12:34',754),('01:02:03',3723),('０１：３０',90),('1分2秒',62),('9秒',9),('00:00',0)]:
            self.assertEqual(parse_countdown(raw),seconds)
        for raw in ('12:99','12345','剩余12:34','12:34 13:40','-1:00','1:2',''):
            with self.assertRaises(ValueError):parse_countdown(raw)
    def test_countdown_requires_region_and_valid_threshold(self):
        self.profile['end']=dict(mode='countdown',seconds=30,region=None)
        with self.assertRaises(ValueError):validate(dict(version=1,game_exe='',profiles=[self.profile]))
        self.profile['end']['region']=[10,10,100,30]
        validate(dict(version=1,game_exe='',profiles=[self.profile]))
        self.profile['end']['seconds']=-1
        with self.assertRaises(ValueError):validate(dict(version=1,game_exe='',profiles=[self.profile]))
    def test_timer_crop_returns_text_and_exact_location_without_images(self):
        self.service.frame=Image.new('RGB',(1920,1080),'gray');self.service.token='shot'
        self.service.ocr=Mock();self.service.ocr.recognize.return_value=[TextBox('12:34',.99,(0,0,50,20))]
        self.profile['end']['mode']='countdown'
        result=self.service.calibrate(self.profile,'shot','timer',[10,20,100,30],'text','')
        self.assertEqual(result['profile']['end']['region'],[10,20,100,30])
        self.assertIn('754',result['message'])
        self.assertNotIn('desert_timer',result['profile']['script']['images'])
        with self.assertRaises(ValueError):self.service.calibrate(self.profile,'old','timer',[10,20,100,30],'text','')
    def test_point_calibration_skips_recognition_and_survives_save(self):
        self.service.frame=Image.new('RGB',(1920,1080),'gray');self.service.token='shot'
        self.service.ocr=Mock()
        for key in ('buy_npc_click','sell_npc','buy','sell','quantity_field','confirm'):
            result=self.service.calibrate(self.profile,'shot',key,[900,500],'point','')
            self.profile=result['profile']
            target=key.removesuffix('_click')
            self.assertEqual(self.profile['script']['trade_route']['recognition'][target]['point'],[900,500])
        self.service.save(dict(version=1,game_exe=sys.executable,profiles=[self.profile]),'')
        self.service.ocr.recognize.assert_not_called()
        with self.assertRaises(ValueError):self.service.calibrate(self.profile,'old','buy',[1,2],'point','')
        for key,point in [('buy_map',[1,2]),('coins',[1,2]),('buy',[-1,2]),('buy',[1920,2]),('buy',[1,1080]),('buy',[True,2]),('buy',[1])]:
            with self.subTest(key=key,point=point),self.assertRaises(ValueError):
                self.service.calibrate(self.profile,'shot',key,point,'point','')

    def test_point_clicks_use_exact_coordinates_without_old_offsets(self):
        import numpy as np
        script=deepcopy(self.profile['script']);route=script['trade_route']
        route['recognition'].update({key:dict(mode='point',point=[900,500]) for key in ('buy_npc','buy','confirm')})
        route['buy_button_offset']=[10,5]
        task=DesertTrade(Mock(),script,Mock());task.on_map=Mock(return_value=True)
        task.npc=Mock(side_effect=AssertionError('NPC recognition used'))
        frame=np.zeros((1080,1920,3),dtype=np.uint8)
        self.assertEqual(task.npc_point(frame,'buy'),(900,500))
        task.on_map.return_value=None
        self.assertIsNone(task.npc_point(frame,'buy'))
        task.target=Mock(return_value=((788,504,52,17),[]))
        task.match=Mock(return_value=(963,360,80,18))
        task.text_boxes=Mock(side_effect=AssertionError('Button OCR used'))
        self.assertEqual(task.item(frame,(963,360,80,18),'buy')[1],(900,500,1,1))
        task.cargo=Mock(return_value=(100,0));task.cargo_quantity=Mock(return_value=0)
        task.yellow_number=Mock(return_value=10)
        self.assertEqual(task.offer(frame,'buy')[-1],(900,500))
        task.match=Mock(side_effect=AssertionError('Confirmation recognition used'))
        self.assertEqual(task.second_confirmation(frame),(900,500))

    def test_point_quantity_and_confirmation_skip_dialog_but_require_transaction_result(self):
        script=deepcopy(self.profile['script'])
        script['trade_route']['recognition'].update(quantity_field=dict(mode='point',point=[100,200]),confirm=dict(mode='point',point=[300,400]))
        for confirmed in (True,False):
            task=DesertTrade(Mock(),script,Mock());task.click=Mock();task.tap=Mock()
            task.frame=Mock(return_value=(None,'context'))
            task.quantity_dialog=Mock(return_value=None)
            task.shop_state=Mock(return_value=(50,5,5) if confirmed else None)
            task.confirmation_dialog=Mock(return_value=None)
            def observe(description,read,*_):
                if description.endswith('数量和单价'):return (100,0,0,10,5,(900,500)),'context'
                value=read(None)
                if value is None:raise TimeoutError('unconfirmed transaction')
                return value,'context'
            task.observe=Mock(side_effect=observe)
            if confirmed:
                self.assertEqual(task.trade('buy'),50)
                self.assertEqual([call.args[0] for call in task.click.call_args_list],[(900,500),(100,200),(300,400)])
                self.assertEqual(task.report.call_args.kwargs['transaction']['quantity'],5)
            else:
                with self.assertRaises(TimeoutError):task.trade('buy')
                self.assertFalse(any('transaction' in call.kwargs for call in task.report.call_args_list))
            if confirmed:task.quantity_dialog.assert_not_called()

    def test_offer_failure_reports_exact_stage_and_keeps_recent_attempts_without_clicking(self):
        import numpy as np
        task=DesertTrade(Mock(),self.profile['script'],Mock())
        frame=np.zeros((1080,1920,3),dtype=np.uint8)
        task.match=Mock(return_value=(960,360,80,18))
        task.cargo=Mock(return_value=(99999,155));task.item=Mock(return_value=((788,504,52,17),(872,558,29,17)))
        task.yellow_number=Mock(return_value=None);task.cargo_quantity=Mock(return_value=155)
        task.script['end_mode']='countdown'
        task.d.save_failure.return_value='saved'
        def observe(description,read):
            for _ in range(12):self.assertIsNone(read(frame))
            raise TimeoutError('unconfirmed')
        task.observe=observe
        with self.assertRaisesRegex(TimeoutError,'单价未识别'):
            task.trade('sell')
        task.d.click_checked.assert_not_called()
        image,details=task.d.save_failure.call_args.args
        self.assertIs(image,frame)
        self.assertEqual(len(details['attempts']),8)
        self.assertEqual(details['owned'],155)
        self.assertEqual(details['coins'],99999)
        self.assertIsNone(task.offer_ocr)

    def test_offer_diagnostic_stages_distinguish_cargo_row_quantity_and_stability(self):
        import numpy as np
        task=DesertTrade(Mock(),self.profile['script'],Mock())
        frame=np.zeros((1080,1920,3),dtype=np.uint8)
        task.match=Mock(return_value=None)
        self.assertIsNone(task.offer(frame,'sell'));self.assertEqual(task.offer_details['reason'],'货舱标题未识别')
        task.match.return_value=(960,360,80,18);task.cargo=Mock(return_value=None)
        self.assertIsNone(task.offer(frame,'sell'));self.assertEqual(task.offer_details['reason'],'金币或载重未读全')
        task.cargo.return_value=(100,155);task.item=Mock(return_value=None)
        self.assertIsNone(task.offer(frame,'sell'));self.assertEqual(task.offer_details['reason'],'商品行或买卖按钮未确认')
        task.item.return_value=((788,504,52,17),(872,558,29,17))
        task.yellow_number=Mock(return_value=90);task.cargo_quantity=Mock(return_value=None)
        self.assertIsNone(task.offer(frame,'sell'));self.assertEqual(task.offer_details['reason'],'货舱商品数量未识别')
        task.cargo_quantity.return_value=155
        self.assertIsNotNone(task.offer(frame,'sell'));self.assertIn('连续两次一致',task.offer_details['reason'])

    def test_diagnostic_ocr_keeps_low_scores_but_does_not_accept_them(self):
        import numpy as np
        ocr=Mock(confidence=.7)
        ocr.recognize.return_value=[TextBox('90',.4,(1,1,20,10)),TextBox('155',.99,(1,15,20,10))]
        task=DesertTrade(SimpleNamespace(ocr=ocr,checkpoint=lambda:None),self.profile['script'],Mock())
        frame=np.zeros((1080,1920,3),dtype=np.uint8)
        task.offer_ocr=[]
        boxes=task.text_boxes(frame,(0,0,100,40))
        self.assertEqual([b.text for b in boxes],['155'])
        self.assertEqual(len(task.offer_ocr[0]['rows']),2)
        self.assertFalse(task.offer_ocr[0]['rows'][0]['accepted'])
        self.assertEqual(ocr.recognize.call_args.kwargs['confidence'],0)

    def test_failure_files_are_bounded_and_save_errors_keep_original_reason(self):
        import json,numpy as np
        adapter,_=self.adapter([]);adapter.diagnostics=self.data/'diagnostics'
        image=np.zeros((20,30,3),dtype=np.uint8)
        for reason in ('单价未识别','货舱商品数量未识别'):
            result=adapter.save_failure(image,dict(reason=reason,attempts=[]))
            self.assertIn('诊断已保存',result)
        self.assertEqual(len(list(adapter.diagnostics.iterdir())),2)
        saved=json.loads((adapter.diagnostics/'last-offer.json').read_text(encoding='utf-8'))
        self.assertEqual(saved['reason'],'货舱商品数量未识别')
        self.assertEqual(saved['size'],[30,20])
        adapter.diagnostics=self.data/'blocked';adapter.diagnostics.write_text('file')
        self.assertIn('诊断保存失败',adapter.save_failure(image,dict(reason='单价未识别')))

    def adapter(self,values):
        self.profile['end']=dict(mode='countdown',seconds=30,region=[10,10,80,20])
        frame=SimpleNamespace(identity=(1,2,3),bounds=(0,0,1920,1080),image=Image.new('RGB',(1920,1080),'gray'))
        desktop=Mock();desktop.frame.return_value=frame
        executor=Mock(expected=None);executor.native.keyboard=Mock()
        ocr=Mock();ocr.recognize.side_effect=[[TextBox(raw,score,(0,0,20,10))]for raw,score in values]
        return TradeDesktop(desktop,threading.Event(),self.profile,ocr,Mock(),Mock(),executor),executor
    def test_countdown_reads_do_not_emit_logs_and_failure_clears_cached_time(self):
        adapter,_=self.adapter([('12:34',.99),('12:33',.99)])
        image=Image.new('RGB',(1920,1080),'gray')
        self.assertEqual(adapter.read_time(image),754)
        self.assertEqual(adapter.read_time(image),753)
        self.assertEqual(adapter.last_seconds,753)
        adapter.report.assert_not_called()
        with patch('maomao.trade.desktop.read_countdown',side_effect=ValueError('unreadable')):
            with self.assertRaises(RuntimeError):adapter.read_time(image)
        self.assertIsNone(adapter.last_seconds)

    def test_action_logs_append_latest_countdown_without_extra_events(self):
        self.profile=self.service.presets()[0]  # Legacy desktop adapter supplies its latest sample.
        self.profile['end'].update(mode='countdown',region=[10,10,80,20])
        adapter=Mock(last_seconds=None);report=Mock()
        with patch('maomao.trade.service.TradeDesktop',return_value=adapter),patch('maomao.trade.service.DesertTrade') as engine:
            def run():
                emit=engine.call_args.args[2]
                for seconds in (None,288,287,3723,0,None):
                    adapter.last_seconds=seconds
                    emit(task='跑商 · 点击商人')
                self.profile['end']['mode']='coins'
                adapter.last_seconds=100
                emit(task='跑商 · 金币模式')
                return 'done'
            engine.return_value.run.side_effect=run
            self.assertEqual(self.service.run(self.profile,Mock(),Mock(),report,Mock()),'done')
        self.assertEqual([c.kwargs['task'] for c in report.call_args_list],[
            '跑商 · 点击商人','跑商 · 点击商人｜剩余 4:48','跑商 · 点击商人｜剩余 4:47',
            '跑商 · 点击商人｜剩余 1:02:03','跑商 · 点击商人｜剩余 0:00','跑商 · 点击商人','跑商 · 金币模式'])

    def test_countdown_stops_after_two_reads_and_releases_before_confirmation(self):
        adapter,executor=self.adapter([('00:29',.99),('00:28',.99)])
        with self.assertRaises(TradeComplete):adapter.capture_frame()
        executor.release_all.assert_called_once()
        executor.native.mouse.assert_not_called();executor.key.assert_not_called()
    def test_low_confidence_or_missing_timer_stops_instead_of_estimated_time(self):
        adapter,_=self.adapter([('00:29',.1)])
        with self.assertRaisesRegex(RuntimeError,'分数不足'):adapter.capture_frame()
    def test_coin_mode_does_not_require_timer(self):
        adapter,_=self.adapter([]);adapter.profile['end']['mode']='coins'
        self.assertEqual(adapter.capture_frame()['image'].size,(1920,1080))
        adapter.ocr.recognize.assert_not_called()
    def test_countdown_mode_does_not_finish_only_because_balance_is_99999(self):
        script=deepcopy(self.profile['script']);script['end_mode']='countdown'
        task=DesertTrade(Mock(),script,Mock());task.open_shop=Mock();task.trade=Mock(return_value=99999)
        task.observe=Mock(side_effect=[('buy',None),((99999,0,0),None)])
        task.gate=Mock(side_effect=TradeComplete('timer'))
        with self.assertRaises(TradeComplete):task.run()
        task.trade.assert_called_once_with('buy');task.gate.assert_called_once()
    def test_coin_goal_stops_before_buying(self):
        task=DesertTrade(Mock(),self.profile['script'],Mock());task.open_shop=Mock();task.trade=Mock()
        task.observe=Mock(side_effect=[('buy',None),((99999,0,0),None)])
        self.assertIn('99999',task.run());task.trade.assert_not_called()
    def test_quantity_respects_coins_capacity_and_empty_cargo(self):
        self.assertEqual(trade_quantity(100,10,150),5)
        self.assertEqual(trade_quantity(100,10,155),0)
        self.assertEqual(trade_quantity(9,10,0),0)
    def test_stale_context_and_window_change_send_no_input(self):
        adapter,executor=self.adapter([('12:34',.99)])
        frame=adapter.capture_frame()
        self.assertFalse(adapter.pulse(['enter'],.04,('old',)))
        executor.key.assert_not_called()
        adapter.base.check.side_effect=Changed('lost focus')
        self.assertFalse(adapter.click_checked(10,10,frame['context']))
        executor.native.move.assert_not_called()
    def test_trading_uses_existing_worker_and_counts_only_confirmed_sales(self):
        gate=InputGate();actions=ActionService(self.data,gate);attributes=AttributeService(self.data)
        engine=AutomationService(self.data,actions,attributes,gate);self.addCleanup(engine.close)
        engine.trade.save(dict(version=1,game_exe=sys.executable,profiles=[self.profile]),'')
        desktop=Mock();desktop.frame.return_value=SimpleNamespace(identity=(1,2,3))
        def run(profile,desktop,stop,report,completed):
            report(task='已读取商店');completed();return '金币已达到 99999'
        with patch('maomao.automation.service.Executor'),patch.object(engine.trade,'run',side_effect=run):
            result=engine._run_trade(self.profile['id'],Mock(),0,desktop)
        desktop.activate.assert_not_called()
        desktop.frame.assert_not_called()
        self.assertEqual(engine.status()['rounds'],1)
        self.assertEqual(engine.status()['script']['type'],'跑商')
        self.assertIn('99999',result)

    def test_builtin_batch_only_advances_after_verified_settlement(self):
        from maomao.trade.circuit import BUILTIN_ID
        gate = InputGate()
        engine = AutomationService(self.data,ActionService(self.data,gate),AttributeService(self.data),gate)
        self.addCleanup(engine.close)
        engine.trade.save(dict(version=1,game_exe=sys.executable,profiles=[]),'')
        def run(profile, desktop, stop, report, completed, *, settled):
            completed()
            if engine.status()['script']['settled_rounds'] == 0:
                settled()
                return '已存币'
            return '倒计时不足'
        desktop = Mock()
        reader = Mock()
        reader.character_name.return_value = '角色'
        with (patch('maomao.automation.service.LocationReader',return_value=reader),
              patch.object(engine.trade,'run',side_effect=run) as trade):
            result = engine._run_trade(BUILTIN_ID,threading.Event(),0,desktop,maximum=3)
        self.assertEqual(trade.call_count,2)
        self.assertEqual(engine.status()['script']['settled_rounds'],1)
        self.assertIn('1/3 轮',result)
        desktop.activate.assert_not_called()

    def test_builtin_batch_keeps_two_settled_rounds_after_interruption_and_relaunch(self):
        from maomao.trade.circuit import BUILTIN_ID
        gate = InputGate()
        actions, attributes = ActionService(self.data,gate), AttributeService(self.data)
        first = AutomationService(self.data,actions,attributes,gate)
        self.addCleanup(first.close)
        first.trade.save(dict(version=1,game_exe=sys.executable,profiles=[]),'')
        reader = Mock()
        reader.character_name.return_value = '角色'
        stop, desktop = threading.Event(), Mock()
        def interrupted(*args, settled):
            if first.status()['script']['settled_rounds'] == 2:
                raise Changed('数量框超时')
            settled()
            return '已存币'
        with (patch('maomao.automation.service.LocationReader',return_value=reader),
              patch.object(first.trade,'run',side_effect=interrupted)):
            with self.assertRaisesRegex(Changed,'数量框超时'):
                first._run_trade(BUILTIN_ID,stop,0,desktop,maximum=3)
        resumed = AutomationService(self.data,actions,attributes,gate)
        self.addCleanup(resumed.close)
        def finish(*args, settled):
            self.assertEqual(resumed.status()['script']['settled_rounds'],2)
            settled()
            return '已存币'
        with (patch('maomao.automation.service.LocationReader',return_value=reader),
              patch.object(resumed.trade,'run',side_effect=finish) as trade):
            result = resumed._run_trade(BUILTIN_ID,stop,0,desktop,maximum=3)
        trade.assert_called_once()
        self.assertEqual(resumed.status()['script']['settled_rounds'],3)
        self.assertIn('3/3 轮',result)

    def test_custom_coin_crop_accepts_pure_digits(self):
        profile=deepcopy(self.profile)
        profile['script']['trade_route']['fields']={'coins':[0,0,100,20]}
        task=DesertTrade(Mock(),profile['script'],Mock())
        task.texts=Mock(return_value=['99999']);task.number=Mock(return_value=0)
        self.assertEqual(task.cargo(None,(10,10,20,20)),(99999,0))

    def test_calibration_preserves_anchored_coin_area(self):
        self.service.frame=Image.new('RGB',(1920,1080),'gray');self.service.token='shot'
        self.service.ocr=Mock();self.service.ocr.recognize.return_value=[TextBox('12345',.99,(0,0,50,20))]
        with patch('maomao.trade.vision.find_feature',return_value=(300,100,80,18)):
            result=self.service.calibrate(self.profile,'shot','coins',[390,100,70,20],'text','')
        self.assertEqual(result['profile']['script']['trade_route']['fields']['coins'],[90,0,70,20])

    def test_trade_configuration_cannot_be_changed_during_execution(self):
        from maomao.ui.trade_bridge import TradeBridge
        gate=InputGate();engine=AutomationService(self.data,ActionService(self.data,gate),AttributeService(self.data),gate)
        self.addCleanup(engine.close);bridge=TradeBridge(engine.trade,engine)
        engine.report('trading','正在交易')
        result=bridge.save(dict(version=1,game_exe=sys.executable,profiles=[self.profile]),'')
        self.assertFalse(result['ok']);self.assertIn('停止',result['error'])

    def test_client_mapping_and_offscreen_click_rejection(self):
        adapter,executor=self.adapter([]);adapter.profile['end']['mode']='coins'
        adapter.base.frame.return_value=SimpleNamespace(identity=(1,2,3),bounds=(100,50,1466,818),image=Image.new('RGB',(1366,768),'gray'))
        adapter.gui.size.return_value=(1920,1080)
        frame=adapter.capture_frame()
        self.assertTrue(adapter.move_checked(960,540,frame['context']))
        executor.native.move.assert_called_once_with(783,434)
        adapter.gui.size.return_value=(500,400)
        with self.assertRaises(Changed):adapter.move_checked(960,540,frame['context'])
        self.assertEqual(executor.native.move.call_count,1)

    def test_purchase_button_ocr_is_confined_to_selected_item_row(self):
        profile=deepcopy(self.profile)
        profile['script']['trade_route'].setdefault('recognition',{})['buy']={'mode':'text','text':'購買|购买'}
        task=DesertTrade(Mock(),profile['script'],Mock())
        task.target=Mock(return_value=((788,504,52,17),[]))
        task.text_boxes=Mock(return_value=[TextBox('購買',.99,(874,532,24,12))])
        result=task.item(None,(963,360,80,18),'buy')
        self.assertEqual(result[1],(874,532,24,12))
        self.assertEqual(task.text_boxes.call_args.args[1],(868,522,38,29))
        task.text_boxes.return_value.append(TextBox('購買',.99,(874,548,24,12)))
        self.assertIsNone(task.item(None,(963,360,80,18),'buy'))
        task.text_boxes.return_value=[TextBox('購',.99,(874,532,12,12))]
        self.assertIsNone(task.item(None,(963,360,80,18),'buy'))

    def test_click_waits_for_mouse_move_and_delivery_before_returning(self):
        adapter,executor=self.adapter([])
        adapter.move_checked=Mock(return_value=True)
        events=[]
        executor.wait.side_effect=lambda seconds:events.append(('wait',seconds))
        executor.button.side_effect=lambda name,down:events.append(('button',down))
        executor.release_all.side_effect=lambda:events.append(('release',))
        self.assertTrue(adapter.click_checked(10,10,('context',)))
        self.assertEqual(events,[('wait',.12),('button',True),('wait',.08),('release',),('wait',.15)])

    def test_failed_mouse_delivery_releases_without_advancing(self):
        adapter,executor=self.adapter([]);adapter.move_checked=Mock(return_value=True)
        executor.wait.side_effect=Changed('focus changed')
        with self.assertRaises(Changed):adapter.click_checked(10,10,('context',))
        executor.button.assert_not_called();executor.release_all.assert_called_once()

    def test_missing_shop_releases_track_hold_and_stops(self):
        task=DesertTrade(MagicMock(),self.profile['script'],Mock(),clock=lambda:0)
        task.frame=Mock(return_value=(None,'context'))
        task.observe=Mock(side_effect=[(('scroll',(286,170),314),'context'),TimeoutError('滚动后商店货舱')])
        task.match=Mock(return_value=None)
        with self.assertRaisesRegex(TimeoutError,'滚动后商店货舱'):task.find_sell_row()
        task.d.hold_scroll.return_value.__exit__.assert_called_once()


    def test_scroll_waits_for_temporarily_missing_cargo_before_next_input(self):
        task=DesertTrade(MagicMock(),self.profile['script'],Mock(),clock=lambda:0)
        task.frame=Mock(side_effect=[('before','context'),('missing','context')])
        task.match=Mock(side_effect=lambda image,*_:None if image=='missing' else (960,360,80,18))
        task.item=Mock(side_effect=lambda image,*_:image=='recovered')
        def observe(description,read,*_):
            if description=='商店滚动槽或出售行':return ('scroll',(915,440),606),'context'
            return read('recovered'),'context'
        task.observe=Mock(side_effect=observe)
        task.find_sell_row()
        self.assertEqual(task.d.hold_scroll.call_count,1)
        self.assertIn('滚动后商店货舱',[c.args[0] for c in task.observe.call_args_list])
        self.assertTrue(all(c.args[0]=='recovered' for c in task.item.call_args_list))

    def test_track_hold_only_moves_once_and_always_releases(self):
        adapter,executor=self.adapter([]);adapter.move_checked=Mock(return_value=True)
        with adapter.hold_scroll(286,314,('context',)):
            executor.button.assert_called_once_with('left',True)
        adapter.move_checked.assert_called_once_with(286,314,('context',))
        executor.release_all.assert_called_once()

    def test_track_watchdog_releases_during_blocked_ocr_on_timeout_or_focus_loss(self):
        for reason in ('timeout','focus'):
            with self.subTest(reason=reason):
                adapter,executor=self.adapter([]);adapter.move_checked=Mock(return_value=True)
                released=threading.Event();executor.release_all.side_effect=released.set
                adapter.input_ready=Mock(return_value=reason!='focus')
                with self.assertRaises(TimeoutError if reason=='timeout'else Changed):
                    with adapter.hold_scroll(286,314,('context',),timeout=.03 if reason=='timeout'else 8):
                        self.assertTrue(released.wait(1),'Mouse stayed down while OCR was blocked')
                self.assertGreaterEqual(executor.release_all.call_count,1)

    def test_scroll_releases_before_ocr_and_checks_between_short_presses(self):
        task=DesertTrade(MagicMock(),self.profile['script'],Mock(),clock=lambda:0)
        held=[False]
        task.d.hold_scroll.return_value.__enter__.side_effect=lambda:held.__setitem__(0,True)
        task.d.hold_scroll.return_value.__exit__.side_effect=lambda *_:held.__setitem__(0,False)
        task.frame=Mock(side_effect=[('initial','first'),('one','second'),('ready','last')])
        task.match=Mock(return_value=(331,92,80,18));task.thumb=Mock(return_value=(286,250))
        def item(image,*_):
            self.assertFalse(held[0],'OCR ran while mouse remained down')
            return image in ('ready','stable')
        task.item=Mock(side_effect=item)
        task.observe=Mock(side_effect=lambda description,read,*_: (('scroll',(286,170),314),'first') if description=='商店滚动槽或出售行' else (read('stable'),'done'))
        task.find_sell_row()
        self.assertEqual(task.d.hold_scroll.call_count,2)
        self.assertTrue(all(call.kwargs['timeout']==1 for call in task.d.hold_scroll.call_args_list))
        self.assertFalse(held[0]);self.assertIn(unittest.mock.call(.08),task.d.pause.call_args_list)

    def test_scroll_stops_when_click_point_covered_without_product_instead_of_overrunning(self):
        task=DesertTrade(MagicMock(),self.profile['script'],Mock(),clock=lambda:0)
        task.frame=Mock(return_value=(None,'context'));task.observe=Mock(return_value=(('scroll',(286,170),314),'context'))
        task.match=Mock(return_value=(331,92,80,18));task.item=Mock(return_value=None);task.thumb=Mock(return_value=(286,300))
        with self.assertRaisesRegex(RuntimeError,'覆盖点击位置'):task.find_sell_row()
        task.d.hold_scroll.assert_called_once();task.d.hold_scroll.return_value.__exit__.assert_called_once()

    def test_scroll_has_bounded_press_count(self):
        task=DesertTrade(MagicMock(),self.profile['script'],Mock(),clock=lambda:0)
        task.frame=Mock(return_value=(None,'context'));task.observe=Mock(return_value=(('scroll',(286,170),314),'context'))
        task.match=Mock(return_value=(331,92,80,18));task.item=Mock(return_value=None);task.thumb=Mock(return_value=(286,170))
        with self.assertRaises(TimeoutError):task.find_sell_row()
        self.assertEqual(task.d.hold_scroll.call_count,8)

    def test_scroll_rebound_reobserves_and_gets_a_fresh_press_budget(self):
        task=DesertTrade(MagicMock(),self.profile['script'],Mock(),clock=lambda:0)
        task.frame=Mock(return_value=('frame','context'))
        task.match=Mock(return_value=(960,360,80,18))
        positions=[472,506,540,574,472,506,540,574,600]
        task.thumb=Mock(side_effect=[(915,y) for y in positions])
        task.item=Mock(side_effect=[False]*8+[True,True])
        def observe(description,read,*_):
            if description in ('商店滚动槽或出售行','回弹后的商店位置'):
                return ('scroll',(915,440 if description=='商店滚动槽或出售行' else 472),606),'stable-context'
            return read('frame'),'stable-context'
        task.observe=Mock(side_effect=observe)
        task.find_sell_row()
        self.assertEqual(task.d.hold_scroll.call_count,9)
        self.assertIn('回弹后的商店位置',[call.args[0] for call in task.observe.call_args_list])
        self.assertEqual(task.d.hold_scroll.return_value.__exit__.call_count,9)

    def test_repeated_scroll_rebounds_stop_after_three_recoveries(self):
        task=DesertTrade(MagicMock(),self.profile['script'],Mock(),clock=lambda:0)
        task.frame=Mock(return_value=('frame','context'))
        task.match=Mock(return_value=(960,360,80,18));task.item=Mock(return_value=None)
        task.observe=Mock(return_value=(('scroll',(915,540),606),'context'))
        task.thumb=Mock(return_value=(915,472))
        with self.assertRaisesRegex(TimeoutError,'恢复次数已用尽'):task.find_sell_row()
        self.assertEqual(task.d.hold_scroll.call_count,4)
        self.assertEqual(task.d.hold_scroll.return_value.__exit__.call_count,4)

    def test_scroll_recovery_does_not_extend_overall_deadline(self):
        now=[0]
        task=DesertTrade(MagicMock(),self.profile['script'],Mock(),clock=lambda:now[0])
        task.frame=Mock(return_value=('frame','context'));task.match=Mock(return_value=(960,360,80,18))
        task.item=Mock(return_value=None);task.thumb=Mock(return_value=(915,472))
        def observe(description,*_):
            if description=='回弹后的商店位置':now[0]=41
            return ('scroll',(915,540),606),'context'
        task.observe=Mock(side_effect=observe)
        with self.assertRaisesRegex(TimeoutError,'滚动定位超时'):task.find_sell_row()
        task.d.hold_scroll.assert_called_once()
        task.d.hold_scroll.return_value.__exit__.assert_called_once()
