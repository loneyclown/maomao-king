"""Independent trade profiles, screenshot calibration and execution."""
import base64
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import threading
from uuid import uuid4
from PIL import Image
from ..storage import JsonStore
from ..vision import LocalOCR, ocr_details
from ..windows.desktop import Desktop
from .desktop import TradeDesktop,TradeComplete
from .circuit import BUILTIN_ID, BUILTIN_NAME, run_circuit
from .countdown import parse_countdown, read_countdown
from .engine import DesertTrade,TARGETS,POINT_TARGETS,ASSETS,validate_desert_trade,center
from .vision import image_asset
from .statistics import TradeStatistics
from .stationary import is_seal_route, run_stationary

FIELDS={"coins","weight","buy_price","sell_price"}
CALIBRATIONS=tuple(sorted(ASSETS|{"buy_portrait"}|FIELDS|{"timer","buy_npc_click","sell_npc_click"}))


def rectangle(value,anchored=False):
    if not isinstance(value,list) or len(value)!=4 or any(type(v)is not int for v in value):raise ValueError("框选区域须为四个整数")
    x,y,w,h=value
    if not 1<=w<=1920 or not 1<=h<=1080 or not (-1920 if anchored else 0)<=x<1920 or not (-1080 if anchored else 0)<=y<1080:
        raise ValueError("框选区域越界")
    if not anchored and (x+w>1920 or y+h>1080):raise ValueError("框选区域越界")
    return value


def validate_profile(profile):
    if not isinstance(profile,dict) or not isinstance(profile.get("id"),str) or not profile["id"] or not isinstance(profile.get("name"),str) or not profile["name"].strip() or len(profile["name"])>100:raise ValueError("跑商名称和 ID 无效")
    script=profile["script"]
    validate_desert_trade(script)
    if script.get("images",{}).keys()-{"desert_"+k for k in ASSETS|{"buy_portrait"}}:raise ValueError("跑商图片名称无效")
    for value in script["images"].values():
        if not isinstance(value,str):raise ValueError("图片格式无效")
        image_asset(value)
    for key,region in script.get("trade_route",{}).get("fields",{}).items():
        if key not in FIELDS:raise ValueError("数字识别项目无效")
        rectangle(region,True)
    confidence=profile.get("confidence")
    if type(confidence)not in(int,float) or not .1<=confidence<=1:raise ValueError("OCR 分数须为 0.1～1")
    end=profile.get("end",{})
    if end.get("mode")not in("coins","countdown") or type(end.get("seconds"))is not int or not 0<=end["seconds"]<=359999:raise ValueError("结束条件无效")
    if end.get("region") is not None:rectangle(end["region"])
    if end["mode"]=="countdown" and end.get("region") is None:raise ValueError("请框选倒计时纯文本区域")
    return profile


def validate(document):
    if document.get("version")!=1 or not isinstance(document.get("game_exe"),str) or not isinstance(document.get("profiles"),list) or len(document["profiles"])>100:raise ValueError("跑商配置无效")
    seen=set()
    for p in document["profiles"]:
        validate_profile(p)
        if p["id"] in seen or p["id"] == BUILTIN_ID:raise ValueError("跑商 ID 重复或为内置方案保留")
        seen.add(p["id"])
    return document


class TradeService:
    def __init__(self,data):
        self.store=JsonStore(data/"trade.json",lambda:dict(version=1,game_exe="",profiles=[]),validate)
        self.statistics=TradeStatistics(data)
        self.ocr=LocalOCR()
        self.lock=threading.RLock()
        self.frame=None;self.token=None
    def presets(self):
        return json.loads(Path(__file__).with_name("presets.json").read_text(encoding="utf-8"))
    def load(self):return self.store.read()
    def save(self,document,revision):return self.store.save(document,revision)
    def catalog(self):
        return [dict(id=BUILTIN_ID,name=BUILTIN_NAME), *self.load()["document"]["profiles"]]
    def profile(self,ident):
        doc=self.load()["document"]
        if ident == BUILTIN_ID:
            p=next(p for p in self.presets() if is_seal_route(p))
            p.update(id=BUILTIN_ID,name=BUILTIN_NAME,end=dict(mode="profit",seconds=0,region=None))
        else:
            p=next((p for p in doc["profiles"]if p["id"]==ident),None)
        if p is None:raise ValueError("找不到跑商配置，请重新选择")
        if not doc["game_exe"] or not Path(doc["game_exe"]).is_file():raise ValueError("请在跑商设置中选择游戏 EXE")
        return deepcopy(p),doc["game_exe"]
    def capture(self,game_exe,delayed):
        import pythoncom
        if not Path(game_exe).is_file():raise ValueError("请先选择游戏 EXE")
        with self.lock:
            pythoncom.CoInitialize()
            try:
                desktop=Desktop(game_exe,threading.Event())
                if delayed:desktop.pause(3)
                frame=desktop.frame()
                self.frame=frame.image.resize((1920,1080))
                self.token=uuid4().hex
                out=BytesIO();self.frame.save(out,format="PNG")
                return dict(token=self.token,image="data:image/png;base64,"+base64.b64encode(out.getvalue()).decode(),size=[1920,1080])
            finally:pythoncom.CoUninitialize()
    def test_region(self,profile,token,key,region,mode,text):
        import cv2
        import numpy as np
        from .vision import find_feature
        if key not in CALIBRATIONS:raise ValueError("校准项目无效")
        rectangle(region)
        if mode not in("image","text"):raise ValueError("识别方式无效")
        with self.lock:
            if self.frame is None or token!=self.token:raise ValueError("截图已过期，请重新截取")
            x,y,w,h=region;crop=self.frame.crop((x,y,x+w,y+h))
            boxes=self.ocr.recognize(crop,confidence=0) if mode=="text" or key in FIELDS|{"timer"} else []
            targets=[part for part in text.split("|")if part.strip()]if isinstance(text,str)else []
            result=ocr_details(crop,boxes,profile["confidence"],targets,"contains" if key.endswith("_npc")else "exact")
            if key=="timer":
                try:
                    reading=read_countdown(crop,self.ocr,profile["confidence"],boxes)
                    metric="结构分数"if reading["reader"]=="数码管"else "OCR 分数"
                    reason=f"{reading['reader']}识别 {reading['text']} = {reading['seconds']} 秒（{metric} {reading['confidence']:.3f}）；停止阈值 {profile['end']['seconds']} 秒；下方保留普通 OCR 原文"
                    return dict(result,hit=reading["seconds"]<=profile["end"]["seconds"],recognized=True,reader=reading["reader"],reason=reason)
                except ValueError as error:return dict(result,hit=False,recognized=False,reason=str(error)+"；以下保留全部识别原文")
            if key in FIELDS:
                raw="".join(b.text for b in boxes)
                if not boxes:return dict(result,hit=False,reason="未识别到文字")
                if any(b.confidence<profile["confidence"]for b in boxes):return dict(result,hit=False,reason="OCR 分数不足；以下保留全部原文")
                try:
                    import re
                    pattern=r"[0-9]{1,3}/155" if key=="weight" else r"[0-9]{1,6}(?:[個个])?"
                    hit=re.fullmatch(pattern,raw) is not None
                    return dict(result,hit=hit,reason="数字格式正确" if hit else "数字格式无法解析，以下保留识别原文")
                except ValueError as error:return dict(result,hit=False,reason=str(error)+"；以下保留识别原文")
            if key.endswith("_npc_click"):
                return dict(result,hit=None,reason="此选区用于设置点击偏移；测试商人识别请切换到买入／出售商人项目")
            if mode=="text":
                count=sum(row["accepted"]for row in result["rows"])
                if not targets:return result
                return dict(result,hit=count==1,reason="唯一文字命中" if count==1 else f"命中 {count} 个目标，无法唯一定位" if count>1 else result["reason"])
            template=np.asarray(image_asset(profile["script"]["images"]["desert_"+key]))
            pixels=np.asarray(crop)
            if h<template.shape[0]or w<template.shape[1]:
                return dict(result,hit=False,mode="image",score=0,reason="选区小于已有模板，请扩大选区或重新录入样本")
            scores=cv2.matchTemplate(pixels,template,cv2.TM_CCOEFF_NORMED)
            score=float(np.nan_to_num(scores,nan=-1,posinf=-1,neginf=-1).max())
            threshold=TARGETS.get(key,.93)
            box=find_feature(pixels,template,(0,0,w,h),threshold,unique=True)
            return dict(result,mode="image",score=score,hit=box is not None,
                        reason=f"图片相似度 {score:.3f}，阈值 {threshold:.3f}"+("；没有唯一匹配"if box is None else ""))

    def calibrate(self,profile,token,key,region,mode,text):
        import numpy as np
        from .vision import find_feature
        if key not in CALIBRATIONS:raise ValueError("校准项目无效")
        if mode == "point":
            target = key.removesuffix("_click")
            if target not in POINT_TARGETS:raise ValueError("此项目不支持准星点击")
            with self.lock:
                if self.frame is None or token!=self.token:raise ValueError("截图已过期，请重新截取")
                result=deepcopy(profile)
                result["script"]["trade_route"].setdefault("recognition",{}).setdefault(target,{}).update(mode="point",point=region)
                validate_desert_trade(result["script"])
                return dict(profile=result,rows=[],message=f"已更新准星点位 {region}，不执行识别；保存配置后生效")
        rectangle(region)
        if mode not in("image","text"):raise ValueError("识别方式无效")
        with self.lock:
            if self.frame is None or token!=self.token:raise ValueError("截图已过期，请重新截取")
            result=deepcopy(profile);script=result["script"];route=script["trade_route"]
            x,y,w,h=region;crop=self.frame.crop((x,y,x+w,y+h))
            rows=[dict(text=b.text,confidence=b.confidence) for b in self.ocr.recognize(crop,confidence=0)] if mode=="text" or key in FIELDS|{"timer"} else []
            raw="".join(row["text"] for row in rows)
            if key=="timer":
                reading=read_countdown(crop,self.ocr,profile["confidence"],rows)
                result["end"]["region"]=region
                return dict(profile=result,rows=rows,message=f"{reading['reader']}识别倒计时 {reading['text']} = {reading['seconds']} 秒；已应用选区，保存配置后生效")
            if key in ("buy_npc_click","sell_npc_click"):
                from types import SimpleNamespace
                preview=DesertTrade(SimpleNamespace(ocr=self.ocr,checkpoint=lambda:None),script,lambda **_:None)
                side=key.split("_")[0]
                box=preview.target(np.asarray(self.frame),side+"_npc")[0]
                if box is None:raise ValueError("请先校准商人文字或图片，再框选该商人的点击位置")
                px,py=center(box)
                offset=[round(x+w/2-px),round(y+h/2-py)]
                route[side+"_npc_offset"]=offset
                route.setdefault("recognition",{}).setdefault(side+"_npc",{})["offset"]=offset
                return dict(profile=result,rows=[],message=f"已更新商人点击偏移 {offset}，保存配置后生效")
            anchored=key in FIELDS|{"item","cargo_item"}
            anchor=None
            if anchored:
                anchor=find_feature(np.asarray(self.frame),np.asarray(image_asset(script["images"]["desert_cargo"])),(0,0,1920,1080),.93,unique=True)
                if anchor is None:raise ValueError("请先打开商店并校准货舱标题，再框选商品、金币、重量或单价")
            saved_region=[x-anchor[0],y-anchor[1],w,h]if anchor else region
            if key in FIELDS:route.setdefault("fields",{})[key]=saved_region
            elif key in TARGETS:
                recognition=route.setdefault("recognition",{}).setdefault(key,{})
                recognition["mode"]=mode
                if mode=="text":
                    if not isinstance(text,str)or not text.strip():text=raw
                    if not text.strip():raise ValueError("未识别到文字，请填写目标文字")
                    recognition.update(text=text,region=saved_region)
                    if key.endswith("_npc"):
                        offset=recognition.get("offset",route[key+"_offset"])
                        recognition["offset"]=offset
                else:
                    route[key+"_region"]=saved_region
            if key not in FIELDS and mode=="image":
                if key in POINT_TARGETS:
                    route.setdefault("recognition",{}).setdefault(key,{})["mode"]="image"
                output=BytesIO();crop.save(output,format="PNG")
                script["images"]["desert_"+key]="data:image/png;base64,"+base64.b64encode(output.getvalue()).decode()
            # Timer setup can be a draft before its first crop; full validation happens on save.
            check=deepcopy(result)
            if check["end"]["mode"]=="countdown" and not check["end"].get("region"):check["end"]["mode"]="coins"
            validate_profile(check)
            return dict(profile=result,rows=rows,message="已更新框选识别；保存配置后生效")
    def run(self,profile,desktop,stop,report,completed,*,settled=None):
        self.ocr.confidence=profile["confidence"]
        session=self.statistics.begin(profile["id"],profile["name"])
        sequence=0
        def resume(activity):
            nonlocal session, sequence
            session, sequence, ledger = self.statistics.resume(session, activity)
            return ledger

        def realized_profit():
            row=self.statistics.status().get(profile["id"], {})
            if row.get("session") != session:
                return 0
            return row.get("last_run", {}).get("realized_profit", 0)

        def report_trade(**values):
            nonlocal sequence
            pending=values.pop("pending",None)
            if pending is not None:
                self.statistics.prepare(session,pending)
                return
            transaction=values.pop("transaction",None)
            if transaction is not None:
                sequence+=1
                try:self.statistics.record(session,sequence,transaction)
                except (OSError,ValueError) as error:
                    raise RuntimeError("交易已确认，但统计保存失败，已停止；本笔可能未入账："+str(error)) from error
                values["book_cash"]=transaction.get("cash")
            seconds=values.pop("remaining_seconds",None) if adapter is None else adapter.last_seconds
            if profile["end"]["mode"]=="countdown" and type(seconds) is int and isinstance(values.get("task"),str):
                minutes,second=divmod(seconds,60)
                remaining=f"{minutes//60}:{minutes%60:02d}:{second:02d}" if minutes>=60 else f"{minutes}:{second:02d}"
                values["task"]+=f"｜剩余 {remaining}"
            report(**values)
        adapter=None
        script=deepcopy(profile["script"]);script["end_mode"]=profile["end"]["mode"]
        try:
            if profile["id"] == BUILTIN_ID:
                result=run_circuit(desktop,stop,profile,self.ocr,report_trade,completed,realized_profit,resume=resume)
                if settled is not None:
                    settled()
                return result
            if is_seal_route(profile):
                return run_stationary(desktop,stop,profile,self.ocr,report_trade,completed)
            adapter=TradeDesktop(desktop,stop,profile,self.ocr,report_trade,completed,
                                 diagnostics=self.store.path.parent/"trade-diagnostics")
            return DesertTrade(adapter,script,report_trade).run()
        except TradeComplete as done:return str(done)
        finally:
            self.statistics.end(session)
            if adapter is not None:adapter.release_all()
