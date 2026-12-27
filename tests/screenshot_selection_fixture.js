"use strict";
window.addEventListener("load",async()=>{
    const check=(condition,message)=>{if(!condition)throw Error(message);};
    try{
        const source=document.createElement("canvas");source.width=640;source.height=360;
        source.getContext("2d").fillRect(0,0,640,360);
        for(const mode of ["region","point"]){
            const canvas=document.createElement("canvas");canvas.style.width="320px";canvas.style.height="180px";
            document.body.append(canvas);canvas.setPointerCapture=()=>{};
            let value=null,blocked=false,cancels=0;
            const picker=new ScreenshotSelection(canvas,{mode,disabled:()=>blocked,change:v=>value=v,cancel:()=>cancels++});
            await picker.load(source.toDataURL());
            const send=(type,x,y,button=0)=>{const r=canvas.getBoundingClientRect();canvas.dispatchEvent(new PointerEvent(type,
                {clientX:r.left+x*r.width,clientY:r.top+y*r.height,button,pointerId:1}));};
            send("pointerdown",.75,.75);send("pointermove",.25,.25);send("pointerup",.25,.25);
            check(mode==="region"?JSON.stringify(value)==="[0.25,0.25,0.75,0.75]":value.x===480&&value.y===270,
                "scaled reverse drag region and single click point use correct coordinates");
            const old=JSON.stringify(value);blocked=true;send("pointerdown",0,0);send("pointermove",1,1);send("pointerup",1,1);
            check(JSON.stringify(value)===old,"busy selection never changes value");blocked=false;
            send("pointerdown",0,0,2);check(JSON.stringify(value)===old,"right click ignored");
            send("pointerdown",-1,-1);send("pointermove",2,2);send("pointerup",2,2);
            check(mode==="region"?JSON.stringify(value)==="[0,0,1,1]":value.x===0&&value.y===0,"out of bounds start clamps");
            send("pointerdown",1,1);send("pointerup",1,1);
            if(mode==="point")check(value.x===639&&value.y===359,"point right edge stays inside image");
            send("pointercancel",.5,.5);const cancelled=JSON.stringify(value);send("pointermove",0,0);
            check(cancels===1&&JSON.stringify(value)===cancelled,"cancel releases drag anchor");
            canvas.style.width="160px";canvas.style.height="90px";
            send("pointerdown",.5,.5);send("pointerup",.5,.5);
            check(mode==="region"?JSON.stringify(value)==="[0.5,0.5,0.5,0.5]":value.x===320&&value.y===180,"resize preserves coordinates");
        }
        const picker=new ScreenshotPicker(),writes=[],shots=[],frame={image:source.toDataURL(),token:"frame-1",baseline:{width:640,height:360,dpi:96}};
        await picker.open({capture:async delayed=>{shots.push(delayed);return frame;},startCapture:false,
            test:async()=>({image:frame.image,rows:[{raw_text:"测试提取123",confidence:.99}],hit:null}),apply:value=>writes.push(value)});
        picker.selector.select([.1,.2,.8,.9]);await picker.perform(()=>picker.test());
        check(picker.el("preview").textContent.includes("测试提取123")&&!writes.length,"testing extracts raw content without writeback");
        await picker.perform(()=>picker.setMode("point"));picker.selector.select({x:320,y:180});
        check(picker.el("test").hidden&&!picker.tested,"switching to crosshair clears OCR result");
        await picker.perform(()=>picker.apply());
        check(writes.length===1&&writes[0].point.x===320&&writes[0].frame.baseline.dpi===96,"apply returns point and frame to caller");
        await picker.open({mode:"region",capture:async delayed=>{shots.push(delayed);return frame;},startCapture:true,apply:value=>writes.push(value)});
        picker.selector.select([.1,.2,.8,.9]);await picker.close();
        check(writes.length===1&&shots.join(",")==="false,true","cancel has no writeback and both capture modes work");
        await picker.open({mode:"point",capture:async()=>{throw Error("截图失败");},apply:value=>writes.push(value)});
        await picker.perform(()=>picker.capture(false));await picker.perform(()=>picker.apply());
        check(writes.length===1&&picker.el("notice").textContent.includes("请先截图"),"failed recapture never reuses stale frame");
        await picker.close();document.body.dataset.testResult="passed";
    }catch(error){document.body.dataset.testResult="failed";document.body.dataset.testError=error.stack;}
});
