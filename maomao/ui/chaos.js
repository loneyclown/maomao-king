"use strict";
const names=["力量","敏捷","智力","运气","物理攻击","魔法攻击"];
let saved=null, active=false;
function enable(){
    $("chaos-settings").disabled=busy||active;
    $("stop").disabled=busy||!active;
}
const act=handler=>action(handler,enable);
function render(){
    const doc=saved.document;
    $("stats").replaceChildren(...names.map((name,index)=>{
        const row=document.createElement("tr"),label=document.createElement("th");
        label.scope="row";label.textContent=name;row.append(label);
        for(const group of ["single","total"]){
            const cell=document.createElement("td"),input=document.createElement("input");
            input.id=group+"-"+index;input.type="number";input.min="0";input.max=group==="single"?"18":"54";
            input.step="1";input.value=doc.minimums[group][name];
            input.setAttribute("aria-label",name+(group==="single"?"单次最低值":"最终最低值"));
            cell.append(input);row.append(cell);
        }
        return row;
    }));
    $("maximum").value=doc.max_rounds;
    $("attack-swap").checked=doc.allow_attack_swap;
    $("stat-swap").checked=doc.allow_stat_swap;
    $("cumulative").checked=doc.allow_cumulative===true;
    enable();
}
async function save(){
    const doc=structuredClone(saved.document);
    for(const group of ["single","total"]){
        for(const [index,name] of names.entries()){
            const input=$(group+"-"+index);
            if(!input.value.trim())throw Error("请填写全部属性门槛，0 表示不限");
            doc.minimums[group][name]=Number(input.value);
        }
    }
    doc.max_rounds=Number($("maximum").value);
    doc.allow_attack_swap=$("attack-swap").checked;
    doc.allow_stat_swap=$("stat-swap").checked;
    doc.allow_cumulative=$("cumulative").checked;
    saved=await api("save",doc,saved.revision);render();
    $("notice").textContent="设置已保存";
}
async function poll(){
    try{
        const state=await api("status");active=state.active;
        $("status").textContent=state.message;
        const logs=$("logs"), signature=JSON.stringify(state.logs);
        if(logs.dataset.last!==signature&&!hasLogSelection(logs)){
            const rows=state.logs.map(message=>{
                const result=renderChaosLog(message);
                if(result)return result;
                const row=document.createElement("li");row.textContent=message;return row;
            });
            replaceLogRows(logs,rows);
            logs.dataset.last=signature;
        }
        enable();
    }catch(error){$("notice").textContent=error.message;}
    setTimeout(poll,500);
}
window.addEventListener("pywebviewready",()=>{
    $("save").onclick=act(save);
    $("run").onclick=act(async()=>{await save();await api("run");});
    $("run-legacy").onclick=act(async()=>{await save();await api("run_legacy");});
    $("stop").onclick=act(()=>api("stop"));
    act(async()=>{saved=await api("load");render();await poll();})();
});
