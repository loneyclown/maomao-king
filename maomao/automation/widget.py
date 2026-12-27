"""Automation's optional dashboard provider."""
from math import ceil
import time

from ..party.widget import circuit_choices, CIRCUIT_IDS, CIRCUIT_SCRIPT
from ..trade.circuit import BUILTIN_ID
from ..garden import SEEDS
from .. import farming
from ..widgets import BOUNTY_WIDGET, COMPACT_SIZES, FARMING_WIDGET, GARDEN_WIDGET, MYSTERY_SHOP_WIDGET
from .service import selected_match_ids


def register_farming(registry, service, game_exe):
    def countdown(deadline, now):
        minutes, seconds = divmod(max(0, ceil(deadline - now)), 60)
        return f'{minutes:02d}:{seconds:02d}'

    def snapshot():
        state = service.farming_status()
        active = state['active']
        timers = state['timers']
        metrics = []
        if timers:
            now = time.monotonic()
            buff_until = timers['buff_until']
            buff_status = timers['buff_status']
            attack_at = timers['attack_at']
            metrics = [dict(label='F1', value=countdown(attack_at, now) if attack_at > now else '待发送'),
                       dict(label='轮回', value=countdown(buff_until, now) if buff_until is not None
                            and buff_status == '生效中' else buff_status)]
        return dict(active=active, lock_map=state.get('lock_map', False),
                    message='' if timers else state['message'], metrics=metrics, logs=state['logs'],
                    actions=[dict(id='start', label='启动', enabled=not active, hide_when_disabled=True),
                             dict(id='stop', label='停止', enabled=active, hide_when_disabled=True)])

    registry.register(FARMING_WIDGET, farming.LABEL, snapshot,
                      dict(start=lambda value: service.start_farming(game_exe(), lock_map=False if value is None else value),
                           stop=lambda _: service.stop_farming()),
                      sizes=('1x1',))


def register_garden(registry, service, bridge):
    def snapshot():
        state = service.garden_status()
        seed = state['seed_id']
        return dict(active=state['active'], logs=state['logs'],
                    message=state['message'] if seed is not None else '请先在「种菜」配置页选择种子',
                    metrics=[dict(label='种子', value=SEEDS[seed] if seed is not None else '未配置'),
                             dict(label='下次收菜巡检', value=state['next_run'] or '—')],
                    actions=[dict(id='start', label='启动种菜', enabled=state['can_start'] and seed is not None,
                                  hide_when_disabled=state['active']),
                             dict(id='stop', label='停止种菜', enabled=state['active'], hide_when_disabled=True)])
    registry.register(GARDEN_WIDGET, '种菜', snapshot,
                      dict(start=lambda _: bridge.start_garden(), stop=lambda _: service.stop_garden()),
                      sizes=COMPACT_SIZES)


def register_mystery_shop(registry, bridge):
    def snapshot():
        state = bridge._mystery_shop_status()
        return dict(active=state['active'], message=state['message'], logs=state['logs'],
                    metrics=[dict(label='已监听商品', value=state['watched_count'], unit='个'),
                             dict(label='下次购买（预计）', value=state['next_purchase'] or '—')],
                    actions=[dict(id='start', label='开始监听', enabled=not state['active'], hide_when_disabled=True),
                             dict(id='stop', label='停止监听', enabled=state['active'], hide_when_disabled=True)])
    registry.register(MYSTERY_SHOP_WIDGET, '神秘商店', snapshot,
                      dict(start=lambda _: bridge.start_mystery_shop(), stop=lambda _: bridge.stop_mystery_shop()),
                      sizes=COMPACT_SIZES)


def register_bounty(registry, service, chat, game_exe):
    def snapshot():
        state = service.bounty_status()
        active = state['active']
        message = state['message']
        if active and not chat.status()['active']:
            message += ' · 聊天读取未运行'
        return dict(active=active, message=message, logs=state['logs'],
                    metrics=[dict(label='公告下次刷新', value=state['next_refresh'] or '—')],
                    actions=[dict(id='start', label='开始监听', enabled=not active, hide_when_disabled=True),
                             dict(id='stop', label='停止监听', enabled=active, hide_when_disabled=True)])

    def start(_):
        chat.start()
        service.start_bounty(game_exe())

    registry.register(BOUNTY_WIDGET, '赏金 BOSS', snapshot,
                      dict(start=start, stop=lambda _: service.stop_bounty()), sizes=COMPACT_SIZES)


def register_widgets(registry, service, bridge):
    def snapshot():
        state = service.status()
        scripts = service.load()["document"]["scripts"]
        presets = service.attributes.load()["document"]["presets"] if any(selected_match_ids(s) for s in scripts) else []
        rule_names = {preset["id"]: preset["name"] for preset in presets}
        choices = [dict(id=s["id"], label=s["name"], group="洗属性",
                        match_label="、".join(rule_names.get(key, "未配置") for key in selected_match_ids(s)) or "未配置")
                   for s in scripts]
        choices += [dict(id="trade/" + p["id"], label=p["name"], group="跑商")
                    for p in service.trade.catalog()]
        choices += [dict(choice, group="组队", manage_label="打开组队页面") for choice in circuit_choices()]
        choices.append(dict(id="chaos/memory",label="强混三次 · 内存版",group="强化"))
        choices.append(dict(id="chaos/three",label="强混三次 · 旧版",group="强化"))
        choices.append(dict(id='familiar/cards',label='开卡遇特殊即停',group="怪怪"))
        script = state["script"]
        listener = bool(state.get('listener_kind'))
        active = state['active'] and not listener
        rounds = 0 if listener else state['rounds']
        message = state['message']
        if listener:
            script = None
            message = '暂无运行中的脚本'
        cube_resume = state.get('cube_resume')
        metrics = [dict(label="当前脚本", value=script["name"] if script else "无"),
                   dict(label="已完成", value=rounds*10 if script and script.get("type")=="怪怪" else rounds, unit="张" if script and script.get("type")=="怪怪" else "次" if script and script.get("type")=="组队" else "趟" if script and script.get("type") == "跑商" else "轮")]
        if script and script.get("id") == "trade/"+BUILTIN_ID and script.get("maximum") is not None:
            metrics[1] = dict(label="本批已完成", value=f"{script.get('settled_rounds', 0)}/{script['maximum']}", unit="轮")
        elif script and script.get('type') == '怪怪方块':
            metrics[1] = dict(label='方块库存', value=script.get('cube_stock', '—'), unit='个')
            metrics.append(dict(label='本批还可用', value=script.get('cube_available', '—'), unit='个'))
        elif script and script.get("maximum") is not None:
            metrics.append(dict(label="目标数量", value=script["maximum"], unit="张" if script.get('type')=='怪怪' else "次" if script.get('type')=='组队' else "轮"))
        if script and script.get("type") == "跑商":
            cash = script.get("book_cash")
            metrics.append(dict(label="账面余额", value=f"{cash:,}" if cash is not None else "—",
                                unit="金币" if cash is not None else ""))
        repeat_choices = [choice["id"] for choice in choices
                          if choice["id"] in CIRCUIT_IDS or choice["id"] == "trade/"+BUILTIN_ID]
        return dict(message=message, active=active, logs=state["logs"], daily_logs=state.get("daily_logs", []), choices=choices,
                    metrics=metrics, repeat_choice=CIRCUIT_SCRIPT,
                    repeat_choices=repeat_choices,
                    current_choice=script["id"] if active and script else None,
                    actions=[dict(id="resume_dragon", label="继续御龙魔", enabled=bool(state.get("dragon_resume")), hide_when_disabled=True),
                             dict(id='resume_cube', label=f"恢复洗怪怪（还可用 {cube_resume['available']} 个）" if cube_resume else '恢复洗怪怪',
                                  enabled=bool(cube_resume), hide_when_disabled=True),
                             dict(id="start", label="启动（3 秒后）", input="choice_repeat", enabled=not state["active"] and bool(choices), hide_when_disabled=True),
                             dict(id="stop", label="停止脚本", enabled=active, hide_when_disabled=True),
                             dict(id="manage", label="打开模块页面", input="choice", enabled=bool(choices))])
    def start(value):
        if isinstance(value, dict):
            if value['id'] == "trade/"+BUILTIN_ID:
                return service.start_script(value['id'],maximum=value['maximum'])
            return bridge.run_escape(value['id'],maximum=value['maximum'])
        if value.startswith('party/'):
            return bridge.run_escape(value)
        if value=='chaos/three':
            return bridge.run_chaos(False)
        if value=='chaos/memory':
            return bridge.run_chaos()
        return bridge.run_familiar() if value=='familiar/cards' else service.start_script(value)
    registry.register("automation.runner", "当前任务", snapshot, dict(
        start=start,
        resume_dragon=lambda _: bridge.party_resume_dragon(),
        resume_cube=lambda _: service.resume_cube(),
        stop=lambda _: service.stop_runner(),
        manage=lambda value: bridge.open_chaos() if value in ("chaos/three","chaos/memory") else bridge.open_party() if value.startswith('party/') else bridge.open_familiar() if value=='familiar/cards' else bridge.open_trade() if value.startswith("trade/") else bridge.open_attributes()),
        sizes=("4x2", "4x4"))
