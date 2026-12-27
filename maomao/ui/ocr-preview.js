"use strict";
function renderOCRPreview(container,result) {
    container.classList.add("ocr-diagnostics");
    const image=document.createElement("img");image.src=result.image;image.alt="本次识别选区";
    const summary=document.createElement("p");summary.setAttribute("role","status");
    summary.textContent=(result.mode==="image"?"图片测试：":"识别测试：")+(result.recognized===true?(result.hit?"达到结束条件":"识别成功，未达到结束条件"):result.hit==null?"仅查看原文":result.hit?"命中":"未命中")+(result.mode!=="image"&&result.targets?.length?" · 目标："+result.targets.join(" | "):"")+(result.mode!=="image"&&result.threshold!=null?" · 最低分数 "+Number(result.threshold).toFixed(2):"")+(result.reason?" · "+result.reason:"");
    const text=document.createElement("pre");
    text.textContent=(result.rows||[]).map((row,index)=>{
        const raw=row.raw_text??row.text;
        const low=result.threshold!=null&&row.confidence<result.threshold;
        return (index+1)+". "+raw+" [OCR "+Number(row.confidence).toFixed(3)+"]"+
            (row.hit===true?" | 文字命中":row.hit===false?" | 未命中目标":"")+(low?" | 低于门槛":"");
    }).join("\n")||(result.mode==="image"?"图片模式未执行 OCR；文字识别请切换为「文字」。":"未识别到任何文字，请调整选区或截图。");
    container.replaceChildren(image,summary,text);
}
