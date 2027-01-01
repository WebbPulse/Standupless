"""The passes of the scheduled sweeps the every minute notify digest flush also runs.

Each sweep starts one pass per window of its interval, the windows counted from the
epoch so an hourly one opens on the hour. The first tick in a window claims it on
the sweep's pass row, so a tick that lands late, or a minute the schedule skipped,
still starts that window's pass, and two ticks racing on one window start it once.

A pass does not have to fit in one invocation. It walks its units, such as projects,
teams or people, in a fixed order, starts none once the invocation's time is nearly
spent, and records how far it got. The next tick carries on from there, whatever
the window, until the pass is through. The claim is a lease, so a pass Lambda killed is
taken over once the lease runs out, from the last place recorded. The per item
markers each sweep keeps make a repeated unit send nothing twice.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Callable, Iterable, Iterator, TypeVar

from app.common.api.dependencies.repositories import Repositories
from app.common.db.dynamo.workspaces import Workspace
from app.common.stream_deadline import Expiring, current_deadline

_log = logging.getLogger(__name__)

_Item = TypeVar("_Item")


class SweepWalk:
    """One pass's way through its units in `(workspace, unit)` order, stopping when time is spent."""

    def __init__(self, deadline: Expiring | None = None, *, after: str = "") -> None:
        """Start a walk behind the unit a previous invocation got to.

        Args:
            deadline: Checked before each unit; the invocation's own when left out.
            after: The `position` an earlier invocation of this pass stopped at, or empty.
        """
        self._deadline = deadline or current_deadline()
        self._stopped = False
        self.position = after

    @property
    def stopped(self) -> bool:
        """Whether the walk ended with units left."""
        return self._stopped

    def expired(self) -> bool:
        """Whether no new work should be started, for a unit long enough to stop part way."""
        return self._deadline.expired()

    def stop(self) -> None:
        """End the walk before the unit in hand, which the next invocation starts again."""
        self._stopped = True

    def workspaces(self, repositories: Repositories) -> Iterator[Workspace]:
        """Every live workspace from where the pass got to, in id order, until the walk stops."""
        reached = _parts(self.position)[0]
        for workspace in sorted(repositories.workspaces.list_active(), key=lambda item: item.id):
            if workspace.is_purging or workspace.id < reached:
                continue
            if self._stopped:
                return
            yield workspace

    def units(self, workspace_id: str, items: Iterable[_Item], key: Callable[[_Item], str]) -> Iterator[_Item]:
        """One workspace's units not yet walked, in key order, until the time is spent.

        A unit counts as walked once the caller asks for the next one, so leaving
        the loop after `stop` keeps the unit for the next invocation.

        Args:
            workspace_id: The workspace the units belong to.
            items: The units, in any order.
            key: A unit's stable key, unique in its workspace across the whole pass.
        """
        for item in sorted(items, key=key):
            position = f"{workspace_id}#{key(item)}"
            if _parts(position) <= _parts(self.position):
                continue
            if self._stopped or self.expired():
                self._stopped = True
                return
            yield item
            self.position = position


def _parts(position: str) -> tuple[str, str]:
    """A position's workspace id and unit key."""
    workspace_id, _, key = position.partition("#")
    return workspace_id, key


def window_start(now: datetime, interval: timedelta) -> int:
    """The epoch second the window of `interval` holding `now` opens at."""
    step = int(interval.total_seconds())
    stamp = int(now.timestamp())
    return stamp - stamp % step


def run_pass(
    repositories: Repositories,
    name: str,
    interval: timedelta,
    now: datetime,
    body: Callable[[SweepWalk], object],
    deadline: Expiring | None = None,
) -> bool:
    """Run sweep `name` when the tick at `now` owes it a pass or the rest of one.

    Nothing is claimed once `deadline` has expired, so the pass waits for a tick with
    time to run it. A `body` that raises is logged and carried on by the next tick,
    so one sweep failing never holds up the others.

    Args:
        repositories: The notify consumer's repositories.
        name: The name the sweep keeps its pass row under.
        interval: How often a new pass starts.
        now: The tick's moment.
        body: Does the pass's work, walking its units through the walk it is given.
        deadline: When to stop; the invocation's own when left out.

    Returns:
        Whether this tick ran any of the sweep.
    """
    budget = deadline or current_deadline()
    if budget.expired():
        return False
    claim = repositories.inbox.claim_sweep(name, window_start(now, interval), now)
    if claim is None:
        return False
    walk = SweepWalk(budget, after=claim.position)
    try:
        body(walk)
    except Exception:
        _log.exception("A notify sweep failed.", extra={"event": "views.notify.sweep_failed", "sweep": name})
        walk.stop()
    if walk.stopped:
        repositories.inbox.pause_sweep(claim, walk.position)
        _log.info(
            "A notify sweep will carry on next tick.", extra={"event": "views.notify.sweep_paused", "sweep": name}
        )
    else:
        repositories.inbox.finish_sweep(claim)
    return True
