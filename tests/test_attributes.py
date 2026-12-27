from copy import deepcopy
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from maomao.attributes.service import AttributeService, candidate, matcher
from maomao.attributes.template_rules import TemplateMatcher
from maomao.vision import TextBox


def rows(*texts, score=.99):
    return [{"raw_text": text, "confidence": score} for text in texts]


def library():
    return {"templates": {"str": {"name": "力量", "text": "STR : {数值}%"}},
            "aliases": {}}


def preset(required=1):
    return {"id": "rule", "name": "力量门槛", "kind": "template", "min_confidence": .8,
            "config": {"groups": [{"name": "力量", "required": required,
                                  "conditions": [{"template": "str", "values": {"数值": {"op": "ge", "value": "12"}}}]}]}}


class AttributeTests(unittest.TestCase):
    def test_multi_rule_ocr_reuses_region_and_can_match_later_region(self):
        service = AttributeService(Path("unused"))
        desktop = Mock()
        desktop.frame.return_value = SimpleNamespace(image=Image.new("RGB", (200, 100)), identity=1, bounds=(0, 0, 200, 100))
        service._ocr = Mock()
        service._ocr.recognize.side_effect = [[], [TextBox("STR : +12%", .99, (2, 2, 60, 12))]]
        left = dict(preset(), id="left", region=[0, 0, .5, 1])
        also_left = dict(left, id="also-left")
        right = dict(left, id="right", region=[.5, 0, 1, 1])
        result = service.evaluate_frame_matches(desktop, library(), [left, also_left, right], 1)
        self.assertTrue(result["passed"])
        self.assertEqual(result["preset"]["id"], "right")
        self.assertEqual(result["region_index"], 1)
        self.assertEqual(service._ocr.recognize.call_count, 2)
        self.assertEqual(desktop.frame.call_count, 2)

    def test_premium_groups_are_independent_alternatives_for_both_rule_kinds(self):
        doc = library()
        premium = []
        for title in ("最終傷害", "物理攻擊力", "魔法攻擊力"):
            doc["templates"][title] = {"name": title, "text": title + " : {数值}%"}
            premium.append({"name": "三条" + title, "required": 3, "conditions": [
                {"template": title, "values": {"数值": {"op": "any"}}}]})
        for ordinary in (preset(), dict(kind="text", config=dict(pattern="STR"))):
            engine = matcher(doc, dict(ordinary, premium_groups=premium))
            for group in premium:
                title = group["conditions"][0]["template"]
                triplet = [title + " : +20%"] * 3
                result = engine.evaluate(rows(*triplet))
                self.assertTrue(result["passed"])
                self.assertEqual(result["premium_group"], group["name"])
                self.assertEqual(result["matches"], [True, True, True])
                self.assertFalse(engine.evaluate(rows(*triplet, score=.2))["passed"])
            mixed = engine.evaluate(rows("最終傷害 : +20%", "最終傷害 : +20%", "物理攻擊力 : +20%"))
            self.assertFalse(mixed["passed"])
            self.assertTrue(mixed["valid"])
            self.assertFalse(engine.evaluate(rows(*(["物理攻擊力 : +20"] * 3)))["passed"])
            self.assertNotIn("premium_group", engine.evaluate(rows("STR : +12%", "DEX : +9%", "LUK : +6%")))

    def test_flat_templates_numeric_threshold_and_unknown_result(self):
        doc = library()
        engine = matcher(doc, preset(3))
        self.assertTrue(engine.evaluate(rows(*(["STR : +12%"] * 3)))["passed"])
        low = engine.evaluate(rows(*(["STR : +9%"] * 3)))
        self.assertTrue(low["decidable"])
        self.assertFalse(low["passed"])
        self.assertFalse(engine.evaluate(rows("DEX : +12%"))["decidable"])
        other = engine.evaluate(rows("DEX : +12%", "INT : +12%", "LUK : +12%"))
        self.assertTrue(other["decidable"])
        self.assertFalse(other["passed"])
        mixed = engine.evaluate(rows("STR : +12%", "DEX : +12%", "LUK : +12%"))
        self.assertTrue(mixed["decidable"])
        self.assertFalse(mixed["passed"])
        self.assertEqual(mixed["groups"][0]["hits"], 1)
        self.assertFalse(engine.evaluate([])["decidable"])
        self.assertFalse(engine.evaluate(rows(*(["STR : +12%"] * 3), score=.2))["valid"])

    def test_overlapping_groups_allocate_distinct_rows(self):
        selection = {"groups": [
            {"name": "任意", "required": 1, "conditions": [{"template":"str","values":{"数值":{"op":"any"}}}]},
            {"name": "至少12", "required": 1, "conditions": [{"template":"str","values":{"数值":{"op":"ge","value":"12"}}}]},
        ]}
        engine = TemplateMatcher(library(), selection)
        self.assertFalse(engine.evaluate(rows("STR : +12%"))["passed"])
        self.assertTrue(engine.evaluate(rows("STR : +12%", "STR : +9%"))["passed"])

    def test_regex_templates_and_timeout_protection(self):
        doc = {"templates": {"str": {"name":"力量","text":r"STR\s*:\s*{数值}%","regex":True}}, "aliases": {}}
        engine = matcher(doc, preset())
        self.assertTrue(engine.evaluate(rows("STR : +12%"))["passed"])
        self.assertFalse(engine.evaluate(rows("DEX : +12%"))["passed"])
        doc["templates"]["str"]["text"] = "(a+)+$"
        value = preset()
        value["config"]["groups"][0]["conditions"][0]["values"] = {}
        engine = matcher(doc, value)
        with patch("maomao.attributes.template_rules.MATCH_TIMEOUT", .000001):
            with self.assertRaisesRegex(ValueError, "超时"):
                engine.evaluate(rows("a" * 4000 + "!"))

    def test_save_rejects_stale_revision_and_used_template_removal(self):
        with tempfile.TemporaryDirectory() as directory:
            service = AttributeService(Path(directory))
            initial = service.load()
            saved = service.save(initial["document"], initial["revision"])
            with self.assertRaisesRegex(ValueError, "其他位置"):
                service.save(initial["document"], initial["revision"])
            damaged = deepcopy(saved["document"])
            referenced = next(p for p in damaged["presets"] if p["kind"] == "template")
            key = referenced["config"]["groups"][0]["conditions"][0]["template"]
            del damaged["templates"][key]
            with self.assertRaises(ValueError):
                service.save(damaged, saved["revision"])
            self.assertEqual(service.load(), saved)

    def test_capture_recognition_merges_split_line_and_rejects_old_token(self):
        with tempfile.TemporaryDirectory() as directory:
            service = AttributeService(Path(directory))
            game = Path(directory) / "game.exe"
            game.touch()
            desktop = Mock()
            desktop.frame.return_value = SimpleNamespace(image=Image.new("RGB", (200, 100), "white"))
            service._ocr = Mock()
            service._ocr.recognize.return_value = [TextBox("STR :", .98, (2,2,30,12)),
                                                   TextBox("+12%", .91, (35,2,30,12))]
            with patch("maomao.attributes.service.Desktop", return_value=desktop):
                first = service.capture(str(game), False)
                result = service.recognize(first["token"], [0,0,1,1])
                self.assertEqual(result["rows"], rows("STR : +12%", score=.91))
                self.assertEqual(result["candidates"][0]["text"], "STR : {数值}%")
                second = service.capture(str(game), False)
                self.assertNotEqual(first["token"], second["token"])
                with self.assertRaisesRegex(ValueError, "失效"):
                    service.recognize(first["token"], [0,0,1,1])

    def test_ocr_candidate_has_distinct_number_fields(self):
        value = candidate({"raw_text":"攻击时有15%机率恢复95 HP","confidence":.98}, 0)
        self.assertEqual(value["text"], "攻击时有{数值}%机率恢复{数值2} HP")
        self.assertTrue(value["selected"])



if __name__ == "__main__":
    unittest.main()
