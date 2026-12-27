"""Read NPC keyboard choices and select one with guarded arrow keys."""
from collections import Counter
import struct
import time

import numpy as np

from .boss_drops import read_string
from .chat.native import ChatReader, SnapshotChanged


# shortcut: verified client only; recalibrate dialog fields after updates.
DIALOG_VTABLE = 0x8425200
ELEMENT_SIZE = 144
YES_NO_SELECTION = 0x7C0
BUTTON_VTABLE = 0x82457E8
LIST_SELECTION = 0x408
LIST_INDEX = 0x410
MODAL_RESULT = 0x250
MODAL_ENDED = 0x254
MODAL_STACK = 0x9A03F60
NUMBER_LIMITS = 0x3B8
NUMBER_RESULT = 0x3C8
NUMBER_EDIT = 0x6B8
EDIT_VTABLE = 0x8247170


def repeated_option_ids(options):
    return {number for number, count in Counter(number for number, _ in options).items() if count > 1}


def selection_block_reason(options):
    if repeated_option_ids(options):
        return '含重复编号的菜单仅可读取'
    if any(not label for _, label in options):
        return '含无文字图片选项的菜单仅可读取'
    return ''


class MenuReader(ChatReader):
    _menu_address = None
    _next_menu_discovery = 0
    _stack_bound = False

    def read_menu(self):
        """Read a fresh validated snapshot; cache only this reader's menu address."""
        self.checkpoint()
        try:
            head_raw = self.read(self.base + MODAL_STACK,8)
        except SnapshotChanged:
            if self._stack_bound:
                self._menu_address = None
                raise
        else:
            self._stack_bound = True
            self._menu_address = None
            head = struct.unpack('<Q',head_raw)[0]
            if not 0x10000 <= head < 0x800000000000:
                raise SnapshotChanged('当前未打开可识别的NPC对话')
            address_raw = self.read(head,8)
            address = struct.unpack('<Q',address_raw)[0]
            if not 0x10000 <= address < 0x800000000000:
                raise SnapshotChanged('当前NPC对话尚未就绪')
            result = self.snapshot(address)
            if self.read(self.base + MODAL_STACK,8) != head_raw or self.read(head,8) != address_raw:
                raise SnapshotChanged('当前对话正在切换')
            self._menu_address = address
            return result
        if self._menu_address is not None:
            try:
                result = self.snapshot(self._menu_address)
            except (SnapshotChanged, ValueError, UnicodeError):
                if time.monotonic() >= self._next_menu_discovery:
                    self._menu_address = None
                raise
        else:
            if time.monotonic() < self._next_menu_discovery:
                raise SnapshotChanged('等待重新定位对话框')
            try:
                result = self.discover_menu()
            finally:
                self._next_menu_discovery = time.monotonic() + 3
        self._menu_address = result['identity'][0]
        self._next_menu_discovery = time.monotonic() + 3
        return result

    def read_options(self):
        """Return all choices in keyboard order as {index, id, label} records."""
        menu = self.read_menu()
        return [dict(index=index, id=number, label=label)
                for index, (number, label) in enumerate(menu['options'])]

    def read_selection(self):
        """Return the item Enter would activate, freshly read from game memory."""
        menu = self.read_menu()
        index = menu['index']
        if index is None:
            raise SnapshotChanged('当前对话框没有可选项目')
        number, label = menu['options'][index]
        return dict(index=index, id=number, label=label)

    def read_text(self):
        """Return non-option dialog text, preserving displayed line breaks."""
        return self.read_menu()['text']

    def read_buttons(self):
        """Read list choices and live text/yes-no controls without submitting them."""
        menu = self.read_menu()
        kind = menu['dialog_type']
        address = menu['identity'][0]
        if kind in (6,7,16):
            payload = self.read(address + LIST_SELECTION, 4)
            if self.snapshot(address) != menu or self.read(address + LIST_SELECTION, 4) != payload:
                raise SnapshotChanged('列表选择状态正在变化')
            repeated = repeated_option_ids(menu['options'])
            return dict(menu=menu,
                        buttons=[dict(index=i,id=number,label=label,highlighted=None,enabled=number not in repeated)
                                 for i,(number,label) in enumerate(menu['options'])],
                        selected_index=menu['index'], choice_id=struct.unpack('<i',payload)[0],
                        writable=True, button_identity=(menu['identity'][2],))
        if kind not in (0,1,4):
            return dict(menu=menu,buttons=[],selected_index=None,writable=False)
        header = self.read(address, YES_NO_SELECTION + 4)
        array = struct.unpack_from('<Q', header, 0x790)[0]
        index = struct.unpack_from('<i', header, YES_NO_SELECTION)[0]
        if (struct.unpack_from('<Q', header)[0] != self.base + DIALOG_VTABLE
                or struct.unpack_from('<i', header, 0x2D0)[0] != kind
                or struct.unpack_from('<Q', header, 0x798)[0] != menu['identity'][1]):
            raise SnapshotChanged('对话身份或按钮引用未确认')
        if kind == 1:
            if not 0x10000 <= array < 0x800000000000:
                raise SnapshotChanged('是非按钮数组尚未就绪')
            count_raw = self.read(array - 8,4)
            if count_raw != struct.pack('<I',2) or index not in (-1,0,1):
                raise SnapshotChanged('当前按钮结构或选择值尚未适配')
            refs = self.read(array,32)
            pointers = [struct.unpack_from('<Q',refs,i*16+8)[0] for i in range(2)]
        else:
            # Type0's confirmed ID1 control lives at +0x708 even when the focus array is null.
            pointers = [struct.unpack_from('<Q',header,off)[0] for off in (0x6F8,0x708)]
            pointers = [pointer for pointer in pointers if pointer]
            if not pointers:
                raise SnapshotChanged('普通提示按钮尚未就绪')
            index = None
        buttons, records, seen = [], [], set()
        members = {struct.unpack_from('<Q',header,off)[0] for off in (0x6F8,0x708)}
        labels = {6:'是',7:'否'} if kind == 1 else {1:'确认',0x2000:'上一步',0x2001:'确认／下一步'}
        if kind == 4:
            labels = {1:'确认',2:'停止对话'}
        for i,pointer in enumerate(pointers):
            if not pointer or pointer not in members:
                raise SnapshotChanged('按钮不属于当前对话')
            raw = self.read(pointer, 0xB0)
            number = struct.unpack_from('<I',raw,0x38)[0]
            enabled = struct.unpack_from('<I',raw,0x5C)[0]
            highlighted = struct.unpack_from('<I',raw,0xAC)[0]
            if (struct.unpack_from('<Q',raw)[0] != self.base + BUTTON_VTABLE
                    or number not in labels or number in seen
                    or enabled not in (0,1) or highlighted not in (0,1)):
                raise SnapshotChanged('按钮身份、编号或启用状态未确认')
            seen.add(number)
            buttons.append(dict(index=i,id=number,label=labels[number],
                                highlighted=bool(highlighted),enabled=bool(enabled)))
            records.append((pointer,raw))
        if kind == 1 and seen != {6,7}:
            raise SnapshotChanged('是非按钮编号不完整')
        if kind == 4 and seen != {1,2}:
            raise SnapshotChanged('数量对话按钮编号不完整')
        final = self.read(address, len(header))
        if (any(final[a:b] != header[a:b] for a,b in
                ((0,8),(0x2D0,0x2D4),(0x6F8,0x710),(0x790,0x7A0),(YES_NO_SELECTION,YES_NO_SELECTION+4)))
                or (kind == 1 and (self.read(array - 8,4) != count_raw or self.read(array,len(refs)) != refs))
                or any(self.read(pointer,len(raw)) != raw for pointer,raw in records)
                or self.snapshot(address) != menu):
            raise SnapshotChanged('对话或按钮正在变化')
        state = dict(menu=menu,buttons=buttons,selected_index=index,writable=True,
                     button_identity=(array if kind == 1 else None,tuple(pointer for pointer,_ in records)))
        if kind == 4:
            state['numeric'] = self._numeric_value(address, header, menu)
            state['button_identity'] += (struct.unpack_from('<Q', header, NUMBER_EDIT)[0],)
        return state

    def _numeric_value(self, address, header, menu):
        edit = struct.unpack_from('<Q', header, NUMBER_EDIT)[0]
        low, high = struct.unpack_from('<2q', header, NUMBER_LIMITS)
        if (not 0 <= low <= high <= 9007199254740991 or not edit
                or self.read(edit, 8) != struct.pack('<Q', self.base + EDIT_VTABLE)):
            raise SnapshotChanged('数量范围或输入控件未确认')
        ref = self.read(edit + 0xE8, 16)
        value = ''
        for pointer in struct.unpack('<2Q', ref):
            if not pointer:
                continue
            raw_header = self.read(pointer - 16, 16)
            refs, capacity, length = struct.unpack_from('<3I', raw_header)
            if not (refs < 65536 and length <= capacity <= 1024):
                raise SnapshotChanged('数量框字符串结构未确认')
            raw = self.read(pointer, length + 1)
            if (raw[-1:] != b'\0' or (length and not raw[:-1].isdigit())
                    or self.read(pointer - 16, 16 + len(raw)) != raw_header + raw):
                raise SnapshotChanged('数量框内容无法读取')
            if length:
                value = raw[:-1].decode('ascii')
                break
        if value and (not value.isdecimal() or len(value) > 16 or int(value) > 9007199254740991):
            raise SnapshotChanged('数量框内容超出已校准范围')
        if (self.read(address + NUMBER_EDIT, 8) != struct.pack('<Q', edit)
                or self.read(address + NUMBER_LIMITS, 16) != struct.pack('<2q', low, high)
                or self.read(edit + 0xE8, 16) != ref or self.snapshot(address) != menu):
            raise SnapshotChanged('数量对话正在变化')
        return dict(value=int(value) if value else None, minimum=low, maximum=high)

    def read_modal_state(self, snapshot):
        """Read the sampled modal return fields and require this dialog at stack top."""
        menu = snapshot['menu']
        if not snapshot['writable'] or menu['dialog_type'] not in (0,1,4,6,7,16):
            raise SnapshotChanged('当前对话结构尚未适配')
        address = menu['identity'][0]
        header = self.read(address, 0x2D4)
        head_raw = self.read(self.base + MODAL_STACK, 8)
        head = struct.unpack('<Q', head_raw)[0]
        if not 0x10000 <= head < 0x800000000000:
            raise SnapshotChanged('当前模态对话栈未确认')
        top_raw = self.read(head, 8)
        if struct.unpack('<Q', top_raw)[0] != address:
            raise SnapshotChanged('当前对话不是模态栈顶，禁止提交')
        final = self.read(address, len(header))
        if (any(final[a:b] != header[a:b] for a,b in
                ((0,8),(0x3C,0x40),(MODAL_RESULT,MODAL_ENDED+4),(0x2B8,0x2C0),(0x2C8,0x2D4)))
                or self.read(self.base + MODAL_STACK, 8) != head_raw
                or self.read(head, 8) != top_raw or self.snapshot(address) != menu):
            raise SnapshotChanged('模态对话状态正在变化')
        return dict(return_code=struct.unpack_from('<i',header,MODAL_RESULT)[0],
                    ended=struct.unpack_from('<I',header,MODAL_ENDED)[0],
                    callback=struct.unpack_from('<Q',header,0x2B8)[0],
                    mode=struct.unpack_from('<I',header,0x2C8)[0],
                    created=struct.unpack_from('<I',header,0x3C)[0], stack_head=head)

    def decode_elements(self, raw):
        rows = []
        for offset in range(0, len(raw), ELEMENT_SIZE):
            kind = struct.unpack_from("<I", raw, offset)[0]
            text = ""
            if kind in (0, 1):
                text_pointer = struct.unpack_from("<Q", raw, offset + 0x28)[0]
                if text_pointer:
                    try:
                        text = read_string(self, text_pointer, 65536)[:-1].decode("cp950")
                    except ValueError as error:
                        raise SnapshotChanged(f'NPC菜单文字尚未稳定：{error}') from error
            rows.append(dict(kind=kind, text=text))
        return rows

    def read_menu_elements(self, expected):
        """Read the rendered elements belonging to the expected active dialog."""
        current = self.read_menu()
        if not self._stack_bound or current != expected:
            raise SnapshotChanged('当前对话已更换')
        snapshot, elements = self.snapshot(expected['identity'][0], with_elements=True)
        if snapshot != expected or self.read_menu() != expected:
            raise SnapshotChanged('读取元素期间对话已更换')
        return elements

    def snapshot(self, address, *, with_elements=False):
        self.checkpoint()
        header = self.read(address, 0x7A0)
        if struct.unpack_from('<Q', header)[0] != self.base + DIALOG_VTABLE:
            raise SnapshotChanged('菜单窗口已更换')
        # shortcut: type 1 selection was sampled in one dialog; recalibrate other button layouts before writing.
        dialog_type = struct.unpack_from('<i', header, 0x2D0)[0]
        if dialog_type not in (0, 1, 4, 6, 7, 16):
            raise SnapshotChanged('当前窗口不是支持的对话框')
        index, choices, count, pointers = None, 0, 0, b''
        if dialog_type in (6, 7, 16):
            index = struct.unpack_from('<i', header, 0x410)[0]
            choices = struct.unpack_from('<Q', header, 0x418)[0]
        array = struct.unpack_from('<Q', header, 0x798)[0]
        if array < 0x10000 or (dialog_type in (6, 7, 16) and choices < 0x10000):
            raise SnapshotChanged('菜单选项尚未就绪')
        if dialog_type in (6, 7, 16):
            count_raw = self.read(choices - 8, 4)
            count = struct.unpack('<I', count_raw)[0]
            if not 0 <= index < count <= 2000:
                raise SnapshotChanged('菜单选择索引无效')
            pointers = self.read(choices, count * 8)
        element_count_raw = self.read(array - 8, 4)
        element_count = struct.unpack('<I', element_count_raw)[0]
        if not 1 <= element_count <= 2000:
            raise SnapshotChanged('菜单文字数量无效')
        raw = self.read(array, element_count * ELEMENT_SIZE)
        rows = self.decode_elements(raw)
        text_parts, last_y = [], None
        for i, row in enumerate(rows):
            if row['kind'] not in (0, 1) or not row['text']:
                continue
            if struct.unpack_from('<i', raw, i * ELEMENT_SIZE + 0x48)[0] >= 0:
                continue
            y = struct.unpack_from('<i', raw, i * ELEMENT_SIZE + 0x3C)[0]
            if last_y is not None and y != last_y:
                text_parts.append('\n')
            text_parts.append(row['text'])
            last_y = y
        options, seen_pointers = [], set()
        for pointer in struct.unpack(f'<{count}Q', pointers):
            offset = pointer - array
            if offset < 0 or offset % ELEMENT_SIZE or offset // ELEMENT_SIZE >= len(rows):
                raise SnapshotChanged('菜单选项不属于当前文字数组')
            if struct.unpack_from('<I', raw, offset)[0] != 4:
                raise SnapshotChanged('菜单选项标记未确认')
            if pointer in seen_pointers:
                raise SnapshotChanged('菜单选项引用重复')
            seen_pointers.add(pointer)
            selection = struct.unpack_from('<i', raw, offset + 0x48)[0]
            if selection < 0:
                raise SnapshotChanged('菜单选项编号无效')
            # A game ID can occur at multiple markers, each with its own label.
            elements = []
            for i in range(offset // ELEMENT_SIZE + 1, len(rows)):
                row = rows[i]
                if row['kind'] == 4:
                    break
                if struct.unpack_from('<i', raw, i * ELEMENT_SIZE + 0x48)[0] == selection:
                    elements.append(row)
            label = ''.join(row['text'] for row in elements if row['kind'] in (0, 1)).strip()
            if not label and not any(row['kind'] == 2 for row in elements):
                raise SnapshotChanged('存在没有可识别文字的菜单选项')
            options.append((selection, label))
        final = self.read(address, len(header))
        if (any(final[start:end] != header[start:end] for start, end in
                ((0, 8), (0x2D0, 0x2D4), (0x410, 0x420), (0x798, 0x7A0)))
                or (choices and (self.read(choices - 8, 4) != count_raw
                                 or self.read(choices, len(pointers)) != pointers))
                or self.read(array - 8, 4) != element_count_raw
                or self.read(array, len(raw)) != raw):
            raise SnapshotChanged('菜单正在更新，请重新读取')
        snapshot = dict(identity=(address, array, choices, tuple(options)),
                        index=index, options=tuple(options), text=''.join(text_parts).strip(),
                        dialog_type=dialog_type)
        if with_elements:
            for i, row in enumerate(rows):
                offset = i * ELEMENT_SIZE
                tag, item_id = struct.unpack_from('<2I', raw, offset + 4)
                row['item_id'] = item_id if row['kind'] == 0 and tag == 1 else None
                row['line_end'] = struct.unpack_from('<I', raw, offset + 0x50)[0] == 1
            return snapshot, rows
        return snapshot

    def discover_menu(self):
        matches = []
        for position, raw in self.memory_chunks():
            words = np.frombuffer(raw, dtype='<u8', count=len(raw) // 8)
            for index in np.flatnonzero(words == self.base + DIALOG_VTABLE):
                address = position + int(index) * 8
                try:
                    matches.append(self.snapshot(address))
                except (SnapshotChanged, ValueError, UnicodeError):
                    continue
        if len(matches) != 1:
            raise SnapshotChanged('未找到唯一的可识别对话框，请打开对话框后重新读取')
        return self.snapshot(matches[0]['identity'][0])


def select_option(reader, initial, target, executor):
    """Move one row at a time; never press Enter or retry an unconfirmed key."""
    if not 0 <= target < len(initial['options']):
        raise ValueError('目标选项不存在')
    if reason := selection_block_reason(initial['options']):
        raise ValueError(reason)
    current = initial
    try:
        for _ in range(len(initial['options']) + 1):
            executor.check()
            current = reader.snapshot(initial['identity'][0])
            if current['identity'] != initial['identity']:
                raise SnapshotChanged('菜单已变化，请重新读取选项')
            if current['index'] == target:
                return current
            step = 1 if target > current['index'] else -1
            key = 0x28 if step > 0 else 0x26
            executor.check()
            executor.key(key, True)
            try:
                executor.wait(.06)
            finally:
                executor.key(key, False)
            deadline = time.monotonic() + 1
            while True:
                executor.wait(.05)
                updated = reader.snapshot(initial['identity'][0])
                if updated['identity'] != initial['identity']:
                    raise SnapshotChanged('按键期间菜单已变化')
                if updated['index'] != current['index']:
                    if updated['index'] != current['index'] + step:
                        raise SnapshotChanged('指针移动异常，已停止')
                    break
                if time.monotonic() >= deadline:
                    raise RuntimeError('方向键后指针未移动，已停止；请检查游戏是否接收按键')
        raise RuntimeError('选择步骤超限，已停止')
    finally:
        executor.release_all()
