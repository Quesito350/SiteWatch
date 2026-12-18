"""One live poller per device: ping + ports (reach.py) and its reader (readers.py), in one result -
the pipeline takes a component's metrics from one result at a time.

The reader runs at most every READ_EVERY_S; between reads its last outcome goes out again, so a fast
ping (Rajant: 10 s) stays fast. A failed read on a device that answers ping is `read_ok{via}` = 0
(Warning "Device data (snmp): Not read") with the reason in info.read_error.

1.7.1: the last outcome is kept whether the read worked or failed. Before, only a good read was, so
the checks between two failed reads carried no read_ok and the card went OK / Warning on every check.
"""

from __future__ import annotations

import asyncio
import logging

from ..model import CompResult, Metric
from .reach import ReachPoller
from .readers import READ_EVERY_S, ReadError

log = logging.getLogger("sitewatch.drivers")


class DevicePoller(ReachPoller):
    def __init__(self, comp, can_ping: bool, reader=None, interval: float | None = None):
        super().__init__(comp, can_ping, interval)
        self.reader = reader
        self.last_read = -1e18
        self.outcome: tuple[list[Metric], dict] | ReadError | None = None     # the last read: its values, or why not
        if reader:
            self.timeout += 12.0

    @property
    def has_work(self) -> bool:
        return bool(self.ping_host or self.ports or self.reader)

    async def poll(self, now: float) -> list[CompResult]:
        due = bool(self.reader) and now - self.last_read >= READ_EVERY_S and not self.reader.missing()
        jobs = [super().poll(now)]
        if due:
            jobs.append(self._read(now))
        got = await asyncio.gather(*jobs)
        base = got[0][0]
        read = got[1] if due else None
        out = self.merge(base, read)
        live = getattr(self.reader, "live", None)
        if live is not None and out.reachable:     # 1.6.0: a state the reader keeps up itself (All-Stop RUN / STOP)
            try:
                lm, li = live()
                out.metrics, out.info = [*out.metrics, *lm], {**out.info, **li}
            except Exception:  # noqa: BLE001 - never stops the ping
                log.exception("live state of %s failed on %s", self.reader.via, self.comp.id)
        return [out]

    def close(self) -> None:
        """1.6.0: the device left the inventory - a reader with its own connection (All-Stop MQTT) stops it."""
        close = getattr(self.reader, "close", None)
        if close is not None:
            close()

    async def _read(self, now: float):
        try:
            return await self.reader.read(now)
        except ReadError as e:
            return e
        except Exception as e:  # noqa: BLE001 - a reader bug must not stop the ping
            log.exception("reader %s failed on %s", self.reader.via, self.comp.id)
            return ReadError(f"reader error ({type(e).__name__})")

    def merge(self, base: CompResult, read) -> CompResult:
        if not self.reader:
            return base
        info = dict(base.info)
        metrics = list(base.metrics)
        missing = self.reader.missing()
        if missing:
            info["reader"] = f"{self.reader.label} not set up - add {', '.join(missing)} to secrets.env"
            return CompResult(base.comp_id, base.ts, base.reachable, metrics, info, base.error)
        if read is not None:
            self.last_read = base.ts
            self.outcome = read
        read = self.outcome                    # 1.7.1: between reads the last outcome, good or failed
        if read is None:
            return base
        if isinstance(read, ReadError):
            if read.quiet:                     # 1.2.0: nothing to read there - a note, not a failed read
                info["reader"] = str(read)
                if not (self.ping_host or self.ports):    # 1.4.0: read only from a cloud that is not reached
                    return CompResult(base.comp_id, base.ts, True, [Metric("cloud_ok", 0.0, {"via": self.reader.via})],
                                      info)                # (Celona): Unknown, never Offline
                return CompResult(base.comp_id, base.ts, base.reachable, metrics, info, base.error)
            info["read_error"] = str(read)
            if not (self.ping_host or self.ports):    # read from a cloud (ALMS): the reader is all there is
                return CompResult(base.comp_id, base.ts, False, [], info, str(read))
            metrics.append(Metric("read_ok", 0.0, {"via": self.reader.via}))
            return CompResult(base.comp_id, base.ts, base.reachable, metrics, info, base.error)
        r_metrics, r_info = read
        info.update(r_info)
        info.pop("read_error", None)
        metrics += r_metrics + [Metric("read_ok", 1.0, {"via": self.reader.via})]
        # the device answered its reader even if ping and ports did not (ICMP filtered)
        if self.comp.host:
            info.setdefault("address", self.comp.host.split(":")[0])
        return CompResult(base.comp_id, base.ts, True, metrics, info, None)
