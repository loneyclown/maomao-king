"use strict";
// Shared screenshot coordinates and input for OCR regions and calibrated click points.
class ScreenshotSelection {
    constructor(canvas,{mode="region",disabled=()=>false,change=()=>{},cancel=()=>{}}={}) {
        this.canvas=canvas;this.context=canvas.getContext("2d");
        this.mode=mode;this.disabled=disabled;this.change=change;this.cancel=cancel;
        this.image=null;this.selection=null;this.anchor=null;
        canvas.onpointerdown=event=>{
            if(disabled()||!this.image||event.button!==0)return;
            if(mode==="point")this.select(this.point(event));
            else{this.anchor=this.point(event);canvas.setPointerCapture(event.pointerId);this.extend(event);}
        };
        canvas.onpointermove=event=>{
            if(disabled()||!this.image)return;
            if(mode==="point")this.draw(this.selection,this.point(event));
            else if(this.anchor)this.extend(event);
        };
        canvas.onpointerup=event=>{if(this.anchor&&!disabled())this.extend(event);this.anchor=null;};
        canvas.onpointerleave=()=>{if(mode==="point")this.draw();};
        canvas.onpointercancel=()=>{this.anchor=null;this.draw();cancel();};
    }
    async load(source) {
        const image=new Image();image.src=source;await image.decode();
        this.image=image;this.anchor=null;
        this.canvas.width=image.naturalWidth;this.canvas.height=image.naturalHeight;
        this.canvas.style.setProperty("--shot-ratio",this.canvas.width/this.canvas.height);
        this.canvas.hidden=false;this.draw();return image;
    }
    point(event) {
        const rect=this.canvas.getBoundingClientRect(),bound=n=>Math.max(0,Math.min(1,n));
        const x=bound((event.clientX-rect.left)/rect.width),y=bound((event.clientY-rect.top)/rect.height);
        return this.mode==="point"?{x:Math.min(this.canvas.width-1,Math.floor(x*this.canvas.width)),
            y:Math.min(this.canvas.height-1,Math.floor(y*this.canvas.height))}:[x,y];
    }
    extend(event) {
        const [x,y]=this.point(event),[left,top]=this.anchor;
        this.select([Math.min(left,x),Math.min(top,y),Math.max(left,x),Math.max(top,y)]);
    }
    select(value) {this.draw(value);this.change(value);}
    draw(value=this.selection,hover=null) {
        this.selection=value;
        if(!this.image)return;
        const ctx=this.context,{width,height}=this.canvas;
        ctx.drawImage(this.image,0,0);
        const selected=hover||value;if(!selected)return;
        ctx.strokeStyle=hover?"#ff3535":"#52e2cc";ctx.lineWidth=Math.max(2,width/600);
        if(this.mode==="point"){
            ctx.beginPath();ctx.moveTo(selected.x,0);ctx.lineTo(selected.x,height);
            ctx.moveTo(0,selected.y);ctx.lineTo(width,selected.y);ctx.stroke();
            ctx.beginPath();ctx.arc(selected.x,selected.y,8,0,Math.PI*2);ctx.stroke();
        }else{
            const [l,t,r,b]=selected;ctx.strokeRect(l*width,t*height,(r-l)*width,(b-t)*height);
        }
    }
}

class ScreenshotPicker {
    constructor() {
        this.dialog=document.createElement("dialog");this.dialog.className="screenshot-picker";
        this.dialog.setAttribute("aria-label","截图校准");
        this.dialog.innerHTML=`<header class="dialog-header"><h2 data-title>截图校准</h2><div class="row">
            <button data-shot>截图</button><button data-delayed>3秒后截图</button>
            <select data-mode aria-label="选择方式"><option value="region">框选识别区域</option><option value="point">准星点击位置</option></select>
            <button data-test>测试识别</button><button data-apply class="primary">应用</button><button data-close>取消（Esc）</button></div></header>
            <p data-notice class="notice" role="status"></p><div class="screenshot-workspace"><div class="screenshot-stage">
            <p data-empty>截图后，拖动框选识别区域或单击录入准星。</p><canvas hidden aria-label="截图区域或准星选择"></canvas></div>
            <aside><label data-target-label hidden>目标文字<input data-target></label>
            <div data-point-inputs hidden class="row"><label>X<input data-x type="number" min="0" step="1"></label><label>Y<input data-y type="number" min="0" step="1"></label></div>
            <p data-selection role="status">尚未选择</p><div data-preview>框选后可以测试提取内容；应用后才写回调用模块。</div></aside></div>`;
        document.body.append(this.dialog);this.canvas=this.dialog.querySelector("canvas");
        for(const [name,fn] of Object.entries({shot:()=>this.capture(false),delayed:()=>this.capture(true),
            test:()=>this.test(),apply:()=>this.apply(),close:()=>this.close()}))this.el(name).onclick=()=>this.perform(fn);
        this.el("mode").onchange=()=>this.perform(()=>this.setMode(this.el("mode").value));
        for(const key of ["x","y"])this.el(key).oninput=()=>{
            this.selector.select({x:Number(this.el("x").value),y:Number(this.el("y").value)});
        };
        this.el("target").oninput=()=>this.invalidate();
        this.dialog.oncancel=event=>{event.preventDefault();if(!this.busy)this.perform(()=>this.close());};
    }
    el(name){return this.dialog.querySelector(`[data-${name}]`);}
    async open(config) {
        this.config=config;this.frame=null;this.busy=false;this.tested=null;this.canvas.hidden=true;
        this.el("empty").hidden=false;this.el("notice").textContent="";this.el("preview").replaceChildren();
        this.el("title").textContent=config.title||"截图校准";
        this.el("mode").value=config.mode||"region";
        this.el("mode").hidden=!!config.mode;
        this.el("target-label").hidden=!config.target;
        this.el("target").value=config.target?.value||"";this.el("target").disabled=!!config.target?.disabled;
        await this.setMode(config.mode||"region");this.selector.draw(config.selection||null);
        this.showSelection(config.selection||null);this.dialog.showModal();
        if(config.startCapture!==undefined)await this.perform(()=>this.capture(config.startCapture));
    }
    async setMode(mode) {
        this.selector=new ScreenshotSelection(this.canvas,{mode,disabled:()=>this.busy,
            change:value=>{this.invalidate();this.showSelection(value);}});
        this.el("point-inputs").hidden=mode!=="point";
        this.el("test").hidden=mode!=="region"||!this.config.test;
        this.showSelection(null);
        if(this.frame)await this.selector.load(this.frame.image);
        this.invalidate();
    }
    invalidate(){
        this.tested=null;
        this.el("preview").textContent=this.selector.mode==="point"?"单击截图或输入坐标，点击「应用」写回准星位置。":"选区改变后请重新测试；应用后才写回调用模块。";
    }
    showSelection(value) {
        if(!value){this.el("selection").textContent="尚未选择";this.el("x").value="";this.el("y").value="";return;}
        if(this.selector.mode==="point"){
            this.el("x").value=value.x;this.el("y").value=value.y;
            this.el("selection").textContent=`准星 X ${value.x}，Y ${value.y}`;
        }else{
            const [l,t,r,b]=value,{width,height}=this.canvas;
            this.el("selection").textContent=this.frame?`区域 X ${Math.round(l*width)}，Y ${Math.round(t*height)}；宽 ${Math.round((r-l)*width)}，高 ${Math.round((b-t)*height)}`:"已有区域配置，截图后可重新选择";
        }
    }
    async capture(delayed) {
        this.frame=null;this.selector.image=null;this.selector.anchor=null;this.selector.draw(null);
        this.canvas.hidden=true;this.el("empty").hidden=false;this.showSelection(null);this.invalidate();
        this.el("notice").textContent=delayed?"请切回游戏，3秒后截图…":"正在截图…";
        const frame=await this.config.capture(delayed);
        await this.selector.load(frame.image);this.frame=frame;this.selector.draw(null);
        this.el("empty").hidden=true;this.showSelection(null);this.invalidate();
        if(this.config.fullscreen)await this.config.fullscreen(true);
        this.el("notice").textContent="";
    }
    value() {
        if(!this.frame)throw Error("请先截图");
        const value=this.selector.selection,{width,height}=this.canvas;
        if(this.selector.mode==="point"){
            if(this.el("x").value===""||this.el("y").value==="")throw Error("请选择准星位置或输入X/Y");
            const x=Number(this.el("x").value),y=Number(this.el("y").value);
            if(!Number.isInteger(x)||!Number.isInteger(y)||x<0||y<0||x>=width||y>=height)throw Error("点位超出截图客户区");
            return {mode:"point",point:{x,y},frame:this.frame,image:this.selector.image};
        }
        if(!value||(value[2]-value[0])*width<2||(value[3]-value[1])*height<2)throw Error("请框选有效识别区域");
        const [l,t,r,b]=value;
        return {mode:"region",region:[...value],pixelRegion:[Math.round(l*width),Math.round(t*height),Math.round((r-l)*width),Math.round((b-t)*height)],
            frame:this.frame,image:this.selector.image,target:this.el("target").value};
    }
    async test() {
        const value=this.value();if(value.mode!=="region"||!this.config.test)throw Error("当前模式无需识别");
        this.tested=null;
        const result=await this.config.test(value);renderOCRPreview(this.el("preview"),result);
        this.tested=result;return result;
    }
    async apply() {
        const value=this.value();await this.config.apply(value,this.tested);await this.close();
    }
    async close() {
        if(this.config.fullscreen)await this.config.fullscreen(false);
        this.dialog.close();
    }
    async perform(fn) {
        if(this.busy)return;this.busy=true;this.el("notice").textContent="";
        const controls=[...this.dialog.querySelectorAll("button,input,select")];
        const disabled=controls.map(element=>element.disabled);controls.forEach(element=>element.disabled=true);
        try{await fn();}catch(error){this.el("notice").textContent=error.message;}
        finally{this.busy=false;controls.forEach((element,i)=>element.disabled=disabled[i]);}
    }
}
