"""Pirate map 6: click Rain and verify the public party lobby."""
from .pirate import PirateMap, run_route
SCRIPT_ID = 'party/pirate/map6'
LABEL = '海盗船 · 地图6'
RAIN_NPC = 2094001
# shortcut: screenshot calibration applies only at the verified spawn and client size.
SPAWN_CLICK = ((-16, 238), (698, -24), (1160, 376))

class Route(PirateMap):
    map_id, destination, label = 925100600, 100030301, LABEL

    def execute(self):
        self.io.npc(destination=self.destination, npc_id=RAIN_NPC, spawn_click=SPAWN_CLICK)

def run(game_exe, stop, report):
    return run_route(game_exe, stop, report, Route)
