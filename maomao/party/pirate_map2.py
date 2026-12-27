"""Pirate map 2: exactly two right teleports, real inventory counts and guarded NPC steps."""
from .pirate import PirateMap, run_route
SCRIPT_ID = 'party/pirate/map2'
LABEL = '海盗船 · 地图2'

class Route(PirateMap):
    map_id, destination, label = 925100100, 925100200, LABEL

    def execute(self):
        for _ in range(2):
            self.io.teleport('right')
        self.io.tap(0x70)
        self.collect({4001120: 20, 4001121: 20, 4001122: 20}, timeout=60)
        self.io.move(87)
        if self.same_map()['y'] > -5:
            self.io.up()
        for expected in ('中級', '老手', '下一階段'):
            self.io.npc()
            self.io.acknowledge(expected)
        self.portal(1324, 238, teleports=True)

def run(game_exe, stop, report):
    return run_route(game_exe, stop, report, Route)
