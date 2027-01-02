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

One bad unit never holds up the rest. After a tick that got no further, such as a
killed one, the next records each unit before starting it, so a unit that kills the
run again is left behind for the rest of the pass. A unit that fails the walk, or
outlasts the time on its own, is left behind after `UNIT_TRIES`. The next pass tries
it again.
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

UNIT_TRIES = 5
"""How many ticks in a row may get no further than one unit before the pass goes on without it."""

_WHOLE_WORKSPACE = "\uffff"
"""A unit key after every real one, for a position behind all of a workspace's units."""


class SweepWalk:
    """One pass's way through its units in `(workspace, unit)` order, stopping when time is spent."""

    def __init__(
        self,
        deadline: Expiring | None = None,
        *,
        after: str = "",
        before_each: Callable[[str], None] | None = None,
    ) -> None:
        """Start a walk behind the unit a previous invocation got to.

        Args:
            deadline: Checked before each unit; the invocation's own when left out.
            after: The `position` an earlier invocation of this pass stopped at, or empty.
            before_each: Called with the position behind each workspace and unit before it is started.
        """
        self._deadline = deadline or current_deadline()
        self._stopped = False
        self._before_each = before_each
        self._in_hand = ""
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

    def leave_behind(self) -> bool:
        """Move past the unit or workspace in hand, answering whether there was one."""
        if not self._in_hand:
            return False
        self.position = self._in_hand
        return True

    def _start(self, position: str) -> None:
        """Take the workspace or unit that ends at `position` in hand."""
        self._in_hand = position
        if self._before_each is not None:
            self._before_each(position)

    def workspaces(self, repositories: Repositories) -> Iterator[Workspace]:
        """Every live workspace from where the pass got to, in id order, until the walk stops."""
        reached, unit = _parts(self.position)
        for workspace in sorted(repositories.workspaces.list_active(), key=lambda item: item.id):
            if workspace.is_purging or workspace.id < reached:
                continue
            if workspace.id == reached and unit == _WHOLE_WORKSPACE:
                continue
            if self._stopped:
                return
            self._start(f"{workspace.id}#{_WHOLE_WORKSPACE}")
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
            self._start(position)
            yield item
            self.position = position
            self._in_hand = f"{workspace_id}#{_WHOLE_WORKSPACE}"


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
    so one sweep failing never holds up the others, and what it keeps failing on is
    left behind after `UNIT_TRIES`.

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
    careful = claim.tries > 0
    walk = SweepWalk(
        budget,
        after=claim.position,
        before_each=(lambda position: repositories.inbox.mark_sweep(claim, position)) if careful else None,
    )
    try:
        body(walk)
    except Exception:
        _log.exception("A notify sweep failed.", extra={"event": "views.notify.sweep_failed", "sweep": name})
        walk.stop()
    if walk.stopped and walk.position == claim.position and claim.tries + 1 >= UNIT_TRIES:
        moved = walk.leave_behind()
        _log.error(
            "A notify sweep kept getting no further and went on without the unit in hand.",
            extra={
                "event": "views.notify.sweep_left_behind",
                "sweep": name,
                "workspace_id": _parts(walk.position)[0],
            },
        )
        if not moved:
            repositories.inbox.finish_sweep(claim)
            return True
    if walk.stopped:
        repositories.inbox.pause_sweep(claim, walk.position)
        _log.info(
            "A notify sweep will carry on next tick.", extra={"event": "views.notify.sweep_paused", "sweep": name}
        )
    else:
        repositories.inbox.finish_sweep(claim)
    return True
