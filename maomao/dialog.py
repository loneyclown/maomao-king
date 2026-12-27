"""Shared validated NPC dialog reads and explicit modal submissions."""
import ctypes
from ctypes import wintypes
from contextlib import contextmanager
import struct

from .chat.native import SnapshotChanged
from .menu_pointer import MenuReader, MODAL_RESULT, MODAL_ENDED, LIST_INDEX, LIST_SELECTION, NUMBER_RESULT


class DialogPreflightChanged(SnapshotChanged):
    """The dialog could not be revalidated before any submission fields were written."""


class DialogClient(MenuReader):
    """One task owns the client; reads never write, submissions require the exact fresh snapshot."""
    def read_buttons(self):
        try:
            state = super().read_buttons()
        except SnapshotChanged as error:
            # Keep only a freshly validated body; failed button metadata never permits a write.
            menu = self.read_menu()
            return dict(menu=menu,buttons=[dict(index=i,id=number,label=label,highlighted=None,enabled=True)
                                          for i,(number,label) in enumerate(menu['options'])],
                        selected_index=menu['index'],writable=False,confirmable=False,buttons_unknown=True,
                        confirmation_reason=f'正文已读取，按钮尚未确认：{error}')
        state.update(confirmable=False, confirmation_reason='当前对话仅可观察')
        if not state['writable']:
            return state
        try:
            modal = self.read_modal_state(state)
        except SnapshotChanged as error:
            state['confirmation_reason'] = str(error)
            return state
        state['modal'] = modal
        enabled = [button.get('enabled',True) for button in state['buttons']]
        blocked_choices = state['menu']['dialog_type'] in (6,7,16) and not all(enabled)
        if modal['callback'] or modal['mode'] != 0 or not modal['created']:
            state['confirmation_reason'] = '回调或窗口模式尚未适配，禁止提交'
        elif modal['ended'] or modal['return_code'] != 0:
            state['confirmation_reason'] = '对话已有返回状态，禁止重复提交，请重新打开'
        elif not any(enabled):
            state['confirmation_reason'] = ('所有菜单选项的编号均重复，仅可读取' if blocked_choices else
                                            '当前游戏按钮尚未启用，请等待文字加载完成')
        else:
            state.update(confirmable=True, confirmation_reason='实验提交会执行对应游戏操作，可能消耗物品；每次只提交一次')
            if blocked_choices:
                state['confirmation_reason'] = '编号重复的选项仅可读取。' + state['confirmation_reason']
        return state

    @contextmanager
    def _write_handle(self):
        api = self.api
        api.WriteProcessMemory.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                          ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
        api.GetProcessTimes.argtypes = [ctypes.c_void_p, *([ctypes.POINTER(wintypes.FILETIME)] * 4)]
        handle = api.OpenProcess(0x428, False, self.process_identity[0])
        if not handle:
            raise OSError(ctypes.get_last_error(), '无法打开对话写入句柄，请确认助手与游戏权限一致')
        try:
            times = []
            for process_handle in (self.handle, handle):
                values = [wintypes.FILETIME() for _ in range(4)]
                if not api.GetProcessTimes(process_handle, *(ctypes.byref(v) for v in values)):
                    raise OSError(ctypes.get_last_error(), '无法核对写入句柄的进程身份')
                times.append((values[0].dwHighDateTime, values[0].dwLowDateTime))
            if times[0] != times[1]:
                raise SnapshotChanged('游戏进程已更换，禁止写入')
            yield handle
        finally:
            api.CloseHandle(handle)

    def _write_int(self, handle, address, value):
        DialogClient._write_value(self, handle, address, struct.pack('<i', value))

    def _write_value(self, handle, address, raw):
        self.checkpoint()
        data = ctypes.create_string_buffer(raw, len(raw))
        written = ctypes.c_size_t()
        if (not self.api.WriteProcessMemory(handle,address,data,len(raw),ctypes.byref(written))
                or written.value != len(raw)):
            raise OSError(ctypes.get_last_error(), '内存写入失败或不完整，停止测试，不重试')

    def submit_button(self, expected, target, *, quantity=None):
        """Submit one button by snapshot row index; return only means the modal fields were written."""
        if (type(target) is not int or not 0 <= target < len(expected.get('buttons',[]))
                or not expected.get('confirmable') or not expected['buttons'][target].get('enabled',True)):
            raise ValueError('当前对话不支持实验提交')
        number = expected['buttons'][target]['id']
        kind = expected['menu']['dialog_type']
        numeric_confirm = kind == 4 and number == 1
        if numeric_confirm:
            limits = expected['numeric']
            if type(quantity) is not int or not limits['minimum'] <= quantity <= limits['maximum']:
                raise ValueError('请输入游戏数量范围内的整数')
        elif quantity is not None:
            raise ValueError('只有数量框的确认按钮可以提交数量')
        if kind == 1 and number in (6,7):
            writes = [(MODAL_RESULT,number)]
        elif kind == 0 and number in (1,0x2000,0x2001):
            writes = [(MODAL_RESULT,0x2001 if number == 1 else number)]
        elif kind == 4 and number in (1,2):
            writes = [(MODAL_RESULT,number)]
        elif kind in (6,7,16):
            writes = [(LIST_INDEX,target),(LIST_SELECTION,number),
                      (MODAL_RESULT,0x2392 if kind == 7 else 0x2001)]
        else:
            raise ValueError('未经确认的按钮类型或编号')
        self._submit(expected, writes, quantity=quantity)

    def dismiss_list(self, expected):
        """Close the confirmed standard list with its native cancel result."""
        if expected['menu']['dialog_type'] != 6 or not expected.get('confirmable'):
            raise ValueError('当前对话不支持关闭列表')
        self._submit(expected, [(MODAL_RESULT,2)])

    def _submit(self, expected, writes, *, quantity=None):
        def verify_before_write():
            try:
                if self.read_buttons() != expected:
                    raise SnapshotChanged('对话快照已变化')
            except SnapshotChanged as error:
                raise DialogPreflightChanged(f'提交前对话未确认：{error}') from error

        verify_before_write()
        address = expected['menu']['identity'][0]
        with self._write_handle() as handle:
            verify_before_write()
            wanted_modal = dict(expected['modal'])
            wanted_menu = dict(expected['menu'])
            wanted_index = expected['selected_index']
            wanted_choice = expected.get('choice_id')
            if quantity is not None:
                quantity_raw = struct.pack('<q', quantity)
                self._write_value(handle, address + NUMBER_RESULT, quantity_raw)
            for offset,value in writes:
                self._write_int(handle,address+offset,value)
                if offset == MODAL_RESULT:
                    wanted_modal['return_code'] = value
                elif offset == LIST_INDEX:
                    wanted_menu['index'] = wanted_index = value
                elif offset == LIST_SELECTION:
                    wanted_choice = value
                prepared = self.read_buttons()
                if (prepared.get('modal') != wanted_modal or prepared['menu'] != wanted_menu
                        or prepared.get('button_identity') != expected.get('button_identity')
                        or prepared['buttons'] != expected['buttons']
                        or prepared.get('numeric') != expected.get('numeric')
                        or prepared['selected_index'] != wanted_index or prepared.get('choice_id') != wanted_choice):
                    raise SnapshotChanged('准备提交时对话发生变化，未写结束标志；停止测试，不重试')
            # Publish completion last; the existing game modal loop performs the subsequent cleanup.
            if quantity is not None and self.read(address + NUMBER_RESULT, 8) != quantity_raw:
                raise SnapshotChanged('数量复读未确认，未提交对话')
            self._write_int(handle,address+MODAL_ENDED,1)

