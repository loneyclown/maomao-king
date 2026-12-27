"use strict";
let libraryDoc=structuredClone(window.librarySeed),libraryRevision=0;
let automationDoc={version:1,scripts:[],recovery:{enabled:false,delay_seconds:5,steps:[]}};
let savedCube=null, cubeResumes=0;
const scriptActions=[{id:'builtin/familiar-cube',name:'后台洗怪怪方块（内置）',kind:'builtin'},{id:'recorded',name:'录制动作',kind:'sequence'}];
window.confirm=()=>true;
const fieldsFor=text=>[...text.matchAll(/\{([^{}]+)\}/g)].map(match=>match[1]);
const loadedLibrary=()=>({document:structuredClone(libraryDoc),revision:String(libraryRevision),
    fields:Object.fromEntries(Object.entries(libraryDoc.templates).map(([id,item])=>[id,fieldsFor(item.text)]))});
const libraryHandlers={load:loadedLibrary,fields:fieldsFor,
    save:doc=>{libraryDoc=structuredClone(doc);libraryRevision++;return loadedLibrary();},
    script_status:()=>({message:"未运行",rounds:0,cube_resume:savedCube}),
    resume_cube:()=>{cubeResumes++;savedCube=null;},
    scripts:()=>({document:structuredClone(automationDoc),revision:'1',actions:scriptActions}),
    save_scripts:doc=>{automationDoc=structuredClone(doc);return libraryHandlers.scripts();},close:()=>{}};
window.pywebview={api:new Proxy({},{get:(_,name)=>async(...args)=>{
    try{if(!libraryHandlers[name])throw Error("Unexpected API: "+name);return {ok:true,data:libraryHandlers[name](...args)};}
    catch(error){return {ok:false,error:error.message};}
}})};
window.addEventListener("load",async()=>{
    const wait=()=>new Promise(resolve=>setTimeout(resolve,50));
    const check=(condition,message)=>{if(!condition)throw Error(message);};
    const selectType=id=>{$("library-type").value=id;$("library-type").dispatchEvent(new Event("change"));};
    try{
        window.dispatchEvent(new Event("pywebviewready"));await wait();await wait();
        check($("library-type").options.length===3,"all/general/familiar filters exist");
        selectType("familiar");check($("template-list").children.length===37,"37 familiar display terms");
        check(!$("familiar-catalog-note").hidden,"provenance and limits visible");
        editTemplate("familiar-40023");
        check($("template-reference").textContent.includes("40023")&&$("template-reference").textContent.includes("+20%"),"ID and special value visible");
        const metadata=JSON.stringify(libraryDoc.templates['familiar-40023'].familiar);
        $("template-name").value="幸运百分比";$("template-save").click();await wait();
        check(JSON.stringify(libraryDoc.templates['familiar-40023'].familiar)===metadata,"editing preserves metadata");
        $("new-type").click();$("type-name").value="怪怪";$("type-save").click();await wait();
        check($("type-dialog").open&&$("type-dialog").textContent.includes("不能重复"),"duplicate type blocked");
        $("type-name").value="装备";$("type-save").click();await wait();
        const equipment=Object.keys(libraryDoc.types).find(id=>libraryDoc.types[id]==="装备");
        check(!!equipment&&$("library-type").value===equipment,"new type saved and selected");
        $("new-template").click();check($("template-type").value===equipment,"new term inherits selected type");
        $("template-name").value="最终傷害";$("template-text").value="装备伤害:{数值}%";
        $("template-save").click();await wait();
        check($("template-list").children.length===1,"new term filtered correctly");
        check(libraryDoc.templates['old-final'].type_id==="familiar","old familiar ID retained");
        editRule();ruleDraft.config.groups[0].conditions.push(conditionFor('old-final'));renderRuleConfig();
        check(document.querySelector('[data-condition]').querySelectorAll('optgroup').length===3,"rule choices grouped by type");
        check($("legacy-premium").hidden, "new rules use script-level multiple selections");
        $("rule-name").value="旧极品规则";
        ruleDraft.premium_groups.push({name:"极品组 1",required:1,conditions:[]});
        renderRuleConfig();
        $("premium-config").querySelector("[data-add-condition]").click();
        const premiumTerm=$("premium-config").querySelector("[data-condition]");
        premiumTerm.value="old-final";premiumTerm.dispatchEvent(new Event("change"));
        const premiumRequired=$("premium-config").querySelector("[data-group-required]");
        premiumRequired.value="3";premiumRequired.dispatchEvent(new Event("input"));
        $("rule-kind").value="text";$("rule-kind").dispatchEvent(new Event("change"));
        $("text-pattern").value="STR";$("text-pattern").dispatchEvent(new Event("input"));
        const premiumId=ruleDraft.id;
        await saveRule();editRule(premiumId);
        check(ruleDraft.kind==="text"&&ruleDraft.premium_groups[0].required===3&&
            ruleDraft.premium_groups[0].conditions[0].template==="old-final","premium group survives save and rule kind change");
        $("rule-dialog").close();selectType("familiar");
        document.querySelector('[data-edit-template="old-final"]').closest('tr').querySelector('details').open=true;
        check(document.body.scrollWidth<=document.body.clientWidth,"no horizontal page overflow");
        state.document.presets=[{id:'three',name:'三条最终伤害'},{id:'magic',name:'三条魔攻'}];
        await loadScripts();navigate('scripts');editScript();
        $("script-name").value='三终怪怪';
        for(const choice of $("script-match").querySelectorAll("input")) choice.checked=true;
        $("script-action").value='builtin/familiar-cube';$("script-action").dispatchEvent(new Event('change'));
        check($("script-settle-field").hidden&&$("script-invalid-field").hidden,'built-in hides both timing controls');
        check(!$("script-cube").hidden&&$("script-help").textContent.includes('后台空格'),'memory mode needs no OCR region');
        check($("script-maximum-label").textContent==='最多消耗方块数','cube budget label');
        const draft=scriptForm();
        check(draft.match_ids.join(",")==="three,magic","both rules selected");
        check(!('settle_ms' in draft)&&!('invalid_seconds' in draft),'built-in omits timing settings');
        check(!('cube_point' in draft)&&!('cube_baseline' in draft),'space mode drops coordinates and geometry');
        check(!document.getElementById('script-cube-pick')&&!document.getElementById('script-cube-x'),'space mode has no calibration controls');
        scriptDraft.cube_point={x:-100,y:99999};scriptDraft.cube_baseline={width:0};
        check(!('cube_point' in scriptForm())&&!('cube_baseline' in scriptForm()),'legacy point fields are removed on save');
        await saveScript();editScript(automationDoc.scripts[0].id);
        check($("script-match").querySelectorAll("input:checked").length===2,"both rules restored");
        check($("script-action").value==='builtin/familiar-cube','built-in choice persists');
        $("script-action").value='recorded';$("script-action").dispatchEvent(new Event('change'));
        check(!$("script-settle-field").hidden&&!$("script-invalid-field").hidden,'recorded actions keep timing controls');
        check(scriptForm().settle_ms===500&&scriptForm().invalid_seconds===30,'switching to recorded restores defaults');
        $("script-action").value='builtin/familiar-cube';$("script-action").dispatchEvent(new Event('change'));
        check(document.body.scrollWidth<=document.body.clientWidth,'script dialog fits window');
        $("script-dialog").close();
        const resume=$("script-resume-cube");
        check(resume.hidden,'resume hidden when there is no saved batch');
        savedCube={available:4963};
        await pollScript();
        check(!resume.hidden&&resume.textContent.includes('还可用 4963 个'),'remaining budget shown on resume');
        resume.click();await wait();
        check(cubeResumes===1,'resume invokes the saved batch endpoint');
        await pollScript();
        check(resume.hidden,'resume hidden when saved batch is picked up');
        document.body.dataset.testResult="passed";
    }catch(error){document.body.dataset.testResult="failed";document.body.dataset.testError=error.stack;}
});
