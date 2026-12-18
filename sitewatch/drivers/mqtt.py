"""1.6.0: a minimal MQTT 3.1.1 subscriber (standard library only, like snmp.py and modbus.py). SiteWatch listens; it
never publishes.

The only packets it can send are CONNECT, SUBSCRIBE, PINGREQ and DISCONNECT (`packet` refuses any other type), so
nothing it does can reach a vehicle. Its client id is its own (`client_id`: "sitewatch-<server>-<4 hex>", new on every
start), never a VCU's - a broker drops the older client when an id connects twice. Clean session, no will message,
QoS 0, keep-alive 30 s (a PINGREQ every 30 s; nothing heard for 1.5x that ends the session). After a drop it connects
again after 5 s, doubling up to 5 min; a refused login waits at least a minute.

Used by drivers/allstop.py for the All-Stop's `asi/stop_cmd` (RUN / STOP / FAIL from Ignition).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets as _rand
import socket
import time

log = logging.getLogger("sitewatch.drivers.mqtt")

CONNECT, CONNACK, PUBLISH, SUBSCRIBE, SUBACK, PINGREQ, PINGRESP, DISCONNECT = 1, 2, 3, 8, 9, 12, 13, 14
ALLOWED_OUT = frozenset({CONNECT, SUBSCRIBE, PINGREQ, DISCONNECT})     # no PUBLISH, ever
MAX_PACKET = 64 * 1024
KEEPALIVE_S = 30
CONNECT_TIMEOUT_S = 10.0
BACKOFF_S, BACKOFF_MAX_S, REFUSED_MIN_S = 5.0, 300.0, 60.0
CONNACK_TEXT = {1: "the broker doesn't speak MQTT 3.1.1", 2: "the broker refused the client id",
                3: "the broker is unavailable", 4: "the broker refused the user name or password",
                5: "the broker refused this user (not authorized)"}


class MqttError(Exception):
    pass


class Refused(MqttError):
    """The broker said no: the login, or the subscription. Retried, but not soon."""


def client_id(server: str | None = None) -> str:
    """sitewatch-<server>-<4 hex>: 23 characters at most (the 3.1.1 limit every broker accepts), new on each start."""
    name = "".join(ch for ch in (server or socket.gethostname()).lower() if ch.isalnum())[:8] or "server"
    return f"sitewatch-{name}-{_rand.token_hex(2)}"


def _str(text: str) -> bytes:
    b = text.encode("utf-8")
    return len(b).to_bytes(2, "big") + b


def _length(n: int) -> bytes:
    out = bytearray()
    while True:
        byte, n = n % 128, n // 128
        out.append(byte | (0x80 if n else 0))
        if not n:
            return bytes(out)


def packet(ptype: int, flags: int, body: bytes) -> bytes:
    if ptype not in ALLOWED_OUT:
        raise ValueError(f"SiteWatch's MQTT client never sends packet type {ptype}")
    return bytes([(ptype << 4) | flags]) + _length(len(body)) + body


def connect_packet(cid: str, user: str | None, password: str | None, keepalive: int = KEEPALIVE_S) -> bytes:
    flags = 0x02                                           # clean session, no will
    tail = _str(cid)
    if user:
        flags |= 0x80
        tail += _str(user)
        if password:
            flags |= 0x40
            tail += _str(password)
    return packet(CONNECT, 0, _str("MQTT") + bytes([4, flags]) + keepalive.to_bytes(2, "big") + tail)


def subscribe_packet(pid: int, topic: str) -> bytes:
    return packet(SUBSCRIBE, 0x02, pid.to_bytes(2, "big") + _str(topic) + bytes([0]))     # QoS 0


PINGREQ_PACKET = packet(PINGREQ, 0, b"")
DISCONNECT_PACKET = packet(DISCONNECT, 0, b"")


async def read_packet(reader: asyncio.StreamReader) -> tuple[int, int, bytes]:
    first = (await reader.readexactly(1))[0]
    n, mult = 0, 1
    for _ in range(4):
        b = (await reader.readexactly(1))[0]
        n += (b & 0x7F) * mult
        mult *= 128
        if not b & 0x80:
            break
    else:
        raise MqttError("a packet length that isn't MQTT")
    if n > MAX_PACKET:
        raise MqttError(f"a {n}-byte packet - more than an All-Stop message")
    return first >> 4, first & 0x0F, await reader.readexactly(n) if n else b""


def parse_publish(flags: int, body: bytes) -> tuple[str, bytes]:
    if len(body) < 2:
        raise MqttError("a PUBLISH without a topic")
    n = int.from_bytes(body[:2], "big")
    topic = body[2:2 + n].decode("utf-8", "replace")
    at = 2 + n + (2 if (flags >> 1) & 3 else 0)            # QoS 1/2 carry a packet id (we subscribe at QoS 0)
    return topic, body[at:]


class Subscriber:
    """One subscription, kept up by `run()` until cancelled. on_message(topic, payload, t); on_state(text, up)."""

    def __init__(self, host: str, port: int, topic: str, cid: str, user: str | None, password: str | None,
                 on_message, on_state, keepalive: int = KEEPALIVE_S):
        self.host, self.port, self.topic, self.cid = host, int(port), topic, cid
        self.user, self.password = user, password
        self.on_message, self.on_state, self.keepalive = on_message, on_state, keepalive
        self.up_at: float | None = None                   # monotonic time of the last SUBACK this session

    async def run(self) -> None:
        wait = BACKOFF_S
        while True:
            self.up_at = None
            try:
                await self._session()
            except asyncio.CancelledError:
                raise
            except Refused as e:
                self.on_state(str(e), False)
                wait = max(wait, REFUSED_MIN_S)
            except (OSError, EOFError, asyncio.IncompleteReadError, asyncio.TimeoutError, MqttError) as e:
                self.on_state(_why(e, self.host, self.port), False)
            if self.up_at is not None and time.monotonic() - self.up_at > REFUSED_MIN_S:
                wait = BACKOFF_S                            # it was up a while (a broker restart): try again soon
            await asyncio.sleep(wait)
            wait = min(wait * 2, BACKOFF_MAX_S)

    async def _session(self) -> None:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(self.host, self.port), CONNECT_TIMEOUT_S)
        pinger = None
        try:
            writer.write(connect_packet(self.cid, self.user, self.password, self.keepalive))
            await writer.drain()
            t, _f, body = await asyncio.wait_for(read_packet(reader), CONNECT_TIMEOUT_S)
            if t != CONNACK or len(body) < 2:
                raise MqttError("the broker didn't answer the login (no CONNACK)")
            if body[1]:
                raise Refused(CONNACK_TEXT.get(body[1], f"the broker refused the login (code {body[1]})"))
            writer.write(subscribe_packet(1, self.topic))
            await writer.drain()
            pinger = asyncio.create_task(self._ping(writer))
            while True:
                t, flags, body = await asyncio.wait_for(read_packet(reader), self.keepalive * 1.5 + 5)
                if t == PUBLISH:
                    topic, payload = parse_publish(flags, body)
                    self.on_message(topic, payload, time.time())
                elif t == SUBACK:
                    if body[2:3] == b"\x80":
                        raise Refused(f"the broker doesn't let this user subscribe to {self.topic}")
                    self.up_at = time.monotonic()
                    self.on_state("", True)
                elif t == DISCONNECT:
                    raise MqttError("the broker closed the session")
        finally:
            if pinger is not None:
                pinger.cancel()
            with contextlib.suppress(Exception):
                if self.up_at is not None:
                    writer.write(DISCONNECT_PACKET)
                writer.close()

    async def _ping(self, writer) -> None:
        while True:
            await asyncio.sleep(self.keepalive)
            writer.write(PINGREQ_PACKET)
            await writer.drain()


def _why(e: Exception, host: str, port: int) -> str:
    if isinstance(e, asyncio.TimeoutError):
        return f"no answer from {host}:{port} (timed out)"
    if isinstance(e, ConnectionRefusedError):
        return f"{host}:{port} refused the connection - is MQTT on that port?"
    if isinstance(e, (EOFError, asyncio.IncompleteReadError)):
        return "the broker closed the connection"
    return (str(e) or type(e).__name__)[:160]
