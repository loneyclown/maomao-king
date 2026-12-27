"""Evaluate the calibrated guard markers against a screenshot."""
from PIL import Image

from ..vision import text_matches
from ..windows.capture import pixels
from .config import sample


class Markers:
    def __init__(self, rules, ocr):
        self.rules, self.ocr = rules, ocr
        self.templates = {name: sample(rule["sample"]) for name, rule in rules.items()
                          if rule and rule["kind"] == "image"}

    def score(self, name, image):
        rule = self.rules[name]
        box = rule.get("box")
        if box is None and rule["kind"] == "text" and name != "quick":
            box = [0, 0, 1, 1]
        crop = image.crop(pixels(box, image.size))
        if rule["kind"] == "text":
            contains = rule.get("match") == "contains"
            rows = self.ocr.recognize(crop, confidence=0)
            return max((row.confidence for row in rows if text_matches(row.text,[rule["text"]],"contains" if contains else "exact")),default=0)
        import cv2
        import numpy as np
        template = self.templates[name]
        scaled = crop.resize(template.size, Image.Resampling.LANCZOS)
        distance = cv2.matchTemplate(np.asarray(scaled), np.asarray(template), cv2.TM_SQDIFF_NORMED)[0, 0]
        return float(1 - distance)

    def hit(self, name, image):
        return self.score(name, image) >= self.rules[name]["threshold"]
