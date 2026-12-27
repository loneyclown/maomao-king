"""Chaos rules from the legacy script, using only the shared dialog client."""
from ..chat.native import SnapshotChanged
from ..windows.desktop import Cancelled
from .engine import ChaosUpgrade


class MemoryChaosUpgrade(ChaosUpgrade):
    def load_templates(self):
        pass

    def activate(self):
        self.check()

    def check(self):
        self.reader.checkpoint()

    def wait(self, seconds):
        if self.reader.stop.wait(seconds):
            raise Cancelled()
        self.check()

    def observe(self, description, read):
        self.status(f"等待确认{description}")
        deadline, previous = self.clock() + 30, None
        while self.clock() < deadline:
            self.check()
            try:
                state = self.reader.read_buttons()
                menu = state['menu']
                value = read(menu) if state.get('confirmable') and state != self._submitted else None
            except SnapshotChanged:
                previous = None
            else:
                current = value, state
                if value is not None and current == previous and self.clock() < deadline:
                    self._ready = state
                    return value, menu
                previous = current if value is not None else None
            self.wait(.15)
        raise TimeoutError(f"未能确认强混{description}，已停止")

    def submit(self, menu, index):
        self.check()
        state = self._ready
        if state['menu'] != menu or state == self._submitted:
            raise SnapshotChanged("强混对话已变化或已提交，停止任务")
        self._submitted = state
        self.reader.submit_button(state, index)
        self.wait(.25)

    def choose(self, index, menu):
        if menu['dialog_type'] not in (6,7,16) or not 0 <= index < len(menu['options']):
            raise SnapshotChanged("当前不是可提交的强混列表")
        button = self._ready['buttons'][index]
        number, label = menu['options'][index]
        if (button['id'], button['label']) != (number, label):
            raise SnapshotChanged("强混列表与提交按钮不一致")
        self.submit(menu, index)

    def enter(self, menu):
        buttons = self._ready['buttons']
        if menu['dialog_type'] != 0 or len(buttons) != 1 or buttons[0]['id'] not in (1,0x2001):
            raise SnapshotChanged("当前不是唯一的普通确认提示")
        self.submit(menu, 0)

    def click_yes(self, menu, phase):
        if menu['dialog_type'] != 1:
            raise SnapshotChanged("当前不是强混是非提示")
        targets = [i for i,b in enumerate(self._ready['buttons']) if b['id'] == 6 and b['label'] == '是']
        if len(targets) != 1:
            raise SnapshotChanged("未找到唯一的是按钮")
        self.submit(menu, targets[0])
