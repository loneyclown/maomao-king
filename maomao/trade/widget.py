"""Trade statistics are business data, independent of widget visibility."""
from datetime import datetime
from ..event_log import format_log


def register_widgets(registry, service):
    def snapshot():
        profiles = service.statistics.status()
        updated = datetime.fromtimestamp(service.statistics.store.path.stat().st_mtime) if profiles else None
        total = {key: sum(row[key] for row in profiles.values())
                 for key in ("trips", "profit")}
        return dict(message="",
                    metrics=[dict(label="本轮次数", value=total["trips"], unit="趟"),
                             dict(label="本轮总利润", value=total["profit"], unit="金币")],
                    actions=[dict(id="reset", label="重置统计", enabled=not service.statistics.is_running())],
                    logs=[format_log(f"{row['name']}：本轮次数 {row['trips']} 趟，本轮总利润 {row['profit']} 金币",updated)
                          for row in profiles.values()])
    registry.register("trade.statistics", "跑商本轮统计", snapshot,
                      {"reset": lambda _: service.statistics.reset()}, sizes=("2x2", "2x4", "4x2", "4x4"),
                      visible_when=dict(source="automation.runner", choice_prefix="trade/"))
