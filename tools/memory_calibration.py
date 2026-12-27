"""Standalone labelled game-memory calibration, without game input or writes."""
import ctypes
from datetime import datetime
import json
import os
from pathlib import Path
import queue
import shutil
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk

import numpy as np
import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from maomao.chat.native import ChatReader, MemoryInfo, SnapshotChanged


class CaptureCancelled(Exception):
    pass


def writable_regions(reader):
    address = 0
    while True:
        info = MemoryInfo()
        if not reader.api.VirtualQueryEx(reader.handle, address, ctypes.byref(info), ctypes.sizeof(info)):
            break
        begin = info.base or 0
        end = begin + info.size
        if end <= address:
            raise RuntimeError('内存区域枚举未前进')
        address = end
        if (info.state == 0x1000 and info.kind == 0x20000 and not info.protect & 0x100
                and info.protect & 255 in (4, 8, 64, 128)):
            yield begin, end


def changed_spans(raw, original):
    """Return adjacent changed pages as byte ranges, including a short last page."""
    if original is None or len(raw) != len(original):
        return [(0, len(raw))] if raw else []
    if raw == original:
        return []
    full = len(raw) // 4096 * 4096
    a = np.frombuffer(raw, dtype=np.uint8, count=full).reshape(-1, 4096)
    b = np.frombuffer(original, dtype=np.uint8, count=full).reshape(-1, 4096)
    pages = list(np.flatnonzero(np.any(a != b, axis=1)))
    if raw[full:] != original[full:]:
        pages.append(full // 4096)
    spans = []
    for page in pages:
        start = int(page) * 4096
        end = min(start + 4096, len(raw))
        if spans and spans[-1][0] + spans[-1][1] == start:
            spans[-1] = (spans[-1][0], end - spans[-1][0])
        else:
            spans.append((start, end-start))
    return spans


def capture(reader, directory, label, stop, progress, baseline=None, regions=None):
    """Write baseline or changes relative to it. Partial captures stay incomplete."""
    regions = list(writable_regions(reader) if regions is None else regions)
    planned = sum(end-begin for begin, end in regions)
    if not planned:
        raise RuntimeError('未找到可读取的游戏私有可写内存')
    directory = Path(directory)
    identity = list(reader.process_identity)
    base_index = {}
    if baseline:
        baseline = Path(baseline)
        metadata = json.loads((baseline/'metadata.json').read_text(encoding='utf-8'))
        if not metadata['complete'] or metadata['identity'] != identity or metadata.get('baseline'):
            raise ValueError('游戏进程已变化或基线不完整，请新建采集会话')
        for row in map(json.loads, (baseline/'index.jsonl').read_text(encoding='utf-8').splitlines()):
            if 'offset' in row:
                base_index[(row['address'], row['size'])] = row['offset']
    directory.mkdir(parents=True, exist_ok=False)
    meta = dict(label=label, identity=identity, module_base=reader.base,
                baseline=str(baseline.resolve()) if baseline else None, complete=False,
                started=datetime.now().isoformat(), planned_bytes=planned,
                scope='Committed writable private memory; sequential, not atomic')
    read_bytes = saved = errors = 0
    began = time.monotonic()
    source = None
    try:
        if shutil.disk_usage(directory).free < planned + 1024**3:
            raise OSError('剩余磁盘不足，请至少预留本轮内存大小加 1 GB')
        (directory/'metadata.json').write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding='utf-8')
        source = (baseline/'memory.bin').open('rb') if baseline else None
        with (directory/'memory.bin').open('xb') as stream, (directory/'index.jsonl').open('x', encoding='utf-8') as index:
            for begin, end in regions:
                for address in range(begin, end, 4*1024*1024):
                    if stop.is_set():
                        raise CaptureCancelled('采集已取消，未完成样本不会作为基线')
                    reader.checkpoint()
                    size = min(4*1024*1024, end-address)
                    try:
                        raw = reader.read(address, size)
                    except SnapshotChanged:
                        errors += 1
                        index.write(json.dumps(dict(address=address, size=size, unreadable=True))+'\n')
                        read_bytes += size
                        progress(read_bytes, planned, saved)
                        continue
                    original = None
                    offset = base_index.get((address, size))
                    if source is not None and offset is not None:
                        source.seek(offset)
                        original = source.read(size)
                        if len(original) != size:
                            raise OSError('基线文件不完整，停止采集')
                    for start, length in changed_spans(raw, original):
                        index.write(json.dumps(dict(address=address+start, size=length, offset=stream.tell()))+'\n')
                        stream.write(raw[start:start+length])
                        saved += length
                    read_bytes += size
                    progress(read_bytes, planned, saved)
        meta.update(complete=True, saved_bytes=saved, unreadable_chunks=errors)
    except Exception as error:
        meta['error'] = str(error)
        raise
    finally:
        if source:
            source.close()
        meta.update(finished=datetime.now().isoformat(), seconds=time.monotonic()-began)
        (directory/'metadata.json').write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding='utf-8')
    return meta


LABELS = ['大厅静止', '大厅右移后', '大厅左移后', '地图1刚进入', '地图1飞翔开启',
          '地图1向上飞后', '地图1向下飞后', '地图1攻击前', '地图1通关后',
          '地图2刚进入', '地图2通关后', '地图3刚进入', '地图3通关后',
          '地图4入口', '地图4出口', '地图5刚进入', '地图5右移后',
          '地图5通关后', '领奖确认弹窗', '领奖后回大厅']


class CalibrationWindow:
    def __init__(self, root):
        self.root = root
        self.worker = None
        self.stop = threading.Event()
        self.events = queue.Queue()
        self.baseline = None
        self.number = 0
        self.session = ROOT/'cache'/'memory-calibration'/datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        root.title('御龙魔 · 内存校准测试')
        root.geometry('680x590')
        root.minsize(620, 520)
        root.protocol('WM_DELETE_WINDOW', self.close)
        box = ttk.Frame(root, padding=18)
        box.pack(fill='both', expand=True)
        ttk.Label(box, text='自己操作角色，停住后采集当前状态', font=('Microsoft YaHei UI', 15, 'bold')).pack(anchor='w')
        ttk.Label(box, text='首次：大厅静止 → 右移约1秒后 → 左移后。再逐图采“刚进入”和“通关后”。\n点击采集后倒数3秒，切回游戏；采集结束会响铃。全程只读，不发送游戏按键。',
                  wraplength=620, justify='left').pack(anchor='w', pady=(10, 12))
        ttk.Label(box, text='当前状态标签（可自行填写）：').pack(anchor='w')
        self.label = ttk.Combobox(box, values=LABELS)
        self.label.set(LABELS[0])
        self.label.pack(fill='x', pady=(4, 10))
        buttons = ttk.Frame(box)
        buttons.pack(fill='x')
        self.start_button = ttk.Button(buttons, text='采集当前状态（3秒后）', command=self.start)
        self.start_button.pack(side='left')
        self.cancel_button = ttk.Button(buttons, text='取消采集', command=self.stop.set, state='disabled')
        self.cancel_button.pack(side='left', padx=8)
        ttk.Button(buttons, text='打开记录目录', command=self.open_folder).pack(side='right')
        self.progress = ttk.Progressbar(box, maximum=100)
        self.progress.pack(fill='x', pady=(15, 6))
        self.status = tk.StringVar(value='尚未采集。首次保存完整基线，之后只保存相对基线变化的内存页。')
        ttk.Label(box, textvariable=self.status, wraplength=620).pack(anchor='w')
        self.log = tk.Text(box, height=13, wrap='word', state='disabled')
        self.log.pack(fill='both', expand=True, pady=10)
        ttk.Label(box, text='采集中请保持角色不动。基线约8GB，请留足磁盘；不要删除会话里的基线。\n同一会话请勿重启游戏。遇到权限拒绝，请关闭后右键启动脚本，以管理员身份运行。',
                  wraplength=620, justify='left').pack(anchor='w')
        self.root.after(100, self.poll)

    def append(self, text):
        self.log.configure(state='normal')
        self.log.insert('end', datetime.now().strftime('%H:%M:%S ') + text + '\n')
        self.log.see('end')
        self.log.configure(state='disabled')

    def start(self):
        if self.worker and self.worker.is_alive():
            return
        label = self.label.get().strip()
        if not label or len(label) > 120:
            self.status.set('请填写1～120字的状态标签')
            return
        self.stop.clear()
        self.start_button.configure(state='disabled')
        self.label.configure(state='disabled')
        self.cancel_button.configure(state='normal')
        self.progress['value'] = 0
        self.append('准备采集：'+label)
        self.number += 1
        destination = self.session/f'{self.number:03d}'
        self.worker = threading.Thread(target=self.run, args=(label, destination), daemon=False)
        self.worker.start()

    def run(self, label, destination):
        reader = None
        try:
            for seconds in (3, 2, 1):
                self.events.put(('status', f'{seconds}秒后采集，请切回游戏并保持角色静止'))
                if self.stop.wait(1):
                    raise CaptureCancelled('已取消')
            self.events.put(('status', '正在验证游戏连接…'))
            matches = [p for p in psutil.process_iter(['name', 'exe'])
                       if (p.info['name'] or '').lower() == 'maplestory.exe']
            if len(matches) != 1:
                raise ValueError('请只打开一个 MapleStory.exe 游戏客户端')
            reader = ChatReader(matches[0].info['exe'], self.stop)
            last_update = 0

            def progress(done, total, saved):
                nonlocal last_update
                now = time.monotonic()
                if now-last_update >= .2 or done == total:
                    self.events.put(('progress', (done, total, saved)))
                    last_update = now

            result = capture(reader, destination, label, self.stop, progress, self.baseline)
            self.events.put(('done', (destination, result)))
        except Exception as error:
            self.events.put(('error', '已取消' if self.stop.is_set() else str(error)))
        finally:
            if reader:
                reader.close()
            self.events.put(('finished', None))

    def poll(self):
        while True:
            try:
                event, value = self.events.get_nowait()
            except queue.Empty:
                break
            if event == 'status':
                self.status.set(value)
            elif event == 'progress':
                done, total, saved = value
                self.progress['value'] = done/total*100
                self.status.set(f'采集中 {done/total:.0%} · 扫描 {done/1024**3:.2f}/{total/1024**3:.2f} GB · 保存 {saved/1024**3:.2f} GB')
            elif event == 'done':
                path, result = value
                if self.baseline is None:
                    self.baseline = path
                message = f"完成【{result['label']}】：{result['seconds']:.1f}秒，保存{result['saved_bytes']/1024**2:.0f} MB，{result['unreadable_chunks']}块未读到"
                self.status.set('采集完成，可以继续操作角色并采下一个状态。')
                self.append(message)
                self.root.bell()
            elif event == 'error':
                self.status.set('采集未完成：'+value)
                self.append('未完成：'+value)
                self.root.bell()
            elif event == 'finished':
                self.start_button.configure(state='normal')
                self.label.configure(state='normal')
                self.cancel_button.configure(state='disabled')
        self.root.after(100, self.poll)

    def open_folder(self):
        self.session.mkdir(parents=True, exist_ok=True)
        os.startfile(self.session)

    def close(self):
        self.stop.set()
        if self.worker and self.worker.is_alive():
            self.status.set('正在结束采集并保存未完成标记…')
            self.root.after(100, self.close)
        else:
            self.root.destroy()


if __name__ == '__main__':
    root = tk.Tk()
    CalibrationWindow(root)
    root.mainloop()
