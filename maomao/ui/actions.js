"use strict";
const esc=v=>String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const copy=v=>JSON.parse(JSON.stringify(v));
const option=(value,label,current)=>`<option value="${esc(value)}" ${value===current?"selected":""}>${esc(label)}</option>`;
let planRecoveryOriginal,state,plan,draft,original,recordId=null,recordHandled=false;
const picker=new ScreenshotPicker();
function enable(){for(const button of document.querySelectorAll("button"))button.disabled=busy;}
function notice(){return Array.from(document.querySelectorAll("dialog[open]")).at(-1)?.querySelector("[data-notice]")||$("notice");}
const act=fn=>action(fn,enable,notice);
function chord(keys){return keys?.length?keys.map(k=>state.key_labels[k]||"VK "+k).join(" + "):"点击录入按键";}
async function refresh(){state=await api("load");plan=await api("plan");planRecoveryOriginal=JSON.stringify(plan.document.recovery);$("game-exe").value=state.document.game_exe;render();renderPlan();}
async function commit(document){document.game_exe=$("game-exe").value.trim();state=await api("save",document,state.revision);render();}
function render(){
    for(const kind of ["fixed","recorded"]){
        $(kind+"-list").innerHTML=state.document.actions.filter(a=>a.kind===kind).map(a=>
            `<article class="scheme"><h2>${esc(a.name)}</h2><p>${a.steps.length} ${kind==="recorded"?"个录制事件":"步"}</p>
            <div class="row"><button data-edit="${esc(a.id)}">编辑</button><button data-run="${esc(a.id)}">执行一次（3 秒后）</button><button data-delete="${esc(a.id)}">删除</button></div></article>`
        ).join("")||"<p>还没有动作。</p>";
    }
    for(const b of document.querySelectorAll("[data-edit]"))b.onclick=()=>edit(b.dataset.edit);
    for(const b of document.querySelectorAll("[data-run]"))b.onclick=act(()=>api("run",b.dataset.run));
    for(const b of document.querySelectorAll("[data-delete]"))b.onclick=act(async()=>{
        if(!confirm("删除这个动作？"))return;
        const doc=copy(state.document);doc.actions=doc.actions.filter(a=>a.id!==b.dataset.delete);
        await commit(doc);
    });
}
function newStep(kind="keys"){return {kind,delay_ms:0,...(kind==="keys"?{keys:[],hold_ms:50}:kind==="text"?{text:""}:kind==="wait"?{}:{hold_ms:35,gap_ms:80})};}
function edit(id=null){
    draft=copy(state.document.actions.find(a=>a.id===id)||{id:crypto.randomUUID(),name:"",kind:"fixed",steps:[newStep()]});
    original=JSON.stringify(draft);$("action-name").value=draft.name;
    $("action-title").textContent=draft.kind==="recorded"?"录制动作":"固定动作";
    renderSteps();$("action-dialog").querySelector("[data-notice]").textContent="";$("action-dialog").showModal();
}
function renderSteps(){
    $("action-baseline").textContent=draft.baseline?`客户区基准 ${draft.baseline.width} × ${draft.baseline.height}，DPI ${draft.baseline.dpi}`:"纯按键动作无需坐标基准";
    $("add-step").hidden=draft.kind==="recorded";
    if(draft.kind==="recorded"){
        $("steps").innerHTML=`<p>共 ${draft.steps.length} 个事件，时长 ${((draft.steps.at(-1)?.at_ms||0)/1000).toFixed(2)} 秒。</p>
        <button id="rerecord">重新录制</button><div class="event-list"><table><thead><tr><th>毫秒</th><th>事件</th><th>内容</th></tr></thead><tbody>${draft.steps.slice(0,1000).map(s=>`<tr><td>${s.at_ms}</td><td>${esc(s.kind)}</td><td>${s.kind==="key"?esc(chord([s.vk]))+(s.down?" ↓":" ↑"):s.kind==="button"?esc(s.button)+(s.down?" ↓":" ↑"):s.kind==="wheel"?s.delta:esc(s.x+", "+s.y)}</td></tr>`).join("")}</tbody></table></div>${draft.steps.length>1000?"<p>仅展示前 1000 个事件，保存和回放使用完整录制。</p>":""}`;
        $("rerecord").onclick=act(async()=>{recordId=draft.id;$("action-dialog").close();recordHandled=false;await api("record",$("game-exe").value.trim());});
        return;
    }
    $("steps").innerHTML=draft.steps.map((s,i)=>`<section class="step"><div class="head"><label>第 ${i+1} 步<select data-kind="${i}">${[["keys","按键"],["click","左键单击"],["double","左键双击"],["right","右键单击"],["move","移动鼠标"],["text","输入文字"],["wait","等待"]].map(([v,l])=>option(v,l,s.kind)).join("")}</select></label>
        <div class="row"><button data-up="${i}">上移</button><button data-down="${i}">下移</button><button data-remove="${i}">删除</button></div></div>
        <div class="form-grid"><label>执行前等待（毫秒）<input data-number="${i}:delay_ms" type="number" min="0" max="600000" value="${s.delay_ms||0}"></label>
        ${s.kind==="keys"?`<label>按键<button class="key-capture" data-chord="${i}">${esc(chord(s.keys))}</button></label>`:""}
        ${["keys","click","right","double"].includes(s.kind)?`<label>按住（毫秒）<input data-number="${i}:hold_ms" type="number" min="0" max="600000" value="${s.hold_ms??50}"></label>`:""}
        ${s.kind==="double"?`<label>双击间隔（毫秒）<input data-number="${i}:gap_ms" type="number" min="0" max="1000" value="${s.gap_ms??80}"></label>`:""}</div>
        ${["click","right","double","move"].includes(s.kind)?`<div class="row"><button data-point="${i}">截图选点</button><p>${s.x===undefined?"尚未选点":s.x+", "+s.y}</p></div>`:""}
        ${s.kind==="text"?`<label>输入内容<textarea data-text="${i}" rows="2">${esc(s.text)}</textarea></label>`:""}</section>`).join("");
    for(const el of document.querySelectorAll("[data-kind]"))el.onchange=()=>{draft.steps[Number(el.dataset.kind)]=newStep(el.value);renderSteps();};
    for(const el of document.querySelectorAll("[data-number]"))el.oninput=()=>{const [i,key]=el.dataset.number.split(":");draft.steps[Number(i)][key]=Number(el.value);};
    for(const el of document.querySelectorAll("[data-text]"))el.oninput=()=>draft.steps[Number(el.dataset.text)].text=el.value;
    for(const key of ["up","down","remove"])for(const b of document.querySelectorAll(`[data-${key}]`))b.onclick=()=>{
        const i=Number(b.dataset[key]),j=i+(key==="up"?-1:1);
        if(key==="remove")draft.steps.splice(i,1);
        else if(j>=0&&j<draft.steps.length)[draft.steps[i],draft.steps[j]]=[draft.steps[j],draft.steps[i]];
        renderSteps();
    };
    for(const b of document.querySelectorAll("[data-point]"))b.onclick=()=>pickPoint(Number(b.dataset.point));
    for(const b of document.querySelectorAll("[data-chord]"))bindChord(b,Number(b.dataset.chord));
}
function bindChord(button,index){
    let listening=false,held=new Set(),keys=[];
    button.onclick=()=>{listening=true;held.clear();keys=[];button.classList.add("listening");button.textContent="请按组合键…";button.focus();};
    button.onkeydown=e=>{
        if(!listening)return;e.preventDefault();e.stopPropagation();
        const vk=e.code==="MetaRight"?92:e.keyCode;
        if(vk===119){notice().textContent="F8 保留为结束录制键";return;}
        if(vk===121&&e.ctrlKey&&e.altKey){notice().textContent="Ctrl+Alt+F10 保留为全局急停键";return;}
        if(vk<8||vk>254)return;
        held.add(vk);if(!keys.includes(vk))keys.push(vk);
        button.textContent=chord(keys);
    };
    button.onkeyup=e=>{
        if(!listening)return;e.preventDefault();e.stopPropagation();
        held.delete(e.code==="MetaRight"?92:e.keyCode);
        if(!held.size&&keys.length){draft.steps[index].keys=keys;listening=false;button.classList.remove("listening");button.textContent=chord(keys);}
    };
    button.onblur=()=>{listening=false;button.classList.remove("listening");button.textContent=chord(draft.steps[index].keys);};
}
function closeEditor(){
    draft.name=$("action-name").value.trim();
    if(JSON.stringify(draft)!==original&&!confirm("放弃当前动作的未保存修改？"))return;
    $("action-dialog").close();
}
async function saveAction(){
    draft.name=$("action-name").value.trim();
    const doc=copy(state.document),i=doc.actions.findIndex(a=>a.id===draft.id);
    if(i<0)doc.actions.push(draft);else doc.actions[i]=draft;
    await commit(doc);$("action-dialog").close();
}
function pickPoint(index){
    picker.open({title:"动作点击位置",mode:"point",selection:draft.steps[index].x===undefined?null:{x:draft.steps[index].x,y:draft.steps[index].y},
        capture:delayed=>api("capture",$("game-exe").value.trim(),delayed),fullscreen:enabled=>api("fullscreen",enabled),
        apply:({point,frame})=>{
            if(draft.baseline&&JSON.stringify(draft.baseline)!==JSON.stringify(frame.baseline)&&draft.steps.some((s,i)=>i!==index&&s.x!==undefined))
                throw Error("其他鼠标步骤使用不同基准，请重新选点或新建动作");
            draft.baseline=frame.baseline;Object.assign(draft.steps[index],point);renderSteps();
        }});
}
function renderPlan(){
    const recovery=plan.document.recovery;
    $("recovery-enabled").checked=recovery.enabled;$("recovery-delay").value=recovery.delay_seconds;
    $("recovery-list").innerHTML=recovery.steps.map((s,i)=>{
        const options=s.kind==="action"?state.document.actions:(plan.script_choices||plan.document.scripts);
        return `<div class="recovery-step"><label>${i+1} · ${s.kind==="action"?"执行动作":"进入脚本"}<select data-recovery="${i}"><option value="">请选择…</option>${options.map(o=>option(o.id,o.name,s.id)).join("")}</select></label><button data-plan-up="${i}">上移</button><button data-plan-down="${i}">下移</button><button data-plan-remove="${i}">移除</button></div>`;
    }).join("")||"<p>添加动作或脚本，按顺序恢复到循环起点。</p>";
    for(const el of document.querySelectorAll("[data-recovery]"))el.onchange=()=>recovery.steps[Number(el.dataset.recovery)].id=el.value;
    for(const key of ["up","down","remove"])for(const b of document.querySelectorAll(`[data-plan-${key}]`))b.onclick=()=>{
        const i=Number(b.dataset["plan"+key[0].toUpperCase()+key.slice(1)]),j=i+(key==="up"?-1:1);
        if(key==="remove")recovery.steps.splice(i,1);else if(j>=0&&j<recovery.steps.length)[recovery.steps[i],recovery.steps[j]]=[recovery.steps[j],recovery.steps[i]];
        renderPlan();
    };
}
function switchPage(page){
    for(const name of ["fixed","recorded","recovery"]){$(name+"-page").hidden=name!==page;$("tab-"+name).setAttribute("aria-pressed",String(name===page));}
}
async function poll(){
    try{
        const status=await api("status");$("task-status").textContent=status.message;
        const record=await api("recording");$("record-state").textContent=record.message+" · "+record.count+" 个事件";
        if(record.state==="done"&&record.events.length&&!recordHandled){
            recordHandled=true;
            const existing=state.document.actions.find(a=>a.id===recordId);
            draft={id:recordId||crypto.randomUUID(),name:existing?.name||"新录制动作",kind:"recorded",steps:record.events,baseline:record.baseline};
            original=existing?JSON.stringify(existing):"";$("action-name").value=draft.name;renderSteps();$("action-dialog").showModal();
        }
    }catch(e){$("notice").textContent=e.message;}
    finally{setTimeout(poll,400);}
}
async function init(){
    await refresh();
    for(const page of ["fixed","recorded"])$("tab-"+page).onclick=()=>switchPage(page);
    $("tab-recovery").onclick=act(async()=>{
        if(JSON.stringify(plan.document.recovery)===planRecoveryOriginal){
            plan=await api("plan");planRecoveryOriginal=JSON.stringify(plan.document.recovery);
            state=await api("load");render();renderPlan();
        }else{
            const latest=await api("plan");plan.document.scripts=latest.document.scripts;plan.script_choices=latest.script_choices;renderPlan();
        }
        switchPage("recovery");
    });
    $("choose-exe").onclick=act(async()=>{const path=await api("pick_exe");if(path)$("game-exe").value=path;});
    $("save-exe").onclick=act(()=>commit(copy(state.document)));
    $("new-fixed").onclick=()=>edit();
    $("add-step").onclick=()=>{draft.steps.push(newStep());renderSteps();};
    $("action-save").onclick=act(saveAction);
    $("action-close").onclick=closeEditor;
    $("action-dialog").oncancel=e=>{e.preventDefault();if(!busy)closeEditor();};
    $("new-recording").onclick=act(async()=>{recordId=null;recordHandled=false;await api("record",$("game-exe").value.trim());});
    $("finish-recording").onclick=act(()=>api("finish_recording"));
    $("stop-all").onclick=act(()=>api("stop"));
    $("close-module").onclick=act(()=>api("close"));
    $("recovery-enabled").onchange=()=>plan.document.recovery.enabled=$("recovery-enabled").checked;
    $("recovery-delay").oninput=()=>plan.document.recovery.delay_seconds=Number($("recovery-delay").value);
    for(const kind of ["action","script"])$("add-recovery-"+kind).onclick=()=>{plan.document.recovery.steps.push({kind,id:""});renderPlan();};
    $("save-recovery").onclick=act(async()=>{plan=await api("save_plan",plan.document,plan.revision);planRecoveryOriginal=JSON.stringify(plan.document.recovery);renderPlan();$("notice").textContent="恢复设置已保存";});
    poll();
}
window.addEventListener("pywebviewready",()=>init().catch(e=>$("notice").textContent=e.message),{once:true});
