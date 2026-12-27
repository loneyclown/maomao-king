"""强混升级、两层属性判断和还原。"""
import time
from pathlib import Path

import numpy as np
from PIL import Image

from ..chat.native import SnapshotChanged
from ..menu_pointer import select_option
from ..trade.vision import find_feature
from ..windows.desktop import Changed
from .native import parse_home


STATS = ("力量", "敏捷", "智力", "运气", "物理攻击", "魔法攻击")
ROUNDS = 3
MAX_GAIN = 18
DEFAULT_MAX_ROUNDS = 100


def validate_chaos_upgrade(script):
    max_rounds = script.get("max_rounds", DEFAULT_MAX_ROUNDS)
    if type(max_rounds) is not int or max_rounds < 1:
        raise ValueError("强混最大重刷轮数须为正整数")
    for key in ("allow_attack_swap", "allow_stat_swap", "allow_cumulative"):
        if type(script.get(key, False)) is not bool:
            raise ValueError(f"强混 {key} 须为布尔值")
    minimums = script.get("minimums")
    if not isinstance(minimums, dict) or minimums.keys() != {"single", "total"}:
        raise ValueError("强混 minimums 必须包含 single 和 total")
    for group, limit in (("single", MAX_GAIN), ("total", MAX_GAIN * ROUNDS)):
        values = minimums[group]
        if (not isinstance(values, dict) or values.keys() != set(STATS)
                or any(type(value) is not int or not 0 <= value <= limit for value in values.values())):
            raise ValueError(f"强混 minimums.{group} 必须填写六项属性，值为 0～{limit} 的整数")


def format_stats(values):
    return " ".join(f"{name} {value}" for name, value in zip(STATS, values))


def meets_minimums(values, minimums, allow_attack_swap, allow_stat_swap):
    if allow_stat_swap:
        values = (*sorted(values[:-2]), *values[-2:])
        minimums = (*sorted(minimums[:-2]), *minimums[-2:])
    if allow_attack_swap:
        values = (*values[:-2], *sorted(values[-2:]))
        minimums = (*minimums[:-2], *sorted(minimums[-2:]))
    return all(value >= target for value, target in zip(values, minimums))


class ChaosUpgrade:
    def __init__(self, desktop, executor, config, reader, report, progress, clock=time.monotonic):
        self.d = desktop
        self.executor, self.script, self.reader = executor, config, reader
        self.report, self.progress, self.clock = report, progress, clock
        self.equipment = None
        self._prepared_dialog = None
        self._submitted = None
        self.load_templates()

    def load_templates(self):
        self.templates = {}
        for name in ('home_npc', 'popup_npc', 'ask', 'reset_ask', 'yes', 'yes_focused'):
            with Image.open(Path(__file__).parent / 'assets' / f'{name}.png') as image:
                self.templates[name] = np.asarray(image.convert('RGB'))

    def status(self, text):
        self.report("强混 · " + text)

    def check(self):
        self.executor.check()
        frame = self.executor.frame
        if frame.identity != self.executor.expected:
            raise Changed("强混游戏窗口已更换")
        if self.reader.process_identity != frame.identity[1:]:
            raise Changed("强混内存与游戏进程不一致")

    def home(self, menu):
        reading = parse_home(menu['text'])
        if reading is None:
            return None
        if self.equipment is None:
            self.equipment = reading['equipment']
        if reading['equipment'] != self.equipment:
            raise Changed("强混第一格装备已变化，停止任务")
        targets = []
        for number, marker in ((1, '強混'), (2, '還原')):
            matches = [index for index, (option_id, label) in enumerate(menu['options'])
                       if option_id == number and marker in label and self.equipment in label]
            if len(matches) != 1:
                raise SnapshotChanged("强混主页选项尚未完整载入")
            targets.append(matches[0])
        return reading['count'], reading['stats'], *targets, reading['stocks']

    def result(self, menu):
        if menu['dialog_type'] != 0 or menu['options']:
            return None
        text = ''.join(menu['text'].split())
        if '失敗了' in text and '祝福卷軸' in text and '裝備沒有損失升級次數' in text:
            return False
        if '恭喜你，強混成功，屬性上漲！' in text:
            return True
        return None

    def observe(self, description, read):
        self.status(f"等待确认{description}")
        deadline = self.clock() + 30
        previous = None
        while self.clock() < deadline:
            self.check()
            try:
                menu = self.reader.read_menu()
                value = None if menu == self._submitted else read(menu)
            except SnapshotChanged:
                previous = None
            else:
                signature = menu['identity'], menu['text'], menu['dialog_type']
                if value is not None and signature != self._prepared_dialog:
                    if self.skip_text(menu):
                        self._prepared_dialog = signature
                    previous = None
                    self.executor.wait(.15)
                    continue
                current = value, menu
                if value is not None and current == previous and self.clock() < deadline:
                    return value, menu
                previous = current
            self.executor.wait(.15)
        raise TimeoutError(f"未能确认强混{description}，已停止")

    def skip_text(self, menu):
        # 内存全文先于逐字动画就绪；复用原NPC名牌点击跳字，不点击选择按钮。
        self.fresh(menu)
        frame = self.d.frame()
        if frame.identity != self.executor.expected:
            raise Changed("强混跳字前游戏窗口已更换")
        self.d.check(frame)
        image = np.asarray(frame.image)
        template = self.templates['home_npc' if menu['options'] else 'popup_npc']
        box = find_feature(image, template, (0, 0, image.shape[1], image.shape[0]), .94, unique=True)
        if not box:
            return False
        self.executor.frame = frame
        self.fresh(menu)
        width, height = frame.image.size
        self.d.click(frame, [box[0]/width, box[1]/height,
                             (box[0]+box[2])/width, (box[1]+box[3])/height])
        self.executor.wait(.25)
        return True

    def fresh(self, menu):
        self.check()
        if self.reader.read_menu() != menu:
            raise SnapshotChanged("强混输入前对话已变化，已停止")

    def key(self, code):
        self.check()
        self.executor.key(code, True)
        try:
            self.executor.wait(.04)
        finally:
            self.executor.key(code, False)

    def enter(self, menu):
        if menu['dialog_type'] == 1:
            raise SnapshotChanged("是非提示须识别并点击“是”，不使用回车")
        if menu == self._submitted:
            raise SnapshotChanged("该强混对话已提交，等待切换，不重复回车")
        self.fresh(menu)
        self._submitted = menu
        self.key(0x0D)
        self.executor.wait(.25)

    def click_yes(self, menu, phase):
        if menu['dialog_type'] != 1 or menu['options'] or menu == self._submitted:
            raise SnapshotChanged("当前不是可提交的是非提示")
        dx, dy = {'ask': (112, 91), 'reset_ask': (142, 84)}[phase]
        deadline, previous = self.clock() + 5, None
        while self.clock() < deadline:
            self.fresh(menu)
            frame = self.d.frame()
            if frame.identity != self.executor.expected:
                raise Changed("强混确认前游戏窗口已更换")
            self.d.check(frame)
            image = np.asarray(frame.image)
            anchor = find_feature(image, self.templates[phase],
                                  (0, 0, image.shape[1], image.shape[0]), .94, unique=True)
            box = None
            if anchor:
                # shortcut: 沿用原提示文字到按钮的校准区域，UI缩放改变时须重采。
                x, y = anchor[0] + dx, anchor[1] + dy
                height, width = self.templates['yes'].shape[:2]
                left, top = max(0, x - 20), max(0, y - 8)
                region = left, top, x + width + 20 - left, y + height + 8 - top
                box = (find_feature(image, self.templates['yes'], region, .94, unique=True)
                       or find_feature(image, self.templates['yes_focused'], region, .94, unique=True))
            current = frame.identity, frame.bounds, box
            if box and current == previous and self.clock() < deadline:
                self.executor.frame = frame
                self.fresh(menu)
                width, height = frame.image.size
                self._submitted = menu
                self.d.click(frame, [box[0]/width, box[1]/height,
                                     (box[0]+box[2])/width, (box[1]+box[3])/height])
                self.executor.wait(.25)
                return
            previous = current
            self.executor.wait(.15)
        raise TimeoutError("未能唯一确认强混“是”按钮，已停止，不改用回车")

    def choose(self, index, menu):
        self.fresh(menu)
        selected = select_option(self.reader, menu, index, self.executor)
        if selected['text'] != menu['text']:
            raise SnapshotChanged("强混选择期间正文已变化，已停止")
        self.executor.wait(.2)
        self.enter(selected)

    def confirm(self, description, phase):
        def prompt(menu):
            text = ''.join(menu['text'].split())
            if menu['options']:
                return None
            if phase == 'reset_done':
                return True if menu['dialog_type'] == 0 and text == '已還原！' else None
            if menu['dialog_type'] != 1:
                return None
            if phase == 'ask':
                return True if all(part in text for part in
                                   ('系統將會自動使用', '祝福卷軸', '是否', '使用強混大師')) else None
            return True if '進行還原' in text else None
        _, menu = self.observe(description, prompt)
        if phase == 'reset_done':
            self.enter(menu)
        else:
            self.click_yes(menu, phase)

    def reset_round(self, index, menu):
        self.choose(index, menu)
        self.confirm("还原提示", "reset_ask")
        self.confirm("还原结果", "reset_done")
        state, context = self.observe("还原后的主页", self.home)
        if state[0] != 0:
            raise RuntimeError("还原后已升级次数未归零，已停止")
        return state, context

    def check_stock(self, stocks, action):
        if len(stocks) != 3:
            raise RuntimeError(f"{action}前无法确认前三种卷轴余量，已停止")
        if min(stocks) < 1:
            raise RuntimeError(f"{action}前卷轴不足（从左到右 {stocks[0]} / {stocks[1]} / {stocks[2]}），已停止")

    def activate(self):
        self.d.activate()

    def run(self):
        self.activate()
        state, context = self.observe("主页和六项属性", self.home)
        if state[0] != 0:
            raise RuntimeError("强混须从已升级次数为 0 的主页启动")
        minimums = self.script["minimums"]
        single_min, total_min = (tuple(minimums[group][name] for name in STATS) for group in ("single", "total"))
        allow_attack_swap = self.script.get("allow_attack_swap", False)
        allow_stat_swap = self.script.get("allow_stat_swap", False)
        allow_cumulative = self.script.get("allow_cumulative", False)
        max_rounds = self.script.get("max_rounds", DEFAULT_MAX_ROUNDS)
        round_number = 1
        self.progress(0)
        while True:
            count, before, start, _, stocks = state
            self.check_stock(stocks, "强混")
            self.status(f"第 {round_number}/{max_rounds} 轮 · 已成功 {count}/{ROUNDS} 次 · 卷轴 {stocks[0]}/{stocks[1]}/{stocks[2]}")
            self.choose(start, context)
            self.confirm("祝福卷轴保护提示", "ask")
            success, result_context = self.observe("升级结果", self.result)
            self.enter(result_context)
            state, context = self.observe("升级后的主页", self.home)
            upgraded, after, _, reset, stocks = state
            if upgraded != count + int(success) or (not success and before != after):
                raise RuntimeError("强混结果与主页的升级次数或属性不一致，已停止")
            if not success:
                self.status("升级失败，祝福卷轴已保护升级次数和属性")
                continue
            gain = tuple(new - old for old, new in zip(before, after))
            if any(not 0 <= value <= MAX_GAIN for value in gain):
                raise RuntimeError("强混单次增量超出 0～18，已停止")
            self.status(f"第 {upgraded} 次成功，单次 {format_stats(gain)}，累计 {format_stats(after)}")
            stage_values = after if allow_cumulative else gain
            stage_minimums = tuple(value * upgraded for value in single_min) if allow_cumulative else single_min
            stage_passed = meets_minimums(stage_values, stage_minimums, allow_attack_swap, allow_stat_swap)
            if upgraded == ROUNDS or not stage_passed:
                self.progress(round_number)
            if not stage_passed:
                self.status("累计进度未达标" if allow_cumulative else "单次属性未达标")
            elif upgraded < ROUNDS:
                continue
            elif meets_minimums(after, total_min, allow_attack_swap, allow_stat_swap):
                result = f"成功 {ROUNDS} 次并达标 · {format_stats(after)}"
                self.status(result)
                return f"强混 · {result}"
            else:
                self.status("累计属性未达标")
            if round_number == max_rounds:
                result = f"已达最大重刷轮数 {max_rounds}，保留第 {upgraded} 次成功的属性 · {format_stats(after)}"
                self.status(result)
                return f"强混 · {result}"
            self.check_stock(stocks, "还原")
            self.status("开始还原")
            state, context = self.reset_round(reset, context)
            round_number += 1
