"""在孤獨的沙漠和仙人掌沙漠之间买卖沙漠石榴。"""
import re

import numpy as np
from PIL import Image

from ..vision import normalize_text
from .vision import matches_text
from .vision import VisualTask, find_feature


LIMIT = 155
GOAL = 99999
ASSETS = {"buy_map", "sell_map", "buy_npc", "sell_npc", "cargo", "item",
          "cargo_item", "buy", "sell", "confirm", "cancel", "quantity_field"}
TARGETS = {"buy_map": .89, "sell_map": .89, "buy_npc": .88, "sell_npc": .88, "item": .97, "cargo_item": .97,"buy": .985,"sell": .985}
POINT_TARGETS = {"buy_npc", "sell_npc", "buy", "sell", "quantity_field", "confirm"}
NPC_TEXT = {
    "buy": ({"史萊", "登記商人"}, -59),
    "sell": ({"馬瑟爾", "慈悲的商人"}, -74),
}
TRADE_SIZE = (1920, 1080)
TRADE_ROUTE_DEFAULTS = {
    "item_name": "沙漠石榴", "buy_merchant": "史萊", "sell_merchant": "馬瑟爾",
    "buy_search": "right", "buy_exit": "left", "sell_exit": "up", "sell_scroll_offset": 222,
}


def validate_desert_trade(script):
    if script.get("steps") != [] or any(not script.get("images", {}).get(f"desert_{name}") for name in ASSETS):
        raise ValueError("沙漠贸易需要完整识别图及空 steps")
    if "trade_route" not in script:
        return
    route = script["trade_route"]
    if not isinstance(route, dict):
        raise ValueError("跑商定制设置须为对象")
    for name in ("item_name", "buy_merchant", "sell_merchant"):
        if not isinstance(route.get(name), str) or not route[name].strip():
            raise ValueError("商品和两边商人名称不能为空")
    if route.get("buy_search") not in ("left", "right", "none") or any(
            route.get(f"{side}_exit") not in ("left", "right", "up") for side in ("buy", "sell")):
        raise ValueError("跑商移动方向无效")
    scroll = route.get("sell_scroll_offset")
    if type(scroll) is not int or not 50 <= scroll < 334:
        raise ValueError("出售滑块目标须位于商店滚动槽内")
    for side in ("buy", "sell"):
        offset = route.get(f"{side}_npc_offset")
        if not isinstance(offset, list) or len(offset) != 2 or any(
                type(value) is not int or abs(value) >= size for value, size in zip(offset, TRADE_SIZE)):
            raise ValueError("商人点击偏移须为客户区内的两个整数")
        button_offset = route.get(f"{side}_button_offset", [0, 0])
        if (not isinstance(button_offset, list) or len(button_offset) != 2
                or any(type(value) is not int or abs(value) > limit
                       for value, limit in zip(button_offset, (14, 8)))):
            raise ValueError("买卖点击位置须落在已识别的按钮内")
    recognition = route.get("recognition", {})
    if not isinstance(recognition, dict) or recognition.keys() - (TARGETS.keys() | POINT_TARGETS):
        raise ValueError("跑商识别设置无效")
    for key in TARGETS.keys() | POINT_TARGETS:
        settings = recognition.get(key, {})
        if not isinstance(settings, dict) or settings.get("mode", "image") not in ("image", "text", "point"):
            raise ValueError("跑商识别方式须为找图、找字或准星")
        if settings.get("mode") == "point":
            point = settings.get("point")
            if (key not in POINT_TARGETS or not isinstance(point, list) or len(point) != 2
                    or any(type(value) is not int or not 0 <= value < size
                           for value, size in zip(point, TRADE_SIZE))):
                raise ValueError("请为点击项目设置客户区内的准星点位")
        elif key not in TARGETS and settings.get("mode", "image") != "image":
            raise ValueError("此项目只支持图片或准星")
        if "text" in settings and not isinstance(settings["text"], str):
            raise ValueError("找字目标须为文字")
        if settings.get("mode") == "text":
            text = settings.get("text")
            if not isinstance(text, str) or not all(normalize_text(part) for part in text.split("|")):
                raise ValueError(f"{key} 找字须填写目标文字")
            if key.endswith("_npc"):
                offset = settings.get("offset")
                if not isinstance(offset, list) or len(offset) != 2 or any(
                        type(value) is not int or abs(value) >= size for value, size in zip(offset, TRADE_SIZE)):
                    raise ValueError("找字的商人须重新框选点击位置")
        for region in (route.get(f"{key}_region"), settings.get("region")):
            if region is None:
                continue
            anchored = key in ("item", "cargo_item")
            if (not isinstance(region, list) or len(region) != 4 or any(type(value) is not int for value in region)
                    or min(region[2:]) <= 0
                    or any(not (-size if anchored else 0) <= start < size or length > size
                           or (not anchored and start + length > size)
                           for start, length, size in zip(region[:2], region[2:], TRADE_SIZE))):
                raise ValueError("识别范围须为有效的 X、Y、宽、高")


def trade_quantity(coins, price, weight):
    return max(0, min(LIMIT, coins // price, LIMIT - weight))


def yellow(image):
    r, g, b = image.transpose(2, 0, 1)
    return ((r > 170) & (g > 140) & (b < 100)).astype(np.uint8)


def center(box):
    x, y, w, h = box
    return x + w // 2, y + h // 2


class DesertTrade(VisualTask):
    label = "沙漠贸易"

    @property
    def route(self):
        return self.script.get("trade_route", TRADE_ROUTE_DEFAULTS)

    def frame(self):
        image, context = super().frame()
        return image, context

    def match(self, image, name, region=None, threshold=.93):
        return find_feature(image, self.templates[f"desert_{name}"],
                            region or (0, 0, image.shape[1], image.shape[0]),
                            threshold, unique=True)

    def text_boxes(self, image, region, *, scale=3):
        x, y, w, h = region
        if x < 0 or y < 0 or x + w > image.shape[1] or y + h > image.shape[0]:
            return []
        trace = getattr(self, "offer_ocr", None)
        crop = Image.fromarray(image[y:y+h, x:x+w])
        if trace is None:
            boxes = self.d.ocr.recognize(crop, (x, y), scale=scale)
        else:
            rows = self.d.ocr.recognize(crop, (x, y), scale=scale, confidence=0)
            threshold = self.d.ocr.confidence
            boxes = [box for box in rows if box.confidence >= threshold]
            trace.append(dict(region=region, scale=scale, threshold=threshold,
                              rows=[dict(text=box.text, confidence=box.confidence, box=box.box,
                                         accepted=box.confidence >= threshold) for box in rows]))
        self.d.checkpoint()
        return boxes

    def texts(self, image, region):
        return [normalize_text(box.text) for box in self.text_boxes(image, region)]

    def target_settings(self, key):
        return self.route.get("recognition", {}).get(key, {})

    def point(self, key):
        settings = self.target_settings(key)
        return tuple(settings["point"]) if settings.get("mode") == "point" else None

    def target(self, image, key, anchor=None, *, mode=None):
        settings = self.target_settings(key)
        mode = mode or settings.get("mode", "image")
        region = settings.get("region") if mode == "text" else self.route.get(f"{key}_region")
        if key in ("item", "cargo_item"):
            if anchor is None:
                return None, []
            x, y = anchor[:2]
            if region is None:
                region = ((-178, 51, 66, 285) if key == "item" else
                          (32, 47, 147, 275) if mode == "text" else (0, 37, 49, 276))
            region = (x + region[0], y + region[1], *region[2:])
        elif region is None:
            region = (36, 40, 115, 36) if key.endswith("_map") else (0, 0, image.shape[1], image.shape[0])
        if mode == "image":
            if region[0] < 0 or region[1] < 0:
                return None, []
            return self.match(image, key, region, TARGETS[key]), []
        targets = settings.get("text", "").split("|")
        if not all(normalize_text(part) for part in targets):
            raise ValueError("请先设置找字的目标文字")
        rows = self.text_boxes(image, region, scale=2 if key == "cargo_item" else 3)
        kind = "contains" if key.endswith("_npc") else "exact"
        hits = [box.box for box in rows if matches_text(box.text, targets, kind)]
        return hits[0] if len(hits) == 1 else None, rows

    def number(self, image, region, pattern=r"([0-9]{1,6})[個个]"):
        texts = self.texts(image, region)
        match = re.fullmatch(pattern, texts[0]) if len(texts) == 1 else None
        return int(match[1]) if match else None

    def observe(self, description, read, seconds=8):
        deadline = self.clock() + seconds
        previous = None
        while self.clock() < deadline:
            image, context = self.frame()
            value = read(image)
            if value is not None and (value, context) == previous and self.clock() < deadline:
                return value, context
            previous = (value, context)
            self.d.pause(.12)
        raise TimeoutError(f"未能确认{description}，已停止")

    def click(self, point, context):
        if not self.d.click_checked(*point, context):
            raise RuntimeError("点击前游戏失焦或窗口移动，已停止")

    def tap(self, key, context):
        if not self.d.pulse([key], .04, context):
            raise RuntimeError("按键前游戏失焦或窗口移动，已停止")

    def retry_action(self, description, perform, value, context, read, retry):
        last = [None]
        retry_after = 0
        def target(image):
            last[0] = image
            return read(image)
        def state(image):
            result = target(image)
            if result is not None:
                return "done", result
            if self.clock() < retry_after:
                return None
            source = retry(image)
            return ("retry", source) if source is not None else None
        try:
            for attempt in range(3):
                perform(value, context)
                try:
                    return self.observe(description, target)
                except TimeoutError:
                    self.status(f"{description}未确认，松键重新检查画面（{attempt+1}/3）")
                    self.d.release_all()
                    retry_after = self.clock() + 1
                    (kind, value), context = self.observe(description+"重试前状态", state)
                    if kind == "done":
                        return value, context
                    if attempt == 2:
                        raise TimeoutError(f"{description}操作3次仍未生效，已停止")
                    self.status(f"已确认仍在操作前画面，重试{description}（{attempt+2}/3）")
        except TimeoutError as error:
            saved = self.d.save_failure(last[0], dict(stage=description, reason=str(error),
                                                      item=self.route["item_name"])) if last[0] is not None else "无可用画面"
            raise TimeoutError(f"{error}；{saved}") from error

    def click_and_clear(self, point, context):
        self.click(point, context)
        if not self.d.move_checked(20, 20, context):
            raise RuntimeError("点击后移开鼠标失败，已停止")

    def on_map(self, image, side):
        return self.target(image, f"{side}_map")[0]

    def npc(self, image, side):
        if "trade_route" in self.script:
            return self.target(image, f"{side}_npc")[0]
        template = yellow(self.templates[f"desert_{side}_npc"])
        # 名牌底色随场景变化，先定位黄色字形，再在小区域用 OCR 确认。
        region = (0, 115, image.shape[1], image.shape[0] - 190)
        return find_feature(yellow(image), template, region, .82, unique=True)

    def buy_portrait(self, image):
        if "trade_route" not in self.script and "desert_buy_portrait" in self.templates:
            return self.match(image, "buy_portrait", (0, 115, image.shape[1], image.shape[0] - 190), .88)
        return None

    def npc_point(self, image, side):
        if not self.on_map(image, side):
            return None
        if point := self.point(f"{side}_npc"):
            return point
        if "trade_route" in self.script:
            box = self.npc(image, side)
            if box:
                x, y = center(box)
                settings = self.target_settings(f"{side}_npc")
                dx, dy = settings["offset"] if settings.get("mode") == "text" else self.route[f"{side}_npc_offset"]
                if 0 <= x + dx < image.shape[1] and 0 <= y + dy < image.shape[0]:
                    return x + dx, y + dy
            return None
        if side == "buy" and (portrait := self.buy_portrait(image)):
            x, y, w, _ = portrait
            return x + w // 2, y + 46
        box = self.npc(image, side)
        if box:
            x, y, w, h = box
            names, offset = NPC_TEXT[side]
            if names.intersection(self.texts(image, (max(0, x-3), y-3, w+6, h+6))):
                return x + w // 2, y + offset
        return None

    def open_shop(self, side):
        self.observe("当前地图", lambda image: self.on_map(image, side), 15)
        if side == "buy" or "trade_route" in self.script:
            image, _ = self.frame()
            anchor = self.match(image, "cargo")
            if anchor and self.item(image, anchor, side):
                self.observe("商店货舱", self.shop_state)
                return
        search = self.route["buy_search"]
        merchant = self.route[f"{side}_merchant"]
        if side == "buy" and search != "none":
            self.status(f"向{'右' if search == 'right' else '左'}寻找{merchant}")
            deadline = self.clock() + 45
            with self.d.movement() as movement:
                while self.clock() < deadline:
                    image, context = self.frame()
                    if self.npc_point(image, side):
                        break
                    if self.on_map(image, side):
                        movement.set([search], context, until=deadline)
                    else:
                        movement.stop()
                    self.d.pause(.05)
                else:
                    raise TimeoutError(f"寻找{merchant}超时")
            self.status(f"已停止移动，等待{merchant}位置稳定")
            self.d.pause(.4)
            point, context = self.stable_buyer_position()
        else:
            point, context = self.observe("商人位置", lambda image: self.npc_point(image, side))
        self.retry_action("商店货舱", self.click_and_clear, point, context,
                          lambda image: self.match(image, "cargo"),
                          lambda image: self.npc_point(image, side))

    def stable_buyer_position(self):
        deadline = self.clock() + 8
        anchor = anchor_context = None
        stable_since = last_seen = self.clock()
        hits = 0
        while self.clock() < deadline:
            image, context = self.frame()
            point = self.npc_point(image, "buy")
            now = self.clock()
            if point is None:
                if context != anchor_context or now - last_seen > .6:
                    anchor, hits = None, 0
            else:
                if (anchor is None or context != anchor_context or now - last_seen > .6
                        or any(abs(current - start) > 4 for current, start in zip(point, anchor))):
                    anchor, anchor_context, stable_since, hits = point, context, now, 0
                last_seen = now
                hits += 1
                if hits >= 3 and now - stable_since >= .5 and now < deadline:
                    return point, context
            self.d.pause(.12)
        raise TimeoutError(f"{self.route['buy_merchant']}坐标未稳定，已停止")

    def field_region(self,key,anchor,default):
        region=self.route.get("fields",{}).get(key)
        return (anchor[0]+region[0],anchor[1]+region[1],*region[2:]) if region else default

    def cargo(self, image, anchor):
        x, y = anchor[:2]
        coin_text = self.texts(image, self.field_region("coins",anchor,(x+86, y-2, 77, 21)))
        # OCR 有时把右侧单位单独识别，并按文字框高度排在数字之前。
        if len(coin_text) == 2 and any(text in ("個", "个") for text in coin_text):
            coin_text = ["".join(sorted(coin_text))]
        coin_pattern=r"([0-9]{1,6})(?:[個个])?" if "coins" in self.route.get("fields",{}) else r"([0-9]{1,6})[個个]"
        coins = re.fullmatch(coin_pattern, coin_text[0]) if len(coin_text) == 1 else None
        weight = self.number(image, self.field_region("weight",anchor,(x+83, y+18, 82, 21)), r"([0-9]{1,3})/155")
        self.cargo_reading = dict(coin_text=coin_text, coins=int(coins[1]) if coins else None, weight=weight)
        if coins is not None and weight is not None and weight <= LIMIT:
            return int(coins[1]), weight
        return None

    def cargo_quantity(self, image, anchor, weight=None):
        x, y = anchor[:2]
        text = self.target_settings("cargo_item").get("mode") == "text"
        if text and weight == 0:
            return 0
        row, _ = self.target(image, "cargo_item", anchor)
        if row is None:
            return None if text else 0
        return self.yellow_number(image, (x+195, row[1] + (0 if text else 3), 52, 24))

    def item(self, image, anchor, side):
        x, y = anchor[:2]
        name, _ = self.target(image, "item", anchor)
        if name is None:
            return None
        nx, ny = name[:2]
        offset = 23 if side == "buy" else 50
        if ny+offset+17 > y+333:
            return None
        if self.target_settings("item").get("mode") == "text":
            region = (x-95, ny+offset-5, 38, 29)
        else:
            region = (nx+79, ny+offset-3, 38, 23)
        settings=self.target_settings(side)
        if point := self.point(side):
            button = (*point, 1, 1)
        elif settings.get("mode","image")=="text":
            words=self.text_boxes(image,region,scale=4)
            targets=settings.get("text") or ("購買|购买" if side=="buy" else "販售|贩售")
            candidates=[b.box for b in words if matches_text(b.text,targets.split("|"),"exact")]
            button=candidates[0] if len(candidates)==1 else None
        else:
            button = self.match(image, side, region, .985)
        return (name, button) if button else None

    def thumb(self, image, anchor):
        x, y = anchor[:2]
        track = image[y+50:y+334, x-45]
        r, g, b = track.T
        rows = np.flatnonzero((r > 210) & (g > 105) & (g < 205) & (b < 45))
        if 15 <= len(rows) <= 50 and rows[-1] - rows[0] + 1 == len(rows):
            return x-45, y+50+(int(rows[0]) + int(rows[-1]))//2
        return None

    def find_sell_row(self):
        name=self.route["item_name"]
        def location(image):
            anchor=self.match(image,"cargo")
            if anchor:
                if self.item(image,anchor,"sell"):return "found",None,None
                thumb=self.thumb(image,anchor)
                if thumb is not None:return "scroll",thumb,anchor[1]+self.route["sell_scroll_offset"]
            return None
        _,context=self.frame()
        if not self.d.move_checked(20,20,context):raise RuntimeError("识别滚动槽前移开鼠标失败")
        self.d.pause(.2)
        (state,thumb,target_y),context=self.observe("商店滚动槽或出售行",location)
        if state=="found":return
        x,y=thumb
        self.status(f"分段点按滚动槽 X={x}, Y={target_y}，每次松开后识别{name}")
        deadline=self.clock()+40
        attempt=recoveries=0
        while attempt<8:
            if self.clock()>=deadline:raise TimeoutError("滚动定位超时，已松开鼠标")
            attempt+=1
            with self.d.hold_scroll(x,target_y,context,timeout=1):
                # Never run OCR while holding the track: inference can span several page scrolls.
                self.d.pause(.08)
            if not self.d.move_checked(20,20,context):raise RuntimeError("滚动后窗口状态已变化")
            self.d.pause(.15)
            image,context=self.frame()
            anchor=self.match(image,"cargo")
            if anchor is None:
                def cargo_frame(frame):
                    nonlocal image
                    image = frame
                    return self.match(frame, "cargo")
                anchor, context = self.observe("滚动后商店货舱", cargo_frame)
            if self.item(image,anchor,"sell"):
                self.status(f"已确认{name}及出售按钮，鼠标已松开")
                break
            current=self.thumb(image,anchor)
            if current:
                self.status(f"第 {attempt} 次滚动后：滑块 Y={current[1]}，点击位置 Y={target_y}")
                if abs(current[1]-target_y)<=25:
                    raise RuntimeError("滑块已覆盖点击位置，但目标商品出售按钮未完整出现；请小幅调整滚动槽点击位置")
                if current[1]<y-8:
                    if recoveries>=3:raise TimeoutError("滚动槽连续回弹，恢复次数已用尽，已停止输入")
                    recoveries+=1
                    self.status(f"滑块回弹 Y={y}→{current[1]}，等待稳定后重试（{recoveries}/3）")
                    self.d.pause(.35)
                    (state,thumb,target_y),context=self.observe("回弹后的商店位置",location,min(3,max(0,deadline-self.clock())))
                    if state=="found":break
                    x,y=thumb
                    attempt=0
                    continue
                y=current[1]
        else:raise TimeoutError("多次分段滚动后仍未确认商品，已停止输入")
        if not self.d.move_checked(20,20,context):raise RuntimeError("滚动结束后窗口状态已变化")
        self.d.pause(.2)
        def visible(image):
            anchor=self.match(image,"cargo")
            return self.item(image,anchor,"sell")if anchor is not None else None
        try:self.observe(f"{name}及出售按钮",visible,3)
        except TimeoutError as error:
            raise RuntimeError(f"滚动槽已松开，但未确认{name}出售行，请调整滚动槽点击位置或商品识别")from error
        self.status(f"已确认{name}及出售按钮，滚动完成")

    def yellow_number(self, image, region):
        x, y, width, height = region
        crop = image[y:y+height, x:x+width]
        if crop.shape[:2] != (height, width):
            return None
        mask = yellow(crop)
        # 单位在第 30 列之后。用数字之间的空列检查 OCR 是否漏字。
        columns = mask[:, :30].any(axis=0)
        digits = np.count_nonzero(columns & ~np.r_[False, columns[:-1]])
        trace = getattr(self, "offer_ocr", None)
        reading = dict(kind="yellow_number", source_region=region, digit_groups=int(digits))
        if trace is not None:
            trace.append(reading)
        if not digits:
            return None
        contrast = np.pad((1-mask)*255, 5, constant_values=255)
        rgb = np.repeat(contrast[:, :, None], 3, axis=2)
        value = self.number(rgb, (0, 0, width+10, height+10))
        reading.update(value=value, digit_count_matches=value is not None and len(str(value)) == digits)
        if value is not None and len(str(value)) == digits:
            return value
        return None

    def offer(self, image, side):
        self.offer_image = image
        details = self.offer_details = dict(side=side, item=self.route["item_name"], reason="货舱标题未识别")
        anchor = self.match(image, "cargo")
        if anchor is None:
            return None
        details["anchor"] = anchor
        cargo = self.cargo(image, anchor)
        if cargo is None:
            details.update(reason="金币或载重未读全", cargo=getattr(self, "cargo_reading", None))
            return None
        coins, weight = cargo
        details.update(coins=coins, weight=weight)
        if coins >= GOAL and self.script.get("end_mode","coins")=="coins":
            details["reason"] = "金币已达到结束阈值"
            return None
        item = self.item(image, anchor, side)
        if item is None:
            details["reason"] = "商品行或买卖按钮未确认"
            return None
        details["item_row"], details["button"] = item
        (x, y, _, _), button = item
        offset = 23 if side == "buy" else 50
        region = ((button[0]-53, button[1]-2, 50, 19) if self.target_settings("item").get("mode") == "text"
                  else (x+30, y+offset-1, 50, 19))
        region = self.field_region(side+"_price",anchor,region)
        details["price_region"] = region
        price = self.yellow_number(image, region)
        owned = self.cargo_quantity(image, anchor, weight)
        details.update(price=price, owned=owned)
        details["reason"] = "、".join(label for value, label in ((price, "单价未识别"),
                                     (owned, "货舱商品数量未识别")) if value is None or label == "单价未识别" and not value)
        if price and owned is not None:
            details["reason"] = "已读到交易数据，但未在时限内连续两次一致"
            quantity = trade_quantity(coins, price, weight) if side == "buy" else min(LIMIT, owned)
            bx, by = center(button)
            dx, dy = (0, 0) if self.point(side) else self.route.get(f"{side}_button_offset", (0, 0))
            return coins, weight, owned, price, quantity, (bx + dx, by + dy)
        return None

    def shop_state(self, image):
        anchor = self.match(image, "cargo")
        if anchor is None:
            return None
        cargo = self.cargo(image, anchor)
        if cargo is None:
            return None
        owned = self.cargo_quantity(image, anchor, cargo[1])
        if owned is not None:
            return (*cargo, owned)
        return None

    def quantity_dialog(self, image, *, quantity=None):
        field = self.match(image, "quantity_field", threshold=.97)
        if field is None:
            return None
        x, y = field[0]-48, field[1]+50
        if quantity is not None and self.number(
                image, (x-29, y-44, 62, 17), r"([0-9]{1,3})") != quantity:
            return None
        return x, y, 78, 22

    def second_confirmation(self, image):
        if point := self.point("confirm"):
            return point
        return self.confirmation_dialog(image)

    def confirmation_dialog(self, image):
        cancel = self.match(image, "cancel", threshold=.985)
        if cancel is None:
            return None
        x, y = cancel[:2]
        # 数量框的顶边比二次弹窗高 10 像素，两者的按钮位置相同。
        if x < 89 or y < 95 or tuple(image[y-95, x+43]) != (66, 220, 230):
            return None
        green_edge = self.templates["desert_confirm"][:, :20]
        if find_feature(image, green_edge, (x-88, y+2, 20, 21), .985):
            return x-49, y+13
        return None

    def trade(self, side):
        name = self.route["item_name"]
        self.offer_details = None
        self.offer_attempts = []
        def read_offer(image):
            self.offer_ocr = []
            try:
                value = self.offer(image, side)
                self.offer_details["ocr"] = self.offer_ocr
            finally:
                self.offer_ocr = None
            self.offer_attempts = [*self.offer_attempts[-7:], self.offer_details.copy()]
            return value
        try:
            (coins, weight, owned, price, quantity, action), context = self.observe(
                f"{name}数量和单价", read_offer)
        except TimeoutError as error:
            details = self.offer_details
            if not details:
                raise
            diagnostic = dict(details, attempts=self.offer_attempts)
            saved = self.d.save_failure(self.offer_image, diagnostic)
            raise TimeoutError(f"{error}；具体原因：{details['reason']}；{saved}") from error
        if quantity <= 0:
            if side == "buy" and owned > 0:
                self.status(f"本轮无法买入，金币 {coins}，直接去卖已有的 {owned} 个{name}")
                return coins
            raise RuntimeError(f"可买或可卖的{name}数量为 0")
        self.status(f"{'买入' if side == 'buy' else '卖出'} {quantity} 个，单价 {price}，金币 {coins}")
        mode={"text":"识字", "point":"准星"}.get(self.target_settings(side).get("mode"), "识图")
        self.status(f"{name}行{'购买' if side=='buy' else '贩售'}按钮｜{mode}｜点击客户区 {action}")
        before = coins, weight, owned
        change = quantity if side == "buy" else -quantity
        expected_cargo = weight+change, owned+change

        def result(image):
            state = self.shop_state(image)
            if state and state[1:] == expected_cargo and ((state[0]-coins) * change < 0 or state[0]==coins==GOAL):
                return state
            return None

        def shop_button(image):
            offer = self.offer(image, side)
            return offer[-1] if offer is not None and offer[:5] == (coins, weight, owned, price, quantity) else None

        input_point = self.point("quantity_field")
        if input_point:
            self.click_and_clear(action, context)
            self.d.pause(.3)
            _, context = self.frame()
        else:
            button, context = self.retry_action("数量输入框", self.click_and_clear, action, context,
                                               self.quantity_dialog, shop_button)

        def fill(point, context):
            self.click(point, context)
            for key in ("end", *("backspace",) * 6, *str(quantity)):
                self.tap(key, context)
            if not self.d.move_checked(20, 20, context):
                raise RuntimeError("填写数量后移开鼠标失败，已停止")

        def input_location(image):
            button = self.quantity_dialog(image)
            return (button[0]+33, button[1]-35) if button else None

        self.status("按准星填写数量" if input_point else "数量输入框已确认，准备填写数量")
        if input_point:
            fill(input_point, context)
        else:
            button, context = self.retry_action("已输入的数量", fill, (button[0]+33, button[1]-35), context,
                                               lambda image: self.quantity_dialog(image, quantity=quantity), input_location)

        def quantity_confirm(image):
            if self.shop_state(image) != before:
                return None
            button = self.quantity_dialog(image, quantity=quantity)
            return (self.point("confirm") or center(button)) if button else None

        if confirm := self.point("confirm"):
            self.d.pause(.2)
            _, context = self.frame()
        elif input_point:
            button, context = self.observe("数量确认按钮", lambda image: self.match(image, "confirm"))
            confirm = center(button)
        else:
            confirm = center(button)

        def next_stage(image):
            completed = result(image)
            if completed is not None:
                return "complete", completed
            if self.shop_state(image) != before:
                return None
            point = self.confirmation_dialog(image)
            return ("confirm", point) if point else None

        (stage, value), context = self.retry_action("二次确认按钮", self.click_and_clear, confirm, context,
                                                  next_stage, quantity_confirm)
        if stage == "complete":
            balance = value[0]
        else:
            def final_button(image):
                if self.shop_state(image) != before:
                    return None
                point = self.confirmation_dialog(image)
                return (self.point("confirm") or point) if point else None

            def final_click(point, context):
                self.click_and_clear(point, context)
                if side == "sell":
                    self.d.pause(1)

            (balance, _, _), _ = self.retry_action("交易后货舱和金币变化", final_click,
                                                  self.point("confirm") or value, context, result, final_button)
        if balance==coins==GOAL:
            self.status(f"金币显示 99999 上限，已按载重与{name}数量变化确认交易")
        self.report(task=f"跑商 · 已确认{'买入' if side=='buy' else '卖出'} {quantity} 个{name}，单价 {price}",
                    transaction=dict(side=side,quantity=quantity,price=price,owned_before=owned))
        return balance

    def gate(self, side, target):
        exit_key = self.route[f"{side}_exit"]
        self.status({"left": "向左走并点按上键过图", "right": "向右走并点按上键过图",
                     "up": "原地按上键过图"}[exit_key])
        deadline = self.clock() + 45
        missing = arrived = 0
        tried = False
        direction, turn_at, sweeping = exit_key, None, False
        with self.d.map_transition(timeout=45), self.d.movement() as movement:
            while self.clock() < deadline:
                image, context = self.frame()
                if self.clock()>=deadline:break
                if getattr(self.d,"transition_resumed",False)is True:
                    arrived=0
                    self.d.transition_resumed=False
                if not self.on_map(image, side):
                    movement.stop()
                    arrived = arrived + 1 if tried and self.on_map(image, target) else 0
                    if arrived == 2:
                        return
                else:
                    arrived = 0
                    if exit_key != "up":
                        if missing < 3:
                            visible = self.npc(image, side) or (side == "buy" and self.buy_portrait(image))
                            missing = 0 if visible else missing + 1
                        now = self.clock()
                        if turn_at is not None and now >= turn_at:
                            if not sweeping:
                                self.status("持续移动未过图，开始左右往返并点按上键")
                                sweeping = True
                            direction = "right" if direction == "left" else "left"
                            turn_at = now + (.30 if direction == "right" else .45)
                        moving = movement.set([direction], context, until=deadline)
                        if moving and turn_at is None:
                            turn_at = self.clock() + 5
                        ready = moving and (missing >= 3 or sweeping)
                    else:
                        ready = True
                    if ready and self.d.pulse(["up"], .04, context):
                        tried = True
                self.d.pause(.04)
        raise TimeoutError("未能确认进入目标地图，已松键")

    def run(self):
        self.d.ensure_active()
        side,_=self.observe("买入或出售地图",lambda image:"buy" if self.on_map(image,"buy") else "sell" if self.on_map(image,"sell") else None,15)
        while True:
            self.open_shop(side)
            (balance,_,owned),_=self.observe("金币余额和货舱",self.shop_state)
            self.status(f"{'买入' if side=='buy' else '出售'}地图｜金币 {balance}｜货物 {owned}")
            if self.script.get("end_mode","coins")=="coins" and balance>=GOAL:
                return "金币已达到 99999，跑商结束"
            if side=="sell" and owned:
                self.find_sell_row()
                balance=self.trade(side)
                self.d.completed_trip()
            elif side=="buy":
                balance=self.trade(side)
            if self.script.get("end_mode","coins")=="coins" and balance>=GOAL:
                return "金币已达到 99999，跑商结束"
            target="sell" if side=="buy" else "buy"
            self.gate(side,target)
            side=target
