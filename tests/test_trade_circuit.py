from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from maomao.trade.circuit import BUILTIN_ID, BUY, EXIT, SELL, TRAIN, SealCircuit
from maomao.trade.service import TradeService
from maomao.windows.desktop import Changed


def dialog(kind, text):
    return {"menu": {"dialog_type": kind, "text": text}}


class SealCircuitTests(unittest.TestCase):
    def setUp(self):
        self.trade = Mock()
        self.trade.reader.base = 0
        self.circuit = SealCircuit(self.trade)

    def test_return_menu_accepts_the_actual_return_prompt_before_waiting_for_train(self):
        circuit = self.circuit
        system = dialog(6,"系統功能")
        challenge = dialog(6,"副本挑戰")
        question = dialog(1,"副本只能從休菲凱曼的探險列車進入，是否回去？")
        circuit.select = Mock(side_effect=[challenge,question,None])
        circuit.wait_map = Mock(return_value={"map_id": TRAIN})
        with patch("maomao.trade.circuit.open_system",return_value=system):
            self.assertEqual(circuit.system_to_train(SELL,returning=True),{"map_id": TRAIN})
        self.assertEqual([call.args[1] for call in circuit.select.call_args_list],[10,33,6])
        circuit.wait_map.assert_called_once_with(SELL,TRAIN)

    def test_live_station_route_uses_strict_profit_and_settles_only_after_trade_returns(self):
        self.trade.io.position.return_value = dict(map_id=BUY,x=1548,y=275)
        self.circuit.start = Mock()
        self.circuit.settle = Mock(return_value=(100001,373601))
        profit = Mock(side_effect=[99999,100001,100001])

        def loop(*, profit_reached):
            self.assertFalse(profit_reached())
            self.circuit.settle.assert_not_called()
            self.assertTrue(profit_reached())
            return 100051

        self.trade.run.side_effect = loop
        self.assertIn("回执已关闭",self.circuit.run(profit))
        self.circuit.start.assert_not_called()
        self.circuit.settle.assert_called_once_with(100051)

    def test_settlement_checks_and_closes_receipt_with_over_cap_coins(self):
        circuit = self.circuit
        circuit.system_to_train = Mock()
        circuit.wait_map = Mock()
        circuit.npc = Mock(side_effect=[
            dialog(1,"你不想再進行貿易了，要離開這裡了嗎？"),
            dialog(6,"我是巨賈哈薩爾！你想要做什麼呢？"),
        ])
        circuit.select = Mock(side_effect=[
            dialog(0,"好的，那麼我們現在就準備離開了！"),
            None,
            dialog(0,"我這裡可以幫你保管貨幣"),
            dialog(1,"費用為\n沙漠金幣\n貨幣50個\n持有貨幣：\n沙漠金幣\n100,051\n儲存的貨幣：273600"),
            dialog(0,"好啦！儲存的貨幣：373601個！"),
            None,
        ])
        self.trade.io.position.return_value = {"map_id": EXIT}
        self.trade.reader.qword.return_value = 0
        self.assertEqual(circuit.settle(100051),(100001,373601))
        circuit.system_to_train.assert_called_once_with(SELL,returning=True)
        circuit.wait_map.assert_called_once_with(TRAIN,EXIT)
        self.assertEqual([call.args[0] for call in circuit.npc.call_args_list],[9001069,9001089])
        self.assertEqual([call.args[1] for call in circuit.select.call_args_list],[6,8193,4,8193,6,8193])

    def test_deposit_stops_before_confirmation_if_held_coins_disagree(self):
        circuit = self.circuit
        circuit.system_to_train = Mock()
        circuit.wait_map = Mock()
        circuit.npc = Mock(side_effect=[dialog(1,"你不想再進行貿易了"),dialog(6,"巨賈哈薩爾")])
        circuit.select = Mock(side_effect=[
            dialog(0,"現在就準備離開了"),
            None,
            dialog(0,"保管貨幣"),
            dialog(1,"費用為沙漠金幣貨幣50個\n持有貨幣：沙漠金幣99999\n儲存的貨幣：273600"),
        ])
        with self.assertRaisesRegex(Changed,"账本"):
            circuit.settle(100051)
        self.assertEqual(circuit.select.call_count,4)

    def test_builtin_is_selectable_and_checks_profit_from_its_own_ledger(self):
        with tempfile.TemporaryDirectory() as temporary:
            service = TradeService(Path(temporary))
            service.save(dict(version=1,game_exe=sys.executable,profiles=[]),"")
            self.assertEqual(service.catalog(),[{"id": BUILTIN_ID, "name": "海豹皮革（内置）"}])
            profile, _ = service.profile(BUILTIN_ID)
            self.assertEqual(service.load()["document"]["profiles"],[])
            self.assertEqual(profile["end"]["mode"],"profit")

            def circuit(desktop, stop, profile, ocr, report, complete, profit, *, resume):
                self.assertEqual(profit(),0)
                trade = dict(item="海豹皮革",quantity=2,opening_cash=50)
                report(task="buy", transaction=dict(trade,side="buy",price=25,owned_before=0,cash=0))
                self.assertEqual(profit(),0)
                report(task="sell", transaction=dict(trade,side="sell",price=80,owned_before=2,cash=160))
                self.assertEqual(profit(),110)
                return "done"

            with patch("maomao.trade.service.run_circuit",side_effect=circuit):
                self.assertEqual(service.run(profile,Mock(),Mock(),Mock(),Mock()),"done")

    def test_resume_restores_original_lot_and_sequence_from_disk(self):
        with tempfile.TemporaryDirectory() as temporary:
            stats=TradeService(Path(temporary)).statistics
            activity=dict(identity=[123,10.0,"角色"],expires=2000)
            name="海豹皮革（内置）"
            token=stats.begin(BUILTIN_ID,name)
            self.assertIsNone(stats.resume(token,activity)[2])
            stats.record(token,1,dict(side="buy",item="海豹皮革",quantity=3,price=14,
                                     owned_before=0,opening_cash=50,cash=8))
            stats.end(token)
            stats=TradeService(Path(temporary)).statistics
            fresh=stats.begin(BUILTIN_ID,name)
            resumed,seq,ledger=stats.resume(fresh,dict(activity,expires=2001))
            self.assertEqual((resumed,seq,ledger["cash"]),(token,1,8))
            sale=dict(side="sell",item="海豹皮革",quantity=3,price=90,owned_before=3,
                      opening_cash=50,cash=278,cash_before=8,weight_before=3,displayed_before=8)
            stats.prepare(resumed,sale)
            stats.end(resumed)
            fresh=stats.begin(BUILTIN_ID,name)
            resumed,seq,ledger=stats.resume(fresh,activity)
            self.assertEqual(ledger["pending"],sale)
            stats.record(resumed,seq+1,sale)
            stats.record(resumed,seq+1,sale)
            info=stats.status()[BUILTIN_ID]
            self.assertEqual((info["trips"],info["profit"]),(1,228))
            self.assertNotIn("pending",info["last_run"])
            stats.end(resumed)
            self.assertIsNone(stats.resume(stats.begin(BUILTIN_ID,name),dict(activity,expires=2010))[2])
