"use strict";
(() => {
    let state = null, pending = false;
    const dialog = document.getElementById('menu-pointer-dialog');
    function enable() {
        document.getElementById('menu-read').disabled = pending || !state || state.active;
        document.getElementById('menu-target').disabled = pending || !state || state.active;
        document.getElementById('menu-select').disabled = pending || !state || state.active || !state.options.length ||
            !!state.selection_block_reason || state.options.some(row => !row.label);
        document.getElementById('menu-stop').disabled = pending || !state?.active;
        document.getElementById('menu-copy').disabled = pending || !state?.options.length;
    }
    async function refresh() {
        const next = await api('menu_status');
        const select = document.getElementById('menu-target');
        if (JSON.stringify(next.options) !== JSON.stringify(state?.options)) {
            select.replaceChildren(...next.options.map((row, index) => {
                const option = document.createElement('option');
                option.value = String(index);
                option.textContent = row.label ? `${index + 1}. ${row.label} [编号 ${row.id}]` : `${index + 1}. 图片选项 [编号 ${row.id}]`;
                return option;
            }));
            select.value = String(next.selected_index);
            document.getElementById('menu-copy-text').value = Array.from(select.options, option => option.textContent).join('\n');
        }
        state = next;
        const dialogText = document.getElementById('menu-dialog-text');
        if (dialogText.value !== (state.text || '')) dialogText.value = state.text || '';
        const current = state.options[state.selected_index];
        document.getElementById('menu-current').textContent = current
            ? `当前选中：${current.label || `图片选项（编号 ${current.id}）`}`
            : state.text ? '当前对话框没有可选项目' : '尚未读取菜单';
        document.getElementById('menu-status').textContent =
            [state.message, state.selection_block_reason].filter(Boolean).join(' · ');
        enable();
    }
    async function command(method, ...args) {
        if (pending) return;
        pending = true;
        document.getElementById('menu-notice').textContent = '';
        enable();
        try {
            await api(method, ...args);
            await refresh();
        } catch (error) {
            document.getElementById('menu-notice').textContent = error.message;
        } finally {
            pending = false;
            enable();
        }
    }
    window.addEventListener('pywebviewready', () => {
        document.getElementById('open-menu-pointer').onclick = async () => {
            dialog.showModal();
            enable();
            try {await refresh();} catch (error) {document.getElementById('menu-notice').textContent = error.message;}
        };
        document.getElementById('close-menu-pointer').onclick = () => dialog.close();
        document.getElementById('menu-read').onclick = () => command('menu_read');
        document.getElementById('menu-select').onclick = () => command('menu_select', Number(document.getElementById('menu-target').value), state.revision);
        document.getElementById('menu-stop').onclick = () => command('menu_stop');
        document.getElementById('menu-copy').onclick = async () => {
            const text = document.getElementById('menu-copy-text');
            try {
                await navigator.clipboard.writeText(text.value);
                document.getElementById('menu-notice').textContent = '列表已复制';
            } catch (_) {
                document.getElementById('menu-copy-details').open = true;
                text.focus();
                text.select();
                document.getElementById('menu-notice').textContent = '已全选列表文本，请按 Ctrl+C 复制';
            }
        };
        setInterval(async () => {
            if (dialog.open && !pending) {
                try {await refresh();} catch (error) {document.getElementById('menu-notice').textContent = error.message;}
            }
        }, 1000);
    });
})();
