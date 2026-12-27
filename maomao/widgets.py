"""Internal widget protocol v1: providers own data; the host owns layout."""
from copy import deepcopy
from datetime import datetime, timezone
import math

from .storage import JsonStore

GRID_SIZES = tuple(f"{columns}x{rows}" for columns in range(1, 5) for rows in range(1, 5))
LAYOUT_VERSION = 2
LEGACY_SIZES = {"1x1": "2x2", "1x2": "2x4", "2x1": "4x2", "2x2": "4x4"}
LEGACY_ALIASES = {"normal": "1x1", "wide": "2x1"}
GARDEN_WIDGET = 'garden.overview'
MYSTERY_SHOP_WIDGET = 'mystery-shop.overview'
BOUNTY_WIDGET = 'bounty.overview'
CHARACTER_WIDGET = 'character.overview'
FARMING_WIDGET = 'farming.overview'
COMPACT_WIDGETS = (GARDEN_WIDGET, MYSTERY_SHOP_WIDGET, BOUNTY_WIDGET)
COMPACT_SIZES = ("1x1", "2x1", "4x1", "2x2", "4x2")
SYSTEM_WIDGETS = ("guard.overview", "memory.overview")


class WidgetRegistry:
    def __init__(self, data):
        self.providers = {}
        self.store = JsonStore(data / "dashboard.json", self.defaults, self.validate)

    def register(self, ident, title, snapshot, actions=None, *, sizes=("1x1",), default_size=None, visible_when=None, listed=True):
        if ident in self.providers:
            raise ValueError("组件 ID 重复：" + ident)
        if not sizes or any(size not in GRID_SIZES for size in sizes) or len(set(sizes)) != len(sizes):
            raise ValueError("组件占格声明无效")
        default_size = default_size or sizes[0]
        if default_size not in sizes:
            raise ValueError("默认占格须在组件支持的尺寸中")
        if visible_when is not None and (not isinstance(visible_when, dict)
                or set(visible_when) != {"source", "choice_prefix"}
                or any(not isinstance(value, str) or not value for value in visible_when.values())
                or visible_when["source"] == ident):
            raise ValueError("组件显示条件无效")
        self.providers[ident] = dict(title=title, snapshot=snapshot, actions=actions or {},
                                     sizes=list(sizes), default_size=default_size, visible_when=deepcopy(visible_when), listed=listed)

    def defaults(self):
        return dict(version=LAYOUT_VERSION, widgets=[dict(type=key, size=p["default_size"])
                                                     for key, p in self.providers.items() if p['listed']])

    def validate(self, document):
        if not isinstance(document, dict) or document.get("version") not in (1, LAYOUT_VERSION):
            raise ValueError("首页布局版本无效")
        widgets = document.get("widgets")
        if not isinstance(widgets, list) or len(widgets) > 100:
            raise ValueError("首页组件列表无效")
        document = deepcopy(document)
        legacy_layout = document["version"] == 1
        valid_sizes = (*LEGACY_SIZES, *LEGACY_ALIASES) if legacy_layout else GRID_SIZES
        seen = set()
        migrated = []
        has_runner = any(isinstance(row,dict) and row.get('type')=='automation.runner' for row in widgets)
        for widget in document["widgets"]:
            if (not isinstance(widget, dict) or not isinstance(widget.get("type"), str)
                    or not 1 <= len(widget["type"]) <= 100 or widget["type"] in seen
                    or widget.get("size") not in valid_sizes):
                raise ValueError("组件类型、尺寸或重复项无效")
            legacy_alias = False
            if legacy_layout:
                if widget['type'] == 'automation.party' and 'automation.runner' in self.providers:
                    if has_runner:
                        continue
                    widget['type'] = 'automation.runner'
                size = widget['size']
                legacy_alias = size in LEGACY_ALIASES
                size = LEGACY_ALIASES.get(size, size)
                if widget['type'] == 'automation.runner' and 'automation.runner' in self.providers:
                    size = {'1x1': '2x1', '1x2': '2x2'}.get(size, size)
                if widget['type'] == 'familiar.results':
                    size = {'1x2': '1x1', '2x2': '2x1'}.get(size, size)
                if (widget['type'] == CHARACTER_WIDGET and size == '2x2'
                        and not document.get('character_compact_layout')
                        and self.providers.get(CHARACTER_WIDGET, {}).get('default_size') == '4x2'):
                    size = '2x1'
                if widget['type'] in COMPACT_WIDGETS and size in ('1x1', '2x1'):
                    widget['size'] = '1x1' if size == '1x1' else '4x1'
                else:
                    widget['size'] = LEGACY_SIZES[size]
            if widget['type'] in seen:
                raise ValueError('组件类型重复')
            provider = self.providers.get(widget["type"])
            if provider and widget["type"] == FARMING_WIDGET and widget["size"] == "2x1":
                widget["size"] = "1x1"
            if (widget["type"] in SYSTEM_WIDGETS and widget["size"] == "2x2"
                    and not document.get("system_widgets_compact_layout")):
                widget["size"] = "2x1"
            if provider and widget["size"] not in provider["sizes"]:
                if legacy_alias:
                    widget["size"] = provider["default_size"]
                else:
                    raise ValueError("组件不支持此占格尺寸")
            seen.add(widget["type"])
            migrated.append(widget)
        for widget_id, flag in ((GARDEN_WIDGET, 'garden_widget_added'),
                                (MYSTERY_SHOP_WIDGET, 'mystery_shop_widget_added'),
                                (BOUNTY_WIDGET, 'bounty_widget_added'),
                                (FARMING_WIDGET, 'farming_widget_added'),
                                (CHARACTER_WIDGET, 'character_widget_added')):
            if widget_id in self.providers and not document.get(flag):
                if widget_id not in seen and len(migrated) < 100:
                    card = dict(type=widget_id, size=self.providers[widget_id]['default_size'])
                    if widget_id == CHARACTER_WIDGET:
                        migrated.insert(0, card)
                    else:
                        migrated.append(card)
                document[flag] = True
        if CHARACTER_WIDGET in self.providers:
            document['character_compact_layout'] = True
        document["system_widgets_compact_layout"] = True
        document['version'] = LAYOUT_VERSION
        document['widgets'] = migrated
        return document

    def catalog(self):
        return [dict(type=key, title=p["title"], sizes=p["sizes"][:], default_size=p["default_size"],
                     visible_when=deepcopy(p["visible_when"]))
                for key, p in self.providers.items() if p['listed']]

    def snapshots(self, ident=None):
        result = {}
        for key, provider in self.providers.items():
            if not provider['listed'] or (ident is not None and key != ident):
                continue
            try:
                state = deepcopy(provider["snapshot"]())
                if not isinstance(state, dict):
                    raise ValueError("组件快照必须是对象")
                self.validate_snapshot(state)
                for action in state.get("actions", []):
                    if action["id"] not in provider["actions"]:
                        raise ValueError("组件声明了未注册的操作")
                result[key] = dict(state, updated_at=datetime.now(timezone.utc).isoformat(), error=None)
            except Exception as error:
                result[key] = dict(error=str(error), metrics=[], actions=[], logs=[])
        return dict(version=1, widgets=result)

    @staticmethod
    def validate_snapshot(state):
        if not isinstance(state.get("message", ""), str) or type(state.get("active", False)) is not bool:
            raise ValueError("组件状态格式无效")
        if state.get("current_choice") is not None and not isinstance(state["current_choice"], str):
            raise ValueError("组件当前选项无效")
        for key in ("metrics", "actions", "logs", "choices"):
            if key in state and (not isinstance(state[key], list) or len(state[key]) > 500):
                raise ValueError("组件列表格式无效：" + key)
        for metric in state.get("metrics", []):
            if (not isinstance(metric, dict) or not isinstance(metric.get("label"), str)
                    or type(metric.get("value")) not in (str, int, float)
                    or not isinstance(metric.get("unit", ""), str)
                    or (type(metric["value"]) is float and not math.isfinite(metric["value"]))):
                raise ValueError("组件指标格式无效")
        for key in ("actions", "choices"):
            ids = set()
            for row in state.get(key, []):
                if (not isinstance(row, dict) or not isinstance(row.get("id"), str)
                        or not isinstance(row.get("label"), str) or row["id"] in ids
                        or type(row.get("enabled", True)) is not bool or row.get("input") not in (None, "choice", "choice_repeat")):
                    raise ValueError("组件控件格式无效")
                ids.add(row["id"])
                if key=='choices' and (not isinstance(row.get('group',''),str) or not isinstance(row.get('manage_label',''),str)):
                    raise ValueError('组件任务类型无效')
        if state.get('repeat_choice') is not None and state['repeat_choice'] not in [row['id'] for row in state.get('choices',[])]:
            raise ValueError('组件循环选项无效')
        if 'repeat_choices' in state:
            repeated = state['repeat_choices']
            if (not isinstance(repeated, list) or any(not isinstance(value, str)
                    or value not in [row['id'] for row in state.get('choices',[])] for value in repeated)):
                raise ValueError('组件循环选项列表无效')
        if any(not isinstance(message, str) for message in state.get("logs", [])):
            raise ValueError("组件日志格式无效")

    def invoke(self, ident, action, value=None):
        if not isinstance(ident, str) or not isinstance(action, str):
            raise ValueError("组件操作无效")
        provider = self.providers.get(ident)
        if provider is None or action not in provider["actions"]:
            raise ValueError("找不到组件操作")
        state = provider["snapshot"]()
        control = next((a for a in state.get("actions", []) if a["id"] == action), None)
        if control is None or not control.get("enabled", True):
            raise ValueError("当前状态不允许此操作")
        if control.get("input") in ("choice", "choice_repeat"):
            choice=value
            if control['input']=='choice_repeat' and isinstance(value,dict):
                if (set(value)!={'id','maximum'} or type(value['maximum']) is not int
                        or not 1<=value['maximum']<=1000000
                        or value['id'] not in state.get('repeat_choices',[state.get('repeat_choice')])):
                    raise ValueError('请选择完整循环，并设置1～1000000的整数执行次数')
                choice=value['id']
            if choice not in [row["id"] for row in state.get("choices", [])]:
                raise ValueError("请选择有效选项")
        result = provider["actions"][action](value)
        if isinstance(result, dict) and "ok" in result:
            if not result["ok"]:
                raise ValueError(result["error"])
            return result.get("data")
        return result
