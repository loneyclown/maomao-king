"""Party scripts use the existing serial worker and dashboard controls."""
from .escape import SCRIPT_ID
from .escape_map2 import SCRIPT_ID as MAP2_SCRIPT
from .escape_map3 import SCRIPT_ID as MAP3_SCRIPT
from .escape_map4 import SCRIPT_ID as MAP4_SCRIPT
from .escape_map5 import SCRIPT_ID as MAP5_SCRIPT
from .escape_circuit import SCRIPT_ID as CIRCUIT_SCRIPT
from .moo_map1 import SCRIPT_ID as MOO_SCRIPT
from .moo_map2 import SCRIPT_ID as MOO_MAP2_SCRIPT
from .moo_map3 import SCRIPT_ID as MOO_MAP3_SCRIPT
from .moo_circuit import SCRIPT_ID as MOO_CIRCUIT_SCRIPT
from .moo_direct_circuit import SCRIPT_ID as MOO_DIRECT_SCRIPT, LABEL as MOO_DIRECT_LABEL
from .pirate_routes import choices as pirate_choices
from .pirate_circuit import SCRIPT_ID as PIRATE_CIRCUIT_SCRIPT, LABEL as PIRATE_CIRCUIT_LABEL
from .dragon_rider import SCRIPT_ID as DRAGON_RIDER_SCRIPT, LABEL as DRAGON_RIDER_LABEL


def circuit_choices():
    return [dict(id=CIRCUIT_SCRIPT,label='逃脱 · 完整循环'),
            dict(id=MOO_CIRCUIT_SCRIPT,label='姆嗚 · 完整循环',description='组队大厅进入 → 地图1飞行过门 → 地图2三座雕像拾取后走下平台过门 → 地图3持续F1至返回大厅'),
            dict(id=MOO_DIRECT_SCRIPT,label=MOO_DIRECT_LABEL,description='后台执行，可从大厅或当前姆嗚关卡开始。背包已备好道具：地图1飞行过门 → 地图2直接走到光门 → 地图3持续F1至回大厅'),
            dict(id=PIRATE_CIRCUIT_SCRIPT,label=PIRATE_CIRCUIT_LABEL,description='组队大厅 → 拉克里斯进入海盗船 → 依次通过地图1～6 → 返回组队大厅计1次'),
            dict(id=DRAGON_RIDER_SCRIPT,label=DRAGON_RIDER_LABEL,description='组队大厅 → 完成地图1～5 → 领取奖励 → 返回组队大厅计1次')]


CIRCUIT_IDS = tuple(row['id'] for row in circuit_choices())


def choices():
    return circuit_choices() + [
            dict(id=SCRIPT_ID,label='逃脱 · 地图1'),dict(id=MAP2_SCRIPT,label='逃脱 · 地图2'),
            dict(id=MAP3_SCRIPT,label='逃脱 · 地图3'),dict(id=MAP4_SCRIPT,label='逃脱 · 地图4'),
            dict(id=MAP5_SCRIPT,label='逃脱 · 地图5'),
            dict(id=MOO_SCRIPT,label='姆嗚 · 地图1',description='确认飞行背包 → 向上飞至Y≤-1000 → 向右飞至光门(6387,65)上方 → 取消飞行并落到平台Y≈72 → 左右微调并点按上过门'),
            dict(id=MOO_MAP2_SCRIPT,label='姆嗚 · 地图2（三座雕像）',description='右跳抓绳上平台 → 依次到三座雕像 → 点击至出现掉落物 → 左右走动按Z拾取，全部消失后换下一座，走下平台进光圈'),
            dict(id=MOO_MAP3_SCRIPT,label='姆嗚 · 地图3',description='间歇F1全屏攻击，连续确认回到组队大厅后停止')] + pirate_choices()


def register_widgets(registry, service, bridge, *, listed=True):
    def snapshot():
        state = service.status()
        options = choices()
        script_id = state['script']['id'] if state['script'] else None
        own = any(row['id'] == script_id for row in options)
        circuit = script_id in CIRCUIT_IDS
        return dict(message=state['message'] if own else '完整循环从组队大厅开始；单张地图可独立测试',
                    active=state['active'] and own, logs=state['logs'] if own else [],
                    dragon_resume=state.get('dragon_resume'),
                    choices=options,
                    current_choice=state['script']['id'] if own and state['active'] else None,
                    repeat_choice=CIRCUIT_SCRIPT,
                    repeat_choices=list(CIRCUIT_IDS),
                    metrics=[dict(label='已完成完整流程',value=state.get('rounds',0),unit='次'),
                             dict(label='目标次数',value=state['script']['maximum'],unit='次')] if circuit else [],
                    actions=[dict(id='start', label='启动（3秒后）', input='choice_repeat', enabled=not state['active']),
                             dict(id='stop', label='停止组队脚本', enabled=state['active'] and own),
                             dict(id='manage',label='打开组队页面')])
    def start(value):
        if isinstance(value, dict):
            return bridge.run_escape(value['id'],maximum=value['maximum'])
        return bridge.run_escape(value)
    registry.register('automation.party', '组队脚本', snapshot,
                      dict(start=start, stop=lambda _: service.stop(), manage=lambda _: bridge.open_party()),
                      sizes=('2x2', '4x2', '2x4', '4x4'), listed=listed)
