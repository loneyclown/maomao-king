"""Familiar card-pack dashboard provider."""

def register_widgets(registry, service, bridge):
    def snapshot():
        state = service.status()
        result = state['result']
        return dict(message=state['message'], active=state['active'],
                    metrics=[dict(label='剩余数量', value=result['remaining'] if result else '—'),
                             dict(label='本批结果', value=len(result['cards']) if result else '—', unit='张')],
                    logs=state.get('logs',[]),
                    actions=[dict(id='start', label='开始读取', enabled=not state['active'], hide_when_disabled=True),
                             dict(id='stop', label='停止读取', enabled=state['active'], hide_when_disabled=True),
                             dict(id='settings',label='打开怪怪')])
    registry.register('familiar.results', '怪怪读取', snapshot,
                      dict(start=lambda _: service.start(), stop=lambda _: service.stop(),
                           settings=lambda _: bridge.open_familiar()),
                      sizes=('2x2', '4x2'))
