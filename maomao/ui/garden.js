"use strict";

window.addEventListener('pywebviewready', () => {
    const dialog = $('garden-dialog');
    const seed = $('garden-seed');
    const notice = $('garden-notice');
    let saved = null;
    let pending = false;

    function enable() {
        seed.disabled = pending || !saved;
        $('garden-save').disabled = seed.disabled || seed.value === '';
        $('garden-start').disabled = $('garden-save').disabled;
    }

    async function execute(handler) {
        if (pending) return;
        pending = true;
        notice.textContent = '';
        enable();
        try {
            await handler();
        } catch (error) {
            notice.textContent = error.message;
        } finally {
            pending = false;
            enable();
        }
    }

    $('open-garden').onclick = () => {
        if (dialog.open) return;
        saved = null;
        seed.replaceChildren();
        dialog.showModal();
        execute(async () => {
            saved = await api('garden_config');
            seed.replaceChildren(new Option('请选择种子', ''), ...saved.seeds.map((name, id) => new Option(name + '種子', id)));
            seed.value = saved.document.seed_id ?? '';
        });
    };
    $('close-garden').onclick = () => dialog.close();
    seed.onchange = enable;
    async function save() {
        saved = await api('save_garden', Number(seed.value), saved.revision);
        notice.textContent = '配置已保存';
    }
    $('garden-save').onclick = () => execute(save);
    $('garden-start').onclick = () => execute(async () => {
        await save();
        await api('start_garden');
        dialog.close();
    });
});
