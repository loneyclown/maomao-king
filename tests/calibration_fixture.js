"use strict";
const calibrationCalls=[];
window.confirm=()=>true;
const fakeProfile={id:"a",name:"校准测试",confidence:.9,end:{mode:"coins",seconds:10},
    script:{trade_route:{recognition:{}},images:{}}};
const fakeGuard={game_exe:"game.exe",launcher_exe:"launcher.exe",launcher_button:"启动",launcher_args:[],
    input_mode:"keyboard",online_mode:"memory",rules:{},points:{}};
const fakeDocs={attributes:{version:1,game_exe:"game.exe",templates:{},presets:[]},
    actions:{version:1,game_exe:"game.exe",actions:[]},trade:{version:1,game_exe:"game.exe",profiles:[fakeProfile]}};
function fakeFrame(){const canvas=document.createElement("canvas");canvas.width=640;canvas.height=360;
    return {image:canvas.toDataURL(),token:"test-frame",baseline:{width:640,height:360,dpi:96}};}
function fakeOCR(){return {image:fakeFrame().image,rows:[{raw_text:"测试内容123",confidence:.99}],candidates:[],hit:null};}
const calibrationHandlers={
    get_config:()=>({config:structuredClone(fakeGuard),has_credentials:false}),get_credentials:()=>({}),
    load:()=>({document:structuredClone(fakeDocs[calibrationPage]),revision:"initial",key_labels:{},presets:[fakeProfile]}),
    plan:()=>({document:{recovery:{enabled:false,delay_seconds:0,steps:[]},scripts:[]}}),
    recording:()=>({state:"idle",message:"未录制",count:0}),status:()=>({message:"未运行"}),
    script_status:()=>({message:"未运行",rounds:0,cube_resume:null}),
    capture:(exe,delayed)=>{calibrationCalls.push(["capture",delayed]);return calibrationPage==="settings"?fakeFrame().image:fakeFrame();},
    fullscreen:enabled=>calibrationCalls.push(["fullscreen",enabled]),selection_fullscreen:enabled=>calibrationCalls.push(["fullscreen",enabled]),
    recognize:()=>{calibrationCalls.push(["recognize"]);return fakeOCR();},
    evaluate:()=>({valid:true,decidable:true,passed:true}),
    test_marker:()=>{calibrationCalls.push(["test_marker"]);return fakeOCR();},
    test_region:()=>{calibrationCalls.push(["test_region"]);return fakeOCR();},
    calibrate:(profile,token,key,region)=>{calibrationCalls.push(["calibrate",region]);return {profile,message:"已应用"};}
};
window.pywebview={api:new Proxy({}, {get:(_,name)=>async(...args)=>{
    try{if(!calibrationHandlers[name])throw Error("Unexpected API: "+name);return {ok:true,data:calibrationHandlers[name](...args)};}
    catch(error){return {ok:false,error:error.message};}
}})};
window.addEventListener("load",async()=>{
    const check=(condition,message)=>{if(!condition)throw Error(message);};
    const until=async fn=>{for(let i=0;i<700&&!fn();i++)await new Promise(resolve=>setTimeout(resolve,10));check(fn(),"async UI completes");};
    try{
        window.dispatchEvent(new Event("pywebviewready"));await new Promise(resolve=>setTimeout(resolve,100));
        const open=async delayed=>{
            if(calibrationPage==="settings"){$("settings-tab-calibration").click();await capture(delayed);}
            else if(calibrationPage==="attributes"){openRegion("add");await until(()=>picker.dialog.open);await picker.perform(()=>picker.capture(delayed));}
            else if(calibrationPage==="actions"){
                edit();draft.steps=[{kind:"click",delay_ms:0,hold_ms:35}];pickPoint(0);
                await until(()=>picker.dialog.open);await picker.perform(()=>picker.capture(delayed));
            }else{edit("a");await capture(delayed);}
            await until(()=>picker.dialog.open&&!!picker.frame&&!picker.busy);
        };
        await open(false);check(document.querySelectorAll(".screenshot-picker").length===1,"one shared screenshot dialog");
        const point=calibrationPage==="actions";
        picker.selector.select(point?{x:320,y:180}:[.1,.1,.8,.8]);
        if(!point){await picker.perform(()=>picker.test());check(picker.el("preview").textContent.includes("测试内容123"),"OCR raw text stays in public dialog");}
        check(!calibrationCalls.some(c=>c[0]==="calibrate"),"testing never applies calibration");
        await picker.close();
        if(calibrationPage==="settings")check(!Object.keys(config.rules).length,"cancel does not change guard config");
        if(point)check(draft.steps[0].x===undefined,"cancel does not write point");
        await open(true);picker.selector.select(point?{x:320,y:180}:[.1,.1,.8,.8]);
        await picker.perform(()=>picker.apply());check(!picker.dialog.open,"applying closes common dialog");
        if(calibrationPage==="settings")check(JSON.stringify(config.rules.online.box)==="[0.1,0.1,0.8,0.8]","guard region written only on apply");
        if(point)check(draft.steps[0].x===320&&draft.baseline.width===640,"action point and baseline written on apply");
        if(calibrationPage==="attributes")check($("scan-dialog").open,"OCR application returns candidates to attribute module");
        if(calibrationPage==="trade")check(calibrationCalls.some(c=>c[0]==="calibrate"&&JSON.stringify(c[1])==="[64,36,448,252]"),"trade receives pixel region on apply");
        check(calibrationCalls.some(c=>c[0]==="capture"&&c[1]===true),"three second capture uses shared entry");
        if(calibrationPage==="attributes"){
            $("scan-dialog").close();editRule();const before=JSON.stringify(ruleDraft);
            openRegion("test");await until(()=>picker.dialog.open);await picker.perform(()=>picker.capture(false));
            picker.selector.select([.2,.2,.7,.7]);await picker.perform(()=>picker.test());
            check(JSON.stringify(ruleDraft)===before,"testing does not replace saved rule region");
            await picker.perform(()=>picker.apply());
            check(JSON.stringify(ruleDraft.region)==="[0.2,0.2,0.7,0.7]"&&$("rule-preview").textContent.includes("达标"),"applying writes rule region and renders evaluation");
        }
        document.body.dataset.testResult="passed";
    }catch(error){document.body.dataset.testResult="failed";document.body.dataset.testError=error.stack;}
});
