"""Door-to-door seal trade using the shared background input interfaces."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from maomao.trade.stationary import PortalTrade, STOPS
from maomao.windows.desktop import Changed


class StationaryTradeTests(unittest.TestCase):
    def setUp(self):
        import win32con

        self.location = "buy"
        self.phase = "field"
        self.coins, self.owned = 50, 0
        self.prices = {"海豹皮革":(42,134),"棉花團":(20,70)}
        self.transfers = []
        self.quantity = 1
        self.quantity_selected = False
        self.hwnd = 23
        t = self.trade = PortalTrade.__new__(PortalTrade)
        t.script = {"trade_route":{"item_name":"海豹皮革"}}
        t.reader = Mock(base=0)
        t.reader.qword.return_value = 0
        t.reader.npc_screen_position.side_effect = self.project
        t.window = dict(hwnd=self.hwnd, width=1920, height=1080, dpi=96)
        t.win, t.keys = Mock(), win32con
        t.win.PostMessage.side_effect = self.type_character
        self.x_offset = 0
        t.io = SimpleNamespace(position=lambda: dict(map_id=STOPS[self.location][0],
                                                     x=STOPS[self.location][1]+self.x_offset, y=275),
                               read=lambda f: f(), pause=lambda _: None, map_id=None, tap=self.tap)
        t.report, t.completed = Mock(), Mock()
        t.check_time, t.last_seconds = Mock(), 300
        t.screen = lambda: self.phase
        t.shop_state = lambda phase: (self.coins, self.owned, self.owned) if phase == "shop" else None
        t.match = lambda phase, name: (960,360,80,18) if name == "cargo" and phase == "shop" else None
        t.quantity_dialog = lambda phase, quantity=None: (876,572,78,22) if phase == "qty" and quantity in (None,self.quantity) else None
        t.confirmation_dialog = lambda phase: (915,578) if phase == "confirm" else None
        t.confirmation = lambda phase, side, amount: (915,578) if (phase, amount) == ("confirm", self.price*self.quantity) else None
        t.read_quote = lambda phase: (self.coins,self.owned,self.owned,self.price,1,(880,530)) if phase == "shop" else None
        t.end = dict(mode="coins",seconds=0)
        patcher = patch("maomao.trade.stationary.geometry",return_value=t.window)
        patcher.start()
        self.addCleanup(patcher.stop)
        clicker = patch("maomao.trade.stationary.click", side_effect=self.click)
        self.background_click = clicker.start()
        self.addCleanup(clicker.stop)

    @property
    def price(self):
        return self.prices[self.trade.route["item_name"]][0 if self.location == "buy" else 1]

    def project(self, map_id, merchant, bounds, **kwargs):
        self.assertEqual((map_id,merchant), (STOPS[self.location][0],STOPS[self.location][2]))
        return dict(client=(1079,83) if self.location=="buy" else (1899,489))

    def type_character(self, hwnd, msg, value, flags):
        keys = self.trade.keys
        self.assertEqual((hwnd,msg,flags,self.phase),(self.hwnd,keys.WM_CHAR,1,"qty"))
        digit = int(chr(value))
        self.quantity = digit if self.quantity_selected else self.quantity*10+digit
        self.quantity_selected = False

    def tap(self, key):
        self.assertEqual((key,self.phase),(self.trade.keys.VK_UP,"field"))
        self.transfers.append(self.location)
        self.location = "sell" if self.location=="buy" else "buy"

    def click(self, reader, x, y, map_id):
        self.assertIs(reader,self.trade.reader)
        self.assertEqual(map_id,STOPS[self.location][0])
        pixel = (x,y)
        if self.phase == "field":
            self.assertEqual(pixel,(1079,83) if self.location=="buy" else (1899,489))
            self.phase = "shop"
        elif self.phase == "shop" and pixel == (1226,337):
            self.phase = "field"
        elif self.phase == "shop":
            self.assertEqual(pixel,(880,530))
            self.quantity = 1
            self.quantity_selected = True
            self.phase = "qty"
        elif self.phase == "qty":
            self.assertEqual(pixel,(915,583))
            self.phase = "confirm"
        else:
            self.assertEqual(pixel,(915,578))
            delta = self.quantity if self.location=="buy" else -self.quantity
            self.coins -= delta*self.price
            self.owned += delta
            self.phase = "shop"

    def test_buys_sells_and_returns_with_up_only(self):
        def end_at_return(**event):
            if self.transfers == ["buy","sell"]:
                raise StopIteration()
        self.trade.report.side_effect = end_at_return
        with self.assertRaises(StopIteration):
            self.trade.run()
        self.assertEqual((self.coins,self.owned,self.location),(142,0,"buy"))
        records = [c.kwargs["transaction"] for c in self.trade.report.call_args_list if "transaction" in c.kwargs]
        self.assertEqual([(r["side"],r["quantity"],r["price"]) for r in records],[("buy",1,42),("sell",1,134)])
        self.trade.completed.assert_called_once_with()

    def test_unaffordable_leather_uses_one_cotton_trip_then_leather(self):
        self.prices["海豹皮革"] = (65,135)
        t = self.trade
        t.read_quote = lambda phase: (self.coins,self.owned,self.owned,self.price,
                                      int(self.location=="sell" or self.coins>=self.price),(880,530))
        def finish(**event):
            if self.transfers == ["buy","sell","buy","sell"]:
                raise StopIteration()
        t.report.side_effect = finish
        with self.assertRaises(StopIteration):
            t.run()
        rows = [call.kwargs["transaction"] for call in t.report.call_args_list if "transaction" in call.kwargs]
        self.assertEqual([(row["item"],row["cash"]) for row in rows],
                         [("棉花團",30),("棉花團",100),("海豹皮革",35),("海豹皮革",170)])
        self.assertEqual(t.completed.call_count,2)

    def test_multiple_digits_replace_the_selected_default_before_both_confirmations(self):
        t = self.trade
        self.coins = 600
        self.phase = "shop"
        t.bind_side("buy")
        t.cash = t.opening_cash = 600
        t.transact((600,0,0,42,12,(880,530)))
        self.assertEqual((self.coins,self.owned),(96,12))
        self.assertEqual([call.args[2] for call in t.win.PostMessage.call_args_list],[ord("1"),ord("2")])

    def test_preconfirmation_timeout_requotes_before_recording_one_final_submission(self):
        t = self.trade
        self.phase = "shop"
        t.bind_side("buy")
        t.journal = True
        t.cash = t.opening_cash = 50
        first = (50,0,0,42,1,(880,530))
        refreshed = (50,0,0,41,1,(880,530))
        self.prices["海豹皮革"] = (41,134)
        t.get_quote = Mock(return_value=refreshed)
        t.cancel_unsubmitted = Mock()
        with patch.object(t,"prepare_order",side_effect=[TimeoutError("填写数量"),(915,578)]):
            self.phase = "confirm"
            balance = t.transact(first)
        self.assertEqual(balance,9)
        t.cancel_unsubmitted.assert_called_once_with((50,0,0))
        self.assertEqual(t.get_quote.call_count,1)
        events = [call.kwargs for call in t.report.call_args_list]
        self.assertEqual(sum("pending" in event for event in events),1)
        self.assertEqual(sum("transaction" in event for event in events),1)
        self.assertEqual(self.background_click.call_count,1)

    def test_resume_bought_inventory_switches_to_sell_without_buying_again(self):
        t = self.trade
        self.coins,self.owned = 8,1
        self.phase = "shop"
        ledger = dict(cash=8, opening_cash=50,
                      trades=[dict(side="buy",item="海豹皮革",quantity=1,unit_price=42)])
        self.assertEqual(t.run(profit_reached=lambda: True,resume=ledger,journal=True),142)
        self.assertEqual(self.transfers,["buy"])
        events = [call.kwargs for call in t.report.call_args_list]
        self.assertEqual([e["transaction"]["side"] for e in events if "transaction" in e],["sell"])

    def test_unresolved_final_popup_stops_without_replaying_click(self):
        t = self.trade
        self.phase = "confirm"
        ledger = dict(cash=50,opening_cash=50,trades=[],
                      pending=dict(item="海豹皮革",side="buy"))
        with self.assertRaisesRegex(Changed,"最终确认尚未核实"):
            t.run(profit_reached=lambda: False,resume=ledger,journal=True)
        self.background_click.assert_not_called()

    def test_resume_reconciles_paid_sale_and_finishes_without_replaying_confirmation(self):
        t = self.trade
        self.location, self.phase = "sell", "shop"
        self.coins, self.owned = 142, 0
        ledger = dict(cash=8,opening_cash=50,
                      trades=[dict(side="buy",item="海豹皮革",quantity=1,unit_price=42)],
                      pending=dict(side="sell",item="海豹皮革",quantity=1,price=134,
                                   owned_before=1,displayed_before=8,weight_before=1,cash=142))
        self.assertEqual(t.run(profit_reached=lambda: True,resume=ledger,journal=True),142)
        self.assertEqual([call.args[1:3] for call in self.background_click.call_args_list],[(1226,337)])
        t.completed.assert_called_once_with()

    def test_cross_display_cap_then_buy_below_it(self):
        self.coins = 99980
        t = self.trade
        t.end["mode"] = "countdown"
        t.shop_state = lambda phase: (min(99999,self.coins),self.owned,self.owned) if phase=="shop" else None
        def quote(phase):
            if len(self.transfers)>=2 and self.location=="buy":
                self.prices["海豹皮革"] = (110,134)
            return (min(99999,self.coins),self.owned,self.owned,self.price,1,(880,530))
        t.read_quote = quote
        def finish(**event):
            if len(self.transfers)==3:
                raise StopIteration()
        t.report.side_effect = finish
        with self.assertRaises(StopIteration):
            t.run()
        rows = [call.kwargs["transaction"] for call in t.report.call_args_list if "transaction" in call.kwargs]
        self.assertEqual([row["cash"] for row in rows],[99938,100072,99962])

    def test_empty_seller_returns_to_buy_without_counting_sale(self):
        self.location = "sell"
        def end_at_return(**event):
            if self.transfers:
                raise StopIteration()
        self.trade.report.side_effect = end_at_return
        with self.assertRaises(StopIteration):
            self.trade.run()
        self.assertEqual(self.location, "buy")
        self.trade.completed.assert_not_called()

    def test_profit_stop_closes_the_sold_out_shop_without_another_portal(self):
        t = self.trade
        t.end["mode"] = "profit"
        goal = Mock(return_value=True)
        self.assertEqual(t.run(profit_reached=goal),142)
        self.assertEqual((self.location,self.phase,self.owned),("sell","field",0))
        self.assertEqual(self.transfers,["buy"])
        t.completed.assert_called_once_with()
        goal.assert_called_once_with()

    def test_blank_coin_field_requires_known_over_cap_balance_and_no_digits(self):
        import numpy as np
        t = self.trade
        t.cargo_reading = dict(coin_text=[],weight=2)
        image = np.zeros((60,220,3),dtype=np.uint8)
        with patch("maomao.trade.engine.DesertTrade.cargo",return_value=None):
            t.cash = 50
            self.assertIsNone(t.cargo(image,(0,3)))
            t.cash = 100020
            self.assertEqual(t.cargo(image,(0,3)),(99999,2))
            image[10,90] = (255,200,30)
            self.assertIsNone(t.cargo(image,(0,3)))

    def test_off_portal_stops_before_input(self):
        self.x_offset = 100
        with self.assertRaises(Changed):
            self.trade.run()
        self.background_click.assert_not_called()
        self.trade.win.PostMessage.assert_not_called()

    def test_existing_confirmation_stops_before_input(self):
        self.phase = "confirm"
        with self.assertRaises(Changed):
            self.trade.run()
        self.background_click.assert_not_called()
        self.trade.win.PostMessage.assert_not_called()
