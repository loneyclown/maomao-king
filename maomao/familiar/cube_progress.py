"""Saved progress for a manually resumed cube batch."""
import hashlib
import json

from ..windows.desktop import Changed, path_key
from .cube import TARGET_FIELDS


def configuration_key(snapshot):
    doc, preset = snapshot['attributes'], snapshot['preset']
    presets = snapshot.get('presets', [preset])
    rules = [rule_configuration(doc, rule) for rule in presets]
    data = rules[0] if len(rules) == 1 else rules
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()


def rule_configuration(doc, preset):
    data = dict(game_exe=path_key(doc['game_exe']), rule=preset['id'], kind=preset['kind'],
                config=preset['config'], min_confidence=preset.get('min_confidence', .8))
    groups = preset['config']['groups'] if preset['kind'] == 'template' else []
    premium = preset.get('premium_groups', [])
    if premium:
        data['premium_groups'] = premium
    if groups or premium:
        data['aliases'] = list(doc.get('aliases', {}).items())
        data['templates'] = {c['template']: doc['templates'][c['template']]
                             for group in groups + premium for c in group['conditions']}
    return data


def result_key(current):
    return dict(target=[current[key] for key in TARGET_FIELDS],
                options=[option['id'] for option in current['options']], remaining=current['remaining'])


def stop_stock(batch):
    return max(0, batch['starting_stock'] - batch['maximum'])


def validate(batch):
    if type(batch['version']) is not int or batch['version'] not in (1, 2) or any(
            not isinstance(batch[key], str) or not batch[key] for key in ('id', 'configuration')):
        raise ValueError('怪怪方块恢复记录格式无效')
    maximum, pending = batch['maximum'], batch['pending']
    if type(maximum) is not int or not 1 <= maximum <= 1000000 or type(pending) is not bool:
        raise ValueError('怪怪方块恢复记录的上限或确认状态无效')
    last = batch['last']
    if (type(last['remaining']) is not int or last['remaining'] < 0
            or not isinstance(last['target'], list) or len(last['target']) != len(TARGET_FIELDS)
            or not isinstance(last['options'], list) or len(last['options']) != 3
            or any(type(value) is not int for value in last['target'] + last['options'])):
        raise ValueError('怪怪方块恢复记录的目标或库存无效')
    if batch['version'] == 1:
        used = batch['used']
        if type(used) is not int or not 0 <= used <= maximum:
            raise ValueError('旧版怪怪方块恢复记录的计数无效')
        batch = dict(batch, version=2, starting_stock=last['remaining'] + used)
        del batch['used']
    starting_stock = batch['starting_stock']
    if (type(starting_stock) is not int or not last['remaining'] <= starting_stock <= 2147483647
            or (pending and last['remaining'] <= stop_stock(batch))):
        raise ValueError('怪怪方块恢复记录的起始库存或确认状态无效')
    return batch


def check_resume(batch, current, *, old_dialog_resolved=False):
    key = result_key(current)
    last = batch['last']
    if key['target'] != last['target']:
        raise Changed('恢复失败：请放回原怪怪和原方块格子')
    if batch['pending']:
        if key['remaining'] != last['remaining'] - 1 and not (old_dialog_resolved and key == last):
            raise Changed('恢复失败：上次确认的扣量仍无法核对，请确认游戏内的库存和结果')
    elif key['remaining'] > last['remaining']:
        raise Changed(f"恢复失败：方块库存高于存档（存档 {last['remaining']}，当前 {key['remaining']}）")
