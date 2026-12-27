"use strict";
const pointLabels={disassemble:"分解按钮",open:"开10张按钮"};
let saved=null,draft=null,active=false,reading=false;
const picker=new ScreenshotPicker();
function enable(){
    $("settings").disabled=busy||active;
    $("stop").disabled=busy||!active;
    $("read-start").disabled=busy||reading;$("read-stop").disabled=busy||!reading;
    $("close").disabled=busy;
}
const act=fn=>action(fn,enable,()=>$("notice"));
function render(){
    $("maximum").value=draft.maximum;
    const base=draft.baseline;
    $("baseline").textContent=base?`客户区基准：${base.width} × ${base.height}，DPI ${base.dpi}`:"尚未截图校准";
    $("game-exe").textContent=draft.game_exe?"已校准游戏："+draft.game_exe:"游戏 EXE 沿用守护设置";
    $("points").replaceChildren(...Object.entries(pointLabels).map(([key,label])=>{
        const row=document.createElement("div"),button=document.createElement("button"),text=document.createElement("p");
        button.textContent="准星设置 · "+label;button.dataset.point=key;
        text.textContent=draft.points[key]?`X ${draft.points[key].x}，Y ${draft.points[key].y}`:"尚未设置";
        button.onclick=()=>picker.open({title:"准星选点 · "+label,mode:"point",selection:draft.points[key],
            capture:delayed=>api("capture",delayed),fullscreen:enabled=>api("fullscreen",enabled),
            apply:({point,frame})=>{
                const changed=draft.baseline&&(JSON.stringify(draft.baseline)!==JSON.stringify(frame.baseline)||draft.game_exe!==frame.game_exe);
                if(changed&&Object.values(draft.points).some(Boolean)){
                    if(!confirm("截图基准已变化，需要重新设置两个主按钮。清空旧点位并继续？"))throw Error("已取消应用点位");
                    draft.points=Object.fromEntries(Object.keys(draft.points).map(key=>[key,null]));
                }
                draft.points[key]=point;draft.baseline=structuredClone(frame.baseline);draft.game_exe=frame.game_exe;render();
            }});
        row.append(button,text);return row;
    }));enable();
}
async function load(){saved=await api("load");draft=structuredClone(saved.document);render();}
async function save(){
    draft.maximum=Number($("maximum").value);
    if(!Number.isInteger(draft.maximum)||draft.maximum<10||draft.maximum>1000000||draft.maximum%10)throw new Error("开卡张数须为10的倍数，范围10～1000000");
    saved=await api("save",draft,saved.revision);draft=structuredClone(saved.document);render();$("notice").textContent="设置已保存";
}
async function poll(){
    try{const [state,monitor]=await Promise.all([api("status"),api("reading_status")]);
        reading=monitor.active;$("reading-status").textContent=monitor.message;
        const result=monitor.result;$("remaining").textContent=result?result.remaining.toLocaleString():"—";
        $("result-count").textContent=result?result.cards.length:"—";
        $("results").replaceChildren(...(result?.cards||[]).map(card=>{
            const row=document.createElement("tr");
            for(const value of [card.index,`${card.name}（${card.card_id}）`,card.grade_code,
                `${card.special_flag?"特殊卡":"非特殊卡"}（${card.special_flag}）`,
                {ready:"未分解",pending:"分解中",done:"已分解"}[card.disassembly_state]||"未知"]){
                const cell=document.createElement("td");cell.textContent=value;row.append(cell);
            }return row;
        }));
        active=state.active;$("status").textContent=state.message+
        (state.script?.type==="怪怪"?` · 本次已开 ${state.rounds*10}/${state.script.maximum} 张（${state.rounds} 轮）`:"");enable();}
    catch(error){$("notice").textContent=error.message;}
    finally{setTimeout(poll,1000);}
}
async function init(){
    $("save").onclick=act(save);
    $("run").onclick=act(async()=>{await save();await api("run");active=true;enable();});
    $("stop").onclick=act(()=>api("stop"));$("close").onclick=act(()=>api("close"));
    $("read-start").onclick=act(async()=>{await api("start_reading");reading=true;});
    $("read-stop").onclick=act(async()=>{await api("stop_reading");reading=false;});
    await load();poll();
}
window.addEventListener("pywebviewready",()=>init().catch(error=>$("notice").textContent=error.message),{once:true});
