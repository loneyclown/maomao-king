"""Read the game's illuminated seven-segment timer, with ordinary text fallback."""
import re
import unicodedata
import cv2
import numpy as np


def parse_countdown(text):
    text="".join(unicodedata.normalize("NFKC",text).split())
    match=re.fullmatch(r"([0-9]{1,3}):([0-5][0-9])(?::([0-5][0-9]))?",text)
    if match:
        a,b,c=match.groups()
        return int(a)*60+int(b) if c is None else int(a)*3600+int(b)*60+int(c)
    match=re.fullmatch(r"(?:(\d{1,3})分)?([0-5]?[0-9])秒",text)
    if match:return int(match[1] or 0)*60+int(match[2])
    raise ValueError("倒计时须为 分:秒、时:分:秒 或 分秒文字")



DIGITS={"1111110":"0","0110000":"1","1101101":"2","1111001":"3","0110011":"4",
        "1011011":"5","1011111":"6","1110000":"7","1111111":"8","1111011":"9"}
SEGMENTS=((.2,0,.8,.16),(.75,.15,1,.43),(.75,.58,1,.86),(.2,.84,.8,1),
          (0,.58,.25,.86),(0,.15,.25,.43),(.2,.42,.8,.58))


def seven_segment(image):
    if image.height<12 or image.width<15:return None
    image=image.resize((round(image.width*64/image.height),64))
    pixels=np.asarray(image.convert("RGB"),dtype=float)
    height,width=pixels.shape[:2]
    if height<12 or width<15:return None
    r,g,b=pixels.transpose(2,0,1)
    mask=((r>155)&(g>140)&(r>=b-10)&(r>g*.9)).astype(np.uint8)
    _,_,stats,_=cv2.connectedComponentsWithStats(mask)
    vertical=[s for s in stats[1:]if s[3]>=max(6,height*.18)and s[2]<=s[3]*.85
              and s[0]>1 and s[0]+s[2]<width-1 and s[1]>1 and s[1]+s[3]<height-1]
    if len(vertical)<3:return None
    top=max(0,min(s[1]for s in vertical)-3);bottom=min(height,max(s[1]+s[3]for s in vertical)+3)
    left=max(0,min(s[0]for s in vertical)-round((bottom-top)*.7));right=min(width,max(s[0]+s[2]for s in vertical)+3)
    band=mask[top:bottom,left:right]
    projection=(band.sum(axis=0)>=max(1,band.shape[0]*.05)).astype(np.uint8)[None,:]
    projection=cv2.morphologyEx(projection,cv2.MORPH_CLOSE,np.ones((1,max(1,round(band.shape[0]*.07))),np.uint8))[0]
    spans=[];start=None
    for x,active in enumerate(list(projection)+[False]):
        if active and start is None:start=x
        elif not active and start is not None:
            crop=band[:,start:x];ys=np.flatnonzero(crop.any(axis=1))
            if len(ys)and ys[-1]-ys[0]+1>=band.shape[0]*.72:
                spans.append((start,x,int(ys[0]),int(ys[-1])+1))
            start=None
    if len(spans)not in(3,4,6):return None
    # Units or colon spaces must separate the seconds from the preceding digits.
    gaps=[spans[i+1][0]-spans[i][1]for i in range(len(spans)-1)]
    if len(spans)==3:
        # A single minute still needs a clear unit gap and complete, uncropped digit cells.
        if left+spans[0][0]<4 or width-(left+spans[-1][1])<4:return None
        if gaps[0]<max(gaps[1]*1.4,band.shape[0]*.35):return None
    if gaps[len(spans)-3]<max(2,np.median([s[1]-s[0]for s in spans])*.35):return None
    digits=[];quality=[]
    for x0,x1,y0,y1 in spans:
        crop=band[y0:y1,x0:x1];h,w=crop.shape
        if w/h<.28:
            if crop.mean()<.45:return None
            digits.append("1");quality.append(min(.99,float(crop.mean())/.65));continue
        if not .35<=w/h<=.9:return None
        values=[]
        for x,y,xx,yy in SEGMENTS:
            a,b=round(x*w),round(y*h);c,d=max(a+1,round(xx*w)),max(b+1,round(yy*h))
            values.append(float(crop[b:d,a:c].mean()))
        code="".join("1"if value>=.18 else "0"for value in values)
        if code not in DIGITS:return None
        confidence=min(min(1,value/.5)if bit=="1"else min(1,(1-value)/.9)for bit,value in zip(code,values))
        if confidence<.7:return None
        digits.append(DIGITS[code]);quality.append(min(.99,confidence))
    raw="".join(digits)
    text=raw[:-2]+":"+raw[-2:]if len(raw)<6 else raw[:2]+":"+raw[2:4]+":"+raw[4:]
    try:seconds=parse_countdown(text)
    except ValueError:return None
    return dict(text=text,seconds=seconds,confidence=min(quality),reader="数码管")


def read_countdown(image,ocr,threshold,boxes=None):
    digital=seven_segment(image)
    if digital is not None and digital["confidence"]>=threshold:return digital
    boxes=ocr.recognize(image,confidence=0)if boxes is None else boxes
    if not boxes:raise ValueError("倒计时未识别到文字或完整数码管数字")
    scores=[b["confidence"]if isinstance(b,dict)else b.confidence for b in boxes]
    raw="".join(b["text"]if isinstance(b,dict)else b.text for b in boxes)
    if min(scores)<threshold:raise ValueError("倒计时 OCR 分数不足；原文："+raw)
    return dict(text=raw,seconds=parse_countdown(raw),confidence=min(scores),reader="OCR")
