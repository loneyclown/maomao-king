from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from maomao.chat.native import SnapshotChanged
from maomao.familiar.script import POINTS, FamiliarLoop, FamiliarScript, validate
from maomao.windows.desktop import Cancelled, Changed


def configuration(maximum=20):
    return dict(version=1,maximum=maximum,game_exe=__file__,baseline=dict(width=1920,height=1080,dpi=96),
                points={key:dict(x=i*20+10,y=100) for i,key in enumerate(POINTS)})


def result(remaining=100, first=1, state='ready', special=False):
    return dict(item_id=5537001,remaining=remaining,cards=[dict(index=i+1,serial=first+i,
        card_id=9970000+i,name='特殊边框怪怪' if special and i==0 else f'怪怪{i+1}',
        grade_code=1,special_flag=int(special and i==0),disassembly_state=state) for i in range(10)])


class Simulation:
    def __init__(self,maximum=20,state='ready'):
        self.config=configuration(maximum)
        self.current=result(state=state)
        self.seconds=0
        self.clicks=[]
        self.progress=[]
        self.messages=[]
        self.after_click=lambda key:None
        self.special_next=False
        self.stall=False
        self.cancel=False
        self.reader=Mock(base=0x140000000,process_identity=(99,1.2))
        self.reader.qword.return_value=0x20000
        self.reader.poll.side_effect=lambda:deepcopy(self.current)
        self.executor=Mock(expected=(7,99,1.2))
        self.executor.check.side_effect=self.check
        self.executor.wait.side_effect=self.wait
        self.executor.submit.side_effect=self.play
        self.loop=FamiliarLoop(self.config,self.reader,self.executor,self.messages.append,self.progress.append,
                               clock=lambda:self.seconds)

    def check(self):
        if self.cancel:raise Cancelled()

    def wait(self,seconds):
        self.check();self.seconds+=seconds

    def play(self,key,original,guard):
        guard()
        self.clicks.append(key)
        if key=='disassemble_confirm':
            for card in self.current['cards']:card['disassembly_state']='done'
        elif key=='open_confirm' and not self.stall:
            self.current=result(self.current['remaining']-10,self.current['cards'][0]['serial']+10,
                                special=self.special_next)
        self.after_click(key)


class FamiliarLoopTests(unittest.TestCase):
    def test_exact_quota_and_initial_result_is_not_counted(self):
        sim=Simulation(20);message=sim.loop.run()
        self.assertEqual(sim.progress,[0,10,20]);self.assertEqual(sim.clicks,list(POINTS)*2)
        self.assertEqual(sim.current['remaining'],80)
        self.assertTrue(all(c['disassembly_state']=='ready' for c in sim.current['cards']))
        self.assertIn('20 张',message)

    def test_initial_special_card_prevents_every_click_even_when_already_disassembled(self):
        sim=Simulation(state='done');sim.current['cards'][0]['special_flag']=1
        self.assertIn('发现特殊卡',sim.loop.run());self.assertEqual(sim.clicks,[])

    def test_new_special_card_stops_before_any_more_disassembly(self):
        sim=Simulation(100);sim.special_next=True
        self.assertIn('发现特殊卡',sim.loop.run());self.assertEqual(sim.clicks,list(POINTS))
        self.assertEqual(sim.progress,[0,10])

    def test_already_disassembled_result_skips_disassembly(self):
        sim=Simulation(10,'done');sim.loop.run()
        self.assertEqual(sim.clicks,['open','open_confirm'])

    def test_stalled_open_does_not_send_another_confirmation_or_open(self):
        sim=Simulation(10);sim.stall=True
        with self.assertRaises(TimeoutError):sim.loop.run()
        self.assertEqual(sim.clicks,list(POINTS));self.assertEqual(sim.progress,[0])

    def test_same_serials_with_quantity_decreased_are_not_new_results(self):
        sim=Simulation(10)
        def restore(key):
            if key=='open_confirm':
                for i,card in enumerate(sim.current['cards']):card['serial']=i+1
        sim.after_click=restore
        with self.assertRaises(TimeoutError):sim.loop.run()
        self.assertEqual(sim.clicks,list(POINTS))

    def test_request_succeeds_on_primary_click_does_not_click_extra_confirmation(self):
        sim=Simulation(10)
        def fast(key):
            if key=='disassemble':
                for card in sim.current['cards']:card['disassembly_state']='done'
            elif key=='open':sim.current=result(90,11)
        sim.after_click=fast;sim.loop.run()
        self.assertEqual(sim.clicks,['disassemble','open'])

    def test_partial_or_excessive_consumption_stops_without_repeating_clicks(self):
        for delta in (1,20):
            sim=Simulation(10,'done')
            def consume(key):
                if key=='open_confirm':sim.current['remaining']=100-delta
            sim.after_click=consume
            with self.assertRaisesRegex(RuntimeError,'非预期变化'):sim.loop.run()
            self.assertEqual(sim.clicks,['open','open_confirm'])

    def test_special_card_appearing_before_confirmation_prevents_confirmation(self):
        sim=Simulation(10);sim.after_click=lambda key:sim.current['cards'][0].update(special_flag=1)
        self.assertIn('发现特殊卡',sim.loop.run());self.assertEqual(sim.clicks,['disassemble'])

    def test_reader_process_mismatch_window_change_and_cancel_prevent_input(self):
        sim=Simulation(10);sim.reader.process_identity=(100,1.2)
        with self.assertRaises(Changed):sim.loop.run()
        self.assertEqual(sim.clicks,[])
        sim=Simulation(10);sim.reader.qword.return_value=0
        with self.assertRaises(Changed):sim.loop.run()
        self.assertEqual(sim.clicks,[])
        sim=Simulation(10);sim.cancel=True
        with self.assertRaises(Cancelled):sim.loop.run()
        self.assertEqual(sim.clicks,[])

    def test_unstable_memory_does_not_trigger_clicks(self):
        sim=Simulation(10);sim.reader.poll.side_effect=SnapshotChanged('数据变化')
        with self.assertRaises(TimeoutError):sim.loop.run()
        self.assertEqual(sim.clicks,[])

    def test_insufficient_remaining_never_opens(self):
        sim=Simulation(10,'done');sim.current['remaining']=8
        self.assertIn('不足10',sim.loop.run());self.assertEqual(sim.clicks,[])


class FamiliarScriptSettingsTests(unittest.TestCase):
    def test_quota_is_strict_integer_multiple_of_ten_with_one_million_limit(self):
        for maximum in (10,20,1000000):validate(configuration(maximum))
        for maximum in (True,0,1,11,1000001,10.0,'10'):
            with self.assertRaises(ValueError):validate(configuration(maximum))

    def test_prepare_requires_only_main_points_and_valid_geometry(self):
        with tempfile.TemporaryDirectory() as directory:
            service=FamiliarScript(Path(directory))
            with self.assertRaises(ValueError):service.prepare()
            config=configuration();loaded=service.store.save(config,'')
            self.assertEqual(service.prepare()['maximum'],20)
            invalid=deepcopy(config);invalid['points']['open']['x']=1920
            with self.assertRaises(ValueError):service.store.save(invalid,loaded['revision'])
            config['points']['open_confirm']=None;service.store.save(config,loaded['revision'])
            self.assertIsNone(service.prepare()['points']['open_confirm'])
            loaded=service.store.read()
            config['points']['open']=None;service.store.save(config,loaded['revision'])
            with self.assertRaisesRegex(ValueError,'开10张按钮'):service.prepare()

    def test_reader_handle_is_closed_on_runtime_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            service=FamiliarScript(Path(directory));reader=Mock(base=0x140000000)
            with patch('maomao.familiar.script.FamiliarReader',return_value=reader), patch('maomao.familiar.script.FamiliarExecutor'), patch('maomao.familiar.script.FamiliarLoop.run',side_effect=Changed('窗口变化')):
                with self.assertRaises(Changed):service.run(configuration(),Mock(),Mock(),Mock())
            reader.close.assert_called_once()
