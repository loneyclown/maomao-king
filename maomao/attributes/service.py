"""Flat attribute library, matching presets and read-only OCR previews."""
import base64
from copy import deepcopy
import hashlib
from io import BytesIO
import json
import math
from pathlib import Path
import re
import threading
from uuid import uuid4

from ..vision import LocalOCR, ocr_details
from ..windows.capture import pixels
from ..windows.desktop import Desktop
from .template_rules import TemplateMatcher, slots, validate_library
from .text_rules import Matcher
from .library import upgrade


class PremiumFallback:
    def __init__(self, ordinary, premium):
        self.ordinary, self.premium = ordinary, premium

    def evaluate(self, rows):
        result = self.ordinary.evaluate(rows)
        if result["passed"]:
            return result
        premium = self.premium.evaluate(rows)
        return premium if premium["passed"] else result


def matcher(document, preset):
    config = preset["config"]
    confidence = preset.get("min_confidence", .8)
    if preset["kind"] == "template":
        ordinary = TemplateMatcher(document, config, confidence)
    elif preset["kind"] == "text":
        ordinary = Matcher(**dict(config, min_confidence=confidence))
    else:
        raise ValueError("请选择词条条件或文字／正则匹配")
    groups = preset.get("premium_groups", [])
    if not isinstance(groups, list):
        raise ValueError("极品属性组须为列表")
    if not groups:
        return ordinary
    return PremiumFallback(ordinary, TemplateMatcher(document, {"groups": groups}, confidence, any_group=True))


def any_match(results):
    first = uncertain = None
    for result in results:
        if first is None:
            first = result
        if not result["valid"] or result.get("decidable") is False:
            if uncertain is None:
                uncertain = result
        elif result["passed"]:
            return result
    return uncertain if uncertain is not None else first


def validate(document):
    if not isinstance(document, dict) or document.get("version") != 1:
        raise ValueError("不支持的洗属性配置版本")
    if not isinstance(document.get("game_exe"), str):
        raise ValueError("游戏路径格式无效")
    validate_library(document)
    presets = document.get("presets")
    if not isinstance(presets, list) or len(presets) > 200:
        raise ValueError("匹配方案最多 200 个")
    ids = set()
    for preset in presets:
        if (not isinstance(preset, dict) or not isinstance(preset.get("id"), str) or not preset["id"]
                or preset["id"] in ids or not isinstance(preset.get("name"), str) or not preset["name"].strip()):
            raise ValueError("匹配方案需要唯一 ID 和非空名称")
        ids.add(preset["id"])
        confidence = preset.get("min_confidence", .8)
        if type(confidence) not in (int, float) or not math.isfinite(confidence) or not 0 <= confidence <= 1:
            raise ValueError("最低 OCR 分数须在 0 到 1 之间")
        if preset.get("region") is not None:
            pixels(preset["region"], (1920, 1080))
        if preset.get("kind") == "text":
            pattern = preset.get("config", {}).get("pattern")
            if not isinstance(pattern, str) or not 1 <= len(pattern) <= 2048:
                raise ValueError("匹配内容须为 1 到 2048 字")
        try:
            matcher(document, preset)
        except (KeyError, TypeError, AttributeError) as error:
            raise ValueError(f"{preset['name']} 的条件不完整") from error
    return document


def merge_rows(boxes):
    groups = []
    for row in sorted(boxes, key=lambda row: row.box[1]):
        x, y, width, height = row.box
        center = y + height / 2
        group = next((g for g in groups if abs(g["y"] - center) < height / 2), None)
        if group is None:
            group = {"y": center, "parts": []}
            groups.append(group)
        group["parts"].append((x, row.text, row.confidence))
    return [{"raw_text": " ".join(part[1] for part in sorted(group["parts"])),
             "confidence": min(part[2] for part in group["parts"])} for group in groups]


def candidate(row, index):
    count = 0

    def field(_):
        nonlocal count
        count += 1
        return "{数值}" if count == 1 else "{数值" + str(count) + "}"

    raw = row["raw_text"].strip()
    text = re.sub(r"[+-]?\d+(?:\.\d+)?", field, raw)
    name = re.sub(r"[+-]?\d+(?:\.\d+)?", "", re.split(r"[:：]", raw)[0]).strip() or f"识别词条 {index + 1}"
    return dict(selected=True, raw=raw, name=name, text=text, regex=False, confidence=row["confidence"])


class AttributeService:
    def __init__(self, data):
        self._path = data / "attributes.json"
        self._lock = threading.RLock()
        self._ocr = LocalOCR()
        self._frame = None
        self._token = None

    def _read(self):
        path = self._path if self._path.exists() else Path(__file__).with_name("defaults.json")
        if path.stat().st_size > 10_000_000:
            raise ValueError("洗属性配置超过 10 MB")
        raw = path.read_bytes()
        doc = validate(upgrade(json.loads(raw.decode("utf-8-sig"))))
        revision = hashlib.sha256(raw).hexdigest() if path == self._path else ""
        return doc, revision

    def load(self):
        with self._lock:
            document, revision = self._read()
            fields = {key: slots(item["text"], item.get("regex", False)) for key, item in document["templates"].items()}
            return {"document": document, "revision": revision, "fields": fields}

    def save(self, document, revision):
        with self._lock:
            _, current = self._read()
            if revision != current:
                raise ValueError("配置已在其他位置修改，请先重新读取")
            doc = validate(deepcopy(document))
            encoded = json.dumps(doc, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
            if len(encoded) > 10_000_000:
                raise ValueError("洗属性配置超过 10 MB")
            self._path.parent.mkdir(parents=True, exist_ok=True)
            temp = self._path.with_suffix(".tmp")
            try:
                temp.write_bytes(encoded)
                temp.replace(self._path)
            finally:
                temp.unlink(missing_ok=True)
            return self.load()

    def fields(self, text, regex_mode):
        if type(regex_mode) is not bool:
            raise ValueError("请选择模板或正则")
        from .template_rules import compile_template
        compile_template(text, regex_mode)
        return slots(text, regex_mode)

    def capture(self, game_exe, delayed):
        import pythoncom

        if not isinstance(game_exe, str) or not Path(game_exe).is_file():
            raise ValueError("请先选择游戏 EXE，并打开游戏")
        with self._lock:
            pythoncom.CoInitialize()
            try:
                desktop = Desktop(game_exe, threading.Event())
                if delayed:
                    desktop.pause(3)
                frame = desktop.frame()
                self._frame = frame.image
                self._token = uuid4().hex
                output = BytesIO()
                frame.image.save(output, format="PNG")
                result = {"image": "data:image/png;base64," + base64.b64encode(output.getvalue()).decode("ascii"),
                          "token": self._token, "size": list(frame.image.size)}
                return result
            finally:
                pythoncom.CoUninitialize()

    def recognize(self, token, region):
        with self._lock:
            if self._frame is None or token != self._token:
                raise ValueError("截图已失效，请重新截取")
            crop = self._frame.crop(pixels(region, self._frame.size))
            rows = merge_rows(self._ocr.recognize(crop, confidence=0))
            if len(rows) > 500 or any(len(row["raw_text"]) > 4096 for row in rows):
                raise ValueError("识别内容过多，请缩小区域")
            return dict(ocr_details(crop,rows),rows=rows,candidates=[candidate(row,i)for i,row in enumerate(rows)])

    def evaluate(self, document, preset, rows):
        if not isinstance(rows, list) or len(rows) > 500:
            raise ValueError("识别内容须为最多 500 行")
        for row in rows:
            if (not isinstance(row, dict) or not isinstance(row.get("raw_text"), str)
                    or len(row["raw_text"]) > 4096 or type(row.get("confidence")) not in (int, float)
                    or not math.isfinite(row["confidence"]) or not 0 <= row["confidence"] <= 1):
                raise ValueError("识别行格式无效")
        validate_library(document)
        return matcher(document, preset).evaluate(rows)

    def evaluate_frame(self, desktop, document, preset, identity):
        return self._evaluate_frame(desktop, document, [preset], identity)

    def evaluate_frame_matches(self, desktop, document, presets, identity):
        return self._evaluate_frame(desktop, document, presets, identity)

    def _evaluate_frame(self, desktop, document, presets, identity):
        from PIL import ImageChops, ImageStat
        from ..windows.desktop import Changed

        with self._lock:
            before = desktop.frame()
            desktop.check(before)
            if identity is not None and before.identity != identity:
                raise Changed("游戏窗口已更换")
            regions = [pixels(preset["region"], before.image.size) for preset in presets]
            crops = {region: before.image.crop(region) for region in dict.fromkeys(regions)}
            rows = {region: merge_rows(self._ocr.recognize(crop, confidence=0)) for region, crop in crops.items()}
            after = desktop.frame()
            desktop.check(after)
            if before.identity != after.identity or before.bounds != after.bounds:
                raise Changed("识别期间游戏窗口已变化")
            for region, crop in crops.items():
                difference = ImageChops.difference(crop, after.image.crop(region))
                if sum(ImageStat.Stat(difference).mean)/3 > 3:
                    return dict(valid=False, passed=False, decidable=False, rows=rows[region], reason="识别期间画面变化")
            if len(presets) == 1:
                return dict(self.evaluate(document, presets[0], rows[regions[0]]), rows=rows[regions[0]])
            indices = {region: index for index, region in enumerate(rows)}
            result = any_match(dict(self.evaluate(document, preset, rows[region]), rows=rows[region],
                                    preset=preset, region_index=indices[region])
                               for preset, region in zip(presets, regions))
            return dict(result, region_rows=list(rows.values()))
