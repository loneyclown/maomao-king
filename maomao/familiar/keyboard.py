"""A calibrated background space tap; cube confirmation remains memory-submitted."""
import struct
import threading
import time

from ..chat.native import SnapshotChanged
from ..dialog import DialogClient
from ..event_log import event
from ..windows.desktop import Changed
from .input import INPUT, POOL, QUEUE, QUEUE_STATE, NativeDispatch, key_nodes, input_queue_empty


def open_space(executor, original, guard):
    r = executor.reader
    executor.check()
    guard()
    manager = r.qword(r.base + 0x95D4098)
    started = time.monotonic()
    reported = False
    while True:
        blocker = executor.input_blocker(manager)
        if blocker is None:
            root, pool = r.qword(r.base + INPUT), r.qword(r.base + POOL)
            devices, events = r.read(root + 0x28, 24), r.read(executor.app + 0xE0, 24)
            space = r.read(root + 0x884, 1)
            dormant = False
            if space not in (b'\0', b'\x39') and devices[8:16] == bytes(8) and r.read(root + 0x60, 4) == bytes(4):
                words = struct.unpack('<64I', r.read(root + 0x864, 256))
                space_word = words[0x20 // 4]
                # The disabled table can contain repeated allocator data, including the space slot.
                dormant = (space_word & 0xFF == space[0] and words.count(space_word) >= 4
                           and not executor.user.GetAsyncKeyState(0x20) & 0x8000)
            if space == b'\0' or dormant:
                break
            blocker = f'后台空格状态未释放（读值 {space.hex().upper()}）'
        guard()
        elapsed = time.monotonic() - started
        if elapsed >= 60:
            raise Changed(f'怪怪输入等待60秒超时（{blocker}），尚未发送下一次空格')
        if elapsed >= 3 and not reported:
            event(f'后台洗怪怪等待输入恢复（{blocker}），最多等待60秒')
            reported = True
        executor.wait(.05)
    repeat = r.read(root + 0x964, 16)
    if (not executor.input_ready(manager) or executor.observe(r.poll) != original
            or not struct.unpack_from('<Q', devices)[0]
            or events != r.read(root + 0x48, 24)
            or r.read(root + 0xE4, 4) != struct.pack('<I', 0x39)
            or r.read(root + 0x96C, 4) != bytes(4)
            or not input_queue_empty(r, root)):
        raise Changed('后台空格的焦点、按键或输入环境不符，未发送')
    if reported:
        event('后台洗怪怪输入已恢复，继续当前任务')

    def ready(stage):
        executor.check()
        if (r.poll() != original or r.qword(r.base + INPUT) != root
                or r.read(root + 0x28, 24) != devices
                or r.read(root + 0x48, 24) != events
                or r.read(executor.app + 0xE0, 24) != events
                or r.read(root + 0x964, 16) != repeat
                or r.read(root + 0x884, 1) != space
                or (dormant and (r.read(root + 0x60, 4) != bytes(4)
                                 or (stage == 0 and executor.user.GetAsyncKeyState(0x20) & 0x8000)))
                or not input_queue_empty(r, root)
                or struct.unpack('<I', r.read(executor.app + 0x130, 4))[0] not in (0, 1)):
            raise Changed('后台空格投递期间目标或输入环境变化，已停止且不重发')
        if not executor.input_ready(manager):
            if stage == 0 or executor.confirmation()['result'] != original:
                raise Changed('后台空格的目标焦点已改变')

    with DialogClient._write_handle(r) as handle:
        dispatch = NativeDispatch(r, handle)
        allocation, original_stop = None, r.stop
        try:
            dispatch.prepare_event(struct.unpack_from('<Q', events, 16)[0])
            allocation = r.api.VirtualAllocEx(handle, None, 4096, 0x3000, 4)
            if not allocation:
                raise OSError('无法分配后台空格消息数据')
            dispatch.write(allocation, key_nodes(allocation, r.base, 0x20, 0x39))
            guard()
            executor.observe(lambda: ready(0))
            # Finish this one release before honoring cancellation; never confirm during this interval.
            r.stop = threading.Event()
            with dispatch.paused():
                if r.read(pool + 0x18, 12) != bytes(12):
                    raise Changed('后台空格节点池正在使用，未发送')
                dispatch.patch_dispatch()
                dispatch.restore_active = executor.app + 0x130
            for stage in range(2):
                node = allocation + stage * 64
                deadline = time.monotonic() + 1
                while True:
                    try:
                        with dispatch.paused():
                            ready(stage)
                            dispatch.write(executor.app + 0x130, struct.pack('<I', 1))
                            dispatch.published_nodes.add(node)
                            try:
                                dispatch.write(root + QUEUE + 8, struct.pack('<2Q', node + 0x28, node + 0x28))
                                dispatch.write(root + QUEUE + 4, struct.pack('<I', 1))
                            except BaseException:
                                dispatch.write(root + QUEUE_STATE, bytes(20))
                                dispatch.published_nodes.discard(node)
                                raise
                        break
                    except SnapshotChanged as error:
                        # Only pre-publication reads raise SnapshotChanged; resume before observing again.
                        if time.monotonic() >= deadline:
                            raise SnapshotChanged('后台空格投递前内存持续未稳定，未重发消息：' + str(error)) from error
                        executor.wait(.02)
                if not r.api.SetEvent(dispatch.local_event):
                    raise OSError('无法唤醒后台空格事件')
                deadline = time.monotonic() + 1
                while r.read(root + QUEUE + 4, 4) != bytes(4):
                    if time.monotonic() >= deadline:
                        raise TimeoutError('后台空格未消费，已停止且不重发')
                    executor.wait(.005)
                executor.wait(.12)
        finally:
            try:
                try:
                    dispatch.restore_activity()
                finally:
                    try:
                        if allocation:
                            if dispatch.published_nodes:
                                if not dispatch.cleanup(root, pool, allocation)['cleaned']:
                                    raise RuntimeError('后台空格消息归属未恢复，请重启游戏')
                            elif not r.api.VirtualFreeEx(handle, allocation, 0, 0x8000):
                                raise OSError('无法释放后台空格消息')
                    finally:
                        if dispatch.local_event:
                            r.api.CloseHandle(dispatch.local_event)
                        r.api.CloseHandle(dispatch.suspend_handle)
            finally:
                r.stop = original_stop
    r.checkpoint()
    if (r.read(root + 0x28, 24) != devices or r.read(root + 0x964, 16) != repeat
            or r.read(root + 0x884, 1) != space):
        raise Changed('后台空格结束后输入状态变化，已停止')
    deadline, previous = time.monotonic() + 3, None
    while time.monotonic() < deadline:
        guard()
        try:
            current = executor.confirmation()
        except SnapshotChanged:
            previous = None
        else:
            if current == previous and current['result'] == original:
                return current
            previous = current
        executor.wait(.1)
    raise TimeoutError('后台空格未打开可验证的重设提示，已停止且不重发')
