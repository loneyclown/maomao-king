"use strict";
const familiarWidth=Number(new URLSearchParams(location.search).get("width"));
if(familiarWidth)document.documentElement.style.width=familiarWidth+"px";
const familiarCalls=[];
let familiarDoc={version:1,maximum:10,game_exe:"",baseline:null,
    points:{disassemble:null,disassemble_confirm:null,open:null,open_confirm:null}};
let familiarTask={active:false,message:"自动化未运行",rounds:0,script:null};
let familiarReading=false;
const familiarResult={remaining:912608,cards:Array.from({length:10},(_,i)=>({index:i+1,name:i===0?"特殊边框怪怪":"怪怪"+(i+1),
    card_id:9970000+i,grade_code:1,special_flag:i===0?1:0,disassembly_state:"ready"}))};
const familiarHandlers={
    start_reading:()=>{familiarReading=true;},stop_reading:()=>{familiarReading=false;},
    reading_status:()=>({active:familiarReading,message:familiarReading?"正在实时读取怪怪结果":"怪怪读取未启动",result:familiarReading?structuredClone(familiarResult):null}),
    load:()=>({document:structuredClone(familiarDoc),revision:"initial"}),
    save:(doc,rev)=>{familiarCalls.push(["save",rev]);familiarDoc=structuredClone(doc);return {document:doc,revision:"saved"};},
    capture:delayed=>{
        familiarCalls.push(["capture",delayed]);const shot=document.createElement("canvas");shot.width=640;shot.height=360;
        const context=shot.getContext("2d");context.fillStyle="#24364c";context.fillRect(0,0,640,360);
        context.fillStyle="#43becd";context.fillRect(220,140,200,70);context.fillStyle="white";context.font="20px sans-serif";
        context.fillText("确认按钮（测试画面）",230,183);
        return {image:shot.toDataURL(),size:[640,360],baseline:{width:640,height:360,dpi:96},game_exe:"C:/game/MapleStory.exe"};
    },
    run:()=>{familiarCalls.push(["run"]);familiarTask={active:true,message:"正在等待新结果",rounds:1,script:{id:"familiar/cards",type:"怪怪",maximum:20}};},
    stop:()=>{familiarCalls.push(["stop"]);familiarTask.active=false;familiarTask.message="已停止";},
    fullscreen:enabled=>familiarCalls.push(["fullscreen",enabled]),status:()=>structuredClone(familiarTask),close:()=>familiarCalls.push(["close"])
};
window.pywebview={api:new Proxy({}, {get:(_,name)=>(...args)=>Promise.resolve().then(()=>{
    try{return {ok:true,data:familiarHandlers[name](...args)};}catch(error){return {ok:false,error:error.message};}
})})};
window.addEventListener("load",async()=>{
    const wait=()=>new Promise(resolve=>setTimeout(resolve,60));
    const until=async predicate=>{for(let i=0;i<500&&!predicate();i++)await new Promise(resolve=>setTimeout(resolve,10));};
    const check=(condition,message)=>{if(!condition)throw new Error(message);};
    try{
        window.dispatchEvent(new Event("pywebviewready"));await wait();await wait();
        check(document.querySelectorAll("[data-point]").length===2,"two main point controls; confirmations use memory");
        $("maximum").value="11";$("save").click();await wait();
        check($("notice").textContent.includes("10的倍数")&&!familiarCalls.length,"invalid quota never saves or starts");
        $("read-start").click();await wait();await poll();
        check($("remaining").textContent==="912,608"&&$("results").children.length===10,"independent module shows quantity and ten cards");
        check($("results").textContent.includes("特殊边框怪怪")&&$("results").textContent.includes("特殊卡（1）"),"module shows special flags");
        familiarResult.cards.forEach(card=>card.disassembly_state="done");await poll();
        check($("results").textContent.includes("已分解"),"module updates disassembly state");
        $("read-stop").click();await wait();await poll();
        check(!$("results").children.length&&$("remaining").textContent==="—","stopping reading clears old cards");
        for(const key of Object.keys(pointLabels)){
            document.querySelector(`[data-point=${key}]`).click();await until(()=>picker.dialog.open);picker.el("delayed").click();await until(()=>!picker.busy&&!picker.canvas.hidden);
            const canvas=picker.canvas,dialog=picker.dialog;
            check(dialog.open&&!canvas.hidden,"crosshair screenshot dialog opens");
            const rect=canvas.getBoundingClientRect();
            canvas.dispatchEvent(new PointerEvent("pointerdown",{clientX:rect.left+rect.width/2,clientY:rect.top+rect.height/2,button:0}));
            check(Number(picker.el("x").value)===320&&Number(picker.el("y").value)===180,"single-click crosshair maps image coordinates");
            picker.el("x").value="9999";picker.el("apply").click();await wait();
            check(dialog.open&&picker.el("notice").textContent.includes("超出"),"out of bounds point rejected");
            picker.el("x").value="320";picker.el("apply").click();await wait();
            check(!dialog.open,"point applies without game input");
        }
        $("maximum").value="20";$("save").click();await wait();
        check(Object.keys(pointLabels).every(key=>familiarDoc.points[key].x===320&&familiarDoc.points[key].y===180),"both main point choices saved");
        check(familiarDoc.points.open_confirm===null,"confirmation point is not required");
        check(familiarDoc.maximum===20&&familiarDoc.baseline.dpi===96,"quota and geometry saved");
        $("run").click();await wait();await poll();
        check(familiarCalls.filter(c=>c[0]==="run").length===1,"script dispatches exactly once");
        check($("settings").disabled&&$("status").textContent.includes("10/20"),"running script locks edits and shows card count");
        check($("status").textContent.includes("1 轮"),"ten cards are one round");
        $("stop").click();await wait();await poll();
        check(!$("settings").disabled,"stop unlocks settings");
        check(document.body.scrollWidth<=document.body.clientWidth,"settings have no horizontal overflow");
        // Leave the main page showing both calibrated buttons and the background run control.
        document.body.dataset.testResult="passed";
    }catch(error){document.body.dataset.testResult="failed";document.body.dataset.testError=error.stack;}
});
