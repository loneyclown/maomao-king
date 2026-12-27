"use strict";
let state,draft,shot,selection;
const copy=value=>JSON.parse(JSON.stringify(value));
const fields={buy_map:"买入地图",sell_map:"出售地图",buy_npc:"买入商人",sell_npc:"出售商人",buy_npc_click:"买入商人点击位置",sell_npc_click:"出售商人点击位置",cargo:"货舱标题（定位基准）",item:"商店商品",cargo_item:"货舱商品",buy:"买入按钮",sell:"出售按钮",quantity_field:"数量弹窗定位图",confirm:"确认按钮",cancel:"取消按钮",coins:"金币纯文本",weight:"重量纯文本",buy_price:"买入单价",sell_price:"出售单价",timer:"倒计时纯文本"};
const picker=new ScreenshotPicker();
const pointTargets=["buy_npc","sell_npc","buy","sell","quantity_field","confirm"];
const targetKey=key=>key.replace(/_click$/, "");
function notice(){return picker.dialog.open?picker.el("notice"):$("notice");}
function enable(){for(const id of ["reload","new","pick","save-game","capture","delayed","save","delete","test-last","close"])$(id).disabled=busy;}
const act=handler=>action(handler,enable,notice);
function bindSelect(element,items){element.replaceChildren(...items.map(([value,label])=>{const option=document.createElement("option");option.value=value;option.textContent=label;return option;}));}
function form(){
 if(!draft)return;
 draft.name=$("name").value.trim();const r=draft.script.trade_route;
 for(const [id,key]of Object.entries({item:"item_name","buy-merchant":"buy_merchant","sell-merchant":"sell_merchant",search:"buy_search","buy-exit":"buy_exit","sell-exit":"sell_exit"}))r[key]=$(id).value;
 r.sell_scroll_offset=Number($("scroll").value);draft.confidence=Number($("confidence").value);draft.end.mode=$("end-mode").value;draft.end.seconds=Number($("end-seconds").value);
}
function render(){
 $("profiles").replaceChildren(...state.document.profiles.map(p=>{const b=document.createElement("button");b.textContent=p.name;b.onclick=()=>edit(p.id);return b;}));
}
function edit(id){
 form();
 if(draft&&JSON.stringify(draft)!==JSON.stringify(state.document.profiles.find(p=>p.id===draft.id))&&!confirm("切换会放弃未保存的方案编辑，继续？"))return;
 draft=copy(state.document.profiles.find(p=>p.id===id));showDraft();
}
function showDraft(){
 $("trade-body").hidden=!draft;if(!draft)return;
 $("name").value=draft.name;const r=draft.script.trade_route;
 for(const [id,key]of Object.entries({item:"item_name","buy-merchant":"buy_merchant","sell-merchant":"sell_merchant",search:"buy_search","buy-exit":"buy_exit","sell-exit":"sell_exit"}))$(id).value=r[key];
 $("scroll").value=r.sell_scroll_offset;$("confidence").value=draft.confidence;$("end-mode").value=draft.end.mode;$("end-seconds").value=draft.end.seconds;
 $("end-seconds-label").hidden=draft.end.mode!=="countdown";
 $("timer-note").textContent=draft.end.region?"倒计时区域已框选："+draft.end.region.join(", "):"倒计时方式需先选择「倒计时纯文本」并截图框选。";fieldChanged();
}
function fieldChanged(){if(!draft)return;const key=$("field").value,target=targetKey(key),rec=draft.script.trade_route.recognition?.[target];const text=["timer","coins","weight","buy_price","sell_price"].includes(key);
 const recognized=["buy_map","sell_map","buy_npc","sell_npc","item","cargo_item","buy","sell"].includes(key);
 bindSelect($("mode"),text?[["text","文字"]]:[["image","图片"],...(recognized?[["text","文字"]]:[]),...(pointTargets.includes(target)?[["point","准星（直接点击）"]]:[])]);
 $("mode").disabled=text||!recognized&&!pointTargets.includes(target);
 $("mode").value=text?"text":rec?.mode==="point"?"point":recognized?rec?.mode||"image":"image";$("target").value=rec?.text||(key==="buy"?"購買|购买":key==="sell"?"販售|贩售":"");$("target").disabled=$("mode").value!=="text"||text;
 $("test-last").disabled=busy||$("mode").value==="point";
 $("preview").textContent=rec?.mode==="point"?"准星："+(rec.point?.join(", ")||"尚未设置，请截图选点"):"框选后可测试，命中与否都显示原文和分数。";
}
async function reload(){if(draft&&!confirm("重新读取会丢弃当前方案的未保存修改，继续？"))return;state=await api("load");$("game").value=state.document.game_exe;bindSelect($("preset"),state.presets.map(p=>[p.id,p.name]));render();draft=null;$("trade-body").hidden=true;}
async function save(){form();const doc=copy(state.document);doc.game_exe=$("game").value.trim();const i=doc.profiles.findIndex(p=>p.id===draft.id);if(i<0)doc.profiles.push(draft);else doc.profiles[i]=draft;const saved=await api("save",doc,state.revision);state.document=saved.document;state.revision=saved.revision;render();draft=copy(doc.profiles.find(p=>p.id===draft.id));$("notice").textContent="配置已保存，主窗口脚本列表会自动同步。";}
async function capture(delayed){
 form();const key=$("field").value,mode=$("mode").value;
 await picker.open({title:"跑商校准 · "+fields[key],mode:mode==="point"?"point":"region",startCapture:delayed,
  target:{value:$("target").value,disabled:$("target").disabled},
  capture:wait=>api("capture",$("game").value.trim(),wait),fullscreen:enabled=>api("fullscreen",enabled),
  test:async value=>{
   const result=await api("test_region",draft,value.frame.token,key,value.pixelRegion,mode,value.target);
   renderOCRPreview($("preview"),result);return result;
  },
  apply:async(value,tested)=>{
   if(mode==="point"){
    const result=await api("calibrate",draft,value.frame.token,key,[value.point.x,value.point.y],mode,"");
    draft=result.profile;shot=null;selection=null;showDraft();$("notice").textContent=result.message;return;
   }
   if(!tested){const result=await api("test_region",draft,value.frame.token,key,value.pixelRegion,mode,value.target);renderOCRPreview($("preview"),result);}
   const result=await api("calibrate",draft,value.frame.token,key,value.pixelRegion,mode,value.target);
   shot=value.frame;selection=value.pixelRegion;draft=result.profile;showDraft();$("notice").textContent=result.message;
  }});
}
async function testSelection(){
 if($("mode").value==="point")throw Error("准星直接点击，无需识别测试");
 if(!shot||!selection)throw Error("请先截图并应用选区");
 form();const result=await api("test_region",draft,shot.token,$("field").value,selection,$("mode").value,$("target").value);
 renderOCRPreview($("preview"),result);return result;
}
async function saveGame(){
 const saved=await api("save",{...state.document,game_exe:$("game").value.trim()},state.revision);
 state.document=saved.document;
 state.revision=saved.revision;
 $("notice").textContent="游戏路径已保存。";
}
window.addEventListener("pywebviewready",()=>{$("save-game").onclick=act(saveGame);},{once:true});
window.addEventListener("pywebviewready",()=>{bindSelect($("field"),Object.entries(fields));$("reload").onclick=act(reload);$("close").onclick=act(()=>api("close"));$("pick").onclick=act(async()=>{const p=await api("pick_exe");if(p)$("game").value=p;});$("new").onclick=()=>{if(draft&&!confirm("放弃当前未保存编辑？"))return;draft=copy(state.presets.find(p=>p.id===$("preset").value));draft.id=crypto.randomUUID();draft.name+="（自定义）";showDraft();};$("save").onclick=act(save);$("delete").onclick=act(async()=>{if(!confirm("删除当前方案？"))return;const doc=copy(state.document);doc.profiles=doc.profiles.filter(p=>p.id!==draft.id);const saved=await api("save",doc,state.revision);state.document=saved.document;state.revision=saved.revision;draft=null;showDraft();render();});$("capture").onclick=act(()=>capture(false));$("delayed").onclick=act(()=>capture(true));$("test-last").onclick=act(testSelection);$("end-mode").onchange=()=>{$("end-seconds-label").hidden=$("end-mode").value!=="countdown";};$("field").onchange=fieldChanged;$("mode").onchange=()=>{const r=draft.script.trade_route.recognition||={};const key=targetKey($("field").value);if(["buy_map","sell_map","buy_npc","sell_npc","item","cargo_item","buy","sell","quantity_field","confirm"].includes(key)){r[key]||={};r[key].mode=$("mode").value;r[key].text=$("target").value;}$("target").disabled=$("mode").value!=="text";$("test-last").disabled=$("mode").value==="point";};$("target").oninput=()=>{const r=draft.script.trade_route.recognition||={};const key=$("field").value;r[key]||={};r[key].text=$("target").value;};reload().catch(e=>$("notice").textContent=e.message);},{once:true});
