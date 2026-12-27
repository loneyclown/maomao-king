"""Start, trade and settle the built-in seal leather route in the background."""
from contextlib import ExitStack, closing
import re
import time

from ..actions.background_mouse import click, geometry
from ..chat.native import SnapshotChanged
from ..garden import GardenReader, choose, observe, open_system
from ..menu_pointer import MODAL_STACK
from ..party.escape import EscapeMap1
from ..party.moo_direct_circuit import MooBackgroundExecutor, MooMovement
from ..windows.desktop import Changed
from .stationary import PortalTrade, STOPS


BUILTIN_ID = "seal-leather-builtin"
BUILTIN_NAME = "海豹皮革（内置）"
PROFIT_TARGET = 99999
TRAIN, EXIT = 993000801, 993000837
BUY, SELL = STOPS["buy"][0], STOPS["sell"][0]
# Map, arrival coordinates, lift height, horizontal release X, door X and landing Y.
FLIGHTS = (
    (993000802, -1699, 275, -131, -306, -279, -85),
    (993000805, -1699, 275, 64, 1118, 1139, 275),
    (993000808, -1623, 275, -255, 1436, 1460, -205),
    (BUY, -900, 35, -23, 1610, 1548, 275),
)


class SealMovement(MooMovement):
    allow_inactive_key_workspace = True


class SealCircuit:
    def __init__(self, trade):
        self.trade = trade
        self.reader, self.io = trade.reader, trade.io
        self.io.movement_type = SealMovement

    def report(self, task):
        self.trade.report(task=f"海豹皮革 · {task}")

    def wait_map(self, origin, *targets):
        deadline = time.monotonic()+15
        previous = None
        while time.monotonic() < deadline:
            self.io.check()
            try:
                pos = self.reader.position()
            except SnapshotChanged:
                previous = None
            else:
                if pos["map_id"] not in (origin, *targets):
                    raise Changed(f'意外进入地图 {pos["map_id"]}')
                if pos["map_id"] in targets and pos == previous:
                    self.io.map_id = pos["map_id"]
                    return pos
                previous = pos
            self.io.pause(.18)
        raise TimeoutError(f"未确认到达地图 {targets}")

    def select(self, state, number, label=None):
        self.io.check()
        return choose(self.reader, state, number, label, timeout=10)

    @staticmethod
    def expect(state, kind, text):
        if state is None or state["menu"]["dialog_type"] != kind or text not in state["menu"]["text"]:
            raise Changed(f"未确认跑商对话「{text}」")
        return state

    def npc(self, npc_id):
        self.io.check()
        r = self.reader
        if geometry(r) != self.trade.window:
            raise Changed("NPC 点击前游戏客户区已变化")
        width, height = self.trade.window["width"], self.trade.window["height"]
        point = self.io.read(lambda: r.npc_screen_position(
            self.io.map_id, npc_id, (0, 0, width, height), zoom=1.4, offset=(0, -55)))
        click(r, *point["client"], self.io.map_id, no_modal=True)
        return observe(r)

    def system_to_train(self, current, *, returning=False):
        state = open_system(self.reader, None, retry_map=current)
        state = self.expect(self.select(state, 10), 6, "副本挑戰")
        state = self.select(state, 33, "進入<沙漠貿易>")
        if state is not None:
            state = self.expect(state, 1, "是否回去")
            if self.select(state, 6, "是") is not None:
                raise Changed("回到列车时出现未识别提示")
        if returning:
            return self.wait_map(current, TRAIN)
        return self.wait_map(current, TRAIN, EXIT)

    def countdown_running(self):
        previous = None
        found_positive = False
        for _ in range(4):
            self.io.check()
            if self.io.position()["map_id"] != TRAIN:
                raise Changed("读取接单倒计时时已离开列车")
            try:
                seconds = self.trade.time_left()
            except SnapshotChanged:
                seconds = None
            if seconds is not None and seconds > 0:
                found_positive = True
                if previous is not None and seconds < previous:
                    return True
            previous = seconds
            self.io.pause(1.05)
        if found_positive:
            raise Changed("读到正数倒计时但未确认递减")
        return False

    def start(self, current):
        if current != TRAIN:
            current = self.system_to_train(current)["map_id"]
        if current == EXIT:
            state = self.expect(self.npc(9001089), 6, "巨賈哈薩爾")
            if self.select(state, 7, "更換跑商專用頻道三") is not None:
                raise Changed("切换跑商频道时出现未识别提示")
            self.wait_map(EXIT, TRAIN)
        if not self.countdown_running():
            if self.reader.qword(self.reader.base+MODAL_STACK):
                raise Changed("接单前已有对话")
            self.io.move(389)
            pos = self.io.position()
            if pos["map_id"] != TRAIN or abs(pos["x"]-389) > 35 or pos["y"] != 54:
                raise Changed("未到巨商哈沙勒站位")
            self.io.tap(0x46, duration=.08)
            state = self.expect(observe(self.reader), 6, "巨賈哈薩爾")
            if self.select(state, 5, "我要開始跑商") is not None or not self.countdown_running():
                raise Changed("接单后未确认倒计时递减")
        self.report("已确认活动倒计时递减")
        self.io.enter_portal(807, 54)
        self.wait_map(TRAIN, FLIGHTS[0][0])
        self.travel(0)

    def fly_to_door(self, route):
        map_id, start_x, start_y, rise_y, fly_x, door_x, platform_y = route
        pos = self.io.position()
        if pos["map_id"] != map_id or abs(pos["x"]-start_x) > 40 or abs(pos["y"]-start_y) > 8:
            raise Changed(f"地图 {map_id} 的飞行起点不符")
        self.trade.check_time()
        with ExitStack() as stack:
            flight = EscapeMap1(self.reader, MooBackgroundExecutor(self.io, stack), self.report)
            flight.map_id, flight.label = map_id, str(map_id)

            def fly(direction, reached, seconds):
                deadline = time.monotonic()+seconds
                while time.monotonic() < deadline:
                    location, buff = flight.sample()
                    if not buff["active"]:
                        raise Changed("赶路时飞行背包已关闭")
                    if reached(location):
                        return
                    flight.hold(direction)
                    self.io.pause(.025)
                raise TimeoutError(f"地图 {map_id} 飞行未到达目标")

            try:
                flight.enable_flight()
                fly("up", lambda pos: pos["y"] <= rise_y, 9)
                fly("right", lambda pos: pos["x"] >= fly_x, 18)
                flight.cancel_flight()
            finally:
                flight.release()
        deadline = time.monotonic()+7
        previous = None
        while time.monotonic() < deadline:
            pos = self.io.position()
            if pos["map_id"] != map_id:
                raise Changed("落地前地图已变化")
            if pos == previous and abs(pos["y"]-platform_y) <= 8:
                return
            previous = pos
            self.io.pause(.18)
        raise TimeoutError(f"地图 {map_id} 未确认落到门口平台")

    def travel(self, first):
        for index in range(first, len(FLIGHTS)):
            route = FLIGHTS[index]
            map_id, *_, door_x, y = route
            self.report(f"地图 {map_id} 飞往光门")
            self.fly_to_door(route)
            if map_id == BUY:
                with self.io.motion() as movement:
                    movement.walk_to(door_x, tolerance=8, timeout=10)
                self.trade.bind_side("buy")
                return
            self.io.enter_portal(door_x, y)
            self.wait_map(map_id, FLIGHTS[index+1][0])

    def settle(self, cash):
        self.report(f"净利润达标，已售清并关店，账面余额 {cash}")
        self.system_to_train(SELL, returning=True)
        state = self.expect(self.npc(9001069), 1, "你不想再進行貿易了")
        state = self.expect(self.select(state, 6, "是"), 0, "現在就準備離開了")
        if self.select(state, 8193) is not None:
            raise Changed("退出跑商时出现未识别提示")
        self.wait_map(TRAIN, EXIT)
        self.report("已退出副本，到达探險列車出口")
        state = self.expect(self.npc(9001089), 6, "巨賈哈薩爾")
        state = self.expect(self.select(state, 4, "儲存貨幣"), 0, "保管貨幣")
        state = self.expect(self.select(state, 8193), 1, "持有貨幣")
        body = state["menu"]["text"]
        amounts = re.search(
            r"費用為\s*沙漠金幣\s*貨幣([\d,]+)個.*?持有貨幣：\s*沙漠金幣\s*([\d,]+)"
            r"\s*儲存的貨幣：\s*([\d,]+)", body, re.S)
        if amounts is None:
            raise Changed("未确认持有货币、手续费和原储存额")
        fee, held, stored = (int(amount.replace(",", "")) for amount in amounts.groups())
        if held != cash or fee != 50 or held <= fee:
            raise Changed(f"存币前持有 {held}、手续费 {fee} 与账本或实测规则不符")
        state = self.expect(self.select(state, 6, "是"), 0, "儲存的貨幣")
        receipt = re.search(r"儲存的貨幣：\s*([\d,]+)個", state["menu"]["text"])
        if receipt is None or int(receipt[1].replace(",", "")) != stored+held-fee:
            raise Changed("未确认存币回执的储存总额")
        if (self.select(state, 8193) is not None or self.io.position()["map_id"] != EXIT
                or self.reader.qword(self.reader.base+MODAL_STACK)):
            raise Changed("已确认存币，但未核对回执关闭")
        return held-fee, stored+held-fee

    def run(self, profit, *, resume=None):
        if resume is not None:
            self.trade.journal = True
        pos = self.io.position()
        current = self.io.map_id = pos["map_id"]
        at_door = current == SELL or current == BUY and abs(pos["x"]-STOPS["buy"][1]) <= 100
        if not at_door:
            first = next((i for i, route in enumerate(FLIGHTS) if route[0] == current), None)
            if first is None:
                self.start(current)
            else:
                self.travel(first)
        options = {}
        if resume is not None:
            self.trade.check_time()
            name = self.io.read(self.reader.character_name)
            options["resume"] = resume(dict(identity=[*self.reader.process_identity, name],
                                            expires=time.time()+self.trade.last_seconds))
            options["journal"] = True
        cash = self.trade.run(profit_reached=lambda: profit() > PROFIT_TARGET, **options)
        stored, total = self.settle(cash)
        return f"净赚 {profit()} 金币，已存入 {stored}，储存总额 {total}，回执已关闭"


def run_circuit(desktop, stop, profile, ocr, report, completed, profit, *, resume=None):
    with closing(GardenReader(desktop.expected, stop)) as reader:
        trade = PortalTrade(reader, profile, ocr, report, completed)
        if desktop.identity and desktop.identity != (trade.window["hwnd"], *reader.process_identity):
            raise Changed("跑商启动前游戏窗口已更换")
        return SealCircuit(trade).run(profit, resume=resume)
