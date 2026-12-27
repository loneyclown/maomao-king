"""Pirate map 3: clear, use long-distance teleports, skip side doors."""
from .pirate import PirateMap, run_route
SCRIPT_ID = 'party/pirate/map3'
LABEL = '海盗船 · 地图3'

class Route(PirateMap):
    map_id, destination, label = 925100200, 925100400, LABEL

    def execute(self):
        self.io.tap(0x70)
        self.clear()
        self.portal(2133, 238, teleports=True)

def run(game_exe, stop, report):
    return run_route(game_exe, stop, report, Route)
