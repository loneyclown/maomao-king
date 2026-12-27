"""Trade-local template matching, using the shared OCR service."""
import time
import base64
from io import BytesIO
from pathlib import Path
import cv2
import numpy as np
from PIL import Image
from ..vision import normalize_text, text_matches


matches_text=text_matches

def image_asset(value):
    if value.startswith("data:image/png;base64,"):
        raw=base64.b64decode(value.split(",",1)[1],validate=True)
        if len(raw)>3000000:raise ValueError("识别图片过大")
        source=BytesIO(raw)
    else:
        root=Path(__file__).parent.resolve()
        source=(root/value).resolve()
        if root not in source.parents or source.suffix.lower()!=".png":raise ValueError("识别图片路径无效")
    with Image.open(source) as im:
        if im.width>1920 or im.height>1080:raise ValueError("识别图片尺寸过大")
        return im.convert("RGB").copy()


def find_feature(image, template, region, threshold=0.85, unique=False, mask=None, margin=0):
    """同一帧内匹配；多个分离的候选目标时不返回坐标。"""
    x, y, w, h = region
    crop = image[y:y + h, x:x + w]
    th, tw = template.shape[:2]
    if crop.shape[0] < th or crop.shape[1] < tw:
        return None
    margin = min(margin, max(0, (min(th, tw)-2)//2))
    if margin:
        template = template[margin:-margin, margin:-margin]
        mask = mask[margin:-margin, margin:-margin] if mask is not None else None
    scores = cv2.matchTemplate(crop, template, cv2.TM_CCOEFF_NORMED, mask=mask)
    np.nan_to_num(scores, copy=False, nan=-1, posinf=-1, neginf=-1)
    if margin:
        scores[:margin] = scores[-margin:] = -1
        scores[:, :margin] = scores[:, -margin:] = -1
    _, score, _, point = cv2.minMaxLoc(scores)
    if not np.isfinite(score) or score < threshold:
        return None
    px, py = point
    if unique:
        scores[max(0, py - th):py + th, max(0, px - tw):px + tw] = -1
        if np.any(scores >= threshold):
            return None
    return x + px - margin, y + py - margin, tw, th




class VisualTask:
    def __init__(self,desktop,script,report,clock=time.monotonic):
        self.d,self.script,self.report,self.clock=desktop,script,report,clock
        self.templates={name:np.asarray(image_asset(value)) for name,value in script["images"].items() if value}
    def frame(self):
        result=self.d.capture_frame()
        self.native_size=result.get("native_size",(1920,1080))
        return np.asarray(result["image"]),result["context"]
    def status(self,text):
        self.report(task="跑商 · "+text)
