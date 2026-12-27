"""Literal/regex numeric templates and distinct-row matching across groups."""
from copy import deepcopy
from decimal import Decimal, InvalidOperation
import re
import unicodedata
import time
import regex
from opencc import OpenCC
from .text_rules import Matcher

_SCRIPT = OpenCC('t2s')
_SLOT = re.compile(r'\{([^{}]+)\}')
OPS = {'等于': 'eq', '至少': 'ge', '至多': 'le', '范围': 'range', '任意': 'any'}
MATCH_TIMEOUT = .15


def slot_matches(text, regex_mode=False):
    if not regex_mode:
        return list(_SLOT.finditer(text))
    found, index, in_class = [], 0, False
    while index < len(text):
        char = text[index]
        if char == '\\':
            if index + 2 < len(text) and text[index+1] in 'pPNgxou' and text[index+2] == '{':
                close = text.find('}', index+3)
                if close >= 0:
                    index = close+1
                    continue
            index += 2
            continue
        if char == '[':
            in_class = True
        elif char == ']':
            in_class = False
        elif char == '{' and not in_class:
            match = _SLOT.match(text, index)
            if match and match[1].isidentifier():
                found.append(match)
                index = match.end()
                continue
        index += 1
    return found


def slots(text, regex_mode=False):
    if not isinstance(text, str) or not text.strip() or len(text) > 2048:
        raise ValueError('模板必须是 1～2048 字的文字。')
    names = [match[1] for match in slot_matches(text, regex_mode)]
    rest = _SLOT.sub('', text)
    if regex_mode:
        if len(names) != len(set(names)) or '__slot_' in text:
            raise ValueError('占位符名称不能重复；__slot_ 是内部保留的捕获组前缀。')
        return names
    if ('{' in rest or '}' in rest or len(names) != len(set(names)) or
            any(not n.isidentifier() for n in names) or re.search(r'\}\s*\{', text)):
        raise ValueError('占位符请写成 {名称}，名称不能重复，相邻占位符须用文字或标点隔开。')
    return names


def normalize_text(text, aliases, compact=True):
    text = _SCRIPT.convert(unicodedata.normalize('NFKC', text))
    for old, new in aliases.items():
        text = text.replace(_SCRIPT.convert(old), _SCRIPT.convert(new))
    return ''.join(c for c in text if not c.isspace() and c != ':') if compact else text


def compile_template(text, regex_mode=False, aliases=None):
    slots(text, regex_mode)
    aliases = aliases or {}
    def fragment(value):
        if not regex_mode:
            return re.escape(normalize_text(value, aliases))
        # Keep regex syntax and escapes intact; do not strip whitespace or colons.
        value = _SCRIPT.convert(value)
        for old, new in aliases.items():
            value = value.replace(_SCRIPT.convert(old), _SCRIPT.convert(new))
        return value
    parts, end, fields = [], 0, []
    for i, match in enumerate(slot_matches(text, regex_mode)):
        literal = fragment(text[end:match.start()])
        if i and not literal:
            raise ValueError('占位符之间须有有效文字、单位或分隔表达式。')
        parts += [literal, rf'(?P<__slot_{i}>[+-]?\d+(?:\.\d+)?)']
        fields.append(match[1])
        end = match.end()
    parts.append(fragment(text[end:]))
    try:
        pattern = regex.compile(''.join(parts), regex.IGNORECASE)
        if any(f'__slot_{i}' not in pattern.groupindex for i in range(len(fields))):
            raise ValueError('占位符不能放在字符集合、注释或不形成捕获的正则结构内。')
        return pattern, fields
    except regex.error as exc:
        raise ValueError(f'模板正则无效：{exc}') from exc


def validate_library(library):
    try:
        if not isinstance(library["templates"], dict) or len(library["templates"]) > 2000:
            raise ValueError("词条库最多保存 2000 条词条。")
        aliases = library.get("aliases", {})
        if not isinstance(aliases, dict) or any(not isinstance(k, str) or not k or not isinstance(v, str) or not v
                                               for k, v in aliases.items()):
            raise ValueError("识别别名须为非空文字到文字的映射。")
        types = library.get('types', {'general': '通用'})
        if (not isinstance(types, dict) or not 1 <= len(types) <= 100
                or any(not isinstance(k, str) or not 1 <= len(k) <= 100
                       or not isinstance(v, str) or not v.strip() or len(v) > 80 for k,v in types.items())
                or len(set(types.values())) != len(types)):
            raise ValueError('词条类型须有唯一ID和名称，最多100种。')
        names = set()
        for key, item in library["templates"].items():
            if not isinstance(key, str) or not key or not isinstance(item["name"], str) or not item["name"].strip():
                raise ValueError("词条需要非空 ID 和名称。")
            type_id = item.get('type_id', 'general')
            if type_id not in types:
                raise ValueError('词条引用了不存在的类型。')
            name = type_id, item['name']
            if name in names:
                raise ValueError("同一类型的词条名称不能重复。")
            names.add(name)
            regex_mode = item.get("regex", False)
            if type(regex_mode) is not bool:
                raise ValueError("词条格式须为模板或正则。")
            fields = slots(item["text"], regex_mode)
            compile_template(item["text"], regex_mode, aliases)
            variants = item.get("variants", [])
            if not isinstance(variants, list) or len(variants) > 50:
                raise ValueError("其他写法最多 50 条。")
            for variant in variants:
                if set(slots(variant, regex_mode)) != set(fields):
                    raise ValueError("同一词条的其他写法必须使用相同占位符。")
                compile_template(variant, regex_mode, aliases)
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"词条库结构不正确：{exc}") from exc
    return library


def number(value):
    try:
        result = Decimal(str(value))
        if not result.is_finite():
            raise ValueError('数值必须是有限数字。')
        return result
    except InvalidOperation as exc:
        raise ValueError(f'无效数值：{value}') from exc


def check_constraint(rule):
    op = rule.get('op')
    if op not in OPS.values():
        raise ValueError('无效的数值比较方式。')
    if op != 'any':
        low = number(rule.get('value', ''))
        if op == 'range' and low > number(rule.get('max', '')):
            raise ValueError('范围下限不能大于上限。')


def accepts(value, rule):
    op = rule['op']
    if op == 'any':
        return True
    value, low = number(value), number(rule['value'])
    if op == 'eq':
        return value == low
    if op == 'ge':
        return value >= low
    if op == 'le':
        return value <= low
    return low <= value <= number(rule['max'])


class TemplateMatcher:
    def __init__(self, library, selection, min_confidence=.8, *, any_group=False):
        validate_library(library)
        try:
            templates = library['templates']
            allowed = templates
            groups = deepcopy(selection['groups'])
            if not 1 <= len(groups) <= 20:
                raise ValueError('请配置 1～20 个条件组。')
            self.aliases = library.get('aliases', {})
            self.groups = []
            total = 0
            for group in groups:
                required = group['required']
                if type(required) is not int or not 1 <= required <= 100 or not group['name'].strip():
                    raise ValueError('条件组名称不能为空，至少命中数量须为 1～100。')
                total += required
                conditions = group['conditions']
                if not 1 <= len(conditions) <= 100:
                    raise ValueError('每个条件组需要 1～100 个候选词条。')
                compiled = []
                for condition in conditions:
                    key = condition['template']
                    if key not in allowed:
                        raise ValueError(f'找不到引用的词条：{key}')
                    template = templates[key]
                    regex_mode = template.get('regex', False)
                    names = slots(template['text'], regex_mode)
                    if set(condition['values']) != set(names):
                        raise ValueError(f"{template['name']}：请为所有占位符明确设置条件。")
                    for rule in condition['values'].values():
                        check_constraint(rule)
                    patterns = []
                    for text in [template['text']] + template.get('variants', []):
                        patterns.append(compile_template(text, regex_mode, self.aliases))
                    compiled.append((template['name'], condition['values'], patterns, regex_mode))
                self.groups.append((group, compiled))
            if not any_group and total > 100:
                raise ValueError('所有组的至少命中数量合计不能超过 100。')
        except (KeyError, TypeError, AttributeError) as exc:
            raise ValueError(f'模板条件配置不正确：{exc}') from exc
        self.quality = Matcher('.', mode='regex', min_confidence=min_confidence)
        self.any_group = any_group
        self.config = {'mode': 'templates', 'scope': 'templates', 'selection': deepcopy(selection),
                       'min_confidence': min_confidence, 'required': total}
        self.has_regex = any(condition[3] for _, compiled in self.groups for condition in compiled)

    def normalize(self, text):
        return normalize_text(text, self.aliases)

    def evaluate(self, rows):
        if len(rows) > 500 or any(len(r['raw_text']) > 4096 for r in rows):
            raise ValueError('模板模式最多处理 500 行，每行不超过 4096 字。请缩小识别区域。')
        result = self.quality.evaluate(rows)
        requirements = [group['required'] for group, _ in self.groups]
        required_rows = min(requirements) if self.any_group else sum(requirements)
        if len(rows) < required_rows:
            result['valid'] = False
            result['reason'] = '；'.join(filter(None, [result['reason'], f'实际识别 {len(rows)} 行，至少需要 {required_rows} 行']))
        normalized = [self.normalize(r['raw_text']) for r in rows]
        regex_text = [normalize_text(r['raw_text'], self.aliases, compact=False) for r in rows]
        deadline = time.monotonic() + MATCH_TIMEOUT
        eligible, observed, candidates = [], [], {}
        details = [{'template': '', 'values': {}, 'group': ''} for _ in rows]
        for g, (_, compiled) in enumerate(self.groups):
            hits, seen = [], []
            for r, text in enumerate(normalized):
                for name, values, patterns, regex_mode in compiled:
                    accepted = False
                    for pattern, fields in patterns:
                        try:
                            remaining = deadline - time.monotonic()
                            if remaining <= 0:
                                raise TimeoutError()
                            match = pattern.fullmatch(regex_text[r] if regex_mode else text, timeout=remaining, concurrent=True)
                        except TimeoutError as exc:
                            raise ValueError('模板正则匹配超时，已停止。请简化模板或缩小识别区域。') from exc
                        if not match:
                            continue
                        # A skipped branch or repeated capture cannot stand for one numeric field.
                        if any(len(match.captures(f'__slot_{i}')) != 1 for i in range(len(fields))):
                            continue
                        extracted = {field: match[f'__slot_{i}'] for i, field in enumerate(fields)}
                        details[r] = {'template': name, 'values': extracted, 'group': ''}
                        seen.append(r)
                        if all(accepts(extracted[field], rule) for field, rule in values.items()):
                            candidates[g, r] = {'template': name, 'values': extracted, 'group': self.groups[g][0]['name']}
                            hits.append(r)
                            accepted = True
                            break
                    if accepted:
                        break
            eligible.append(hits)
            observed.append(list(dict.fromkeys(seen)))
        winner = None
        if self.any_group:
            winner = next((g for g, required in enumerate(requirements) if len(eligible[g]) >= required), None)
        seats = [g for g, required in enumerate(requirements) if not self.any_group or g == winner
                 for _ in range(required)]
        # Maximum bipartite matching reassigns broad matches when a stricter group needs a row.
        def allocate(rows_by_group):
            owners = {}
            def assign(seat, seen):
                for row in rows_by_group[seats[seat]]:
                    if row in seen:
                        continue
                    seen.add(row)
                    if row not in owners or assign(owners[row], seen):
                        owners[row] = seat
                        return True
                return False
            for seat in range(len(seats)):
                assign(seat, set())
            return owners
        owners = allocate(eligible)
        observed_owners = allocate(observed)
        counts = [0] * len(self.groups)
        for row, seat in owners.items():
            group = seats[seat]
            counts[group] += 1
            details[row] = candidates[group, row]
        qualified = []
        for row in range(len(rows)):
            groups = [g for g in range(len(self.groups)) if (g, row) in candidates]
            qualified.append(bool(groups))
            if groups and row not in owners:
                details[row] = dict(candidates[groups[0], row], group='')
            details[row]['qualified_groups'] = [self.groups[g][0]['name'] for g in groups]
        observed_counts = [0] * len(self.groups)
        for _, seat in observed_owners.items():
            observed_counts[seats[seat]] += 1
        summary = [{'name': group['name'], 'hits': counts[g], 'recognized': observed_counts[g],
                    'required': group['required'], 'candidates': len(eligible[g])}
                   for g, (group, _) in enumerate(self.groups)]
        result.update(scope='templates', hits=len(owners), matches=[i in owners for i in range(len(rows))],
                      qualified_matches=qualified,
                      decidable=result['valid'],
                      passed=result['valid'] and bool(seats) and len(owners) == len(seats),
                      signature=tuple(regex_text if self.has_regex else normalized),
                      details=details, groups=summary)
        if self.any_group and result['passed']:
            result['premium_group'] = summary[winner]['name']
            result['groups'] = [summary[winner]]
        return result
