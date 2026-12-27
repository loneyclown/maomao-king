"""Dropped inputs and delayed screens, with a fake clock and no game access."""
from collections import Counter
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock

from maomao.trade.engine import DesertTrade
from maomao.trade.service import TradeService
from maomao.windows.desktop import Cancelled, Changed


class TradeRetryTests(TestCase):
    def task(self):
        script=TradeService(Path("unused")).presets()[1]["script"]
        desktop=Mock();desktop.save_failure.return_value="saved"
        now=[0.0]
        desktop.pause.side_effect=lambda seconds:now.__setitem__(0,now[0]+seconds)
        task=DesertTrade(desktop,script,Mock(),clock=lambda:now[0])
        return task,now

    def test_late_success_during_recheck_does_not_repeat_action(self):
        task,now=self.task();performed=Mock()
        task.frame=Mock(side_effect=lambda:("ready" if now[0]>=8.3 else "old","context"))
        result=task.retry_action("popup",performed,(10,20),"context",
                                 lambda image:(30,40) if image=="ready" else None,
                                 lambda image:None)
        self.assertEqual(result,((30,40),"context"));performed.assert_called_once()

    def test_unknown_screen_waits_without_blind_clicks_and_saves_failure(self):
        task,now=self.task();performed=Mock();task.frame=Mock(return_value=("unknown","context"))
        with self.assertRaises(TimeoutError):
            task.retry_action("popup",performed,(10,20),"context",lambda image:None,lambda image:None)
        performed.assert_called_once();task.d.save_failure.assert_called_once()
        self.assertLess(now[0],17)

    def test_known_unchanged_screen_limits_attempts_to_three(self):
        task,now=self.task();performed=Mock();task.frame=Mock(return_value=("old","context"))
        with self.assertRaisesRegex(TimeoutError,"3次"):
            task.retry_action("popup",performed,(10,20),"context",lambda image:None,lambda image:(10,20))
        self.assertEqual(performed.call_count,3);self.assertLess(now[0],50)

    def test_cancellation_and_focus_loss_never_retry(self):
        for error in (Cancelled(),Changed("focus")):
            with self.subTest(error=type(error).__name__):
                task,_=self.task();performed=Mock();task.frame=Mock(side_effect=error)
                with self.assertRaises(type(error)):
                    task.retry_action("popup",performed,(10,20),"context",lambda image:None,lambda image:(10,20))
                performed.assert_called_once()

    def run_trade(self,drop=None,delay_final=0,side="buy",wrong_result=False):
        task,now=self.task();state={"screen":"shop","number":"","focus":False,"pending":None}
        calls=Counter();clicks=[]
        before=(100,0,0) if side=="buy" else (100,5,5)
        after=(50,5,5) if side=="buy" else (150,0,0)
        def screen():
            if state["pending"] is not None and now[0]>=state["pending"]:
                state["screen"]="done";state["pending"]=None
            return state["screen"]
        task.frame=Mock(side_effect=lambda:(screen(),"context"))
        task.quantity_dialog=Mock(side_effect=lambda image,quantity=None:
            (100,100,78,22) if image=="quantity" and (quantity is None or state["number"]==str(quantity)) else None)
        task.confirmation_dialog=Mock(side_effect=lambda image:(300,400) if image=="confirm" else None)
        task.shop_state=Mock(side_effect=lambda image: ((100,5,4) if wrong_result else after) if image=="done" else before)
        offer=(*before,10,5,(900,500))
        task.offer=Mock(side_effect=lambda image,side:offer if image=="shop" else None)
        observe=task.observe
        task.observe=lambda description,read,*args: (offer,"context") if description.endswith("数量和单价") else observe(description,read,*args)
        def click(point,context):
            stage=screen();clicks.append((stage,point));calls[stage]+=1
            if drop==stage and calls[stage]==1:return
            if stage=="shop":state["screen"]="quantity"
            elif stage=="quantity":
                if point==(133,65):state["focus"]=True
                elif point==(139,111) and state["number"]=="5":state["screen"]="confirm"
            elif stage=="confirm":
                if delay_final:state["pending"]=now[0]+delay_final
                else:state["screen"]="done"
        task.click=Mock(side_effect=click)
        def tap(key,context):
            if not state["focus"]:return
            if key=="backspace":state["number"]=state["number"][:-1]
            elif key.isdigit():state["number"]+=key
        task.tap=Mock(side_effect=tap)
        return task,clicks,calls,now

    def test_dropped_open_input_quantity_confirm_and_final_click_recover_once(self):
        for side in ("buy","sell"):
            for drop in ("shop","quantity","confirm"):
                with self.subTest(side=side,drop=drop):
                    task,clicks,calls,_=self.run_trade(drop,side=side)
                    self.assertEqual(task.trade(side),50 if side=="buy" else 150)
                    events=[c.kwargs["transaction"] for c in task.report.call_args_list if "transaction" in c.kwargs]
                    self.assertEqual(len(events),1)
                    self.assertEqual(calls["shop"],2 if drop=="shop" else 1)
                    self.assertEqual(calls["confirm"],2 if drop=="confirm" else 1)

    def test_dropped_quantity_confirm_retries_confirm_without_refilling(self):
        task,clicks,_,_=self.run_trade()
        original=task.click.side_effect;dropped=[False]
        def click(point,context):
            if point==(139,111) and not dropped[0]:
                dropped[0]=True;clicks.append(("dropped-confirm",point));return
            original(point,context)
        task.click.side_effect=click
        self.assertEqual(task.trade("buy"),50)
        self.assertEqual(sum(point==(133,65) for _,point in clicks),1)
        self.assertEqual(sum(point==(139,111) for _,point in clicks),2)

    def test_delayed_commit_is_observed_without_duplicate_final_click(self):
        task,_,calls,_=self.run_trade(delay_final=8.3)
        self.assertEqual(task.trade("buy"),50)
        self.assertEqual(calls["confirm"],1)

    def test_partial_or_unexpected_transaction_does_not_retry_or_count(self):
        task,_,calls,_=self.run_trade(wrong_result=True)
        with self.assertRaises(TimeoutError):task.trade("buy")
        self.assertEqual(calls["confirm"],1)
        self.assertFalse(any("transaction" in c.kwargs for c in task.report.call_args_list))

    def test_changed_cargo_before_final_confirmation_blocks_the_click(self):
        task,_,calls,_=self.run_trade()
        original=task.shop_state.side_effect
        task.shop_state.side_effect=lambda image:(100,3,3) if image=="confirm" else original(image)
        with self.assertRaises(TimeoutError):task.trade("buy")
        self.assertEqual(calls["confirm"],0)
        self.assertFalse(any("transaction" in c.kwargs for c in task.report.call_args_list))

    def test_open_shop_retries_a_dropped_npc_click(self):
        task,_=self.task();task.script["trade_route"]["buy_search"]="none"
        state={"open":False,"clicks":0}
        task.frame=Mock(side_effect=lambda:("cargo" if state["open"] else "npc","context"))
        task.on_map=Mock(return_value=True)
        task.npc_point=Mock(return_value=(500,600))
        task.match=Mock(side_effect=lambda image,key:(960,360,80,18) if image=="cargo" else None)
        def click(point,context):
            state["clicks"]+=1
            if state["clicks"]==2:state["open"]=True
        task.click=Mock(side_effect=click)
        task.open_shop("buy")
        self.assertTrue(state["open"]);self.assertEqual(state["clicks"],2)
