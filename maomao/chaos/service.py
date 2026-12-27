"""Persistent chaos settings using the common atomic document store."""
from copy import deepcopy
from pathlib import Path

from ..storage import JsonStore
from .engine import ChaosUpgrade, validate_chaos_upgrade
from ..menu_pointer import MenuReader
from ..dialog import DialogClient
from .memory import MemoryChaosUpgrade


SCRIPT_ID = "chaos/three"
MEMORY_SCRIPT_ID = "chaos/memory"
DEFAULT = dict(version=1, max_rounds=100, allow_attack_swap=False, allow_stat_swap=False, allow_cumulative=False,
               minimums={group: {name: 0 for name in ("力量", "敏捷", "智力", "运气", "物理攻击", "魔法攻击")}
                         for group in ("single", "total")})


def validate(document):
    if not isinstance(document, dict) or document.get("version") != 1:
        raise ValueError("强混配置版本无效")
    validate_chaos_upgrade(document)
    return document


class ChaosService:
    def __init__(self, data):
        self.store = JsonStore(data / "chaos.json", lambda: DEFAULT, validate)

    def prepare(self, game_exe):
        if not game_exe or not Path(game_exe).is_file():
            raise ValueError("请先在守护设置选择游戏 EXE")
        return dict(deepcopy(self.store.read()["document"]), game_exe=game_exe)

    def run(self, config, desktop, executor, stop, report, progress):
        reader = MenuReader(config["game_exe"], stop)
        try:
            return ChaosUpgrade(desktop, executor, config, reader, report, progress).run()
        finally:
            reader.close()

    def run_memory(self, config, stop, report, progress):
        reader = DialogClient(config['game_exe'], stop)
        try:
            return MemoryChaosUpgrade(None, None, config, reader, report, progress).run()
        finally:
            reader.close()
