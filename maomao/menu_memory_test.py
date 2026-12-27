"""Demo compatibility for the shared dialog client and legacy focus-only test."""
from .dialog import DialogClient
from .actions.background_mouse import geometry
from .chat.native import SnapshotChanged
from .guard.native import LocationReader
from .menu_pointer import YES_NO_SELECTION


class MenuMemoryTestReader(DialogClient, LocationReader):
    def window_geometry(self):
        window = geometry(self)
        if min(window["width"], window["height"], window["dpi"]) <= 0:
            raise SnapshotChanged("游戏客户区尺寸或窗口 DPI 暂不可读")
        return {key: window[key] for key in ("width", "height", "dpi")}

    def write_selection(self, expected, target):
        if (type(target) is not int or target not in (0, 1) or not expected.get('writable')
                or expected['menu']['dialog_type'] != 1):
            raise ValueError('仅允许写入已校准是非对话的选择索引0或1')
        current = self.read_buttons()
        if current != expected:
            raise SnapshotChanged('对话或按钮状态已变化，请等待刷新后重试')
        if current['selected_index'] == target:
            return current, False
        with self._write_handle() as handle:
            if self.read_buttons() != expected:
                raise SnapshotChanged('写入前对话已变化，禁止写入')
            address = expected['menu']['identity'][0] + YES_NO_SELECTION
            # shortcut: only the selection index is calibrated; no highlight update or dialog submission.
            self._write_int(handle,address,target)
            result = self.read_buttons()
            before = dict(expected, selected_index=target)
            if (result['menu'] != before['menu'] or result.get('button_identity') != before.get('button_identity')
                    or result['selected_index'] != target or not result.get('writable')):
                raise SnapshotChanged('已写入但复读未确认，停止测试，不重试或回滚')
            return result, True
