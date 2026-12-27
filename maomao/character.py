"""Live character and daily handbook data for the dashboard."""
from contextlib import closing
from datetime import datetime
import re
from pathlib import Path
import threading

from .arcane_park import HANDBOOK_OPTIONS, is_handbook_directory
from .chat.native import GameUnavailable, SnapshotChanged
from .chat.rewards import RewardLog
from .garden import GardenReader, choose, observe, open_system, require_map
from .guard.native import LocationReader
from .menu_pointer import MODAL_STACK
from .widgets import CHARACTER_WIDGET
from .windows.desktop import Cancelled, Changed


HANDBOOK_TITLE = re.compile(r'^★\s*每\s*日\s*手\s*冊\s*★')


def is_handbook(menu):
    return menu['options'] == HANDBOOK_OPTIONS and HANDBOOK_TITLE.match(menu['text'])


def read_handbook(game_exe, expected, stop):
    with closing(GardenReader(game_exe, stop)) as reader:
        def check_character():
            if (reader.process_identity, *reader.character_identity()) != expected:
                raise Changed('同步备忘期间角色已切换')

        check_character()
        origin = reader.position()['map_id']
        state = observe(reader) if reader.qword(reader.base + MODAL_STACK) else None
        already_open = state is not None and is_handbook(state['menu'])
        if not already_open:
            if state is not None and is_handbook_directory(state['menu']) and state['confirmable']:
                reader.dismiss_list(state)
                state = observe(reader, after=state['menu'])
            system = open_system(reader, state, retry_map=origin)
            check_character()
            require_map(reader, origin, '读取每日备忘前')
            state = choose(reader, system, 129)
        if state is None or not is_handbook(state['menu']):
            raise Changed('未确认游戏备忘的《每日手冊》')
        check_character()
        require_map(reader, origin, '读取每日备忘')
        text = state['menu']['text']
        if not already_open:
            returned = choose(reader, state, 10087)
            if returned is not None and is_handbook_directory(returned['menu']) and returned['confirmable']:
                reader.dismiss_list(returned)
        check_character()
        return text


def handbook_text(text):
    text = re.sub(r'\(\s*(\d+)\s*/\s*(\d+)\s*\)', r'(\1/\2)', text)
    lines = [line.strip() for line in text.splitlines()]
    return '\n'.join(part for line in lines if line and not HANDBOOK_TITLE.match(line)
                     and line.strip('=') for part in re.split(r' {2,}(?=\S)', line))


class CharacterProfile:
    reader_type = LocationReader

    def __init__(self):
        self.lock = threading.Lock()
        self._stop = threading.Event()
        self._worker = None
        self.clear()

    def clear(self, message='等待登录角色'):
        with self.lock:
            self._state = dict(message=message)
            self._identity = None

    def start(self, game_exe):
        with self.lock:
            if self._worker is not None or self._stop.is_set():
                return
            self._worker = threading.Thread(target=self._run, args=(game_exe,), name='character-reader')
            self._worker.start()

    def close(self):
        with self.lock:
            self._stop.set()
            worker = self._worker
        if worker:
            worker.join()

    def _run(self, game_exe):
        reader = None
        try:
            while not self._stop.is_set():
                delay = .5
                try:
                    if reader is None:
                        path = game_exe()
                        if not isinstance(path, str) or not Path(path).is_file():
                            self.clear('请在守护设置选择游戏 EXE')
                            self._stop.wait(1)
                            continue
                        reader = self.reader_type(path, self._stop)
                    self.sample(reader, self.identity(reader))
                except GameUnavailable as error:
                    if reader:
                        reader.close()
                        reader = None
                    self.clear(str(error))
                except SnapshotChanged:
                    self.clear()
                except (OSError, RuntimeError, ValueError) as error:
                    if reader:
                        reader.close()
                        reader = None
                    self.clear(str(error))
                    delay = 3
                self._stop.wait(delay)
        except Cancelled:
            pass
        finally:
            if reader:
                reader.close()
            self.clear()

    @staticmethod
    def identity(reader):
        try:
            return reader.process_identity, *reader.character_identity()
        except SnapshotChanged:
            return None

    def sample(self, reader, identity):
        if identity is None:
            self.clear()
            return
        level = location = None
        try:
            level = reader.character_level()
        except SnapshotChanged:
            pass
        try:
            location = reader.location()
        except (SnapshotChanged, UnicodeError):
            try:
                location = reader.position()
            except SnapshotChanged:
                pass
        if location is None or self.identity(reader) != identity:
            self.clear()
            return
        with self.lock:
            self._identity = identity
            self._state = dict(name=identity[2], level=level, location=location)

    def snapshot(self):
        with self.lock:
            return self._state.copy(), self._identity


def register_widgets(registry, profile, chat, automation):
    rewards = RewardLog(chat.log_file)

    def snapshot():
        state, identity = profile.snapshot()
        name = state.get('name')
        location = state.get('location') or {}
        map_name = '－'.join(location[key] for key in ('region', 'map_name') if location.get(key))
        map_id = location.get('map_id')
        map_text = f'{map_name}（{map_id}）' if map_name else map_id
        now = datetime.now()
        day = now.date().isoformat()
        trade, bosses, key_drops = rewards.read(name, day) if name else (None, [], 0)
        handbook = automation.handbook_status(identity, day)
        return dict(
            message=state.get('message', ''),
            metrics=[dict(label='名称', value=name or '未确认'),
                     dict(label='等级', value=state.get('level') or '未确认'),
                     dict(label='当前坐标', value=f"X {location['x']}，Y {location['y']}" if location else '未确认'),
                     dict(label='当前地图', value=map_text if map_id is not None else '未确认')],
            overview=dict(day=day, handbook=handbook, trade=trade, bosses=bosses, key_drops=key_drops),
            actions=[dict(id='refresh', label='同步', enabled=bool(identity) and not automation.status()['active']),
                     dict(id='sync_boss', label='同步日志', enabled=bool(name))])

    def refresh(_):
        _, identity = profile.snapshot()
        if identity is None:
            raise ValueError('尚未确认当前角色')
        automation.start_handbook(chat.game_exe(), identity)

    def sync_boss(_):
        state, _ = profile.snapshot()
        name = state.get('name')
        if not name:
            raise ValueError('尚未确认当前角色')
        rewards.read(name, datetime.now().date().isoformat(), rebuild=True)

    registry.register(CHARACTER_WIDGET, '角色概览', snapshot, dict(refresh=refresh, sync_boss=sync_boss),
                      sizes=('4x2', '4x4'))
