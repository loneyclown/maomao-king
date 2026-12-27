"""Guard's optional dashboard provider."""

LABELS = dict(stopped="未启动", checking="检查中", starting="启动中", online="在线",
              logging_in="登录中", disconnected="掉线", unknown="待确认", retry="等待重试", error="已停止")


def register_widgets(registry, service, bridge):
    def snapshot():
        state = service.status()
        return dict(message=state["message"], active=state["running"], logs=state["events"],
                    metrics=[dict(label="守护状态", value=LABELS.get(state["phase"], state["phase"])),
                             dict(label="当前角色", value=state.get("character_name") or "未确认")],
                    actions=[dict(id="start", label="启动守护", enabled=not state["running"] and not bridge._settings_open, hide_when_disabled=True),
                             dict(id="stop", label="停止守护", enabled=state["running"], hide_when_disabled=True),
                             dict(id="settings", label="守护设置", enabled=not state["running"])])
    registry.register("guard.overview", "游戏守护", snapshot, dict(
        start=lambda _: bridge.start(), stop=lambda _: service.stop(), settings=lambda _: bridge.open_settings()),
        sizes=("2x1", "2x2", "4x2"))
