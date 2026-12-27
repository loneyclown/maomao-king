"""Run the five Dragon Rider stages and optionally claim the reward."""
import argparse
from dataclasses import dataclass
import os
from pathlib import Path
import re
import signal
import threading
import time

from ..actions.background import KEY_PREFLIGHT_ERRORS, BackgroundMovement, MovementBusy, MovementModalBusy, MovementPositionUnknown
from ..actions.background_mouse import BackgroundModalBusy, click as background_click
from ..chat.native import SnapshotChanged
from ..dialog import DialogPreflightChanged
from ..familiar.input import ForegroundUnavailable, foreground_pid
from ..garden import GardenReader, choose, observe, open_system
from ..menu_pointer import MODAL_STACK
from ..windows.desktop import Cancelled, Changed
from ..windows.keyboard import virtual_key
from .config import require, store
from .dragon_foreground import DragonForegroundIO
from .escape_circuit import LOBBY_MAP, validate_maximum
from .pirate import PirateIO
from .recovery import PartySnapshotTimeout, recover_step


SCRIPT_ID = 'party/dragon-rider/circuit'
LABEL = '御龙魔 · 完整循环'
MAPS = (240080100, 240080200, 240080300, 240080400, 240080500)
PORTALS = ((369, -1586), (8, -1364), (1773, 147), (1484, 18), (-975, -10))
REWARD_TEXT = '御龍魔已死，是否領取獎勵離開?'
OCCUPIED_TEXT = '已經有人正在進行了,請換其他頻道嘗試。'
DAILY_LIMIT = 60
PARTY_POINTS = re.compile(r'【組隊積分】:獲得[1-9][0-9]*點組隊積分')
DAILY_CAP = re.compile(r'今日已經領取了([1-9][0-9]*)次獎勵，無法再次領取基礎獎勵[。！]?')
DAILY_COUNT = re.compile(r'【累計獎勵】已領取([1-9][0-9]*)次，額外獲得.+|'
                         r'【雙倍獎勵】隊伍人數[0-9]+人，今日已完成([1-9][0-9]*)次獎勵。')


class DragonStepTimeout(TimeoutError):
    """A route checkpoint can be rechecked without replaying an unconfirmed input."""


RETRYABLE_INTERRUPTS = (ForegroundUnavailable, *KEY_PREFLIGHT_ERRORS, PartySnapshotTimeout,
                        DragonStepTimeout, DialogPreflightChanged)


@dataclass
class CircuitProgress:
    identity: tuple | None = None
    rounds: int = 0
    step: int = 0
    entry_requested: bool = False
    boss_cleared: bool = False
    reward: str = 'pending'
    exit_map: int | None = None
    reward_cursor: int | None = None
    exhausted: bool = False


class DragonFlightMovement(BackgroundMovement):
    allow_inactive_key_workspace = True
    # shortcut: J and down map to these scan codes on the verified client; flight needs a live route check.
    scans = {**BackgroundMovement.scans, 0x28: 0xD0, 0x4A: 0x24}
    direction_keys = (*BackgroundMovement.direction_keys, 0x28)


def reward_index(state):
    if state is None or state['menu']['dialog_type'] != 1 or ''.join(state['menu']['text'].split()) != REWARD_TEXT:
        raise Changed('未确认御龙魔通关对话，已停止')
    matches = [row['index'] for row in state['buttons'] if row['id'] == 6 and row['enabled']]
    if len(matches) != 1:
        raise Changed('通关对话未确认可用按钮 ID 6，已停止')
    return matches[0]


class DragonRider:
    def __init__(self, reader, stop, report=print, *, adaptive=False):
        self.reader, self.stop, self.report = reader, stop, report
        self.io = None
        self.map_id = None
        self.progress = None
        self.adaptive = adaptive

    def bind(self, map_id):
        self.map_id = map_id
        if self.adaptive and foreground_pid() == self.reader.process_identity[0]:
            self.io = DragonForegroundIO(self.reader, map_id, self.stop, self.report)
        else:
            self.io = PirateIO(self.reader, self.reader, map_id, self.stop, self.report,
                               movement_type=DragonFlightMovement)
        self.io.check()
        self.same_map()

    def pause(self, seconds):
        if self.stop.wait(seconds):
            raise Cancelled()

    def read(self, action):
        deadline = time.monotonic()+1.5
        while True:
            try:
                return action()
            except SnapshotChanged as error:
                if time.monotonic() >= deadline:
                    raise PartySnapshotTimeout(f'读数持续不稳定：{error}') from error
                self.pause(.05)

    def position(self):
        return self.read(self.reader.position)

    def modal(self):
        return self.reader.qword(self.reader.base+MODAL_STACK)

    def same_map(self):
        pos = self.position()
        if pos['map_id'] != self.map_id:
            raise Changed(f'期望地图 {self.map_id}，实际 {pos["map_id"]}，已停止')
        return pos

    def tap(self, key, duration=.08):
        self.io.tap(virtual_key(key), duration=duration)

    def flight(self):
        return self.reader.flight_state(dragon_rider=True)

    def enable_flight(self):
        state = self.read(self.flight)
        if (state['value'], state['source']) == (0,0):
            self.tap('j', .10)
            deadline = time.monotonic()+3
            while (state['value'], state['source']) == (0,0) and time.monotonic() < deadline:
                self.pause(.10)
                state = self.read(self.flight)
        if not state['active']:
            raise Changed(f'未确认御龙魔的飛翔状态：{(state["value"], state["source"])}')

    def clear(self):
        deadline, next_attack, zeros = time.monotonic()+26, 0, 0
        while time.monotonic() < deadline:
            self.same_map()
            count = self.read(self.reader.mob_count)
            zeros = zeros+1 if count == 0 else 0
            if zeros >= 3:
                self.report('实时怪物数连续三次为 0')
                return
            if count and time.monotonic() >= next_attack:
                self.tap('f1', .12)
                next_attack = time.monotonic()+1.25
            self.pause(.25)
        raise DragonStepTimeout('清怪超时')

    def wait_map(self, target, old):
        previous = None
        deadline = time.monotonic()+12
        while time.monotonic() < deadline:
            current = self.position()['map_id']
            if current == previous:
                if current == target:
                    return
                if current != old:
                    raise Changed(f'过图目的地不符：{current}')
            previous = current
            self.pause(.15)
        raise DragonStepTimeout(f'未确认进入地图 {target}')

    def hold_right_to(self, x, deadline):
        right = virtual_key('right')
        while time.monotonic() < deadline:
            pos = self.position()
            if pos['map_id'] != self.map_id or pos['x'] >= x:
                return
            if not self.read(self.flight)['active']:
                raise Changed('移动期间飛翔状态变化')
            progress_x, progress_at = pos['x'], time.monotonic()
            try:
                with self.io.motion() as keys:
                    keys.key(right, True)
                    try:
                        while time.monotonic() < deadline:
                            self.io.check()
                            keys.wait(.05)
                            try:
                                pos = self.reader.position()
                                if pos['map_id'] != self.map_id or pos['x'] >= x:
                                    return
                                flight = self.flight()
                            except SnapshotChanged:
                                break
                            if not flight['active']:
                                raise Changed('移动期间飛翔状态变化')
                            if pos['x'] >= progress_x+3:
                                progress_x, progress_at = pos['x'], time.monotonic()
                            elif time.monotonic()-progress_at >= 2.5:
                                self.report(f'第 4 图右飞停滞，按当前位置重新对位：({pos["x"]}, {pos["y"]})')
                                return
                    finally:
                        keys.key(right, False)
            except MovementPositionUnknown:
                pass
            self.pause(.05)
        raise DragonStepTimeout('第 4 图持续右飞超时，已松键')

    def fly_to_portal(self, x, y, destination):
        deadline, stationary = time.monotonic()+38, 0
        if self.map_id == MAPS[3]:
            self.report('第 4 图持续按住右键飞向出口')
            self.hold_right_to(x-25, deadline)
        while time.monotonic() < deadline:
            pos = self.position()
            if pos['map_id'] != self.map_id:
                return self.wait_map(destination, self.map_id)
            if not self.read(self.flight)['active']:
                raise Changed('移动期间飛翔状态变化')
            dx, dy = x-pos['x'], y+13-pos['y']
            if abs(dx) <= 17 and abs(dy) <= 20:
                self.tap('up')
                self.pause(.4)
                continue
            if abs(dy) > 110 or abs(dx) <= 17:
                key, distance, axis = ('down' if dy > 0 else 'up'), abs(dy), 'y'
            else:
                key, distance, axis = ('right' if dx > 0 else 'left'), abs(dx), 'x'
            self.tap(key, min(.32, max(.045, distance/410)))
            self.pause(.07)
            after = self.position()
            if after['map_id'] != self.map_id:
                return self.wait_map(destination, self.map_id)
            stationary = stationary+1 if abs(after[axis]-pos[axis]) < 2 else 0
            if stationary >= 4:
                raise DragonStepTimeout(f'飞向光门时未测得位移：{after}')
        raise DragonStepTimeout('飞向光门或换图超时')

    def watch_mobs(self, seconds):
        seen = False
        deadline = time.monotonic()+seconds
        while time.monotonic() < deadline:
            self.same_map()
            try:
                seen |= self.reader.mob_count() > 0
            except SnapshotChanged:
                pass
            self.pause(.04)
        return seen

    def teleport(self, direction):
        before = self.same_map()
        self.io.teleport(direction)
        after = self.same_map()
        dx = (after['x']-before['x'])*(1 if direction == 'right' else -1)
        self.report(f'{direction}＋空格，实际横向位移 {dx}')
        return dx

    def boss(self):
        self.tap('f1', .12)
        seen = False
        for _ in range(7):
            if seen or self.same_map()['x'] >= 320:
                break
            self.teleport('right')
            seen |= self.watch_mobs(2)
        if seen:
            self.report('已观测到首领出现')
        elif self.same_map()['x'] >= 320:
            # A full-screen hit can clear the boss between samples; the exit dialog must confirm the kill.
            self.report('已通过首领区但未采到非零计数，回出口核对通关对话')
        else:
            raise Changed('未确认抵达首领区，停止找门')
        self.clear()
        if self.progress is not None:
            self.progress.boss_cleared = True
        self.open_reward()

    def open_reward(self):
        x, y = PORTALS[-1]
        returned = 0
        for _ in range(6):
            if self.same_map()['x'] <= x+185:
                break
            returned += self.teleport('left') >= 150
            self.pause(2)
        self.report(f'确认向左瞬移 {returned} 次')
        pos = self.same_map()
        offsets = iter((0, -12, 12, -24, 24, -34, 34))
        deadline = time.monotonic()+20
        offset, nudges = None, 0
        while time.monotonic() < deadline:
            if self.modal():
                return
            pos = self.same_map()
            dx = x+(offset or 0)-pos['x']
            if abs(y-pos['y']) > 12:
                raise Changed(f'角色不在出口平台：{pos}')
            on_portal = abs(x-pos['x']) <= 35
            aligned = abs(dx) <= (25 if offset is None else 6)
            try:
                if on_portal and (aligned or nudges >= 3):
                    self.tap('up')
                else:
                    self.tap('left' if dx < 0 else 'right', min(.28, max(.035, abs(dx)/310)))
                    nudges = nudges+1 if on_portal else 0
                    self.pause(.15)
                    continue
            except MovementBusy:
                if self.modal():
                    return
                raise
            self.pause(.75)
            if self.modal():
                return
            offset = next((candidate for candidate in offsets if abs(x+candidate-pos['x']) > 6), None)
            if offset is None:
                break
            nudges = 0
            self.report(f'出口未响应，按 X 偏移 {offset:+d} 重新对位（当前 X={pos["x"]}）')
        raise DragonStepTimeout(f'未出现御龙魔通关对话（最后坐标 {pos["x"]}, {pos["y"]}）')

    def poll_reward_chat(self):
        rows = self.reader.poll()
        if not self.reader.managers:
            raise SnapshotChanged('组队奖励聊天栏尚未就绪')
        return rows

    def reward_receipt(self):
        progress = self.progress
        if progress.reward_cursor is None:
            return None
        name = re.escape(''.join(progress.identity[1].split()))
        announcement = re.compile(rf'【組隊任務】:玩家{name}幸運女神眷顧獲得雙倍獎勵！今日已完成([1-9][0-9]*)次獎勵。')
        deadline, points_at, daily = time.monotonic()+4, None, None
        while time.monotonic() < deadline:
            rows = self.read(self.poll_reward_chat)
            if max(self.reader.managers.values()) < progress.reward_cursor:
                raise Changed('聊天记录已重置，无法核对本轮御龙魔奖励')
            for row in rows:
                if row['sequence'] <= progress.reward_cursor:
                    continue
                text = ''.join(row['text'].split())
                if row['channel'] == 11:
                    if cap := DAILY_CAP.fullmatch(text):
                        return False, int(cap[1])
                    if PARTY_POINTS.fullmatch(text):
                        if points_at is None:
                            points_at = time.monotonic()
                    if count := DAILY_COUNT.fullmatch(text):
                        daily = int(count[1] or count[2])
                elif row['channel'] == 21 and (count := announcement.fullmatch(text)):
                    daily = int(count[1])
            if points_at is not None and (daily is not None or time.monotonic()-points_at >= 1):
                break
            self.pause(.2)
        return (True, daily) if points_at is not None else None

    def stage(self, number, *, claim=False):
        self.bind(MAPS[number-1])
        self.report(f'御龙魔第 {number} 图，地图 {self.map_id}')
        if number < 5:
            self.enable_flight()
            if number <= 3:
                self.clear()
            self.fly_to_portal(*PORTALS[number-1], MAPS[number])
            return
        if claim and self.progress is not None and self.progress.reward_cursor is None:
            self.read(self.poll_reward_chat)
            self.progress.reward_cursor = max(self.reader.managers.values())
        if not self.modal():
            if self.progress is not None and self.progress.boss_cleared:
                self.clear()
                self.open_reward()
            else:
                self.boss()
        self.same_map()
        try:
            state = observe(self.reader)
        except TimeoutError as error:
            raise PartySnapshotTimeout(f'第 5 图对话尚未稳定：{error}') from error
        if state is None:
            raise PartySnapshotTimeout('第 5 图对话在确认前关闭')
        try:
            index = reward_index(state)
        except Changed as error:
            self.report_blocked_dialog()
            raise MovementModalBusy(str(error)) from error
        if claim:
            if not state['confirmable']:
                raise MovementModalBusy('通关对话当前不可提交：'+state['confirmation_reason'])
            self.same_map()
            self.io.check()
            if self.progress is not None:
                self.progress.reward = 'submitting'
            try:
                self.reader.submit_button(state, index)
            except DialogPreflightChanged:
                if self.progress is not None:
                    self.progress.reward = 'pending'
                raise
            if self.progress is not None:
                self.progress.reward = 'submitted'
            self.report('已提交通关按钮 ID 6')
            self.wait_reward_exit()
        else:
            self.report('通关对话已确认，按钮 ID 6 保持待选择')

    def wait_reward_exit(self):
        deadline, previous = time.monotonic()+12, None
        while time.monotonic() < deadline:
            current = self.position()['map_id']
            if current not in MAPS and not self.modal():
                if current == previous:
                    if self.progress is not None:
                        self.progress.exit_map = current
                    self.report(f'已确认离开御龙魔副本，当前地图 {current}')
                    return
                previous = current
            else:
                previous = None
            self.pause(.15)
        raise DragonStepTimeout('已提交 ID 6，未确认离开副本')

    def open_lobby_menu(self, entry):
        size = self.io.calibrated_size()
        if any(size[key] != entry['baseline'][key] for key in ('width', 'height', 'dpi')):
            raise Changed('大厅 NPC 标定与当前游戏窗口规格不符')
        point = entry['point']
        deadline, idle_since = time.monotonic()+3, None
        while time.monotonic() < deadline:
            self.same_map()
            if self.modal():
                idle_since = None
            elif idle_since is None:
                idle_since = time.monotonic()
            elif time.monotonic()-idle_since >= .45:
                try:
                    if isinstance(self.io, DragonForegroundIO):
                        self.io.click_entry(point['x'], point['y'], size)
                    else:
                        background_click(self.reader, point['x'], point['y'], LOBBY_MAP, no_modal=True)
                except BackgroundModalBusy:
                    idle_since = None
                else:
                    break
            self.pause(.1)
        else:
            raise MovementModalBusy('大厅对话尚未释放输入，未点击拉克里斯')
        return observe(self.reader)

    def enter(self, entry, *, resume=False):
        self.bind(LOBBY_MAP)
        existing = resume and self.modal()
        state = observe(self.reader) if existing else self.open_lobby_menu(entry)
        if existing and state is None:
            existing = False
            state = self.open_lobby_menu(entry)
        self.same_map()
        if state is not None and state['menu']['dialog_type'] == 6 and '組隊任務' in state['menu']['text']:
            self.io.check()
            state = choose(self.reader, state, 4, '進入<御 龍 魔>')
        elif not existing:
            raise Changed('未确认拉克里斯组队菜单')
        if state is None or state['menu']['dialog_type'] != 6 or '<肝帝副本：御龍魔>' not in state['menu']['text']:
            raise Changed('未确认御龙魔入口菜单，请关闭其他对话后继续')
        self.same_map()
        self.io.check()
        if self.progress is not None:
            self.progress.entry_requested = True
        state = choose(self.reader, state, 0, '執行副本')
        if (state is not None and state['menu']['dialog_type'] == 0
                and ''.join(state['menu']['text'].split()) == OCCUPIED_TEXT):
            if self.progress is not None:
                self.progress.entry_requested = False
            raise Changed('当前频道已有队伍在打御龙魔。请关闭提示并手动换频道，然后继续御龙魔。')
        self.wait_map(MAPS[0], LOBBY_MAP)

    def return_lobby(self, *, expected=None):
        current = self.position()['map_id']
        if expected is not None and current not in (expected, LOBBY_MAP):
            raise Changed(f'当前地图 {current} 与御龙魔结算落点不符')
        self.bind(current)
        if self.map_id != LOBBY_MAP:
            existing = self.modal()
            if existing and not self.adaptive:
                raise MovementModalBusy('已有游戏对话，未打开系统菜单')
            self.report(f'从地图 {self.map_id} 使用系统菜单返回组队大厅')
            state = observe(self.reader) if existing else None
            menu = state['menu'] if state else {}
            if menu.get('dialog_type') != 6 or menu.get('text') != '請選擇目的地:':
                if menu.get('dialog_type') != 6 or '雲遊冒險島' not in menu.get('text', ''):
                    self.io.check()
                    if isinstance(self.io, DragonForegroundIO):
                        state = open_system(self.reader, state, shortcut=lambda _: self.tap('`'))
                    else:
                        state = open_system(self.reader, state)
                    self.io.check()
                    state = choose(self.reader, state, 5)
                if state is None or state['menu']['dialog_type'] != 6 or '雲遊冒險島' not in state['menu']['text']:
                    raise Changed('未确认系统传送菜单')
                self.io.check()
                state = choose(self.reader, state, 1, '組隊宗門')
            if state is None or state['menu']['dialog_type'] != 6 or state['menu']['text'] != '請選擇目的地:':
                raise Changed('未确认组队目的地菜单')
            self.io.check()
            choose(self.reader, state, 1, '【組隊大廳】')
        recover_step(lambda: self.wait_map(LOBBY_MAP, self.map_id), self.recovery_map, self.pause,
                     self.report, current=self.map_id, following=(LOBBY_MAP,))
        self.report(f'已确认组队大厅 {LOBBY_MAP}')

    def recovery_map(self):
        return self.reader.position()['map_id']

    def report_blocked_dialog(self):
        try:
            if not self.modal():
                return
            text = self.reader.read_text()
        except SnapshotChanged:
            self.report('游戏对话挡住后台输入，正文暂不可读')
        else:
            self.report('游戏对话挡住后台输入：'+' '.join(text.split())[:180])

    def locate_step(self, progress, *, fresh=False):
        allowed = (LOBBY_MAP,)
        if fresh:
            allowed += MAPS
        elif progress.reward == 'submitted':
            allowed += (progress.exit_map or MAPS[-1],)
        elif progress.reward == 'pending' and progress.step:
            allowed += MAPS[progress.step-1:progress.step+1]
        elif progress.reward == 'pending' and progress.entry_requested:
            allowed += (MAPS[0],)
        deadline, previous = time.monotonic()+4, None
        while time.monotonic() < deadline:
            current = self.position()['map_id']
            if current == previous:
                if current not in allowed:
                    if progress.reward == 'submitting':
                        raise Changed('奖励提交结果不明，请在游戏中核对本轮结果')
                    if fresh:
                        raise Changed(f'当前地图 {current} 不是组队大厅或御龙魔关卡')
                    raise Changed(f'当前地图 {current} 与御龙魔中断进度不符')
                if progress.reward == 'pending':
                    if current == LOBBY_MAP and progress.step == len(MAPS) and progress.reward_cursor is not None:
                        return current
                    if current == LOBBY_MAP and progress.step:
                        self.report('未确认本轮结算，保留已完成次数并从大厅重跑本轮')
                        progress.entry_requested = progress.boss_cleared = False
                    progress.step = 0 if current == LOBBY_MAP else MAPS.index(current)+1
                return current
            previous = current
            self.pause(.15)
        raise PartySnapshotTimeout('未确认御龙魔起点')

    def circuit(self, entry, maximum, completed, *, claim=True, progress=None, resume=False):
        self.progress = progress = progress if progress is not None else CircuitProgress()
        identity = self.reader.process_identity, self.read(self.reader.character_name)
        if progress.identity is not None and progress.identity != identity:
            raise Changed('御龙魔续跑需要原游戏进程和角色')
        current = self.locate_step(progress, fresh=not resume or progress.identity is None)
        progress.identity = identity
        manual_lobby = (resume and current == LOBBY_MAP and progress.step == len(MAPS)
                        and progress.reward == 'pending' and progress.reward_cursor is not None)
        if resume:
            location = '已回大厅，核对手动结算' if manual_lobby else (
                '继续核对奖励结算' if progress.reward != 'pending' else
                f'从第 {progress.step} 图继续' if progress.step else '从组队大厅继续')
            self.report(f'{LABEL}：{location}，已完成 {progress.rounds}/{maximum} 次')
        elif progress.step:
            self.report(f'{LABEL}：从当前第 {progress.step} 图开始新批次')
        for count in range(progress.rounds+1, maximum+1):
            receipt = None
            if manual_lobby:
                self.return_lobby(expected=LOBBY_MAP)
                receipt = self.reward_receipt()
                if receipt is None:
                    self.report('回大厅后未读到本轮奖励，保留已完成次数并重跑本轮')
                    progress.step, progress.entry_requested, progress.boss_cleared = 0, False, False
                    progress.reward_cursor = None
                elif receipt[0]:
                    self.report('已核对到手动领取的御龙魔奖励，补计本轮')
                manual_lobby = False
            if receipt is None:
                self.report(f'{LABEL}：开始第 {count}/{maximum} 次')
                if progress.step == 0:
                    recover_step(lambda: self.enter(entry, resume=resume), self.recovery_map, self.pause, self.report,
                                 current=LOBBY_MAP, following=(MAPS[0],))
                    progress.step = 1
                while progress.step < len(MAPS):
                    number = progress.step

                    def stage():
                        try:
                            self.stage(number, claim=claim)
                        except MovementBusy:
                            self.report_blocked_dialog()
                            raise

                    recover_step(stage, self.recovery_map, self.pause, self.report,
                                 current=MAPS[number-1], following=(MAPS[number],),
                                 resume=stage, ready=lambda: not self.modal())
                    progress.step += 1
                if progress.reward == 'pending':
                    self.stage(len(MAPS), claim=claim)
                elif progress.exit_map is None:
                    self.wait_reward_exit()
                if not claim:
                    return '御龙魔已到奖励对话'
                self.return_lobby(expected=progress.exit_map)
                receipt = self.reward_receipt()
                if receipt is None:
                    raise PartySnapshotTimeout('已回大厅，暂未读到本轮基础奖励聊天提示')
            self.reader.checkpoint()
            received, daily = receipt
            if received:
                completed(count)
                progress.rounds = count
                self.report(f'{LABEL}：已确认领奖并返回组队大厅，完成 {count}/{maximum} 次')
            if not received or (daily is not None and daily >= DAILY_LIMIT):
                progress.exhausted = True
                return f'今日基础奖励已领满 {daily} 次，本批次确认 {progress.rounds}/{maximum} 次'
            progress.step, progress.entry_requested, progress.boss_cleared = 0, False, False
            progress.reward, progress.exit_map = 'pending', None
            progress.reward_cursor = None
            resume = False
        return f'御龙魔完整流程已完成 {maximum}/{maximum} 次，当前位于组队大厅'


def run(game_exe, stop, report, *, entry, maximum=1, completed=lambda count: None,
        progress=None, resume=False):
    validate_maximum(maximum)
    reader = GardenReader(game_exe, stop)
    try:
        return DragonRider(reader, stop, report, adaptive=progress is not None).circuit(
            entry, maximum, completed, progress=progress, resume=resume)
    finally:
        reader.close()


def main():
    parser = argparse.ArgumentParser(description='后台运行御龙魔五图流程，默认停在奖励对话')
    parser.add_argument('--game-exe', required=True)
    parser.add_argument('--stage', type=int, choices=range(1,6), help='只运行指定单图')
    parser.add_argument('--background', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--claim', action='store_true', help='提交奖励对话的按钮 ID 6')
    parser.add_argument('--return-lobby', action='store_true', help='单独使用系统菜单返回组队大厅')
    args = parser.parse_args()
    if args.return_lobby and (args.stage or args.claim):
        parser.error('--return-lobby 单独使用')
    if args.claim and args.stage not in (None,5):
        parser.error('--claim 仅用于第 5 图或五图流程')

    stop = threading.Event()
    previous = signal.signal(signal.SIGINT, lambda *_: stop.set())
    try:
        reader = GardenReader(args.game_exe, stop)
        try:
            route = DragonRider(reader, stop)
            if args.return_lobby:
                route.return_lobby()
            elif args.stage:
                route.stage(args.stage, claim=args.claim)
            else:
                entry = require(store(Path(os.environ['LOCALAPPDATA'])/'冒冒大王').read()['document'], args.game_exe)
                route.circuit(entry, 1, lambda count: None, claim=args.claim)
        finally:
            reader.close()
    except Cancelled:
        print('已取消御龙魔脚本')
    finally:
        signal.signal(signal.SIGINT, previous)


if __name__ == '__main__':
    main()
