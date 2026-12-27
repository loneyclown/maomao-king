"""Match complete OCR text, without game-specific parsing or substitutions."""
import time
import math
import regex


class Matcher:
    def __init__(self, pattern, mode='contains', scope='lines', required=1,
                 expected=0, ignore_case=False, ignore_space=False, line_break=None, min_confidence=.8):
        if not pattern.strip():
            raise ValueError('请填写匹配文字或正则表达式。')
        if mode not in ('contains', 'regex') or scope not in ('lines', 'full'):
            raise ValueError('无效的匹配方式或范围。')
        if scope == 'full':
            required, expected = 1, 0
        if not 1 <= required <= 10000 or not 0 <= expected <= 10000:
            raise ValueError('命中行数需为 1～10000；预期行数需为 0～10000。')
        line_break = line_break or ('join' if mode == 'contains' else 'keep')
        if line_break not in ('keep', 'join', 'space'):
            raise ValueError('无效的换行处理方式。')
        if not math.isfinite(min_confidence) or not 0 <= min_confidence <= 1:
            raise ValueError('OCR 阈值必须为 0～1；0 表示不按分数拦截。')
        self.config = dict(pattern=pattern, mode=mode, scope=scope, required=required,
                           expected=expected, ignore_case=ignore_case, ignore_space=ignore_space, line_break=line_break,
                           min_confidence=min_confidence)
        literal = self.clean(pattern) if mode == 'contains' else pattern
        if mode == 'contains' and scope == 'full':
            literal = self.separator().join(literal.splitlines())
        try:
            self.expression = regex.compile(regex.escape(literal) if mode == 'contains' else literal,
                                            regex.MULTILINE | (regex.IGNORECASE if ignore_case else 0))
        except regex.error as exc:
            raise ValueError(f'正则表达式无效：{exc}') from exc

    def clean(self, text):
        # Preserve line breaks, so full-text patterns can address separate rows.
        return ''.join(c for c in text if not c.isspace() or c == '\n') if self.config['ignore_space'] else text

    def separator(self):
        return {'keep': '\n', 'join': '', 'space': ' '}[self.config['line_break']]

    def evaluate(self, rows):
        raw = [r['raw_text'] for r in rows]
        text = '\n'.join(raw)
        cleaned = [self.clean(line) for line in raw]
        config = self.config
        reasons = []
        if not rows or not text.strip():
            reasons.append('未识别到文字')
        if config['scope'] == 'lines' and config['expected'] and len(rows) != config['expected']:
            reasons.append(f"实际识别 {len(rows)} 行，预期 {config['expected']} 行")
        for index, row in enumerate(rows, 1):
            if not row['raw_text'].strip():
                reasons.append(f'第 {index} 行为空')
            elif row['confidence'] < config['min_confidence']:
                reasons.append(f"第 {index} 行 OCR 分数 {row['confidence']:.2f}，低于 {config['min_confidence']:.2f}")
        valid = not reasons
        deadline = time.monotonic() + .15
        def search(value):
            try:
                remaining = deadline-time.monotonic()
                if remaining <= 0:
                    raise TimeoutError()
                return self.expression.search(value, timeout=remaining, concurrent=True)
            except TimeoutError as exc:
                raise ValueError('正则匹配超时，已停止。请简化表达式。') from exc
        if config['scope'] == 'lines':
            signature = tuple(cleaned)
            matches = [search(line) is not None for line in cleaned]
            hits = sum(matches)
            passed = hits >= config['required']
        else:
            separator = self.separator()
            signature = separator.join(cleaned)
            match = search(signature) if rows else None
            hits, passed = int(match is not None), match is not None
            matches, offset = [], 0
            for line in cleaned:
                matches.append(match is not None and match.start() < offset+len(line) and match.end() > offset)
                offset += len(line)+len(separator)
        return {'text': text, 'hits': hits, 'matches': matches, 'valid': valid,
                'passed': bool(valid and passed), 'scope': config['scope'],
                'signature': signature, 'reason': '；'.join(reasons)}
