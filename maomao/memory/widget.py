"""Memory's optional dashboard provider."""


def register_widgets(registry, service):
    def snapshot():
        state = service.status()
        errors = [p["error"] for p in state["processes"] if p["error"]]
        working_set = sum(p.get("working_set", 0) for p in state["processes"] if not p["error"])
        modes = []
        if state["releasing"]:
            modes.append("自动释放")
        if state["cleaning_residual"]:
            modes.append("残留监测")
        message = "、".join(modes) + "已开启" if modes else "自动已关闭"
        return dict(active=state["running"], logs=state["logs"],
                    message="；".join(errors) if errors else state.get("message") or message,
                    metrics=[dict(label="系统可用", value=round(state["available"] / 1024 ** 3, 1), unit="GB"),
                             dict(label="游戏工作集", value=round(working_set / 1024 ** 2), unit="MB")],
                    actions=[dict(id="start", label="开启自动", enabled=not state["running"], hide_when_disabled=True),
                             dict(id="stop", label="关闭自动", enabled=state["running"], hide_when_disabled=True),
                             dict(id="release", label="立即释放")])
    registry.register("memory.overview", "内存助手", snapshot, dict(
        start=lambda _: service.start(), stop=lambda _: service.stop(), release=lambda _: service.release()),
        sizes=("2x1", "2x2", "4x2"))
