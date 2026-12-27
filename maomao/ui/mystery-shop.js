"use strict";

window.addEventListener('pywebviewready', () => {
    const form = $('mystery-shop-form');
    const items = $('mystery-shop-items');
    const notice = $('mystery-shop-notice');
    const rows = new Map();
    let saved = null;
    let active = false;

    function enable() {
        $('mystery-shop-reload').disabled = busy;
        $('mystery-shop-capture').disabled = busy || !saved;
        $('mystery-shop-import').disabled = $('mystery-shop-export').disabled = busy || !saved;
        $('mystery-shop-save').disabled = busy || !saved;
        $('mystery-shop-start').disabled = busy || !saved || active;
        $('mystery-shop-stop').disabled = busy || !active;
        for (const row of rows.values()) {
            row.enabled.disabled = busy;
            row.quantity.disabled = row.threshold.disabled = busy || !row.enabled.checked;
        }
    }
    const act = handler => action(handler, enable, () => notice);

    function numeric(label, value, min, max, placeholder) {
        const input = document.createElement('input');
        input.setAttribute('aria-label', label);
        Object.assign(input, {type:'number', min, max, step:1, placeholder, value:value ?? ''});
        return input;
    }

    function render(append = false) {
        if (!append) {
            rows.clear();
            items.replaceChildren();
        }
        for (const [key, rule] of Object.entries(saved.document.items)) {
            if (rows.has(key)) continue;
            const typed = /^(.*)｜(点券|金币|余额|现金)$/.exec(key);
            const name = typed ? typed[1] : key;
            const currency = typed ? typed[2] : '未指定';
            const row = document.createElement('tr');
            const toggle = row.insertCell();
            toggle.className = 'enabled-column';
            const enabled = document.createElement('input');
            enabled.type = 'checkbox';
            enabled.setAttribute('aria-label', `启用购买 ${name} ${currency}`);
            enabled.checked = rule.enabled;
            enabled.onchange = enable;
            toggle.append(enabled);
            const product = document.createElement('th');
            product.scope = 'row';
            product.textContent = name;
            row.append(product);
            row.insertCell().textContent = currency;
            const quantity = numeric(`${name} ${currency} 购买份数`, rule.quantity, 1, Number.MAX_SAFE_INTEGER, '留空为最大值');
            const threshold = numeric(`${name} ${currency} 价格阈值 (%)`, rule.threshold, 0, 100, '留空不限');
            row.insertCell().append(quantity);
            row.insertCell().append(threshold);
            rows.set(key, {enabled, quantity, threshold});
            items.append(row);
        }
    }

    async function status() {
        const revision = saved.revision;
        const result = await api('mystery_shop_status', revision);
        if (result.config && saved.revision === revision) {
            const incoming = result.config.document.items;
            const appendOnly = Object.entries(saved.document.items).every(([name, rule]) =>
                Object.hasOwn(incoming, name) && ['enabled', 'quantity', 'threshold'].every(key => incoming[name][key] === rule[key]));
            if (appendOnly) {
                saved = result.config;
                render(true);
            } else {
                notice.textContent = '已保存的规则有变化，请重新读取配置';
            }
        }
        active = result.active;
        $('mystery-shop-status').textContent = result.message;
        enable();
    }

    async function save() {
        const value = input => input.value === '' ? null : input.valueAsNumber;
        const document = Object.fromEntries([...rows].map(([name, row]) => [name, {
            enabled:row.enabled.checked, quantity:value(row.quantity), threshold:value(row.threshold)
        }]));
        saved = await api('save_mystery_shop', document, saved.revision);
        notice.textContent = '配置已保存';
    }

    const reload = act(async () => {
        saved = await api('mystery_shop_config');
        render();
        await status();
    });
    $('mystery-shop-reload').onclick = reload;
    $('mystery-shop-capture').onclick = act(async () => {
        saved = await api('capture_mystery_shop', saved.revision);
        render(true);
        notice.textContent = saved.added.length ? `已追加 ${saved.added.length} 个商品` : '当前列表没有新商品';
    });
    $('mystery-shop-import').onclick = act(async () => {
        const result = await api('import_mystery_shop_products', saved.revision);
        if (!result) return;
        saved = result;
        render(true);
        notice.textContent = saved.added.length ? `已导入 ${saved.added.length} 个新商品` : '名单里没有新商品';
    });
    $('mystery-shop-export').onclick = act(async () => {
        const count = await api('export_mystery_shop_products');
        if (count !== null) notice.textContent = `已导出 ${count} 条商品记录`;
    });
    $('close-mystery-shop').onclick = act(() => api('close_mystery_shop'));
    form.onsubmit = event => {event.preventDefault(); act(save)();};
    $('mystery-shop-start').onclick = () => {
        if (!form.reportValidity()) return;
        act(async () => {await save(); await api('start_mystery_shop'); await status();})();
    };
    $('mystery-shop-stop').onclick = act(async () => {await api('stop_mystery_shop'); await status();});
    setInterval(() => {
        if (saved && !busy && !document.hidden) status().catch(error => {notice.textContent = error.message;});
    }, 1000);
    reload();
});
