"""1.6.0: a groov RIO - the All-Stop's base E-stop box (Opto 22 GRV-R7), read-only GETs over HTTPS.

No key needed:
    GET /manage/unprotected/api/v1/system/status/healthcheck     groov Manage answers (judged by the status code,
                                                                 as the RIO setup tool does) -> groov_manage_ok
With a read-only API key (GROOV_RIO_API_KEY in secrets.env, or the card's api_key_ref), sent as the `apiKey` header:
    GET /manage/api/v1/io/local/info                             firmware / model, when the unit gives them
    GET /manage/api/v1/io/local/modules/0/channels/names         the channel names (RUN1, STOP1, LED1 ...)
    GET /manage/api/v1/io/local/modules/0/channels/<n>/digital/state     each named channel on / off
The RIO's certificate is its own (self-signed), so it isn't checked - as in Opto 22's examples. The key goes only to
this RIO; it is never put in info, sent to the browser or logged (config.secret registers it for masking).

Its connection to the All-Stop broker is not read here: the pipeline takes it from the broker card's client list (the
client at this RIO's address) -> groov_broker_connected, info `broker` (pipeline.py `_rio_broker`). Button and LED
states are text only; a pressed STOP shows as APPLIED on the All-Stop card.
"""

from __future__ import annotations

import ssl

import httpx

from .. import httpclient
from ..config import secret
from ..model import Metric

DEFAULT_KEY_REF = "GROOV_RIO_API_KEY"
P_HEALTH = "/manage/unprotected/api/v1/system/status/healthcheck"
P_INFO = "/manage/api/v1/io/local/info"
P_NAMES = "/manage/api/v1/io/local/modules/{m}/channels/names"
P_STATE = "/manage/api/v1/io/local/modules/{m}/channels/{c}/digital/state"
MAX_CHANNELS = 16
_TLS: ssl.SSLContext | None = None


def _tls() -> ssl.SSLContext:
    """The RIO's own certificate isn't checked (built once - see httpclient.py on why)."""
    global _TLS
    if _TLS is None:
        _TLS = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        _TLS.check_hostname = False
        _TLS.verify_mode = ssl.CERT_NONE
    return _TLS


def channel_names(body) -> list[str]:
    """{"names": [...]} or a bare list - the RIO setup tool sees both."""
    names = body.get("names") if isinstance(body, dict) else body
    return [str(n or "").strip()[:24] for n in names] if isinstance(names, list) else []


def channel_state(body) -> bool | None:
    """{"state": bool}, {"value": bool} or a bare bool."""
    if isinstance(body, dict):
        body = body.get("state", body.get("value"))
    return body if isinstance(body, bool) else None


def firmware_of(body) -> tuple[str | None, str | None]:
    """(firmware, model) from io/local/info, when the unit gives them (a 4.1.0 unit gave neither)."""
    if not isinstance(body, dict):
        return None, None
    fw = next((body[k] for k in ("firmwareVersion", "firmware", "version", "osVersion") if body.get(k)), None)
    model = next((body[k] for k in ("modelNumber", "model", "partNumber") if body.get(k)), None)
    return (str(fw)[:40] if fw else None), (str(model)[:40] if model else None)


class GroovReader:
    via = "groov"
    label = "groov Manage API"

    def __init__(self, comp):
        ex = comp.model_extra or {}
        self.comp = comp
        self.key_ref = ex.get("api_key_ref") or DEFAULT_KEY_REF
        self.module = int(ex.get("module") or 0)
        host = str(comp.host or "").split(":")[0]
        self.base = f"https://{host}:{int(ex.get('https_port') or 443)}"

    def missing(self) -> list[str]:
        return []                       # the health check needs no key; the channels do (a note until it's there)

    async def read(self, now: float) -> tuple[list[Metric], dict]:
        """groov Manage not answering is the metric (Critical by the rules), not a failed read."""
        async with httpclient.client(timeout=8.0, verify=_tls()) as c:
            try:
                r = await c.get(self.base + P_HEALTH)
            except httpx.HTTPError as e:
                return [Metric("groov_manage_ok", 0.0)], {
                    "groov_manage": f"Not answering on {self.base} - {str(e) or type(e).__name__}"[:200]}
            ok = r.status_code < 400
            info: dict = {"groov_manage": "Answering" if ok else f"Not answering - the health check gave {r.status_code}"}
            metrics = [Metric("groov_manage_ok", 1.0 if ok else 0.0)]
            key = secret(self.key_ref)
            if not key:
                info["channels"] = (f"Buttons and LEDs not read - add {self.key_ref} (the API key of a groov Manage "
                                    "user that can only read I/O) to secrets.env")
            elif ok:
                try:
                    info.update(await self._io(c, {"apiKey": key}))
                except httpx.HTTPError as e:
                    info["channels"] = f"Buttons and LEDs not read - {str(e) or type(e).__name__}"[:200]
        return metrics, info

    async def _io(self, c: httpx.AsyncClient, head: dict) -> dict:
        out: dict = {}
        try:
            r = await c.get(self.base + P_INFO, headers=head)
            if r.status_code < 400:
                fw, model = firmware_of(r.json())
                if fw:
                    out["firmware"] = fw
                if model:
                    out["model"] = model
        except (httpx.HTTPError, ValueError):
            pass
        r = await c.get(self.base + P_NAMES.format(m=self.module), headers=head)
        if r.status_code in (401, 403):
            return {"channels": f"Buttons and LEDs not read - the RIO refused the API key ({r.status_code})"}
        if r.status_code >= 400:
            return {"channels": f"Buttons and LEDs not read - the channel list gave {r.status_code}"}
        try:
            names = channel_names(r.json())
        except ValueError:
            names = []
        states: dict[str, bool] = {}
        for n, name in list(enumerate(names))[:MAX_CHANNELS]:
            if not name:
                continue
            try:
                s = await c.get(self.base + P_STATE.format(m=self.module, c=n), headers=head)
                v = channel_state(s.json()) if s.status_code < 400 else None
            except (httpx.HTTPError, ValueError):
                v = None
            if v is not None:                   # not a digital channel, or no answer: left out
                states[name] = v
        out["channel_states"] = states
        out["channels"] = " · ".join(f"{k} {'on' if v else 'off'}" for k, v in sorted(states.items(), key=_order)) \
            or "No digital channels named on module 0"
        return out


def _order(kv) -> tuple:
    """STOP1, RUN1, LED1, STOP2 ... - by number, then STOP / RUN / LED."""
    name = kv[0].upper()
    num = "".join(ch for ch in name if ch.isdigit())
    kind = next((i for i, w in enumerate(("STOP", "RUN", "LED")) if name.startswith(w)), 3)
    return (int(num) if num else 99, kind, name)
