"""The user's third escape map reuses map 1's flight route with its actual map identity."""
from .escape import EscapeMap1, run as run_flight

SCRIPT_ID = 'party/escape/map3'
MAP_ID = 921160500
FLIGHT_MAPS = (921160300, 921160400, 921160500)


class EscapeMap3(EscapeMap1):
    map_id = MAP_ID
    map_ids = FLIGHT_MAPS
    map_name = '最后的陷阱'
    stage_number = 3

    def run(self):
        try:
            deadline = self.clock()+60
            while True:
                location, _ = self.sample(other_map=True)
                if location['map_id'] in self.map_ids:
                    self.map_id = location['map_id']
                    self.map_name = location.get('map_name',f'飞行关卡 {self.map_id}')
                    self.report(f'{self.label}：确认实际飞行地图 {self.map_id}')
                    return super().run()
                if self.clock() >= deadline:
                    raise TimeoutError('60秒内未进入逃脱地图3飞行关卡，未发送按键')
                self.executor.wait(.1)
        finally:
            self.release()


def run(game_exe, executor, stop, report):
    return run_flight(game_exe, executor, stop, report, loop_type=EscapeMap3)
