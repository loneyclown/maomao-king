"""Count full lobby-to-lobby circuits with simulated routes and protected inputs."""
from pathlib import Path
from types import SimpleNamespace
import unittest
import json
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image

from maomao.chat.native import SnapshotChanged
from maomao.party.escape_circuit import DIALOG_TEMPLATES, EscapeCircuit, LOBBY_MAP, ROUTES, run, validate_maximum
from maomao.windows.desktop import Cancelled, Changed


class Simulation:
    def __init__(self):
        self.seconds, self.map_id = 0, LOBBY_MAP
        self.stopped, self.focus = False, True
        self.events, self.progress, self.stages = [], [], []
        self.enter_count, self.enters = 0, 0
        self.reader = Mock(process_identity=(99,1.2))
        self.reader.location.side_effect = lambda: dict(map_id=self.map_id,x=0,y=35)
        self.executor = Mock(expected=(7,99,1.2))
        self.executor.client_bounds.side_effect=lambda:self.executor.frame.bounds
        self.executor.frame=SimpleNamespace(bounds=(0,0,1920,1080))
        self.reader.viewport.return_value=(-960,-743,960,337)
        self.executor.party_entry=dict(version=1,game_exe="game.exe",baseline=dict(width=1920,height=1080,dpi=96),point=dict(x=534,y=743))
        self.executor.play.side_effect=lambda action:self.executor.fixed({k:v for k,v in action["steps"][0].items() if k!="hold_ms"})
        self.executor.check.side_effect = self.check
        self.executor.wait.side_effect = self.wait
        self.executor.key.side_effect = self.key
        self.loop = EscapeCircuit(self.reader,self.executor,Mock(),self.progress.append,clock=lambda:self.seconds)

    def check(self):
        if self.stopped:
            raise Cancelled()
        if not self.focus:
            raise Changed('focus')

    def wait(self, seconds):
        self.check()
        self.seconds += seconds

    def key(self, key, down):
        self.check()
        self.events.append((key,down))
        if key == 13 and down:
            self.enters += 1
            if self.enters == 2:
                self.map_id = ROUTES[0].map_id

    def enter(self):
        self.loop.wait_map(LOBBY_MAP)
        self.enter_count += 1
        self.map_id = ROUTES[0].map_id

    def routes(self, failure=None, final=LOBBY_MAP):
        result = []
        for index, real in enumerate(ROUTES):
            def route_type(index=index, real=real):
                sim = self
                class Route:
                    map_id = real.map_id
                    def __init__(self, reader, executor, report, clock):
                        if reader is not sim.reader or executor is not sim.executor:
                            raise AssertionError('must reuse same reader and protected executor')
                    def run(self):
                        sim.check()
                        if sim.map_id != self.map_id:
                            raise AssertionError('wrong stage')
                        sim.stages.append(index+1)
                        if failure == index+1:
                            raise Changed('stage failed')
                        sim.map_id = ROUTES[index+1].map_id if index < 4 else final
                return Route
            result.append(route_type())
        return tuple(result)


class EscapeCircuitTests(unittest.TestCase):
    def test_verified_map_order_and_public_lobby_are_distinct_from_escape_lobby(self):
        self.assertEqual(LOBBY_MAP,100030301)
        self.assertEqual([r.map_id for r in ROUTES],[921160100,921160200,921160500,921160600,921160700])

    def test_two_full_circuits_count_only_after_five_stages_and_return(self):
        sim = Simulation()
        seen = []
        sim.loop.completed = lambda count: seen.append((count,sim.map_id,len(sim.stages)))
        with patch.object(sim.loop,'enter',side_effect=sim.enter), \
                patch('maomao.party.escape_circuit.ROUTES',sim.routes()):
            self.assertIn('2/2',sim.loop.run(2))
        self.assertEqual(sim.enter_count,2)
        self.assertEqual(sim.stages,[1,2,3,4,5]*2)
        self.assertEqual(seen,[(1,LOBBY_MAP,5),(2,LOBBY_MAP,10)])
        sim.executor.release_all.assert_called()

    def test_each_stage_failure_never_counts_or_starts_next_cycle(self):
        for failed_stage in range(1,6):
            with self.subTest(stage=failed_stage):
                sim = Simulation()
                with patch.object(sim.loop,'enter',side_effect=sim.enter), \
                        patch('maomao.party.escape_circuit.ROUTES',sim.routes(failure=failed_stage)):
                    with self.assertRaisesRegex(Changed,'stage failed'):
                        sim.loop.run(2)
                self.assertEqual(sim.progress,[])
                self.assertEqual(sim.enter_count,1)
                sim.executor.release_all.assert_called()

    def test_unexpected_final_map_is_not_a_completed_cycle(self):
        for destination in (921160000,921160800,123):
            with self.subTest(destination=destination):
                sim = Simulation()
                with patch.object(sim.loop,'enter',side_effect=sim.enter), \
                        patch('maomao.party.escape_circuit.ROUTES',sim.routes(final=destination)):
                    with self.assertRaisesRegex(Changed,'地图不符'):
                        sim.loop.run(2)
                self.assertEqual(sim.progress,[])
                self.assertEqual(sim.enter_count,1)

    def test_failure_in_second_cycle_preserves_only_first_count(self):
        sim = Simulation()
        def enter():
            sim.enter()
            if sim.enter_count == 2:
                sim.map_id = 123
        with patch.object(sim.loop,'enter',side_effect=enter), \
                patch('maomao.party.escape_circuit.ROUTES',sim.routes()):
            with self.assertRaises(Changed):
                sim.loop.run(3)
        self.assertEqual(sim.progress,[1])

    def test_entry_click_and_two_separate_enter_pulses(self):
        for name in DIALOG_TEMPLATES:
            with self.subTest(template=name):
                sim = Simulation()
                image = Image.new('RGB', (1920, 1080), (20, 30, 40))
                frame = sim.executor.frame
                frame.identity, frame.foreground, frame.image = sim.executor.expected, True, image
                sim.executor.desktop.frame.return_value = frame
                with Image.open(Path('maomao/party/assets') / name) as source:
                    button = source.convert('RGB')
                sim.executor.fixed.side_effect = lambda _: image.paste(button, (713, 676))
                sim.loop.enter()
                sim.executor.fixed.assert_called_once_with(dict(kind='click',x=534,y=743))
                self.assertEqual(sim.events,[(13,True),(13,False)]*2)
                self.assertEqual(sim.map_id,ROUTES[0].map_id)

    def test_entry_uses_user_fixed_point_without_reading_viewport(self):
        sim=Simulation()
        sample=json.loads(Path("tests/fixtures/party-lobby-npc-coordinates.json").read_text(encoding="utf-8"))
        self.assertEqual(sample["npc"]["id"],"1013106")
        self.assertEqual((sample["npc"]["x"],sample["npc"]["y"]),(-426,30))
        self.assertEqual(sim.loop.npc_point(),tuple(sample["computed_click"]))
        sim.reader.viewport.assert_not_called()
        sim.executor.party_entry['point']=dict(x=600,y=700)
        self.assertEqual(sim.loop.npc_point(),(600,700))

    def test_fixed_npc_click_retries_same_user_point_until_dialog_then_two_enters(self):
        sim=Simulation()
        sim.loop.feature=Mock(side_effect=lambda *names: (1,1,84,15) if sim.executor.fixed.call_count>=3 else None)
        sim.loop.enter()
        self.assertEqual([c.args[0]['x'] for c in sim.executor.fixed.call_args_list],[534,534,534])
        self.assertTrue(all(c.args==DIALOG_TEMPLATES for c in sim.loop.feature.call_args_list))
        self.assertEqual(sim.events,[(13,True),(13,False)]*2)

    def test_unset_point_or_resized_window_never_clicks(self):
        sim=Simulation()
        sim.executor.party_entry['point']=None
        sim.executor.party_entry['baseline']=None
        with self.assertRaisesRegex(ValueError,'准心标定'):sim.loop.npc_point()
        sim.executor.fixed.assert_not_called()
        sim=Simulation()
        sim.executor.frame.bounds=(0,0,1366,768)
        with self.assertRaisesRegex(Changed,'窗口尺寸已变化'):sim.loop.npc_point()
        sim.executor.fixed.assert_not_called()

    def test_missing_calibration_never_clicks_or_presses_enter(self):
        sim=Simulation()
        sim.loop.feature=Mock(return_value=None)
        sim.executor.party_entry['point']=None
        sim.executor.party_entry['baseline']=None
        with self.assertRaisesRegex(ValueError,'准心标定'):sim.loop.enter()
        sim.executor.fixed.assert_not_called()
        self.assertEqual(sim.events,[])

    def test_preexisting_dialog_never_sends_input(self):
        sim = Simulation()
        sim.loop.feature = Mock(return_value=(1,1,84,15))
        with self.assertRaisesRegex(Changed,'已有对话'):
            sim.loop.enter()
        sim.executor.fixed.assert_not_called()
        self.assertEqual(sim.events,[])

    def test_click_without_confirmed_dialog_never_presses_enter(self):
        sim = Simulation()
        sim.loop.feature = Mock(return_value=None)
        with self.assertRaisesRegex(TimeoutError,'未确认对话'):
            sim.loop.enter()
        self.assertGreater(sim.executor.fixed.call_count,1)
        self.assertEqual(sim.events,[])

    def test_wrong_day_or_failed_entry_cannot_start_map1(self):
        sim = Simulation()
        def key(key,down):
            sim.events.append((key,down))
            if len(sim.events)==3:
                sim.map_id=103000800
        sim.executor.key.side_effect=key
        sim.loop.feature=Mock(side_effect=lambda *names: (1,1,84,15) if sim.executor.fixed.called else None)
        with self.assertRaisesRegex(Changed,'地图不符'):
            sim.loop.enter()
        self.assertEqual(sim.progress,[])

    def test_wait_map_requires_two_consecutive_samples(self):
        sim=Simulation()
        sim.reader.location.side_effect=[dict(map_id=m) for m in (921160100,LOBBY_MAP,921160100,921160100)]
        sim.loop.wait_map(921160100,previous=LOBBY_MAP)
        self.assertEqual(sim.reader.location.call_count,4)

    def test_group_wait_requires_same_destination_twice_not_two_different_flight_maps(self):
        sim=Simulation()
        sim.reader.location.side_effect=[dict(map_id=m) for m in (921160300,921160400,921160500,921160500)]
        self.assertEqual(sim.loop.wait_map((921160300,921160400,921160500)),921160500)
        self.assertEqual(sim.reader.location.call_count,4)

    def test_intermediate_flight_maps_repeat_until_actual_600_before_map4(self):
        for path in ((921160300,921160400,921160500),(921160300,921160500),(921160300,), (921160500,),
                     (921160300,921160400,921160300)):
            with self.subTest(path=path):
                sim=Simulation()
                stages=[]
                route_types=[]
                for index,real in enumerate(ROUTES):
                    def make_route(index=index,real=real):
                        class Route:
                            map_id=real.map_id
                            def __init__(self,reader,executor,report,clock):
                                pass
                            def run(self):
                                stages.append(sim.map_id)
                                if index==0:
                                    sim.map_id=921160200
                                elif index==1:
                                    sim.map_id=path[0]
                                elif index==2:
                                    next_index=path.index(sim.map_id)+1
                                    sim.map_id=path[next_index] if next_index<len(path) else 921160600
                                elif index==3:
                                    if sim.map_id!=921160600:
                                        raise AssertionError('map4 before actual 600')
                                    sim.map_id=921160700
                                else:
                                    sim.map_id=LOBBY_MAP
                        if index==2:
                            Route.map_ids=(921160300,921160400,921160500)
                        return Route
                    route_types.append(make_route())
                with patch.object(sim.loop,'enter',side_effect=sim.enter), \
                        patch('maomao.party.escape_circuit.ROUTES',tuple(route_types)):
                    if len(set(path))!=len(path):
                        with self.assertRaises(Changed):
                            sim.loop.run(2)
                        self.assertEqual(sim.progress,[])
                        self.assertNotIn(921160600,stages)
                        continue
                    sim.loop.run(2)
                self.assertEqual(stages,([921160100,921160200]+list(path)+[921160600,921160700])*2)
                self.assertEqual(sim.progress,[1,2])

    def test_start_outside_public_lobby_stops_without_clicking(self):
        sim=Simulation()
        sim.map_id=921160000
        with self.assertRaisesRegex(Changed,'地图不符'):
            sim.loop.run(1)
        sim.executor.fixed.assert_not_called()
        self.assertEqual(sim.progress,[])

    def test_unknown_or_different_process_prevents_progress(self):
        for unknown in (False,True):
            sim=Simulation()
            if unknown:
                sim.reader.location.side_effect=SnapshotChanged('unknown')
                sim.reader.position.side_effect=SnapshotChanged('unknown')
            else:
                sim.reader.process_identity=(100,1.2)
            with self.assertRaises(TimeoutError if unknown else Changed):
                sim.loop.run(1)
            self.assertEqual(sim.events,[])
            self.assertEqual(sim.progress,[])
            sim.executor.release_all.assert_called()

    def test_cancellation_or_focus_loss_prevents_input_and_counts(self):
        for cancelled in (False,True):
            sim=Simulation()
            sim.stopped,sim.focus=cancelled,cancelled
            with self.assertRaises(Cancelled if cancelled else Changed):
                sim.loop.run(1)
            self.assertEqual(sim.events,[])
            self.assertEqual(sim.progress,[])
            sim.executor.release_all.assert_called()

    def test_invalid_limits_are_rejected_before_reading_or_running(self):
        for maximum in (0,-1,1000001,True,1.5,'2',None):
            with self.subTest(maximum=maximum), self.assertRaises(ValueError):
                validate_maximum(maximum)

    def test_wrapper_uses_one_read_only_reader_and_closes_after_failure(self):
        reader,executor=Mock(),Mock()
        with patch('maomao.party.escape_circuit.LocationReader',return_value=reader), \
                patch.object(EscapeCircuit,'run',side_effect=Changed('failed')):
            with self.assertRaises(Changed):
                run('game.exe',executor,Mock(),Mock(),maximum=2)
        reader.close.assert_called_once()
        executor.release_all.assert_called_once()

    def test_template_locator_tracks_nameplate_and_rejects_duplicate_matches(self):
        sim=Simulation()
        with Image.open(Path('maomao/party/assets/lakris-name.png')) as source:
            template=source.convert('RGB')
        image=Image.new('RGB',(800,600),(20,30,40))
        image.paste(template,(140,250))
        frame=SimpleNamespace(identity=(7,99,1.2),bounds=(0,0,800,600),foreground=True,image=image)
        sim.executor.frame=frame
        sim.executor.desktop.frame.return_value=frame
        self.assertEqual(sim.loop.feature('lakris-name.png'),(140,250,81,22))
        image.paste(template,(540,250))
        self.assertIsNone(sim.loop.feature('lakris-name.png'))

    def test_frame_identity_or_bounds_change_prevents_visual_click(self):
        sim=Simulation()
        sim.executor.frame=SimpleNamespace(identity=(7,99,1.2),bounds=(0,0,800,600))
        sim.executor.desktop.frame.return_value=SimpleNamespace(identity=(8,99,1.2),bounds=(0,0,800,600),foreground=True)
        with self.assertRaises(Changed):
            sim.loop.feature('lakris-name.png')
        sim.executor.fixed.assert_not_called()


if __name__=='__main__':
    unittest.main()
