"""Recover a party step inside its existing serial task."""
import time

from ..actions.background import KEY_PREFLIGHT_ERRORS
from ..chat.native import SnapshotChanged
from ..windows.desktop import Changed


class PartySnapshotTimeout(TimeoutError):
    """The route stopped during observation, without issuing another input."""


def recover_step(action, observe, wait, report, *, current, following=(), resume=None,
                 ready=None, clock=time.monotonic):
    """Accept a confirmed handoff or restart a verified, safe same-map checkpoint."""
    operation = action
    for attempt in range(3):
        try:
            return operation()
        except (TimeoutError, SnapshotChanged, *KEY_PREFLIGHT_ERRORS) as error:
            retry_here = (resume is not None and attempt < 2
                          and isinstance(error, (PartySnapshotTimeout, *KEY_PREFLIGHT_ERRORS)))
            if not following and not retry_here:
                raise
            report(f'组队恢复：地图 {current} 的步骤中断（{error}），重新确认当前位置')
            deadline = clock()+10
            previous = None
            while clock() < deadline:
                try:
                    map_id = observe()
                    can_resume = retry_here and map_id == current and (ready is None or ready())
                except SnapshotChanged:
                    previous = None
                else:
                    unexpected = map_id != current and map_id not in following
                    if unexpected and map_id == previous:
                        raise Changed(f'组队恢复：地图 {map_id} 不属于当前交接，停止') from error
                    if map_id in following or can_resume:
                        if map_id == previous:
                            if map_id in following:
                                report(f'组队恢复：已确认进入地图 {map_id}，接续下一步')
                                return map_id
                            report(f'组队恢复：仍在地图 {map_id}，从当前进度继续（第 {attempt+1}/2 次）')
                            operation = resume
                            break
                        previous = map_id
                    else:
                        previous = map_id if unexpected else None
                wait(.2)
            else:
                report('组队恢复：10秒内未确认可接续的位置，停止')
                raise
