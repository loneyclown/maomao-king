"""本地文字识别与文字目标匹配，不发送网络请求。"""
from dataclasses import dataclass
import logging
import math
import unicodedata

DEFAULT_OCR_CONFIDENCE = 0.7


@dataclass(frozen=True)
class TextBox:
    text: str
    confidence: float
    box: tuple


def normalize_text(text):
    return "".join(unicodedata.normalize("NFKC", text).split())


class LocalOCR:
    def __init__(self, confidence=DEFAULT_OCR_CONFIDENCE):
        self.model = None
        self.confidence = confidence

    def recognize(self, image, offset=(0, 0), scale=2, *, confidence=None):
        import cv2
        import numpy as np
        if self.model is None:
            try:
                from onnxocr.onnx_paddleocr import ONNXPaddleOcr
                logger = logging.getLogger("onnxocr")
                logger.setLevel(logging.WARNING)
                self.model = ONNXPaddleOcr(logger=logger, use_openvino=False, use_angle_cls=False, drop_score=0.0)
            except ImportError as error:
                raise RuntimeError("OCR 依赖未安装，请安装 requirements.txt 后重试") from error
            except Exception as error:
                raise RuntimeError("本地 OCR 模型初始化失败，请检查模型文件及运行环境") from error
        frame = np.asarray(image.convert("RGB"))[:, :, ::-1].copy()
        frame = cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        try:
            raw = self.model.ocr(frame)
        except Exception as error:
            raise RuntimeError("本地 OCR 推理失败，请检查图片区域及运行环境") from error
        boxes = []
        threshold = self.confidence if confidence is None else confidence
        for points, (text, score) in (raw[0] or []) if raw else []:
            if not math.isfinite(float(score)) or score < threshold or not normalize_text(text):
                continue
            xs, ys = [float(p[0]) / scale for p in points], [float(p[1]) / scale for p in points]
            if not all(math.isfinite(v) for v in xs + ys):
                continue
            left, top = max(0, math.floor(min(xs))), max(0, math.floor(min(ys)))
            right, bottom = min(image.width, math.ceil(max(xs))), min(image.height, math.ceil(max(ys)))
            if right > left and bottom > top:
                boxes.append(TextBox(text, float(score), (left + offset[0], top + offset[1], right - left, bottom - top)))
        return sorted(boxes, key=lambda box: (box.box[1], box.box[0]))



def text_matches(text,targets,mode="exact"):
    text=normalize_text(text)
    return any(normalize_text(target) in text if mode=="contains" else normalize_text(target)==text for target in targets)


def ocr_details(image,rows,threshold=None,targets=None,mode="exact"):
    """Keep every OCR row for calibration, independently of matching or confidence."""
    import base64
    from io import BytesIO
    if threshold is not None and (type(threshold)not in(int,float) or not math.isfinite(threshold) or not 0<=threshold<=1):
        raise ValueError("OCR 阈值无效")
    if len(rows)>500:raise ValueError("识别结果过多，请缩小区域")
    result=[]
    for row in rows:
        text=row.get("raw_text",row.get("text","")) if isinstance(row,dict) else row.text
        score=row["confidence"]if isinstance(row,dict)else row.confidence
        box=row.get("box")if isinstance(row,dict)else row.box
        if len(text)>4096:raise ValueError("识别文字过长，请缩小区域")
        hit=text_matches(text,targets,mode) if targets else None
        result.append(dict(text=text,raw_text=text,confidence=float(score),box=list(box) if box else None,
                           hit=hit,accepted=bool(hit and (threshold is None or score>=threshold))))
    output=BytesIO();image.save(output,format="PNG")
    hit=any(r["accepted"] for r in result) if targets else None
    reason="未识别到文字" if not result else "未设置目标文字，仅展示识别结果" if not targets else "" if hit else "文字命中，但 OCR 分数不足" if any(r["hit"]for r in result)else "未命中目标文字"
    return dict(image="data:image/png;base64,"+base64.b64encode(output.getvalue()).decode("ascii"),rows=result,
                text="\n".join(r["text"]for r in result),threshold=threshold,targets=list(targets or []),hit=hit,reason=reason,
                score=max((r["confidence"] for r in result if r["hit"]),default=0))
