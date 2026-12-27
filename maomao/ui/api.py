"""WebView response envelope."""
from functools import wraps


def endpoint(function):
    @wraps(function)
    def call(self, *args):
        try:
            return {"ok": True, "data": function(self, *args)}
        except (OSError, RuntimeError, ValueError, TypeError, KeyError) as error:
            return {"ok": False, "error": str(error)}
        except Exception:
            return {"ok": False, "error": "Windows 操作失败，请检查游戏窗口和本地运行环境"}
    return call


