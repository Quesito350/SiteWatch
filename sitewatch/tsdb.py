"""Time-series storage for the numeric metrics.

VictoriaTSDB  - VictoriaMetrics single-node (the real store; 31-day retention).
MemoryTSDB    - in-process store with the same query semantics, for tests and for running
                the simulator without VictoriaMetrics.

Query semantics (both stores): query_range returns points at start, start+step, ... where
each value is `agg` over the window (t - step, t].
"""

from __future__ import annotations

import asyncio
import bisect
import logging
import math
import re
import time
from array import array
from typing import Iterable

import httpx

from . import httpclient

log = logging.getLogger("sitewatch.tsdb")

Point = tuple[str, dict, float, float]          # (metric name, labels, value, ts seconds)
AGGS = ("avg", "max", "min", "last", "p95")


def _agg(values: list[float], fn: str) -> float:
    if fn == "avg":
        return sum(values) / len(values)
    if fn == "max":
        return max(values)
    if fn == "min":
        return min(values)
    if fn == "last":
        return values[-1]
    if fn == "p95":
        s = sorted(values)
        return s[min(len(s) - 1, int(math.ceil(0.95 * len(s))) - 1)]
    raise ValueError(f"unknown aggregation {fn!r}")


def _matches(labels: tuple, match: dict) -> bool:
    d = dict(labels)
    return all(d.get(k) == v for k, v in match.items())


class MemoryTSDB:
    kind = "memory"

    def __init__(self, retention_s: float = 31 * 86400):
        self.retention_s = retention_s
        self.series: dict[tuple[str, tuple], tuple[array, array]] = {}
        self._by_name: dict[str, list[tuple[str, tuple]]] = {}
        self.points_written = 0

    def write(self, points: Iterable[Point]) -> None:
        for name, labels, value, ts in points:
            if value is None or (isinstance(value, float) and math.isnan(value)):
                continue
            key = (name, tuple(sorted(labels.items())))
            entry = self.series.get(key)
            if entry is None:
                entry = self.series[key] = (array("d"), array("d"))
                self._by_name.setdefault(name, []).append(key)
            ts_arr, v_arr = entry
            if not ts_arr or ts >= ts_arr[-1]:
                ts_arr.append(ts)
                v_arr.append(float(value))
            else:
                i = bisect.bisect_right(ts_arr, ts)
                ts_arr.insert(i, ts)
                v_arr.insert(i, float(value))
            self.points_written += 1

    async def flush(self) -> None:
        return None

    async def close(self) -> None:
        return None

    def prune(self, now: float) -> None:
        cut = now - self.retention_s
        for ts_arr, v_arr in self.series.values():
            i = bisect.bisect_left(ts_arr, cut)
            if i:
                del ts_arr[:i]
                del v_arr[:i]

    def _keys(self, name: str, match: dict) -> list[tuple[str, tuple]]:
        return [k for k in self._by_name.get(name, ()) if _matches(k[1], match)]

    async def query_range(self, name: str, match: dict, start: float, end: float, step: float,
                          agg: str = "avg") -> list[dict]:
        out = []
        for key in self._keys(name, match):
            ts_arr, v_arr = self.series[key]
            lo = bisect.bisect_right(ts_arr, start - step)
            hi = bisect.bisect_right(ts_arr, end)
            pts: list[list[float]] = []
            bucket: list[float] = []
            n = 0                               # current bucket covers (start+(n-1)step, start+n*step]
            for i in range(lo, hi):
                t = ts_arr[i]
                k = max(0, math.ceil((t - start) / step - 1e-9))
                if k != n and bucket:
                    pts.append([start + n * step, _agg(bucket, agg)])
                    bucket = []
                n = k
                bucket.append(v_arr[i])
            if bucket and start + n * step <= end + 1e-6:
                pts.append([start + n * step, _agg(bucket, agg)])
            out.append({"labels": dict(key[1]), "points": pts})
        return out

    async def query_range_many(self, name: str, comps: list[str], start: float, end: float, step: float,
                               agg: str = "avg") -> dict[str, list[list[float]]]:
        """query_range for several components at once: {comp: points} (the first series of each)."""
        out: dict[str, list[list[float]]] = {}
        for c in comps:
            res = await self.query_range(name, {"comp": c}, start, end, step, agg)
            if res:
                out[c] = res[0]["points"]
        return out

    async def aggregate(self, name: str, match: dict, start: float, end: float, fn: str) -> float | None:
        vals: list[float] = []
        for key in self._keys(name, match):
            ts_arr, v_arr = self.series[key]
            lo = bisect.bisect_right(ts_arr, start)
            hi = bisect.bisect_right(ts_arr, end)
            vals.extend(v_arr[lo:hi])
        return _agg(vals, fn) if vals else None

    async def has_data_since(self, ts: float) -> bool:
        return any(arr[0] and arr[0][-1] >= ts for arr in self.series.values())


def _esc_tag(v: str) -> str:
    return str(v).replace("\\", "\\\\").replace(",", "\\,").replace(" ", "\\ ").replace("=", "\\=")


def _esc_label_value(v: str) -> str:
    return str(v).replace("\\", "\\\\").replace('"', '\\"')


def line_protocol(points: Iterable[Point], measurement: str = "sw") -> list[str]:
    """Group points with equal labels+ts into one line: sh,comp=a,site=b f1=1,f2=2 <ns>."""
    lines: dict[tuple, list[str]] = {}
    for name, labels, value, ts in points:
        if value is None or (isinstance(value, float) and math.isnan(value)):
            continue
        key = (tuple(sorted(labels.items())), int(round(ts * 1e9)))
        lines.setdefault(key, []).append(f"{_esc_tag(name)}={float(value)!r}")
    out = []
    for (labels, ns), fields in lines.items():
        tags = "".join(f",{_esc_tag(k)}={_esc_tag(v)}" for k, v in labels if v != "")
        out.append(f"{measurement}{tags} {','.join(fields)} {ns}")
    return out


QUERIES_AT_ONCE = 8        # 1.7.0: history queries in flight at a time; the others wait without a connection
STUCK_AFTER = 2            # PoolTimeouts in a row that mean a client's connections are stuck: build it again


class VictoriaTSDB:
    """VictoriaMetrics over HTTP. Writes are buffered and sent in the background.

    1.7.0: saving has its own client, so viewers' chart queries can never hold up the history being saved;
    at most QUERIES_AT_ONCE queries run at a time; and a client whose connection pool is stuck (STUCK_AFTER
    PoolTimeouts in a row - seen after 300 viewers opened the dashboard within 10 s) is closed and built again."""
    kind = "victoriametrics"
    PREFIX = "sw_"

    def __init__(self, url: str, timeout: float = 10.0, max_buffer: int = 2_000_000):
        self.url = url.rstrip("/")
        self.timeout = timeout
        self.writer = self._new_client(2)
        self.client = self._new_client(QUERIES_AT_ONCE + 2)          # queries + ping
        self._queries = asyncio.Semaphore(QUERIES_AT_ONCE)
        self._stuck = {"writer": 0, "client": 0}
        self.rebuilt = 0
        self.buffer: list[str] = []
        self.max_buffer = max_buffer
        self.last_write_ok: float | None = None
        self.last_error: str | None = None
        self.failing_since: float | None = None      # the first write that failed, while saving keeps failing
        self.points_written = 0
        self.queries = 0
        self.slowest_query_ms = 0.0

    def _new_client(self, connections: int) -> httpx.AsyncClient:
        return httpclient.client(timeout=self.timeout,
                                 limits=httpx.Limits(max_connections=connections, max_keepalive_connections=connections))

    def _pool(self, which: str, e: Exception | None) -> None:
        """Count PoolTimeouts in a row for one client; after STUCK_AFTER, replace it (the old one is closed in
        the background - a stuck pool may never finish closing)."""
        if not isinstance(e, httpx.PoolTimeout):
            self._stuck[which] = 0
            return
        self._stuck[which] += 1
        if self._stuck[which] < STUCK_AFTER:
            return
        self._stuck[which] = 0
        old = getattr(self, which)
        setattr(self, which, self._new_client(2 if which == "writer" else QUERIES_AT_ONCE + 2))
        self.rebuilt += 1
        log.warning("VictoriaMetrics: the %s connections were stuck - built them again",
                    "saving" if which == "writer" else "query")

        async def close_old():
            try:
                await asyncio.wait_for(old.aclose(), 5)
            except Exception:  # noqa: BLE001 - it is being thrown away
                pass
        try:
            asyncio.get_running_loop().create_task(close_old())
        except RuntimeError:
            pass

    def write(self, points: Iterable[Point]) -> None:
        pts = list(points)
        self.buffer.extend(line_protocol(pts))
        self.points_written += len(pts)
        if len(self.buffer) > self.max_buffer:          # VM down for a long time: drop oldest
            del self.buffer[: len(self.buffer) - self.max_buffer]

    async def flush(self) -> None:
        while self.buffer:
            chunk = self.buffer[:20000]
            try:
                r = await self.writer.post(f"{self.url}/write", content="\n".join(chunk).encode())
                r.raise_for_status()
            except httpx.HTTPError as e:
                self._pool("writer", e)
                self.last_error = f"write failed: {str(e) or type(e).__name__}"    # some httpx errors have no text
                if self.failing_since is None:
                    self.failing_since = time.time()
                log.warning("VictoriaMetrics %s", self.last_error)
                return
            self._pool("writer", None)
            del self.buffer[: len(chunk)]
            self.last_write_ok = time.time()
            self.last_error = None
            self.failing_since = None

    async def close(self) -> None:
        await self.flush()
        await self.writer.aclose()
        await self.client.aclose()

    def prune(self, now: float) -> None:
        return None                                       # VictoriaMetrics enforces its own retention

    @classmethod
    def selector(cls, name: str, match: dict) -> str:
        inner = ",".join(f'{k}="{_esc_label_value(v)}"' for k, v in sorted(match.items()))
        return f"{cls.PREFIX}{name}{{{inner}}}"

    async def _get(self, path: str, params: dict) -> list[dict]:
        async with self._queries:
            t0 = time.perf_counter()
            try:
                r = await self.client.get(f"{self.url}{path}", params=params)
                r.raise_for_status()
            except httpx.HTTPError as e:
                self._pool("client", e)
                raise
            self._pool("client", None)
            self.queries += 1
            self.slowest_query_ms = max(self.slowest_query_ms, (time.perf_counter() - t0) * 1000)
        body = r.json()
        if body.get("status") != "success":
            raise RuntimeError(body.get("error", "query failed"))
        return body["data"]["result"]

    async def query_range(self, name: str, match: dict, start: float, end: float, step: float,
                          agg: str = "avg") -> list[dict]:
        sel = self.selector(name, match)
        win = f"{int(step)}s"
        q = (f"quantile_over_time(0.95, {sel}[{win}])" if agg == "p95"
             else f"{agg}_over_time({sel}[{win}])")
        res = await self._get("/api/v1/query_range", {"query": q, "start": start, "end": end,
                                                      "step": f"{int(step)}s", "nocache": "1"})
        out = []
        for s in res:
            labels = {k: v for k, v in s["metric"].items() if k != "__name__"}
            out.append({"labels": labels, "points": [[float(t), float(v)] for t, v in s["values"]]})
        return out

    async def query_range_many(self, name: str, comps: list[str], start: float, end: float, step: float,
                               agg: str = "avg") -> dict[str, list[list[float]]]:
        """query_range for several components in one query (comp=~"a|b|c"): {comp: points}, the first series of
        each. 1.7.0, for the cards' sparklines."""
        if not comps:
            return {}
        if len(comps) == 1:
            res = await self.query_range(name, {"comp": comps[0]}, start, end, step, agg)
            return {comps[0]: res[0]["points"]} if res else {}
        alts = "|".join(re.escape(c) for c in comps)
        sel = f'{self.PREFIX}{name}{{comp=~"{_esc_label_value(alts)}"}}'
        win = f"{int(step)}s"
        q = (f"quantile_over_time(0.95, {sel}[{win}])" if agg == "p95"
             else f"{agg}_over_time({sel}[{win}])")
        res = await self._get("/api/v1/query_range", {"query": q, "start": start, "end": end,
                                                      "step": f"{int(step)}s", "nocache": "1"})
        out: dict[str, list[list[float]]] = {}
        for s in res:
            c = s["metric"].get("comp")
            if c in out or c not in comps:
                continue
            out[c] = [[float(t), float(v)] for t, v in s["values"]]
        return out

    async def aggregate(self, name: str, match: dict, start: float, end: float, fn: str) -> float | None:
        sel = self.selector(name, match)
        win = f"{max(1, int(end - start))}s"
        q = {"avg": f"avg_over_time({sel}[{win}])", "max": f"max_over_time({sel}[{win}])",
             "min": f"min_over_time({sel}[{win}])", "last": f"last_over_time({sel}[{win}])",
             "p95": f"quantile_over_time(0.95, {sel}[{win}])"}[fn]
        res = await self._get("/api/v1/query", {"query": q, "time": end})
        vals = [float(s["value"][1]) for s in res]
        if not vals:
            return None
        return max(vals) if fn in ("max", "p95") else min(vals) if fn == "min" else sum(vals) / len(vals)

    async def has_data_since(self, ts: float) -> bool:
        try:
            res = await self._get("/api/v1/query", {"query": f"count(last_over_time({self.PREFIX}status[31d]))",
                                                    "time": time.time()})
        except Exception:  # noqa: BLE001 - empty / unreachable = no data
            return False
        return bool(res) and float(res[0]["value"][1]) > 0

    async def ping(self) -> bool:
        try:
            r = await self.client.get(f"{self.url}/health", timeout=3)
            return r.status_code == 200
        except httpx.HTTPError:
            return False


async def periodic_flush(tsdb, interval: float = 2.0) -> None:
    while True:
        await asyncio.sleep(interval)
        try:
            await tsdb.flush()
        except Exception as e:  # noqa: BLE001
            log.warning("flush failed: %s", e)
