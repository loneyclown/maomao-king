const shopRules = {'永遠不熄滅的火焰':{enabled:false,quantity:3,threshold:10},
    '星彩卷軸自選':{enabled:false,quantity:null,threshold:null}};
let shopActive = false, shopSaved = null, shopClosed = false, discovered = false;
let sharedRevision = null;
const blankRule = {enabled:false,quantity:null,threshold:null};
const imported = {...shopRules,'星彩卷軸自選｜现金':blankRule};
const response = data => Promise.resolve({ok:true,data});
window.pywebview = {api:{
    mystery_shop_config:() => response({document:{items:shopRules},revision:'shop-1'}),
    capture_mystery_shop:() => response({document:{items:imported},revision:'shop-import',added:['星彩卷軸自選｜现金']}),
    import_mystery_shop_products:revision => {
        sharedRevision = revision;
        return response({document:{items:{...imported,'自动发现':blankRule,'好友商品':blankRule}},revision:'shop-shared',added:['好友商品']});
    },
    export_mystery_shop_products:() => response(5),
    save_mystery_shop:(items, revision) => {
        shopSaved = {items,revision};
        return response({document:{items},revision:'shop-2'});
    },
    mystery_shop_status:revision => response({active:shopActive,message:shopActive?'监听中':'未启动',
        config:discovered&&revision==='shop-import'?{document:{items:{...imported,'自动发现':blankRule}},revision:'shop-auto'}:undefined}),
    start_mystery_shop:() => response(shopActive = true),
    stop_mystery_shop:() => response(shopActive = false),
    close_mystery_shop:() => response(shopClosed = true)
}};
document.addEventListener('DOMContentLoaded', async () => {
    const wait = () => new Promise(resolve => setTimeout(resolve,50));
    const check = (passed, reason) => {if (!passed) throw new Error(reason);};
    try {
        window.dispatchEvent(new Event('pywebviewready'));
        await wait();
        const rows = $('mystery-shop-items').rows;
        check(rows.length===2&&rows[0].cells.length===5&&rows[1].cells[2].textContent==='未指定','legacy product row');
        check(rows[0].querySelector('[type=checkbox]').offsetWidth<=18,'checkbox stays compact');
        check(document.querySelector('.shop-table').scrollWidth<=document.querySelector('.shop-table').clientWidth,'table fits window');
        rows[1].querySelector('[type=checkbox]').click();
        rows[1].cells[4].querySelector('input').value='20';
        $('mystery-shop-capture').click();await wait();
        check(rows.length===3&&rows[2].cells[1].textContent==='星彩卷軸自選'&&rows[2].cells[2].textContent==='现金'&&
              !rows[2].querySelector('[type=checkbox]').checked&&
              [...rows[2].querySelectorAll('[type=number]')].every(input=>input.value===''),'capture adds a separate currency');
        discovered = true;
        await new Promise(resolve => setTimeout(resolve,1100));
        check(rows.length===4&&rows[3].cells[1].textContent==='自动发现'&&!rows[3].querySelector('[type=checkbox]').checked&&
              rows[1].cells[4].querySelector('input').value==='20','automatic discovery preserves draft edits');
        $('mystery-shop-import').click();await wait();
        check(sharedRevision==='shop-auto'&&rows.length===5&&rows[4].cells[1].textContent==='好友商品'&&
              rows[1].cells[4].querySelector('input').value==='20','shared catalog appends without losing drafts');
        $('mystery-shop-export').click();await wait();
        check($('mystery-shop-notice').textContent.includes('已导出 5 条商品记录'),'catalog export reports row count');
        $('mystery-shop-start').click();await wait();
        check(shopActive&&shopSaved.revision==='shop-shared'&&shopSaved.items['星彩卷軸自選'].quantity===null&&
              shopSaved.items['星彩卷軸自選'].threshold===20&&!shopSaved.items['星彩卷軸自選｜现金'].enabled,'per-currency configuration and start');
        $('close-mystery-shop').click();await wait();
        check(shopClosed&&shopActive,'closing configuration does not stop listening');
        $('mystery-shop-stop').click();await wait();
        check(!shopActive,'the stop control is independent');
        document.body.dataset.testResult='passed';
    } catch (error) {
        document.body.dataset.testResult='failed';
        document.body.dataset.testError=error.stack;
    }
});
