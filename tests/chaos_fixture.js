"use strict";
const chaosWidth=Number(new URLSearchParams(location.search).get('width'));
if(chaosWidth)document.documentElement.style.width=chaosWidth+'px';
const chaosCalls=[];
const chaosLogs=[
    '[2026-12-01 16:26:54] 强混 · 等待确认升级后的主页',
    '[2026-12-01 16:26:55] 强混 · 第 1 次成功，单次 力量 8 敏捷 0，累计 力量 8 敏捷 0',
];
let chaosDocument={version:1,max_rounds:100,allow_attack_swap:false,allow_stat_swap:false,allow_cumulative:false,
    minimums:Object.fromEntries(['single','total'].map(group=>[group,Object.fromEntries(['力量','敏捷','智力','运气','物理攻击','魔法攻击'].map(name=>[name,0]))]))};
const chaosHandlers={
    load:()=>({document:structuredClone(chaosDocument),revision:'initial'}),
    save:doc=>{chaosCalls.push('save');chaosDocument=structuredClone(doc);return {document:doc,revision:'saved'};},
    run:()=>chaosCalls.push('run'),run_legacy:()=>chaosCalls.push('run_legacy'),stop:()=>chaosCalls.push('stop'),
    status:()=>({active:false,message:'强混 · 内存版待启动',logs:chaosLogs})
};
window.pywebview={api:new Proxy({}, {get:(_,name)=>(...args)=>Promise.resolve({ok:true,data:chaosHandlers[name](...args)})})};
window.addEventListener('load',async()=>{
    const wait=()=>new Promise(resolve=>setTimeout(resolve,80));
    const check=(value,message)=>{if(!value)throw Error(message);};
    try{
        window.dispatchEvent(new Event('pywebviewready'));await wait();
        check(document.querySelectorAll('#stats input').length===12,'all thresholds retained');
        const logs=document.getElementById('logs');
        check(logs.firstElementChild?.classList.contains('chaos-wait') &&
              logs.lastElementChild?.textContent===chaosLogs[1] &&
              logs.lastElementChild.querySelector('.runtime-hit')?.textContent==='第 1 次成功' &&
              logs.querySelectorAll('.chaos-stats').length===2,'settings page uses the same chronological chaos log formatting');
        document.getElementById('single-0').value='8';
        document.getElementById('cumulative').checked=true;
        document.getElementById('run').click();await wait();
        check(chaosCalls.join(',')==='save,run','default starts memory version after save');
        check(chaosDocument.minimums.single['力量']===8&&chaosDocument.allow_cumulative,'same rules persisted');
        document.getElementById('run-legacy').click();await wait();
        check(chaosCalls.join(',')==='save,run,save,run_legacy','legacy remains independently accessible');
        for(const id of ['save','run','run-legacy']){
            const rect=document.getElementById(id).getBoundingClientRect();
            check(rect.left>=0&&rect.right<=chaosWidth,'buttons fit requested width');
        }
        document.body.dataset.testResult='passed';
    }catch(error){document.body.dataset.testResult='failed';document.getElementById('notice').textContent=error.stack;}
});
