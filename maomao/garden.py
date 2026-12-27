"""One timed garden inspection through the calibrated background menus."""
import logging
import re
import time

from .actions.background import BackgroundMovement, MovementKeysBusy, MovementPositionUnknown
from .chat.native import SnapshotChanged
from .dialog import DialogClient
from .guard.native import LocationReader
from .menu_pointer import MODAL_STACK
from .windows.desktop import Cancelled, Changed
from .windows.keyboard import virtual_key


SEEDS = (
    '1000楓葉點卷', '咒文的痕跡', '永不熄滅的火焰碎片', '吞噬?化核心', '天天都有紅包',
    '機器人的燈泡', '星星碎片', '太初之精髓', '夢之石頭', '覺醒的輪迴星火',
)
SYSTEM_IDS = (1, 22, 5, 2, 3, 6, 7, 18, 16, 19, 4, 13, 9, 129, 10, 12, 15)
MAIN = '雲遊花園 - 仙草種植'
POTS = '★ 我的花園 ★'
NO_SEEDS = '你沒有種子，先去購買一些吧！'
PLANT_SEEDS = '一鍵種菜 - 選擇要種下的種子'
BULK = ((999001, '一鍵種菜（全部空盆）'), (999002, '一鍵澆水（全部可澆水作物）'),
        (999004, '一鍵收菜（全部成熟作物）'))
EMPTY = '[這是一個空的花盆，點選栽種]'
MATURITY_BUFFER = 60


def validate(document):
    if not isinstance(document, dict) or document.get('version') != 1:
        raise ValueError('种菜配置版本无效')
    seed = document.get('seed_id')
    if seed is not None and (type(seed) is not int or not 0 <= seed < len(SEEDS)):
        raise ValueError('种子编号无效')
    return dict(version=1, seed_id=seed)


class GardenReader(DialogClient, LocationReader):
    pass


class GardenShortcut(BackgroundMovement):
    # Closing the garden clears focus, but the global shortcut still works.
    allow_no_focus = True
    scans = {0xC0: 0x29}
    direction_keys = ()
    poll_branches = ()


def observe(reader, *, after=None, timeout=5):
    previous, closed_since = None, None
    last_error = None
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        reader.checkpoint()
        try:
            state = reader.read_buttons()
        except SnapshotChanged as error:
            last_error = error
            previous = None
            if not reader.qword(reader.base + MODAL_STACK):
                if closed_since is None:
                    closed_since = time.monotonic()
                elif time.monotonic() - closed_since >= .75:
                    return None
            else:
                closed_since = None
        else:
            last_error = None
            closed_since = None
            menu = state['menu']
            if state == previous and (after is None or (menu['text'], menu['options'], menu['dialog_type']) !=
                                      (after['text'], after['options'], after['dialog_type'])):
                return state
            previous = state
        if reader.stop.wait(.08):
            raise Cancelled()
    reason = str(last_error) if last_error is not None else '对话快照未稳定或仍为提交前的内容'
    raise TimeoutError(f'未确认游戏对话已切换或关闭，已停止；最后读取原因：{reason}') from last_error


def require_page(state, kind, text, *, feature='种菜'):
    if state is None or state['menu']['dialog_type'] != kind or text not in state['menu']['text']:
        raise Changed(f'未确认{feature}对话「{text}」')
    return state


def choose(reader, state, number, label=None, *, quantity=None, timeout=5):
    targets = [row['index'] for row in state['buttons'] if row['id'] == number and row['enabled']
               and (label is None or label in row['label'])]
    if len(targets) != 1 or not state['confirmable']:
        raise Changed(f'游戏选项 {number} 未确认或不可提交')
    reader.submit_button(state, targets[0], quantity=quantity)
    return observe(reader, after=state['menu'], timeout=timeout)


def require_map(reader, expected, action):
    deadline = time.monotonic() + 3
    while True:
        try:
            current = reader.position()['map_id']
        except SnapshotChanged as error:
            if time.monotonic() >= deadline:
                raise Changed(f'{action}未确认地图：{error}') from error
            if reader.stop.wait(.08):
                raise Cancelled()
        else:
            if current != expected:
                raise Changed(f'{action}地图已更换（{expected} → {current}）')
            return


def press_system_shortcut(reader):
    key = virtual_key('`')
    deadline = time.monotonic() + 2
    while True:
        try:
            with GardenShortcut(reader) as keys:
                keys.key(key, True)
                try:
                    reader.stop.wait(.08)
                finally:
                    keys.key(key, False)
        except (MovementPositionUnknown, MovementKeysBusy) as error:
            # This check runs before key-down is published.
            if time.monotonic() >= deadline:
                if isinstance(error, MovementKeysBusy):
                    logging.getLogger(__name__).error('系统菜单快捷键输入诊断：%s', error.diagnostic)
                raise
            if reader.stop.wait(.05):
                raise Cancelled()
        else:
            return


def open_system(reader, state, *, retry_map=None, shortcut=None):
    attempts = 1 if retry_map is None else 4
    for attempt in range(attempts):
        if state is not None:
            break
        if retry_map is not None:
            require_map(reader, retry_map, '打开系统菜单前')
            if reader.qword(reader.base + MODAL_STACK):
                state = observe(reader)
                if state is not None:
                    break
        (shortcut or press_system_shortcut)(reader)
        state = observe(reader)
        if state is None and attempt + 1 < attempts and reader.stop.wait(.35):
            raise Cancelled()
    if state is None:
        raise Changed(f'未确认系統功能图片菜单：按键后未弹出对话（尝试 {attempts} 次）')
    menu = state['menu']
    if menu['dialog_type'] != 6 or menu['options'] != tuple((number, '') for number in SYSTEM_IDS):
        ids = ','.join(str(number) for number, _ in menu['options'])
        raise Changed(f'未确认系統功能图片菜单：实际对话类型 {menu["dialog_type"]}，选项编号 [{ids}]')
    return state


def enter_main(reader, state):
    if state is None:
        state = open_system(reader, state)
        state = require_page(choose(reader, state, 6), 6, '福利中心')
        state = choose(reader, state, 0, '花朵園藝椅子：花壇花園種植')
    return require_page(state, 6, MAIN)


def garden_pots(reader, home):
    state = require_page(choose(reader, home, 0, '照顧花朵'), 6, POTS)
    options = state['menu']['options']
    if options[:len(BULK)] != BULK or len(options) <= len(BULK):
        raise Changed('未确认花园的花盆列表')
    return state, options[len(BULK):]


def seed_stock(state, name, empty):
    require_page(state, 6, PLANT_SEEDS)
    if f'空花盆數量：{empty} 個' not in state['menu']['text'].splitlines():
        raise Changed('种子列表与花盆列表的空盆数量不一致')
    matches = [(number, label) for number, label in state['menu']['options'] if name + '種子' in label]
    if not matches:
        return None, 0
    if len(matches) != 1:
        raise Changed('配置品种在种子列表中不唯一')
    number, label = matches[0]
    name_pattern = re.escape(name)
    stock = re.fullmatch(rf'\[(?:{name_pattern}\s*)?{name_pattern}種子\]\s*數量：\[([0-9]+)\]個', label)
    if number <= 0 or stock is None:
        raise Changed('未确认配置种子的选项编号或库存')
    return number, int(stock[1])


def buy(reader, home, seed_id, name, quantity, report):
    shop = require_page(choose(reader, home, 2, '購買種子'), 6, '以下是您的等級可以購買的種子')
    number = require_page(choose(reader, shop, seed_id, name + '種子'), 4, '請輸入你要購買的數量')
    text = number['menu']['text']
    if name + '種子' not in text or not re.search(r'單價：[0-9]+ 遊戲幣', text):
        raise Changed('种子品种或游戏币单价未确认，未购买')
    report(f'补购 {quantity} 颗「{name}種子」')
    result = choose(reader, number, 1, '确认', quantity=quantity)
    if result is None or result['menu']['dialog_type'] != 0 or result['menu']['text'] != '購買成功！':
        outcome = result['menu']['text'] if result else '对话已关闭'
        raise Changed(f'购买结果未确认，已停止：{outcome}')
    return enter_main(reader, choose(reader, result, 1, '确认'))


def plant(reader, state, number, name, empty, stock):
    amount = require_page(choose(reader, state, number, name + '種子'), 4, '請輸入要種植的數量')
    lines = amount['menu']['text'].splitlines()
    if (f'空花盆：{empty} 個' not in lines or f'該種子數量：{stock} 個' not in lines
            or f'最多可種：{empty} 個' not in lines or amount.get('numeric', {}).get('maximum') != empty):
        raise Changed('种植数量页的库存或空盆数量已变化')
    confirm = require_page(choose(reader, amount, 1, '确认', quantity=empty), 1, '確認一鍵種菜？')
    lines = confirm['menu']['text'].splitlines()
    if name not in lines or f'數量：{empty} 個' not in lines or f'將種入 {empty} 個空花盆' not in lines:
        raise Changed('种植确认页的品种或数量不符')
    result = require_page(choose(reader, confirm, 6, '是'), 0, '一鍵種菜完成！')
    lines = result['menu']['text'].splitlines()
    if name not in lines or f'成功種植：{empty} 個花盆' not in lines:
        raise Changed('种植结果的品种或数量不符')
    return enter_main(reader, choose(reader, result, 1, '确认'))


def finish(reader, state, pots, message):
    reader.dismiss_list(state)
    if observe(reader, after=state['menu']) is not None:
        raise Changed('花园对话未确认关闭')
    remaining = []
    for _, label in pots:
        if label.endswith('作物已經成熟'):
            remaining.append(0)
            continue
        match = re.fullmatch(r'\[[^\]]+\]\s*剩餘\s+([0-9]{1,3})天([0-9]{1,2})小時([0-9]{1,2})分(?:\s*\[[^\]]+\])*', label)
        if not match:
            raise Changed('花盆的成熟时间未确认，无法定时')
        days, hours, minutes = map(int, match.groups())
        if hours >= 24 or minutes >= 60:
            raise Changed('花盆的剩余时间格式无效')
        remaining.append(((days * 24 + hours) * 60 + minutes) * 60)
    return message, min(remaining) + MATURITY_BUFFER


def run(game_exe, seed_id, stop, report, *, expected_character=None):
    reader = GardenReader(game_exe, stop)
    try:
        character = reader.process_identity, reader.character_name()
        if expected_character is not None and character != expected_character:
            raise Changed('游戏进程或角色已更换，自动种菜已停止')
        home = enter_main(reader, observe(reader))
        report('已进入种菜主界面')
        state, pots = garden_pots(reader, home)
        mature = sum(label.endswith('作物已經成熟') for _, label in pots)
        if mature:
            prompt = require_page(choose(reader, state, 999004, '一鍵收菜'), 1, '一鍵收菜將採摘')
            result = require_page(choose(reader, prompt, 6, '是'), 0, '一鍵收菜完成！')
            report(result['menu']['text'])
            home = enter_main(reader, choose(reader, result, 1, '确认'))
            state, pots = garden_pots(reader, home)

        empty = sum(label == EMPTY for _, label in pots)
        if not empty:
            return (*finish(reader, state, pots, '等待作物成熟'), character)
        name = SEEDS[seed_id]
        planting = choose(reader, state, 999001, '一鍵種菜')
        if planting and planting['menu']['dialog_type'] == 0 and planting['menu']['text'] == NO_SEEDS:
            stock = 0
            home = enter_main(reader, choose(reader, planting, 1, '确认'))
        else:
            number, stock = seed_stock(planting, name, empty)
            if stock < empty:
                reader.dismiss_list(planting)
                home = enter_main(reader, observe(reader, after=planting['menu']))

        if stock < empty:
            home = buy(reader, home, seed_id, name, empty - stock, report)
            state, pots = garden_pots(reader, home)
            empty = sum(label == EMPTY for _, label in pots)
            if not empty:
                return (*finish(reader, state, pots, '补购后已无空盆，等待作物成熟'), character)
            planting = choose(reader, state, 999001, '一鍵種菜')
            number, stock = seed_stock(planting, name, empty)
            if stock < empty:
                raise Changed('补购后配置种子仍不足，已停止')
        home = plant(reader, planting, number, name, empty, stock)
        state, pots = garden_pots(reader, home)
        return (*finish(reader, state, pots, f'已种植 {empty} 盆「{name}」'), character)
    finally:
        reader.close()
