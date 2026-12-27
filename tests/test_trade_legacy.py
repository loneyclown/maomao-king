from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import MagicMock,patch,call
import numpy as np
from PIL import Image
from maomao.trade.engine import DesertTrade,trade_quantity
from maomao.vision import TextBox,LocalOCR
from maomao.trade.service import TradeService
SEAL_PRESET=Path("desert_trade_seal.json")
FIXTURES=Path(__file__).parent/"fixtures/trade"
def load_script(path,_):
    service=TradeService(Path("unused"))
    return deepcopy(service.presets()[1 if 'seal' in path.name else 0]['script'])
class LegacyTradeTests(unittest.TestCase):
    def setUp(self):
        self.script=load_script(Path('desert_trade.json'),{})
        self.trade=DesertTrade(None,self.script,None)

    def test_text_npc_requires_unique_match_and_uses_its_own_click_offset(self):
            script = load_script(SEAL_PRESET, {})
            script["trade_route"]["recognition"]["buy_npc"] = dict(mode="text", text="瑪帕", offset=[6, -24])
            trade = DesertTrade(MagicMock(), script, None)
            frame = np.zeros((200, 200, 3), dtype=np.uint8)
            npc = TextBox("[商人] 瑪帕", .99, (30, 80, 50, 20))
            with (patch.object(trade, "on_map", return_value=True),
                  patch.object(trade, "text_boxes", return_value=[npc]) as read):
                self.assertEqual(trade.npc_point(frame, "buy"), (61, 66))
                read.return_value = [npc, TextBox("瑪帕", .99, (130, 130, 30, 20))]
                self.assertIsNone(trade.npc_point(frame, "buy"))

    def test_text_cargo_only_assumes_zero_when_cargo_weight_is_zero(self):
            script = load_script(SEAL_PRESET, {})
            script["trade_route"]["recognition"]["cargo_item"] = dict(mode="text", text="海豹皮革")
            trade = DesertTrade(MagicMock(), script, None)
            with patch.object(trade, "target", return_value=(None, [])):
                self.assertEqual(trade.cargo_quantity(None, (0, 0), 0), 0)
                self.assertIsNone(trade.cargo_quantity(None, (0, 0), 155))

    def test_seal_gate_only_taps_up_in_both_directions(self):
            for side, target in (("buy", "sell"), ("sell", "buy")):
                with self.subTest(side=side):
                    desktop = MagicMock()
                    trade = DesertTrade(desktop, load_script(SEAL_PRESET, {}), MagicMock(), clock=lambda: 0)
                    with (patch.object(trade, "frame", side_effect=[(side, "here"), (target, "there"), (target, "there")]),
                          patch.object(trade, "on_map", side_effect=lambda image, expected: image == expected)):
                        trade.gate(side, target)
                    desktop.pulse.assert_called_once_with(["up"], .04, "here")
                    desktop.movement.return_value.__enter__.return_value.set.assert_not_called()

    def test_cargo_reads_split_coin_unit_without_merging_multiple_numbers(self):
            for coin_text, expected in (
                (["個", "9080"], (9080, 0)),
                (["9080", "個"], (9080, 0)),
                (["1個"], (1, 0)),
                (["90", "80", "個"], None),
            ):
                with self.subTest(coin_text=coin_text), patch.object(
                    self.trade, "texts", side_effect=[coin_text, ["0/155"]]
                ):
                    self.assertEqual(self.trade.cargo(None, (0, 0)), expected)


    def test_gate_reverses_after_five_seconds_and_taps_until_map_changes(self):
            trade = self.trade
            trade.d = MagicMock()
            trade.report = MagicMock()
            now, taps = 0, []

            def pause(seconds):
                nonlocal now
                now += seconds

            def pulse(keys, duration, context):
                self.assertEqual((keys, duration, context), (["up"], .04, "buy"))
                taps.append(now)
                pause(duration)
                return True

            trade.clock = lambda: now
            trade.d.pause.side_effect = pause
            trade.d.pulse.side_effect = pulse
            movement = trade.d.movement.return_value.__enter__.return_value
            with (patch.object(trade, "observe", side_effect=AssertionError("过图不应等待关闭商店")),
                  patch.object(trade, "npc", return_value=None),
                  patch.object(trade, "buy_portrait", return_value=None),
                  patch.object(trade, "on_map", side_effect=lambda image, side: image == side),
                  patch.object(trade, "frame", side_effect=lambda: ("buy", "buy") if now < 5.7 else ("sell", "sell"))):
                trade.gate("buy", "sell")
            directions = [call.args[0][0] for call in movement.set.call_args_list]
            self.assertEqual(directions[0], "left")
            self.assertIn("right", directions)
            self.assertEqual(directions[-1], "left")
            self.assertAlmostEqual(taps[1] - taps[0], .08)
            self.assertLess(taps[-1], 5.7)
            self.assertEqual(movement.stop.call_count, 2)

    def test_stable_buyer_tolerates_brief_occlusion(self):
            trade = self.trade
            trade.d = MagicMock()
            now = 0

            def pause(seconds):
                nonlocal now
                now += seconds

            trade.clock = lambda: now
            trade.d.pause.side_effect = pause
            with (patch.object(trade, "frame", return_value=(None, "shop")),
                  patch.object(trade, "npc_point", side_effect=[
                      (1612, 630), None, (1613, 631), None, (1611, 630), (1612, 631),
                  ])):
                self.assertEqual(trade.stable_buyer_position(), ((1612, 631), "shop"))

    def test_stable_buyer_does_not_accept_continued_motion_or_missing_target(self):
            for mode in ("moving", "missing"):
                with self.subTest(mode=mode):
                    trade = self.trade
                    trade.d = MagicMock()
                    now = 0

                    def pause(seconds):
                        nonlocal now
                        now += seconds

                    trade.clock = lambda: now
                    trade.d.pause.side_effect = pause
                    with (patch.object(trade, "frame", return_value=(None, "shop")),
                          patch.object(trade, "npc_point", side_effect=lambda *args:
                                       (1000+int(now*100), 630) if mode == "moving" else None)):
                        with self.assertRaises(TimeoutError):
                            trade.stable_buyer_position()

    def test_buy_click_waits_for_stable_position_after_stopping(self):
            trade = self.trade
            trade.d = MagicMock()
            trade.report = MagicMock()
            movement = trade.d.movement.return_value.__enter__.return_value
            now = 0

            def pause(seconds):
                nonlocal now
                if now == 0:
                    trade.d.movement.return_value.__exit__.assert_called_once()
                    self.assertEqual(seconds, .4)
                now += seconds

            trade.clock = lambda: now
            trade.d.pause.side_effect = pause
            points = [(1538, 630), (1545, 631), (1552, 630), None,
                      (1558, 630), (1559, 631), (1558, 631), (1558, 630), (1557, 630), (1556, 630)]
            with (patch.object(trade, "observe") as observe,
                  patch.object(trade, "match", return_value=None),
                  patch.object(trade, "frame", return_value=(None, "stopped")),
                  patch.object(trade, "npc_point", side_effect=points),
                  patch.object(trade, "click") as click):
                trade.open_shop("buy")
            movement.set.assert_not_called()
            click.assert_called_once_with((1556, 630), "stopped")
            self.assertEqual([call.args[0] for call in observe.call_args_list], ["当前地图", "商店货舱"])

    def test_buy_shop_already_open_skips_search_and_click(self):
            trade = self.trade
            trade.d = MagicMock()
            with (patch.object(trade, "observe"), patch.object(trade, "frame", return_value=(None, "shop")),
                  patch.object(trade, "match", return_value=(960, 360, 80, 18)),
                  patch.object(trade, "item", return_value=True), patch.object(trade, "click") as click):
                trade.open_shop("buy")
            trade.d.movement.assert_not_called()
            click.assert_not_called()

    def test_second_confirmation_uses_layout_without_reading_text(self):
            with Image.open(FIXTURES / "second_confirmation.png") as image:
                frame = np.array(image)
            frame[27:67, 70:220] = frame[20, 70]
            self.assertEqual(self.trade.second_confirmation(frame), (111, 110))
            self.assertIsNone(self.trade.quantity_dialog(frame))
            with Image.open(FIXTURES / "quantity_dialog.png") as image:
                self.assertIsNone(self.trade.second_confirmation(np.array(image)))

    def test_sell_quantity_dialog_survives_unreadable_prompt(self):
            with Image.open(FIXTURES / "sell_quantity_dialog.png") as image:
                frame = np.array(image)
            frame[27:52, 33:100] = frame[22, 33]
            self.assertEqual(self.trade.quantity_dialog(frame), (73, 108, 78, 22))
            with patch.object(self.trade, "number", return_value=1):
                self.assertIsNone(self.trade.quantity_dialog(frame, quantity=155))

    def test_sell_quantity_dialog_survives_obscured_confirm_button(self):
            with Image.open(FIXTURES / "sell_quantity_cursor.png") as image:
                frame = np.array(image)
            frame[103:129, 66:110] = 255
            self.assertEqual(self.trade.quantity_dialog(frame), (73, 109, 78, 22))
