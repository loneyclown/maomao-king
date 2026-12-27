"""Pirate map 5: confirm clear, then jump and interact with the NPC."""
from .pirate import PirateMap, run_route
SCRIPT_ID = 'party/pirate/map5'
LABEL = '海盗船 · 地图5'
NPC_X = 1

class Route(PirateMap):
    map_id, destination, label = 925100500, 925100600, LABEL

    def execute(self):
        self.io.tap(0x70)
        self.clear()
        self.io.move(NPC_X)
        self.report(f'{self.label}：在邱翁下方跳跃并按F互动')
        deadline = self.clock()+20
        while self.clock() < deadline:
            if self.io.position()['map_id'] != self.map_id:
                return
            self.io.jump_interact()
            self.io.pause(.45)
        raise TimeoutError('跳跃按F互动超时，未进入地图6')

def run(game_exe, stop, report):
    return run_route(game_exe, stop, report, Route)
