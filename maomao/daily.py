"""Run the daily item hand-in loop through verified NPC dialogs."""
import re
import time

from .chat.native import SnapshotChanged
from .garden import GardenReader, SYSTEM_IDS, choose, observe, open_system, require_map
from .windows.desktop import Cancelled, Changed


SCRIPT_ID = 'daily/ring'
HEART_DEMONS_SCRIPT_ID = 'daily/heart-demons'
HEART_DEMONS = ((0, '合體境'), (1, '仙帝境'), (2, '神尊境'), (3, '永恆境'))
TOWN_MAP = 410004100
DAILY_MENU = '日常任務'
SYSTEM_OPTIONS = tuple((number, '') for number in SYSTEM_IDS)
INTRO = '日常任務 - 每日任務10環'
SUCCESS = '恭喜你任務完成，獲得豐厚獎勵！'
BONUS_SUCCESS = SUCCESS + '\n完成6次額外獲得1個\n特別復仇石\n！'
TASK = re.compile(
    r'>>> 正在進行第\s*([0-9]+)\s*環任務： .*?目標：收集\s*(.+?)\s+([0-9]+)\s*個。 '
    r'進度：目前擁有\s*(.+?)\s+([0-9]+)\s*個。?'
)


def validate_heart_demons(document):
    if not isinstance(document, dict) or document.get('version') != 1:
        raise ValueError('心魔配置版本无效')
    selected = document.get('selected')
    valid_ids = {number for number, _ in HEART_DEMONS}
    if (not isinstance(selected, list)
            or any(type(number) is not int or number not in valid_ids for number in selected)
            or len(set(selected)) != len(selected)):
        raise ValueError('心魔选择无效')
    return dict(version=1, selected=sorted(selected))


def wait_for_map(reader, matches, failure):
    deadline = time.monotonic() + 15
    previous = None
    while time.monotonic() < deadline:
        try:
            current = reader.position()['map_id']
        except SnapshotChanged:
            previous = None
        else:
            if matches(current):
                if current == previous:
                    return current
                previous = current
            else:
                previous = None
        if reader.stop.wait(.12):
            raise Cancelled()
    raise TimeoutError(failure)


def return_to_town(reader, *, origin=None):
    """Return to Valora through the verified system menu using background input."""
    if origin is None:
        origin = wait_for_map(reader, lambda _: True, '未确认当前地图，无法回城')
    else:
        require_map(reader, origin, '准备回城')
    if origin == TOWN_MAP:
        return TOWN_MAP
    system = open_system(reader, None, retry_map=origin)
    require_map(reader, origin, '提交回城选项前')
    if choose(reader, system, 1) is not None:
        raise Changed('回城后出现额外对话')
    return wait_for_map(reader, lambda current: current == TOWN_MAP, '未确认返回主城')


def is_cultivation_menu(state):
    return (state is not None and state['menu']['dialog_type'] == 6
            and state['menu']['text'].startswith('魔法之書\n'))


def heart_demon_menu(reader, state, origin):
    if state is None or state['menu']['options'] == SYSTEM_OPTIONS:
        state = choose(reader, open_system(reader, state, retry_map=origin), 22)
    if is_cultivation_menu(state):
        state = choose(reader, state, 116, '我要挑戰心魔')
    if (state is None or state['menu']['dialog_type'] != 6
            or not state['menu']['text'].startswith('<Boss：心魔>\n')):
        raise Changed('未确认心魔选择界面')
    return state


def run_heart_demons(game_exe, selected, stop, report, completed):
    reader = GardenReader(game_exe, stop)
    try:
        state = observe(reader)
        origin = wait_for_map(reader, lambda _: True, '未确认挑战前的地图')
        total = 0
        names = dict(HEART_DEMONS)
        for number in selected:
            name = names[number]
            previous_remaining = None
            while True:
                state = heart_demon_menu(reader, state, origin)
                label = f'<心魔[{name}]>'
                require_map(reader, origin, '提交心魔选项前')
                matching = [re.fullmatch(rf'{re.escape(label)}\s*<剩餘([0-9]+)次>\s*<需要境界[0-9]+以上>', text)
                            for option_id, text in state['menu']['options'] if option_id == number]
                if len(matching) != 1 or matching[0] is None:
                    raise Changed(f'未确认「{name}」的挑战选项和次数')
                remaining = int(matching[0][1])
                if previous_remaining is not None and remaining >= previous_remaining:
                    raise Changed(f'「{name}」回城后剩余次数未减少，已停止')
                if remaining == 0:
                    report(f'「{name}」今日次数已用完')
                    break
                previous_remaining = remaining
                report(f'「{name}」剩余 {remaining} 次，进入挑战')
                if choose(reader, state, number, label) is not None:
                    raise Changed(f'「{name}」进入后出现额外对话')
                challenge = wait_for_map(reader, lambda current: current != origin,
                                         f'「{name}」未确认进入挑战地图')
                report(f'「{name}」已进入地图 {challenge}，正在回主城')
                origin = return_to_town(reader, origin=challenge)
                state = None
                total += 1
                completed(total)
                report(f'「{name}」已回城，累计完成 {total} 次')
        if state is not None:
            reader.dismiss_list(state)
            state = observe(reader, after=state['menu'])
            if is_cultivation_menu(state):
                reader.dismiss_list(state)
                state = observe(reader, after=state['menu'])
            if state is not None:
                raise Changed('未确认心魔选择界面已关闭')
        return f'心魔流程结束，本次完成 {total} 次'
    finally:
        reader.close()


def count(text, pattern):
    values = re.findall(pattern, text)
    if len(values) != 1:
        raise Changed('跑环剩余次数未确认，已停止')
    return int(values[0])


def accept_counts(state):
    if state is None or state['menu']['dialog_type'] != 1:
        raise Changed('未确认跑环接任务对话')
    text = state['menu']['text']
    if not text.startswith(INTRO + '\n') or not text.endswith('是否接任務？'):
        raise Changed('未确认跑环接任务对话')
    return (count(text, r'(?m)^您今日可完成次數：\s*([0-9]+) 次$'),
            count(text, r'(?m)^您今日可重置次數：\s*([0-9]+) 次$'))


def read_task(state):
    if state is None or state['menu']['dialog_type'] != 6:
        raise Changed('跑环任务页未确认，已停止')
    menu = state['menu']
    matched = TASK.fullmatch(' '.join(menu['text'].split()))
    if not matched:
        raise Changed('跑环任务的需求量或持有量未确认，已停止')
    ring, item, required, owned_item, owned = matched.groups()
    if item != owned_item or int(required) == 0 or int(ring) == 0:
        raise Changed('跑环目标和持有物品不一致，已停止')
    options = dict(menu['options'])
    if len(options) != len(menu['options']) or 0 not in options or 1 not in options:
        raise Changed('跑环重置或完成选项未确认，已停止')
    resets = count(options[0], r'^2[.]重置任務\s+可重置次數：\s*([0-9]+) 次$')
    remaining = count(options[1], r'^3[.]完成任務\s+可完成次數：\s*([0-9]+) 次$')
    return int(ring), item, int(required), int(owned), remaining, resets


def is_daily_menu(state):
    return (state is not None and state['menu']['dialog_type'] == 6
            and DAILY_MENU in map(str.strip, state['menu']['text'].splitlines())
            and any(number == 0 and '環球跑環' in label for number, label in state['menu']['options']))


def finish(reader, state, completed, reason):
    if state is not None:
        if state['menu']['dialog_type'] == 1:
            state = choose(reader, state, 7, '否')
        else:
            reader.dismiss_list(state)
            state = observe(reader, after=state['menu'])
    if is_daily_menu(state):
        reader.dismiss_list(state)
        state = observe(reader, after=state['menu'])
    if state is not None:
        raise Changed(f'{reason}，未确认跑环对话已关闭')
    return completed, reason


def run_tasks(reader, state, report):
    completed = 0
    if (state is not None and state['menu']['dialog_type'] == 0
            and state['menu']['text'] in (SUCCESS, BONUS_SUCCESS)):
        state = choose(reader, state, 1, '确认')
        if state is None:
            return completed, '已确认跑环奖励，对话已关闭'
    if state is not None and state['menu']['dialog_type'] == 1:
        remaining, resets = accept_counts(state)
        if not remaining:
            return finish(reader, state, completed, '今日可完成次数已用完')
        state = choose(reader, state, 6, '是')
        if read_task(state)[4:] != (remaining, resets):
            raise Changed('接任务后的剩余次数不一致，已停止')
    while True:
        ring, item, required, owned, remaining, resets = read_task(state)
        detail = f'第 {ring} 环「{item}」持有 {owned}／需要 {required}'
        if not remaining:
            return finish(reader, state, completed, '今日可完成次数已用完')
        if owned < required:
            if not resets:
                return finish(reader, state, completed, f'{detail}，重置次数已用完')
            report(f'{detail}，重置任务（当前剩余 {resets} 次）')
            state = choose(reader, state, 0, '重置任務')
            if (state is not None and state['menu']['dialog_type'] == 1
                    and state['menu']['text'] in ('是否重置任務？', '確定要重置任務嗎？')):
                state = choose(reader, state, 6, '是')
            if state is not None and state['menu']['dialog_type'] == 1:
                if accept_counts(state) != (remaining, resets - 1):
                    raise Changed('重置后的剩余次数不符，已停止')
                state = choose(reader, state, 6, '是')
            next_ring, _, _, _, next_remaining, next_resets = read_task(state)
            if (next_ring, next_remaining, next_resets) != (ring, remaining, resets - 1):
                raise Changed('重置后的环数或剩余次数不符，已停止')
            continue
        report(f'{detail}，提交完成任务')
        success = choose(reader, state, 1, '完成任務')
        if (success is None or success['menu']['dialog_type'] != 0
                or success['menu']['text'] not in (SUCCESS, BONUS_SUCCESS)):
            raise Changed('跑环提交后未确认完成提示，已停止')
        completed += 1
        report(f'第 {ring} 环已完成')
        state = choose(reader, success, 1, '确认')
        if state is None and remaining == 1:
            return completed, '今日可完成次数已用完'
        if accept_counts(state) != (remaining - 1, resets):
            raise Changed('完成后的剩余次数不符，已停止')
        if remaining == 1:
            return finish(reader, state, completed, '今日可完成次数已用完')
        state = choose(reader, state, 6, '是')
        next_ring, _, _, _, next_remaining, next_resets = read_task(state)
        if (next_ring, next_remaining, next_resets) != (ring + 1, remaining - 1, resets):
            raise Changed('接下一环后的环数或剩余次数不符，已停止')


def run(game_exe, stop, report):
    reader = GardenReader(game_exe, stop)
    try:
        state = observe(reader)
        if state is None or state['menu']['options'] == SYSTEM_OPTIONS:
            report('正在打开系统菜单和日常任务')
            state = choose(reader, open_system(reader, state), 9)
        if is_daily_menu(state):
            state = choose(reader, state, 0, '環球跑環')
        return run_tasks(reader, state, report)
    finally:
        reader.close()
