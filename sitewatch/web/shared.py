"""One answer shared by every viewer (1.7.0).

Three hundred people with the Overview open all ask the same question every minute: the cards' sparklines
for the same groups over the same hour. Before 1.7.0 each of them was answered on its own - 49 VictoriaMetrics
queries per viewer at Mendon - and the history charts were almost all of the server's work under load.

`Shared.get(key, ttl, build)`:
  - an answer still fresh for `key` is handed back as it is;
  - while one is being built, the same question waits for it instead of building it again ("single flight");
  - the build runs as its own task, so a viewer that closes the page mid-way cancels only its own wait, never
    the query the others are waiting for (a cancelled query can leave a connection pool stuck);
  - an error is passed to everyone waiting and not kept - the next request tries again.

Only for answers that don't depend on who asks (no session, no admin-only fields). The times in a key are
rounded (`round_range`), so viewers whose clocks are seconds apart share one answer; the answer is built
for the rounded window, so it is the same whoever asked first.
"""

from __future__ import annotations

import asyncio
import math
import time
from typing import Any, Awaitable, Callable, Hashable

MAX_ITEMS = 500


class Shared:
    def __init__(self, clock: Callable[[], float] = time.monotonic, max_items: int = MAX_ITEMS):
        self.clock = clock
        self.max_items = max_items
        self.items: dict[Hashable, tuple[float, Any]] = {}       # key -> (fresh until, answer)
        self.inflight: dict[Hashable, asyncio.Future] = {}
        self.builds = 0                                           # how many answers were built (tests, health)
        self.hits = 0

    async def get(self, key: Hashable, ttl: float, build: Callable[[], Awaitable[Any]]) -> Any:
        hit = self.items.get(key)
        if hit is not None and hit[0] > self.clock():
            self.hits += 1
            return hit[1]
        task = self.inflight.get(key)
        if task is None:
            self.builds += 1
            task = asyncio.ensure_future(build())
            self.inflight[key] = task

            def done(t: asyncio.Future, key=key, ttl=ttl) -> None:
                self.inflight.pop(key, None)
                if t.cancelled() or t.exception() is not None:      # retrieved: no "never retrieved" warning
                    return
                self.items[key] = (self.clock() + ttl, t.result())
                if len(self.items) > self.max_items:
                    self.prune()

            task.add_done_callback(done)
        else:
            self.hits += 1
        return await asyncio.shield(task)

    def prune(self) -> None:
        now = self.clock()
        self.items = {k: v for k, v in self.items.items() if v[0] > now}
        if len(self.items) > self.max_items:                       # still too many: keep the freshest
            keep = sorted(self.items.items(), key=lambda kv: kv[1][0])[-self.max_items:]
            self.items = dict(keep)

    def clear(self) -> None:
        self.items.clear()


def round_range(start: float, end: float, step: float) -> tuple[float, float]:
    """`start` and `end` moved down to whole multiples of `step` (end at least one step after start)."""
    s = math.floor(start / step) * step
    e = math.floor(end / step) * step
    if e <= s:
        e = s + step
    return float(s), float(e)
