"use strict";
(() => {
    let state = null, pending = false, refreshing = false, rendered = '', renderedMobs = '';
    const dialog = document.getElementById('memory-test-dialog');
    const notice = document.getElementById('memory-test-notice');
    function fit() {
        const width = Math.max(0, Math.min(580, document.body.clientWidth - 24));
        dialog.style.width = `${width}px`;
        dialog.style.marginLeft = `${(document.body.clientWidth - width) / 2}px`;
    }
    function enable() {
        document.getElementById('memory-test-start').disabled = pending || !state || state.busy;
        document.getElementById('memory-test-open-system').disabled =
            pending || !state || state.pending || (state.busy && !state.active);
        document.getElementById('memory-test-stop').disabled = pending || !state?.active;
        document.getElementById('memory-test-quantity').disabled = pending || !state?.confirmable;
        for (const button of document.querySelectorAll('#memory-test-buttons button')) {
            button.disabled = pending || !state?.active || state.pending || !state.confirmable || button.dataset.enabled === 'false';
        }
    }
    function renderMobs(snapshot) {
        const signature = JSON.stringify(snapshot ?? null);
        if (signature === renderedMobs) return;
        renderedMobs = signature;
        const monsters = snapshot?.monsters ?? [];
        const boss = snapshot?.boss_hp;
        document.getElementById('memory-test-boss-hp').hidden = !boss;
        document.getElementById('memory-test-boss-name').textContent = boss
            ? 'Boss 顶部血条 · ' + (boss.name || '编号 ' + boss.mob_id) : '';
        document.getElementById('memory-test-boss-value').textContent = boss
            ? BigInt(boss.current_hp).toLocaleString('zh-CN') + ' / ' + BigInt(boss.max_hp).toLocaleString('zh-CN')
                + ' HP（' + boss.hp_percent.toLocaleString('zh-CN', {maximumFractionDigits: 6}) + '%）'
            : '';
        document.getElementById('memory-test-boss-bar').value = boss?.hp_percent ?? 0;
        document.getElementById('memory-test-mobs-status').textContent = snapshot?.error
            || (snapshot?.count == null ? '尚未读取' : snapshot.count === 0
                ? '当前地图没有怪物' : '当前地图 ' + snapshot.count + ' 只怪物');
        document.getElementById('memory-test-mob-table').hidden = monsters.length === 0;
        document.getElementById('memory-test-mobs').replaceChildren(...monsters.map(monster => {
            const row = document.createElement('tr');
            const identity = row.insertCell();
            const name = document.createElement('strong');
            name.textContent = monster.name || '怪物 ' + monster.mob_id;
            identity.append(name, document.createElement('br'),
                '编号 ' + monster.mob_id + ' · 实例 ' + monster.object_id);
            row.insertCell().textContent = 'X ' + monster.x + '，Y ' + monster.y;
            const health = row.insertCell();
            const percent = monster.hp_percent;
            health.textContent = percent == null ? '未报告' : percent.toLocaleString('zh-CN', {
                maximumFractionDigits: 3
            }) + '%';
            if (monster.template_max_hp != null) {
                const maximum = document.createElement('small');
                maximum.textContent = '模板 HP ' + monster.template_max_hp;
                health.append(document.createElement('br'), maximum);
            }
            if (percent != null) {
                const bar = document.createElement('progress');
                bar.max = 100;
                bar.value = percent;
                bar.setAttribute('aria-label', '怪物血条');
                health.append(bar);
            }
            return row;
        }));
    }
    async function refresh() {
        if (refreshing) return;
        refreshing = true;
        try {
            const previousRevision = state?.revision;
            state = await api('memory_test_status');
            const character = state.character;
            const location = character?.location;
            document.getElementById('memory-test-character-name').textContent = character?.name || '未确认';
            document.getElementById('memory-test-map').textContent = location?.map_name
                ? `${location.region}－${location.map_name}（${location.map_id}）`
                : location?.map_id ?? '未确认';
            document.getElementById('memory-test-position').textContent = location
                ? `X ${location.x}，Y ${location.y}` : '未确认';
            const metrics = state.window;
            document.getElementById('memory-test-client-size').textContent = metrics?.width && metrics.height
                ? `${metrics.width} × ${metrics.height}` : '未确认';
            document.getElementById('memory-test-dpi').textContent = metrics?.dpi
                ? `${metrics.dpi}（${Math.round(metrics.dpi / 96 * 100)}%）` : '未确认';
            const windowError = document.getElementById('memory-test-window-error');
            windowError.textContent = metrics?.error || '';
            windowError.hidden = !metrics?.error;
            renderMobs(state.mobs);
            const text = document.getElementById('memory-test-text');
            if (text.value !== state.text) text.value = state.text;
            document.getElementById('memory-test-context').textContent = state.address
                ? `对话类型 ${state.dialog_type} · 对象 ${state.address} · ${state.confirmable ? '可实验提交' : '当前仅可读取'}`
                : '尚无已确认的对话';
            const selected = state.buttons.find(row => row.index === state.selected_index);
            const selectedLabel = selected ? selected.label || `图片选项，编号 ${selected.id}` : '';
            const highlighted = state.buttons.filter(row => row.highlighted).map(row => row.label).join('、');
            document.getElementById('memory-test-selection').textContent =
                `选择索引：${state.selected_index ?? '未知'}${selectedLabel ? `（${selectedLabel}）` : ''} · 游戏高亮：${highlighted || '无／未确认'}`;
            document.getElementById('memory-test-confirmation').textContent = state.confirmation_reason || '';
            const numeric = state.numeric;
            const quantity = document.getElementById('memory-test-quantity');
            document.getElementById('memory-test-quantity-row').hidden = !numeric;
            if (numeric && previousRevision !== state.revision) {
                quantity.min = numeric.minimum;
                quantity.max = numeric.maximum;
                quantity.value = numeric.value ?? '';
            }
            const signature = JSON.stringify([state.dialog_type, state.address, state.text,
                state.buttons.map(row => [row.index, row.id, row.label, row.enabled]), state.confirmable]);
            if (signature !== rendered) {
                const controls = state.buttons.map(row => {
                    const button = document.createElement('button');
                    const label = row.label || '图片选项';
                    button.textContent = state.confirmable && row.enabled !== false
                        ? `提交“${label}”（编号 ${row.id}）`
                        : `${label}（编号 ${row.id}，只读）`;
                    button.dataset.enabled = String(row.enabled !== false);
                    button.onclick = () => {
                        const args = [row.index, Number(button.dataset.revision)];
                        if (state.numeric && row.id === 1) {
                            if (!quantity.reportValidity() || !Number.isSafeInteger(quantity.valueAsNumber)) return;
                            args.push(quantity.valueAsNumber);
                        }
                        command('memory_test_confirm', ...args);
                    };
                    return button;
                });
                document.getElementById('memory-test-buttons').replaceChildren(...controls);
                rendered = signature;
            }
            for (const button of document.querySelectorAll('#memory-test-buttons button')) {
                button.dataset.revision = String(state.revision);
            }
            document.getElementById('memory-test-message').textContent = state.message;
            enable();
        } finally {
            refreshing = false;
        }
    }
    async function command(method, ...args) {
        if (pending) return;
        pending = true;
        notice.textContent = '';
        enable();
        try {
            await api(method, ...args);
            await refresh();
        } catch (error) {
            notice.textContent = error.message;
        } finally {
            pending = false;
            enable();
        }
    }
    async function stopTesting() {
        try {
            await api('memory_test_stop');
            await refresh();
        } catch (error) {notice.textContent = error.message;}
    }
    window.addEventListener('pywebviewready', () => {
        document.getElementById('open-memory-test').onclick = () => {
            fit();
            dialog.showModal();
            enable();
            refresh().catch(error => {notice.textContent = error.message;});
        };
        dialog.addEventListener('cancel', stopTesting);
        dialog.addEventListener('close', () => {if (!dialog.open) stopTesting();});
        document.getElementById('close-memory-test').onclick = () => {stopTesting(); dialog.close();};
        document.getElementById('memory-test-start').onclick = () => command('memory_test_start');
        document.getElementById('memory-test-open-system').onclick = () => command('memory_test_open_system');
        document.getElementById('memory-test-stop').onclick = () => command('memory_test_stop');
        window.addEventListener('resize', () => {if (dialog.open) fit();});
        setInterval(() => {
            if (dialog.open && !pending) refresh().catch(error => {notice.textContent = error.message;});
        }, 250);
    });
})();
