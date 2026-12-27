"""Moo final map and counted lobby-to-lobby handoffs; all input is simulated."""
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from maomao.actions.background import MovementBusy, MovementPositionUnknown
from maomao.chat.native import SnapshotChanged
from maomao.party.escape_circuit import LOBBY_MAP
from maomao.party.moo_circuit import MooCircuit, run
from maomao.party.moo_map3 import MooMap3, MAP_ID
from maomao.windows.desktop import Changed, Cancelled
from tests.test_escape_circuit import Simulation


class MooCircuitTests(unittest.TestCase):
    def final_map(self):
        sim=Simulation()
        sim.map_id=MAP_ID
        sim.loop=MooMap3(sim.reader,sim.executor,Mock(),clock=lambda:sim.seconds)
        sim.reader.location.side_effect=lambda:dict(map_id=sim.map_id,x=-213,y=71)
        return sim

    def test_real_map3_id_and_verified_route_order(self):
        sample=json.loads(Path('tests/fixtures/moo-map3-location.json').read_text(encoding='utf-8'))
        self.assertEqual(sample['map_id'],MAP_ID)
        self.assertEqual([r.map_id for r in MooCircuit.routes],[867155900,867156000,867156100])

    def test_reuses_npc_entry_and_two_enters_but_waits_for_moo_map1(self):
        sim=Simulation()
        sim.loop=MooCircuit(sim.reader,sim.executor,Mock(),sim.progress.append,clock=lambda:sim.seconds)
        sim.loop.feature=Mock(side_effect=lambda *names: (714,676,84,15) if sim.executor.fixed.called else None)
        def key(vk,down):
            sim.events.append((vk,down))
            if sim.events.count((13,True))==2:sim.map_id=867155900
        sim.executor.key.side_effect=key
        sim.loop.enter()
        self.assertEqual(sim.events,[(13,True),(13,False)]*2)
        self.assertEqual(sim.map_id,867155900)
        sim.executor.fixed.assert_called_once()

    def test_returning_early_after_map1_cannot_count_a_round(self):
        sim=Simulation()
        sim.loop=MooCircuit(sim.reader,sim.executor,Mock(),sim.progress.append,clock=lambda:sim.seconds)
        class EarlyRoute:
            map_id=867155900
            def __init__(self,*args,**kwargs):pass
            def run(self):sim.map_id=LOBBY_MAP
        sim.loop.routes=(EarlyRoute,)+MooCircuit.routes[1:]
        with patch.object(sim.loop,'enter',side_effect=lambda:setattr(sim,'map_id',867155900)):
            with self.assertRaises(Changed):sim.loop.run(1)
        self.assertEqual(sim.progress,[])

    def test_final_map_retries_f1_and_stops_immediately_on_lobby(self):
        sim=self.final_map()
        original=sim.key
        def key(vk,down):
            original(vk,down)
            if len([e for e in sim.events if e==(112,True)])==4:
                sim.map_id=LOBBY_MAP
        sim.executor.key.side_effect=key
        self.assertIn('返回组队大厅',sim.loop.run())
        self.assertEqual(sim.events.count((112,True)),4)
        self.assertEqual(sim.events.count((112,False)),4)
        sim.executor.release_all.assert_called()

    def test_final_map_recovers_from_preflight_failure_and_rechecks_lobby(self):
        for already_returned in (False, True):
            with self.subTest(already_returned=already_returned):
                sim = self.final_map()

                def key(vk, down):
                    if vk == 112 and down and sim.seconds < 3:
                        if already_returned:
                            sim.map_id = LOBBY_MAP
                        raise MovementPositionUnknown('地图或坐标正在更新')
                    sim.key(vk, down)
                    if vk == 112 and down:
                        sim.map_id = LOBBY_MAP

                sim.executor.key.side_effect = key
                self.assertIn('返回组队大厅', sim.loop.run())
                self.assertEqual(sim.events.count((112, True)), int(not already_returned))

    def test_final_map_persistent_input_busy_stops_without_sending_f1(self):
        sim = self.final_map()

        def key(vk, down):
            if vk == 112 and down:
                raise MovementBusy('游戏对话尚未关闭')
            sim.key(vk, down)

        sim.executor.key.side_effect = key
        with self.assertRaisesRegex(TimeoutError, '连续15秒'):
            sim.loop.run()
        self.assertNotIn((112, True), sim.events)

    def test_wrong_map_unknown_and_timeout_never_finish(self):
        sim=self.final_map();sim.map_id=123
        with self.assertRaises(Changed):sim.loop.run()
        self.assertEqual(sim.events,[])
        sim=self.final_map();sim.reader.location.side_effect=SnapshotChanged('unknown')
        with self.assertRaisesRegex(TimeoutError,'连续2秒'):sim.loop.run()
        self.assertEqual(sim.events,[])
        sim=self.final_map()
        with self.assertRaisesRegex(TimeoutError,'300秒'):sim.loop.run()
        sim.executor.release_all.assert_called()

    def test_cancel_during_f1_releases_key(self):
        sim=self.final_map()
        original=sim.wait
        def wait(seconds):
            if sim.events:sim.stopped=True
            original(seconds)
        sim.executor.wait.side_effect=wait
        with self.assertRaises(Cancelled):sim.loop.run()
        sim.executor.release_all.assert_called()

    def test_two_full_circuits_reuse_shared_entry_and_count_only_after_lobby(self):
        sim=Simulation()
        sim.loop=MooCircuit(sim.reader,sim.executor,Mock(),sim.progress.append,clock=lambda:sim.seconds)
        def enter():
            sim.loop.wait_map(LOBBY_MAP)
            sim.enter_count+=1
            sim.map_id=867155900
        routes=[]
        for index,identity in enumerate((867155900,867156000,MAP_ID)):
            class Route:
                map_id=identity
                def __init__(self,reader,executor,report,clock,index=index):
                    self.index=index
                    assert reader is sim.reader and executor is sim.executor
                def run(self):
                    sim.stages.append(self.index+1)
                    sim.map_id=(867156000,MAP_ID,LOBBY_MAP)[self.index]
            routes.append(Route)
        sim.loop.routes=tuple(routes)
        with patch.object(sim.loop,'enter',side_effect=enter):
            self.assertIn('2/2',sim.loop.run(2))
        self.assertEqual(sim.stages,[1,2,3,1,2,3])
        self.assertEqual(sim.progress,[1,2])
        self.assertEqual(sim.enter_count,2)

    def test_early_lobby_or_wrong_daily_dungeon_is_not_counted(self):
        sim=Simulation()
        sim.loop=MooCircuit(sim.reader,sim.executor,Mock(),sim.progress.append,clock=lambda:sim.seconds)
        with patch.object(sim.loop,'enter',side_effect=lambda:setattr(sim,'map_id',921160100)):
            with self.assertRaises(Changed):sim.loop.run(1)
        self.assertEqual(sim.progress,[])

    def test_wrapper_closes_reader_on_failure(self):
        reader,executor=Mock(),Mock()
        with patch('maomao.party.escape_circuit.LocationReader',return_value=reader), \
                patch.object(MooCircuit,'run',side_effect=Changed('failure')):
            with self.assertRaises(Changed):run('game.exe',executor,Mock(),Mock())
        reader.close.assert_called_once()
        executor.release_all.assert_called()


if __name__=='__main__':unittest.main()
