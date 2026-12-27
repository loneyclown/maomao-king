"""Add library types and import the verified familiar definitions once."""
from copy import deepcopy
import json
from pathlib import Path
import re

from .template_rules import normalize_text


def familiar_catalog():
    return json.loads(Path(__file__).with_name('familiar-options.json').read_text(encoding='utf-8'))


def familiar_templates():
    grouped = {}
    for row in familiar_catalog()['options']:
        pair = row['normal'], row['special']
        grouped.setdefault(pair, []).append(row)
    result = {}
    for (text, _), options in grouped.items():
        index = 0
        def field(match):
            nonlocal index
            index += 1
            return '{数值}' if index == 1 else '{数值' + str(index) + '}'
        pattern = re.sub(r'[+-]?\d+(?:\.\d+)?', field, text.strip())
        name = text.split(':')[0].strip() if ':' in text else pattern
        if ':' in text:
            name += '（百分比）' if text.endswith('%') else '（固定值）'
        result['familiar-' + str(options[0]['id'])] = dict(
            name=name, text=pattern, regex=False, variants=[], type_id='familiar',
            familiar=dict(grade_code=4, options=deepcopy(options)))
    return result


def upgrade(document):
    document.setdefault('types', {'general': '通用'})
    document['types'].setdefault('general', '通用')
    for item in document['templates'].values():
        item.setdefault('type_id', 'general')
    if document.get('familiar_catalog_version') == 1:
        return document
    document['types'].setdefault('familiar', '怪怪')
    for key, seed in familiar_templates().items():
        if key in document['templates']:
            raise ValueError('怪怪内置词条ID与现有词条冲突，未覆盖原配置')
        equivalent = [item for item in document['templates'].values()
                      if item['type_id'] == 'general' and not item.get('regex', False)
                      and normalize_text(item['text'], {}) == normalize_text(seed['text'], {})]
        if len(equivalent) == 1:
            equivalent[0].update(type_id='familiar', familiar=deepcopy(seed['familiar']))
        else:
            document['templates'][key] = seed
    document['familiar_catalog_version'] = 1
    return document
