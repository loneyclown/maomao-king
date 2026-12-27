"""Independent pirate-map entries only; no full-circuit counter."""
from . import pirate_map1, pirate_map2, pirate_map3, pirate_map4, pirate_map5, pirate_map6
ROUTES = {module.SCRIPT_ID: module for module in
          (pirate_map1, pirate_map2, pirate_map3, pirate_map4, pirate_map5, pirate_map6)}
LABELS = {key: module.LABEL for key, module in ROUTES.items()}

def choices():
    return [dict(id=key, label=module.LABEL,
                 description=f'后台单图测试 · 地图{module.Route.map_id}，成功到{module.Route.destination}即停止')
            for key, module in ROUTES.items()]
