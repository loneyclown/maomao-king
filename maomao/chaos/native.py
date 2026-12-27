"""Extract chaos-upgrade fields from the public NPC dialog text."""
import re
from ..chat.native import SnapshotChanged


LABELS = ("力量", "敏捷", "智力", "運氣", "物理攻擊力", "魔法攻擊力")


def parse_home(text):
    if "強混大師" not in text or "您當前第一格裝備" not in text:
        return None
    stats = []
    for label in LABELS:
        matches = re.findall(re.escape(label) + r"：\s*(\d+)", text)
        if len(matches) != 1 or not 0 <= int(matches[0]) <= 54:
            raise SnapshotChanged("强混属性尚未完整载入")
        stats.append(int(matches[0]))
    count = re.findall(r"已升級次數：\s*(\d+)", text)
    stock = re.search(r"剩餘:\s*(.*?)\s*:\s*(.*?)\s*:\s*(.*?)\s*:", text, re.S)
    equipment = re.findall(r"您當前第一格裝備\s*(.*?)\s*額外屬性為：", text, re.S)
    if len(count) != 1 or not 0 <= int(count[0]) <= 3 or not stock:
        raise SnapshotChanged("强混次数或卷轴余量尚未完整载入")
    if len(equipment) != 1 or not equipment[0].strip():
        raise SnapshotChanged("强混第一格装备尚未确认")
    stocks = [re.search(r"(\d+)\s*$", part) for part in stock.groups()]
    if not all(stocks):
        raise SnapshotChanged("强混卷轴余量尚未完整载入")
    stocks = tuple(int(value[1]) for value in stocks)
    if any(value > 2147483647 for value in stocks):
        raise SnapshotChanged("强混卷轴数量无效")
    return dict(count=int(count[0]), stats=tuple(stats), stocks=stocks, equipment=equipment[0].strip())

