"""WebSocket /ws/live: a full snapshot on connect, then only what changed, once a second.

1.7.0: each message is built and turned into JSON once (LiveTexts) and the same text goes to every viewer at
the same point - before, each of 300 viewers had its own built every second.
"""

from __future__ import annotations

import asyncio
import json
import time

from fastapi import WebSocket, WebSocketDisconnect


def _dump(obj) -> str:
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False)     # as WebSocket.send_json


class LiveTexts:
    """The snapshot for the pipeline's current version, and the delta from each version a viewer is at to the
    current one - built at most once each, whatever the number of viewers."""

    def __init__(self):
        self.snap_key = None
        self.snap_text = ""
        self.delta_key = None
        self.deltas: dict[int, str] = {}
        self.built = 0                         # tests: how many texts were made

    def snapshot(self, r) -> tuple[int, str]:
        pct = round(r.progress.pct, 1)
        key = (r.pipeline.version, pct)
        if key != self.snap_key:
            snap = r.pipeline.snapshot()
            self.snap_key, self.snap_text = (snap["version"], pct), _dump({"type": "snapshot", "backfill": pct, **snap})
            self.built += 1
        return self.snap_key[0], self.snap_text

    def delta(self, r, last: int) -> tuple[int, str]:
        pct = round(r.progress.pct, 1)
        key = (r.pipeline.version, pct)
        if key != self.delta_key:
            self.delta_key, self.deltas = key, {}
        text = self.deltas.get(last)
        if text is None:
            d = r.pipeline.delta_since(last)
            text = self.deltas[last] = _dump({"type": "delta", "backfill": pct, **d})
            self.built += 1
        return self.delta_key[0], text


def live_texts(r) -> LiveTexts:
    t = getattr(r, "live_texts", None)
    if t is None:
        t = r.live_texts = LiveTexts()
    return t


async def live_ws(ws: WebSocket) -> None:
    await ws.accept()
    r = ws.app.state.rt
    texts = live_texts(r)
    last, text = texts.snapshot(r)
    await ws.send_text(text)
    last_sent = time.time()
    try:
        while True:
            await asyncio.sleep(1.0)
            if r.pipeline.version != last:
                last, text = texts.delta(r, last)
                await ws.send_text(text)
                last_sent = time.time()
            elif time.time() - last_sent > 15:
                await ws.send_json({"type": "hb", "ts": time.time()})
                last_sent = time.time()
    except (WebSocketDisconnect, RuntimeError):
        return
