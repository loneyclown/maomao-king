"""A bounded background familiar loop with memory-confirmed operations."""
from copy import deepcopy
from pathlib import Path
import time

from ..actions.model import baseline, integer, position
from ..chat.native import SnapshotChanged
from ..storage import JsonStore
from ..windows.desktop import Changed
from .native import FamiliarReader, WINDOW
from .background import FamiliarExecutor


POINTS = dict(disassemble='分解按钮', disassemble_confirm='分解二次确认',
              open='开10张按钮', open_confirm='开卡二次确认')
SCRIPT_ID = 'familiar/cards'
DEFAULT = dict(version=1, maximum=10, game_exe='', baseline=None,
               points={key: None for key in POINTS})


def validate(document):
    if (not isinstance(document, dict) or document.get('version') != 1
            or not isinstance(document.get('game_exe'), str) or 'baseline' not in document
            or not isinstance(document.get('points'), dict) or set(document['points']) != set(POINTS)):
        raise ValueError('怪怪脚本配置无效')
    integer(document.get('maximum'), 10, 1000000, '开卡数量须为 10 到 1000000 的整数')
    if document['maximum'] % 10:
        raise ValueError('开卡数量必须是 10 的倍数')
    if document['baseline'] is not None:
        baseline(document['baseline'])
    for point in document['points'].values():
        if point is not None:
            if not isinstance(point, dict) or set(point) != {'x','y'} or document['baseline'] is None:
                raise ValueError('请先截图设置点击基准')
            position(point, document['baseline'])
    return document


class FamiliarScript:
    def __init__(self, data):
        self.store = JsonStore(data/'familiar-script.json', lambda: DEFAULT, validate)

    def prepare(self):
        config = deepcopy(self.store.read()['document'])
        if not config['game_exe'] or not Path(config['game_exe']).is_file():
            raise ValueError('请先在怪怪脚本设置中截图校准并保存')
        for key in ('disassemble', 'open'):
            label = POINTS[key]
            if config['points'][key] is None:
                raise ValueError('请先设置' + label + '的准星点位')
        return config

    def run(self, config, stop, report, progress):
        reader = FamiliarReader(config['game_exe'], stop)
        try:
            executor = FamiliarExecutor(reader, config)
            return FamiliarLoop(config, reader, executor, report, progress).run()
        finally:
            reader.close()


class SpecialFound(Exception):
    pass


class FamiliarLoop:
    def __init__(self, config, reader, executor, report, progress, clock=time.monotonic):
        self.config, self.reader, self.executor = config, reader, executor
        self.report, self.progress, self.clock = report, progress, clock
        self.window = reader.qword(reader.base + WINDOW)
        self.initial = self.expected_remaining = None
        self.opening, self.opened = False, 0

    @staticmethod
    def signature(result):
        return (result['item_id'], result['remaining'], tuple(
            (c['serial'], c['card_id'], c['grade_code'], c['special_flag'], c['disassembly_state'])
            for c in result['cards']))

    def read(self):
        self.executor.check()
        if self.reader.process_identity != self.executor.expected[1:]:
            raise Changed('怪怪内存与脚本目标进程不一致，已停止')
        if not self.window or self.reader.qword(self.reader.base + WINDOW) != self.window:
            raise Changed('怪怪卡包窗口已关闭或更换，已停止')
        result = self.reader.poll()
        if result is None or self.reader.qword(self.reader.base + WINDOW) != self.window:
            raise Changed('怪怪卡包窗口已关闭或更换，已停止')
        if self.initial is not None:
            delta = self.expected_remaining - result['remaining']
            if delta not in ((0, 10) if self.opening else (0,)):
                raise RuntimeError('卡包数量发生非预期变化，已停止，请勿同时手动开卡')
            actual = self.initial - result['remaining']
            if actual != self.opened:
                self.opened = actual
                self.progress(actual)
        special = [c['name'] for c in result['cards'] if c['special_flag']]
        if special:
            raise SpecialFound('、'.join(special))
        return result

    def stable(self, predicate, label):
        deadline = self.clock() + 30
        previous = None
        self.report(label)
        while self.clock() < deadline:
            try:
                result = self.read()
                signature = self.signature(result)
                if predicate(result):
                    if previous == signature:
                        return result
                    previous = signature
                else:
                    previous = None
            except SnapshotChanged:
                previous = None
            self.executor.wait(.2)
        raise TimeoutError(label + '超时，已停止；不会重复点击或重复开卡')

    @staticmethod
    def batch(result):
        return result['item_id'], tuple(c['serial'] for c in result['cards'])

    @staticmethod
    def state(result, state):
        return len(result['cards']) == 10 and all(c['disassembly_state'] == state for c in result['cards'])

    def click(self, key, original):
        def guard(*_):
            current = self.read()
            if self.signature(current) != self.signature(original):
                raise Changed('点击前怪怪结果已变化，已停止')
        guard()
        self.report(POINTS[key])
        self.executor.submit(key, original, guard)
        self.executor.wait(.5)

    def run(self):
        try:
            current = self.stable(lambda r: self.state(r, 'ready') or self.state(r, 'done')
                                  or self.state(r, 'pending'), '确认当前10张结果')
            self.initial = self.expected_remaining = current['remaining']
            self.progress(0)
            while True:
                if self.opened >= self.config['maximum']:
                    return f'已完成本次开卡 {self.opened} 张，达到设定数量'
                batch = self.batch(current)
                if not self.state(current, 'done'):
                    if self.state(current, 'ready'):
                        self.click('disassemble', current)
                        after = self.read()
                        if self.batch(after) != batch:
                            raise Changed('分解时卡片结果已更换，已停止')
                        if self.state(after, 'ready'):
                            self.click('disassemble_confirm', after)
                    current = self.stable(lambda r: self.batch(r) == batch and self.state(r, 'done'),
                                          '等待内存确认已分解')
                if current['remaining'] < 10:
                    return f'剩余卡包不足10个，已停止；本次已开 {self.opened} 张'
                before = current
                self.opening = True
                self.click('open', current)
                after = self.read()
                if after['remaining'] == before['remaining']:
                    if self.batch(after) != batch or not self.state(after, 'done'):
                        raise Changed('开卡确认前结果状态异常，已停止')
                    self.click('open_confirm', after)
                old_serials = {c['serial'] for c in before['cards']}
                current = self.stable(lambda r: r['item_id'] == before['item_id']
                                      and r['remaining'] == before['remaining']-10 and self.state(r, 'ready')
                                      and not old_serials.intersection(c['serial'] for c in r['cards']),
                                      '等待新结果及剩余数量减少10')
                self.expected_remaining = current['remaining']
                self.opening = False
        except SpecialFound as found:
            return f'发现特殊卡：{found}，已停止；本次已开 {self.opened} 张'
