"""User-calibrated fixed party entrance point."""
from ..actions.model import baseline, position
from ..storage import JsonStore
from ..windows.desktop import path_key


def validate(document):
    if (not isinstance(document,dict) or document.get('version') != 1
            or not isinstance(document.get('game_exe'),str)):
        raise ValueError('组队入口配置无效')
    point, size = document.get('point'), document.get('baseline')
    if point is not None:
        if not isinstance(point,dict) or set(point) != {'x','y'}:
            raise ValueError('请用准心标定大厅NPC')
        baseline(size)
        position(point,size)
    elif size is not None:
        raise ValueError('入口基准缺少准心位置')
    return document


def store(data):
    return JsonStore(data/'party.json',
                     lambda:dict(version=1,game_exe='',baseline=None,point=None),validate)


def require(document, game_exe=None):
    validate(document)
    if document['point'] is None:
        raise ValueError('请先在组队页面用准心标定大厅NPC')
    if game_exe is not None and path_key(document['game_exe']) != path_key(game_exe):
        raise ValueError('组队入口标定的游戏EXE已变化，请重新标定')
    return document
