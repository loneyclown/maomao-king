"""Persist confirmed cash flow and FIFO profit independently of dashboard views."""
from copy import deepcopy
import threading
from uuid import uuid4

from ..storage import JsonStore


def validate(document):
    if (not isinstance(document, dict) or document.get("version") != 1
            or not isinstance(document.get("profiles"), dict)):
        raise ValueError("跑商统计格式无效")
    for ident, row in document["profiles"].items():
        if not isinstance(ident, str) or not isinstance(row, dict) or not isinstance(row.get("name"), str):
            raise ValueError("跑商统计方案无效")
        for key in ("trips", "income", "expense", "unknown_sold"):
            if type(row.get(key)) is not int or row[key] < 0:
                raise ValueError("跑商统计数值无效")
        if type(row.get("profit")) is not int:
            raise ValueError("跑商利润无效")
        if not isinstance(row.get("session"), str) or type(row.get("sequence")) is not int or row["sequence"] < 0:
            raise ValueError("跑商统计事件无效")
    return document


class TradeStatistics:
    def __init__(self, data):
        self.store = JsonStore(data / "trade-statistics.json", lambda: dict(version=1, profiles={}), validate)
        self.lock = threading.RLock()
        self.sessions = {}

    def begin(self, ident, name):
        with self.lock:
            token = uuid4().hex
            # shortcut: inventory cost is scoped to one execution; resumed cargo has unknown cost.
            self.sessions[token] = dict(ident=ident, name=name, lots=[])
            return token

    def end(self, token):
        with self.lock:
            self.sessions.pop(token, None)

    def resume(self, token, activity):
        """Attach only to the original character, process and running countdown."""
        with self.lock:
            current = self.sessions[token]
            current["activity"] = activity
            row = self.store.read()["document"]["profiles"].get(current["ident"], {})
            ledger = row.get("last_run", {})
            saved = ledger.get("activity", {})
            if (not saved or saved.get("identity") != activity["identity"]
                    or abs(saved.get("expires", 0)-activity["expires"]) > 3):
                return token, 0, None
            previous = row["session"]
            if previous in self.sessions and previous != token:
                raise ValueError("原跑商会话仍在运行")
            last = ledger["trades"][-1] if ledger["trades"] else None
            if last and last["side"] == "buy":
                current["lots"] = [[last["quantity"], last["unit_price"]]]
            self.sessions[previous] = self.sessions.pop(token)
            return previous, row["sequence"], ledger

    @staticmethod
    def _row(profiles, session):
        return profiles.setdefault(session["ident"], dict(
            name=session["name"], trips=0, income=0, expense=0, profit=0,
            unknown_sold=0, session="", sequence=0))

    @staticmethod
    def _ledger(row, token, session, opening_cash):
        if row["session"] != token or "last_run" not in row:
            row["last_run"] = dict(opening_cash=opening_cash, realized_profit=0, trades=[])
            if "activity" in session:
                row["last_run"]["activity"] = session["activity"]
        return row["last_run"]

    def prepare(self, token, order):
        """Persist the order before the one irreversible confirmation click."""
        with self.lock:
            session = self.sessions[token]
            saved = self.store.read()
            row = self._row(saved["document"]["profiles"], session)
            current = row["session"] == token
            ledger = self._ledger(row, token, session, order["opening_cash"])
            if "pending" in ledger:
                raise ValueError("已有未核实的最终确认")
            ledger.update(pending=order, cash=order["cash_before"])
            row.update(session=token, sequence=row["sequence"] if current else 0)
            self.store.save(saved["document"], saved["revision"])

    def record(self, token, sequence, transaction):
        side, quantity, price, owned = (transaction.get(key) for key in ("side", "quantity", "price", "owned_before"))
        if (side not in ("buy", "sell") or type(sequence) is not int or sequence < 1
                or any(type(n) is not int or n < 0 for n in (quantity, price, owned))
                or not 1 <= quantity <= 155 or price < 1 or owned > 155
                or (side == "sell" and quantity > owned) or (side == "buy" and quantity + owned > 155)):
            raise ValueError("成交统计数据无效")
        with self.lock:
            session = self.sessions[token]
            saved = self.store.read()
            row = self._row(saved["document"]["profiles"], session)
            if row["session"] == token and sequence <= row["sequence"]:
                return
            pending = row.get("last_run", {}).get("pending") if row["session"] == token else None
            if pending and any(pending[key] != transaction.get(key) for key in
                               ("side", "item", "quantity", "price", "owned_before", "opening_cash", "cash")):
                raise ValueError("成交回执与待核实订单不符")
            lots = deepcopy(session["lots"])
            if sum(lot[0] for lot in lots) != owned:
                lots = [[owned, None]] if owned else []
            previous_profit = row["profit"]
            amount = quantity * price
            if side == "buy":
                row["expense"] += amount
                lots.append([quantity, price])
            else:
                row["income"] += amount
                row["trips"] += 1
                remaining = quantity
                while remaining:
                    count, cost = lots[0]
                    used = min(count, remaining)
                    if cost is None:
                        row["unknown_sold"] += used
                    else:
                        row["profit"] += used * (price - cost)
                    lots[0][0] -= used
                    remaining -= used
                    if not lots[0][0]:
                        lots.pop(0)
            if "opening_cash" in transaction:
                ledger = self._ledger(row, token, session, transaction["opening_cash"])
                ledger.pop("pending", None)
                ledger["cash"] = transaction["cash"]
                ledger["realized_profit"] += row["profit"] - previous_profit
                ledger["trades"].append(dict(item=transaction["item"], side=side, quantity=quantity,
                                             unit_price=price, amount=amount, cash=transaction["cash"]))
            row.update(name=session["name"], session=token, sequence=sequence)
            self.store.save(saved["document"], saved["revision"])
            session["lots"] = lots

    def is_running(self):
        with self.lock:
            return bool(self.sessions)

    def reset(self):
        with self.lock:
            if self.sessions:
                raise ValueError("跑商运行中不能重置统计，请先停止跑商")
            saved = self.store.read()
            for row in saved["document"]["profiles"].values():
                row.pop("last_run", None)
                for key in ("trips", "income", "expense", "profit", "unknown_sold"):
                    row[key] = 0
            self.store.save(saved["document"], saved["revision"])

    def status(self):
        with self.lock:
            return self.store.read()["document"]["profiles"]
