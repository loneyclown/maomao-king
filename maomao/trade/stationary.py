"""Background seal-leather trading between the two arrival portals."""
import re
import struct
import time
from contextlib import closing
from types import SimpleNamespace

import numpy as np

from ..actions.background_mouse import click, geometry
from ..chat.native import SnapshotChanged
from ..guard.native import CURRENT_STAGE, LocationReader
from ..menu_pointer import MODAL_STACK
from ..party.pirate import PirateIO
from ..windows.capture import capture_client
from ..windows.desktop import Changed
from .countdown import parse_countdown
from .desktop import TradeComplete
from .engine import DesertTrade, GOAL, LIMIT, center, trade_quantity, yellow


# Map, standing X, merchant resource ID. Both arrival platforms have Y=275.
COTTON = "棉花團"
STARTING_COINS = 50
SHOP_WINDOW = (1920, 1080, 96)
STOPS = {"buy": (993000811, 1548, 9001077), "sell": (993000814, -992, 9001087)}


def is_seal_route(profile):
    route = profile.get("script", {}).get("trade_route", {})
    return (route.get("item_name"), route.get("buy_merchant"), route.get("sell_merchant")) == (
        "海豹皮革", "瑪帕", "馬瑟爾")


class PortalTrade(DesertTrade):
    journal = False
    def __init__(self, reader, profile, ocr, report, completed):
        script = dict(profile["script"], end_mode=profile["end"]["mode"])
        super().__init__(SimpleNamespace(ocr=ocr, checkpoint=reader.checkpoint), script, report)
        import win32con
        import win32gui
        self.win, self.keys = win32gui, win32con
        self.reader = reader
        self.end = profile["end"]
        self.last_seconds = None
        self.completed = completed
        self.io = PirateIO(reader, None, None, reader.stop, report)
        self.window = geometry(reader)
        if (self.window["width"], self.window["height"], self.window["dpi"]) != SHOP_WINDOW:
            raise Changed(f"海豹皮革后台商店要求客户区 {SHOP_WINDOW[0]}×{SHOP_WINDOW[1]}、DPI {SHOP_WINDOW[2]}。"
                          f"实际为 {self.window['width']}×{self.window['height']}、DPI {self.window['dpi']}")

    def bind_side(self, side):
        self.side = side
        self.io.map_id, self.portal_x, self.merchant = STOPS[side]
        if self.journal and not self.station_matches(self.io.position()):
            deadline = time.monotonic()+2
            while time.monotonic() < deadline and not self.station_matches(self.io.position()):
                self.io.pause(.15)
            pos = self.io.position()
            if (pos["map_id"] == self.io.map_id and abs(pos["y"]-275) <= 8
                    and 35 < abs(pos["x"]-self.portal_x) <= 100
                    and geometry(self.reader) == self.window
                    and not self.reader.qword(self.reader.base+MODAL_STACK)):
                self.report(task=f"跑商 · 门口落点 {pos['x']}，后台微调至 {self.portal_x}")
                with self.io.motion() as movement:
                    movement.walk_to(self.portal_x, tolerance=10, timeout=5)
        self.check_station()
        self.report(task=f"跑商 · 已在{self.io.map_id}门口，准备原地{'购买' if side == 'buy' else '出售'}")

    def station_matches(self, pos):
        return pos["map_id"] == self.io.map_id and abs(pos["x"]-self.portal_x) <= 35 and abs(pos["y"]-275) <= 8

    def check_station(self):
        pos = self.io.position()
        window = geometry(self.reader)
        if window != self.window:
            raise Changed(f"跑商窗口已变化。客户区 {self.window['width']}×{self.window['height']}、DPI {self.window['dpi']}"
                          f" → {window['width']}×{window['height']}、DPI {window['dpi']}")
        if not self.station_matches(pos):
            raise Changed(f"跑商门口站位不符：地图 {pos['map_id']} 坐标 ({pos['x']},{pos['y']})"
                          f"，预期地图 {self.io.map_id} 门口 ({self.portal_x},275)")

    def time_left(self):
        r = self.reader
        stage = r.qword(r.base + CURRENT_STAGE)
        field = r.qword(stage + 0x1C8)
        clock = r.qword(field + 0x228)
        seconds, = struct.unpack("<i", r.read(clock + 0x270, 4))
        if (not 0 <= seconds <= 1800 or r.qword(field + 0x228) != clock
                or r.qword(stage + 0x1C8) != field or r.qword(r.base + CURRENT_STAGE) != stage):
            raise SnapshotChanged("跑商倒计时正在变化")
        self.last_seconds = seconds
        return seconds

    def check_time(self):
        threshold = self.end["seconds"] if self.end["mode"] == "countdown" else 0
        if self.io.read(self.time_left) <= threshold:
            self.io.pause(.12)
            if self.io.read(self.time_left) <= threshold:
                raise TradeComplete("跑商倒计时达到结束条件")

    def screen(self):
        self.check_station()
        frame = capture_client(self.window["hwnd"], 1920, 1080)
        self.check_station()
        return np.asarray(frame)

    def wait_for(self, read, name, timeout=8):
        deadline = time.monotonic() + timeout
        previous = None
        while time.monotonic() < deadline:
            value = read(self.screen())
            if value is not None and value == previous:
                return value
            previous = value
            self.io.pause(.10)
        raise TimeoutError(f"未能连续确认{name}")

    def click_at(self, point):
        self.check_station()
        self.check_time()
        click(self.reader, *map(int, point), self.io.map_id)
        self.io.pause(.15)

    def select_cotton(self):
        # A leather-specific button point or price crop may refer to a different row.
        recognition = self.leather_route.get("recognition", {}).copy()
        for key in ("buy", "sell"):
            if recognition.get(key, {}).get("mode") == "point":
                recognition.pop(key)
        for key in ("item", "cargo_item"):
            recognition[key] = dict(mode="text", text=COTTON)
        fields = {k: v for k, v in self.leather_route.get("fields", {}).items()
                  if k not in ("buy_price", "sell_price")}
        self.script["trade_route"] = dict(self.leather_route, item_name=COTTON,
                                           recognition=recognition, fields=fields)

    def opening_inventory(self, image):
        state = self.shop_state(image)
        if state is not None and (state[1] == 0 or state[2] > 0):
            return self.route["item_name"], state
        if self.first_store and self.match(image, "cargo"):
            self.select_cotton()
            try:
                cotton = self.shop_state(image)
                if cotton and cotton[2] > 0:
                    return COTTON, cotton
            finally:
                self.script["trade_route"] = self.leather_route
        return None

    def open_store(self):
        image = self.screen()
        if self.quantity_dialog(image) or self.confirmation_dialog(image):
            raise Changed("已有待确认交易，请先处理当前弹窗")
        if self.match(image, "cargo") is None:
            if self.reader.qword(self.reader.base + MODAL_STACK):
                raise Changed("当前有未完成的对话，请核对后再启动")
            def merchant_point():
                return self.reader.npc_screen_position(self.io.map_id, self.merchant,
                    (0, 0, 1920, 1080), zoom=1.4, offset=(0, -55))["client"]
            self.click_at(self.io.read(merchant_point))
        item, state = self.wait_for(self.opening_inventory, "后台点击商人后的货舱")
        if item == COTTON:
            self.select_cotton()
        return state

    def cargo(self, image, anchor):
        state = super().cargo(image, anchor)
        if state is not None:
            return state
        expected = getattr(self, "receipt_cash", self.cash)
        reading = self.cargo_reading
        if (expected is None or expected <= GOAL or reading["weight"] is None
                or not 0 <= reading["weight"] <= LIMIT or reading["coin_text"] not in ([], ["個"], ["个"])):
            return None
        # Only an independently tracked balance can explain an empty over-cap numeric field.
        x, y = anchor[:2]
        x, y, w, h = self.field_region("coins", anchor, (x+86, y-2, 77, 21))
        crop = image[y:y+h, x:x+w]
        if crop.shape[:2] == (h, w) and not yellow(crop).any():
            return GOAL, reading["weight"]
        return None

    def read_quote(self, image):
        offer = self.offer(image, self.side)
        if offer is None:
            return None
        x, y, *_ = self.offer_details["anchor"]
        try:
            refresh = parse_countdown("".join(self.texts(image, (x-105, y+14, 64, 26))))
        except ValueError:
            return None
        if refresh < 8:
            return None
        if self.cash is not None:
            coins, weight, owned, price, quantity, point = offer
            if coins != min(self.cash, GOAL):
                self.offer_details["reason"] = "货舱金币与本次跑商账本不符"
                return None
            if self.side == "buy":
                return coins, weight, owned, price, trade_quantity(self.cash, price, weight), point
        return offer

    def get_quote(self):
        previous = None
        scroll_down = True
        last_progress = time.monotonic()
        while True:
            self.check_time()
            image = self.screen()
            offer = self.read_quote(image)
            if offer and offer == previous and (offer[4] > 0 or offer[2] > 0 or self.can_bootstrap):
                return offer
            previous = offer
            if offer is not None:
                last_progress = time.monotonic()
                self.io.pause(.15 if offer[4] else .8)
                continue
            anchor = self.offer_details.get("anchor")
            if self.side == "sell" and anchor and self.offer_details.get("reason") == "商品行或买卖按钮未确认":
                thumb = self.thumb(image, anchor)
                if thumb:
                    x, y = thumb
                    if y >= anchor[1]+300:
                        scroll_down = False
                    elif y <= anchor[1]+80:
                        scroll_down = True
                    self.click_at((x, y + (29 if scroll_down else -29)))
            if time.monotonic()-last_progress > 45:
                raise TimeoutError("未确认完整商品行、报价和货舱")
            self.io.pause(.15)

    def confirmation(self, image, side, amount):
        button = self.confirmation_dialog(image)
        self.order_observation = "未识别到二次确认"
        if button:
            x, y = button
            body = "".join(self.texts(image, (x-105, y-115, 302, 94)))
            self.order_observation = body
            verb = r"購買|购买" if side == "buy" else r"販售|贩售"
            total = re.search(r"金[幣币]([0-9,]+)[個个]", body)
            if re.search(verb, body) and total and total[1].replace(",", "") == str(amount):
                return button
        return None

    def quantity_dialog(self, image, *, quantity=None):
        box = super().quantity_dialog(image)
        if box is None or quantity is None:
            return box
        x, y = box[:2]
        for scale in (3, 2, 5):
            boxes = self.text_boxes(image, (x-35, y-46, 82, 20), scale=scale)
            text = "".join(b.text for b in boxes).strip().rstrip("|｜").strip()
            if text:
                self.order_observation = f"数量框文字 {text}"
            if text == str(quantity):
                return box
        return None

    def prepare_order(self, offer):
        coins, weight, owned, price, quantity, button = offer
        if self.cash is not None and min(GOAL, self.cash) != coins:
            raise Changed("成交前金币与本次跑商账本不符")
        self.click_at(button)
        self.wait_for(self.quantity_dialog, "数量框")
        if self.quantity_dialog(self.screen(), quantity=quantity) is None:
            # The newly opened field selects its default value. Clicking it can clear that selection.
            for char in str(quantity):
                self.check_station()
                self.check_time()
                self.win.PostMessage(self.window["hwnd"], self.keys.WM_CHAR, ord(char), 1)
        verified = self.wait_for(lambda im: self.quantity_dialog(im, quantity=quantity), "填写数量")
        self.click_at(center(verified))
        amount = quantity*price
        return self.wait_for(lambda im: self.confirmation(im, self.side, amount), "交易方向和总金额")

    def cancel_unsubmitted(self, before):
        def inspect(image):
            if self.shop_state(image) != before:
                return None
            if self.quantity_dialog(image) or self.confirmation_dialog(image):
                cancel = self.match(image, "cancel", threshold=.985)
                return center(cancel) if cancel else None
            if not self.reader.qword(self.reader.base+MODAL_STACK):
                return True

        state = self.wait_for(inspect, "重试前原货舱和弹窗", timeout=5)
        if state is not True:
            self.click_at(state)
            self.wait_for(lambda im: True if inspect(im) is True else None, "取消未提交的报价", timeout=5)

    def transact(self, offer):
        for attempt in range(3):
            self.order_observation = ""
            try:
                confirm = self.prepare_order(offer)
                break
            except TimeoutError as error:
                detail = (f"预期数量 {offer[4]}、金额 {offer[3]*offer[4]}，"
                          f"最后识别 {self.order_observation or '未读到'}")
                if not self.journal:
                    raise TimeoutError(f"{error}（{detail}）") from error
                if attempt == 2:
                    self.cancel_unsubmitted(offer[:3])
                    raise TimeoutError(f"{error}（{detail}，已取消未提交报价）") from error
                self.report(task=f"跑商 · {error}（{detail}），核对货舱后重新报价")
                self.cancel_unsubmitted(offer[:3])
                refreshed = self.get_quote()
                if refreshed[:3] != offer[:3] or refreshed[4] < 1:
                    raise Changed("重试前的货舱已变化，未提交")
                offer = refreshed
        coins, weight, owned, price, quantity, _ = offer
        change = quantity if self.side == "buy" else -quantity
        next_cash = None if self.cash is None else self.cash - price*change
        order = dict(side=self.side, item=self.route["item_name"], quantity=quantity, price=price,
                     owned_before=owned, opening_cash=self.opening_cash, cash=next_cash,
                     cash_before=self.cash, weight_before=weight, displayed_before=coins)
        if self.journal:
            self.report(pending=order)
        self.click_at(confirm)
        return self.confirm_receipt(order)

    def confirm_receipt(self, order):
        coins, weight, owned, price, quantity, next_cash = (
            order[k] for k in ("displayed_before", "weight_before", "owned_before", "price", "quantity", "cash"))
        change = quantity if order["side"] == "buy" else -quantity
        def receipt(image):
            if self.quantity_dialog(image) or self.confirmation_dialog(image):
                return None
            state = self.shop_state(image)
            if state and state[1:] == (weight+change, owned+change):
                if next_cash is not None:
                    return state if state[0] == min(GOAL, next_cash) else None
                # Joined after the display capped. A purchase can expose the exact balance again.
                if min(GOAL, max(0, coins-price*change)) <= state[0] <= GOAL:
                    return state
            return None
        self.receipt_cash = next_cash
        try:
            balance, _, _ = self.wait_for(receipt, "成交后的余额、载重和货物")
        finally:
            del self.receipt_cash
        self.cash = next_cash if next_cash is not None or balance >= GOAL else balance
        item = order["item"]
        balance_note = f"，账面余额 {self.cash}" if self.cash is not None else ""
        self.report(task=f"跑商 · 已确认{'买入' if change>0 else '卖出'}{item} {quantity} 件，单价 {price}{balance_note}",
                    remaining_seconds=self.last_seconds, transaction=dict(side=self.side, item=item, quantity=quantity,
                    price=price, owned_before=owned, opening_cash=self.opening_cash, cash=self.cash))
        if self.side == "sell":
            self.completed()
        return balance

    def close_store(self):
        x, y, *_ = self.wait_for(lambda im: self.match(im, "cargo"), "货舱关闭位置")
        self.click_at((x+266, y-23))
        self.wait_for(lambda im: True if self.match(im, "cargo") is None
                      and not self.reader.qword(self.reader.base+MODAL_STACK) else None,
                      "商店已关闭", timeout=20)

    def switch_map(self, target):
        self.close_store()
        expected = STOPS[target][0]
        for _ in range(3):
            self.check_station()
            self.check_time()
            self.io.tap(self.keys.VK_UP)
            deadline = time.monotonic()+4
            previous = None
            while time.monotonic()<deadline:
                current = self.io.position()["map_id"]
                if current == expected and current == previous:
                    self.bind_side(target)
                    return
                if current not in (expected, self.io.map_id):
                    raise Changed(f"意外进入地图 {current}")
                previous = current
                self.io.pause(.12)
        raise TimeoutError("原地按上后未确认到达另一侧门口")

    def run(self, *, profit_reached=None, resume=None, journal=False):
        self.journal = journal
        self.leather_route = self.route
        self.first_store = True
        self.cash = self.opening_cash = None
        if resume:
            self.cash, self.opening_cash = resume["cash"], resume["opening_cash"]
        current = self.io.position()["map_id"]
        if current not in (STOPS["buy"][0], STOPS["sell"][0]):
            raise Changed(f"当前地图 {current}，须从海豹皮革买图右门或卖图左门启动")
        self.bind_side("sell" if current == STOPS["sell"][0] else "buy")
        if resume:
            self.resume_at_store(resume)
        while True:
            self.check_time()
            if (not resume and profit_reached is not None and self.side == "buy"
                    and self.last_seconds <= 60):
                raise TradeComplete("跑商剩余时间不足 60 秒，净利润目标尚未达成")
            balance, weight, owned = self.open_store()
            if resume:
                last = resume["trades"][-1] if resume["trades"] else None
                expected = last["quantity"] if last and last["side"] == "buy" else 0
                if (balance,weight,owned) != (min(self.cash,GOAL),expected,expected):
                    raise Changed(f"续跑货舱 {(balance,weight,owned)} 与已确认账本不符")
                bootstrap_pending = not last and balance == STARTING_COINS and weight == 0
                self.report(task="跑商 · 已核对原活动货舱，继续原账本", book_cash=self.cash)
                resume = None
                if not owned and profit_reached():
                    if self.side == "buy":
                        self.switch_map("sell")
                        balance, _, _ = self.open_store()
                    return self.finish_sale(balance)
                if self.side == "buy" and owned:
                    self.first_store = False
                    self.switch_map("sell")
                    continue
            elif self.first_store:
                if profit_reached is not None and (weight != 0 or balance >= GOAL):
                    raise Changed("内置跑商须从空仓且可读出确切本金的站位启动")
                bootstrap_pending = balance == STARTING_COINS and weight == owned == 0
                if balance < GOAL:
                    self.cash = self.opening_cash = balance
                self.report(task=f"跑商 · 已核对起账余额 {self.cash}", book_cash=self.cash)
            self.can_bootstrap = bootstrap_pending and self.side == "buy"
            self.first_store = False
            if profit_reached is not None and self.side == "buy" and self.last_seconds <= 60:
                self.close_store()
                raise TradeComplete("跑商剩余时间不足 60 秒，净利润目标尚未达成")
            if self.end["mode"] == "coins" and balance >= GOAL:
                return "金币已达到跑商目标"
            if self.side == "buy" or owned:
                offer = self.get_quote()
                bootstrap_pending = False
                if (self.can_bootstrap and offer[:3] == (STARTING_COINS, 0, 0)
                        and offer[3] > STARTING_COINS and offer[4] == 0):
                    self.can_bootstrap = False
                    self.select_cotton()
                    self.report(task="跑商 · 50 本金买不起海豹皮革，先买卖一趟棉花團")
                    offer = self.get_quote()
                if offer[4]:
                    balance = self.transact(offer)
                    if self.side == "sell":
                        if profit_reached is not None and profit_reached():
                            return self.finish_sale(balance)
                        self.script["trade_route"] = self.leather_route
            if self.end["mode"] == "coins" and balance >= GOAL:
                return "金币已达到跑商目标"
            self.switch_map("sell" if self.side == "buy" else "buy")

    def finish_sale(self, balance):
        if self.wait_for(self.shop_state, "达标后的空仓") != (balance, 0, 0):
            raise Changed("达标后未确认货舱已清空，暂停结算")
        self.close_store()
        return self.cash

    def resume_at_store(self, ledger):
        last = ledger["trades"][-1] if ledger["trades"] else None
        pending = ledger.get("pending")
        item = pending["item"] if pending else last["item"] if last and last["side"] == "buy" else None
        if item == COTTON:
            self.select_cotton()
        self.report(task="跑商 · 正在核对原活动账本", book_cash=self.cash,
                    resumed_trips=sum(row["side"] == "sell" for row in ledger["trades"]))
        image = self.screen()
        if pending:
            if self.side != pending["side"] or self.quantity_dialog(image) or self.confirmation_dialog(image):
                raise Changed("上次最终确认尚未核实，已保留现场")
            self.receipt_cash = pending["cash"]
            try:
                self.open_store()
            finally:
                del self.receipt_cash
            self.confirm_receipt(pending)
            ledger["trades"].append(pending)
            ledger["cash"] = self.cash
            if pending["side"] == "sell":
                self.script["trade_route"] = self.leather_route
        elif self.quantity_dialog(image) or self.confirmation_dialog(image):
            owned = last["quantity"] if last and last["side"] == "buy" else 0
            self.cancel_unsubmitted((min(self.cash, GOAL), owned, owned))


def run_stationary(desktop, stop, profile, ocr, report, completed):
    with closing(LocationReader(desktop.expected, stop)) as reader:
        trade = PortalTrade(reader, profile, ocr, report, completed)
        if desktop.identity and desktop.identity != (trade.window["hwnd"], *reader.process_identity):
            raise Changed("跑商启动前游戏窗口已更换")
        return trade.run()
