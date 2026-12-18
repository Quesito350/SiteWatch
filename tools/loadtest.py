"""SiteWatch load test (1.7.0, tools/loadtest.py): N simulated people with the Overview open.

Each simulated viewer does what a browser on the Overview does: loads the page, the inventory and the live
state, opens the live WebSocket, then every 60 s asks for the Overview's history charts and the event count.
It only reads (GETs and the WebSocket); it changes nothing on the server.

    python -I loadtest.py <server url> <viewers> <ramp seconds> <steady seconds>
    python -I loadtest.py http://192.0.2.10:8080 300 120 120

ramp   = the viewers arrive evenly over this time. Keep it at 60 s or more on a server people rely on:
         300 viewers in about 10 s overloads 1.6.0 and leaves its history saving stuck until the app restarts.
steady = how long everyone keeps watching after the last one arrived.

Every run writes two files to the "logs" folder next to this script:
    <date_time>_<N>viewers.log   what was printed: the setup, a line every 5 s, and the results
    <date_time>_<N>viewers.csv   the 5-second timeline, to open in Excel and chart
Server CPU and RAM are in both when this runs on the server itself (Docker install: read from "docker stats";
run.py: from the process). Run from another PC, use cpu-log.ps1 on the server for the CPU at the same time.

Needs Python 3.10+ with httpx and websockets (psutil only for a run.py server on this PC).
"""
import asyncio
import csv
import ipaddress
import json
import shutil
import socket
import statistics
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import websockets

try:
    import psutil
except ImportError:                              # optional: only for a run.py server on this PC
    psutil = None

EVERY_S = 5
if len(sys.argv) != 5:
    raise SystemExit(__doc__)
BASE, N, RAMP, STEADY = sys.argv[1].rstrip("/"), int(sys.argv[2]), float(sys.argv[3]), float(sys.argv[4])
lat: dict[str, list[float]] = {}
errors: dict[str, int] = {}
ws_lag: list[float] = []                         # receive time - the server's time stamp (includes clock offset)
ws_gap: list[float] = []                         # seconds between two updates to the same viewer
snap_ms: list[float] = []
window: list[tuple[str, float]] = []             # calls since the last timeline line: (name, ms)
window_err = [0]
started = [0]
live_open = [0]
docker_now: dict[str, tuple[float, float]] = {}  # "app" / "vm" -> (CPU %, RAM MB), the latest docker stats
stop = asyncio.Event()

LOGS = Path(__file__).resolve().parent / "logs"
LOGS.mkdir(exist_ok=True)
STEM = LOGS / f"{time.strftime('%Y-%m-%d_%H%M%S')}_{N}viewers"
LOG = open(STEM.with_suffix(".log"), "w", encoding="utf-8", newline="\n")
COLS = ["time", "elapsed_s", "viewers_started", "live_connections", "requests", "errors", "response_p95_ms",
        "charts_p95_ms", "checking_behind_s", "health_ms", "app_cpu_pct", "app_ram_mb", "vm_cpu_pct", "vm_ram_mb"]


def out(line: str = "") -> None:
    print(line, flush=True)
    LOG.write(line + "\n")
    LOG.flush()


# ---- server CPU / RAM ---------------------------------------------------------------------------------------

def server_is_here() -> bool:
    host = urlsplit(BASE).hostname or ""
    if host in ("localhost", "127.0.0.1", "::1"):
        return True
    try:
        mine = set(socket.gethostbyname_ex(socket.gethostname())[2])
        return host in mine or ipaddress.ip_address(host).is_loopback
    except (OSError, ValueError):
        return False


def local_server():
    """The server's process (+ VictoriaMetrics) when it runs on this PC as run.py, else []."""
    if psutil is None:
        return []
    port = BASE.rsplit(":", 1)[-1].split("/")[0]
    for p in psutil.process_iter(["cmdline"]):
        c = " ".join(p.info["cmdline"] or [])
        if "run.py" in c and f"--port {port}" in c:
            return [p] + p.children(recursive=True)
    return []


def mb(text: str) -> float:
    """docker stats memory, e.g. '212.4MiB' -> MB."""
    text = text.strip()
    for unit, f in (("KiB", 1 / 1024), ("MiB", 1), ("GiB", 1024), ("kB", 1 / 1000), ("MB", 1), ("GB", 1000), ("B", 1 / 2**20)):
        if text.endswith(unit):
            return float(text[: -len(unit)]) * f
    return float("nan")


def parse_docker(text: str) -> dict[str, tuple[float, float]]:
    """Lines of 'name<TAB>cpu%<TAB>used / limit' -> {"app": (cpu, MB), "vm": (cpu, MB)} for SiteWatch's containers."""
    got = {}
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) != 3 or "sitewatch" not in parts[0].lower():
            continue
        name = parts[0].lower()
        key = "vm" if "victoria" in name else "app" if "app" in name else None
        if key:
            got[key] = (float(parts[1].strip().rstrip("%") or "nan"), mb(parts[2].split("/")[0]))
    return got


async def docker_read() -> dict[str, tuple[float, float]]:
    proc = await asyncio.create_subprocess_exec(
        "docker", "stats", "--no-stream", "--format", "{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    stdout, _ = await proc.communicate()
    return parse_docker(stdout.decode("utf-8", "replace"))


async def docker_loop():
    while not stop.is_set():
        try:
            docker_now.update(await docker_read())
        except Exception:                        # noqa: BLE001 - keep the last reading
            pass
        try:
            await asyncio.wait_for(stop.wait(), 1)
        except asyncio.TimeoutError:
            pass


# ---- the viewers --------------------------------------------------------------------------------------------

def err(name, e):
    key = f"{name}: {type(e).__name__}"
    errors[key] = errors.get(key, 0) + 1
    window_err[0] += 1


async def call(cl, name, path, **params):
    t = time.perf_counter()
    try:
        r = await cl.get(path, params=params)
        r.raise_for_status()
        ms = (time.perf_counter() - t) * 1000
        lat.setdefault(name, []).append(ms)
        window.append((name, ms))
        return r
    except Exception as e:                       # noqa: BLE001
        err(name, e)
        return None


async def history(cl, ids):
    now = time.time()
    await call(cl, "charts", "/api/history/sparklines", ids=ids, **{"from": now - 3600, "to": now})
    await call(cl, "events", "/api/events", **{"from": now - 3600, "min_status": 3, "kinds": "group", "limit": 99})


async def viewer(i, cl, ids):
    await asyncio.sleep(RAMP * i / N)
    started[0] += 1
    for name, path in (("page", "/"), ("meta", "/api/meta"), ("inventory", "/api/inventory"), ("live", "/api/live")):
        await call(cl, name, path)
    await history(cl, ids)

    async def every_minute():
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), 60)
            except asyncio.TimeoutError:
                await history(cl, ids)

    per = asyncio.create_task(every_minute())
    try:
        t = time.perf_counter()
        async with websockets.connect(BASE.replace("http", "ws", 1) + "/ws/live", max_size=None,
                                      open_timeout=30, ping_interval=None) as ws:
            live_open[0] += 1
            try:
                first, last = True, None
                while not stop.is_set():
                    try:
                        raw = await asyncio.wait_for(ws.recv(), 2)
                    except asyncio.TimeoutError:
                        continue
                    got = time.time()
                    if first:
                        snap_ms.append((time.perf_counter() - t) * 1000)
                        first, last = False, got
                        continue
                    m = json.loads(raw)
                    if m.get("type") in ("delta", "hb"):
                        ws_gap.append(got - last)
                        last = got
                    if m.get("type") == "delta":
                        ws_lag.append((got - m["ts"]) * 1000)
            finally:
                live_open[0] -= 1
    except Exception as e:                       # noqa: BLE001
        err("websocket", e)
    await per


# ---- results ------------------------------------------------------------------------------------------------

def pct(xs, q):
    if not xs:
        return float("nan")
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))]


def row(name, xs, unit="ms"):
    if xs:
        out(f"  {name:26s} n={len(xs):6d}   median {pct(xs, .5):8.1f} {unit}   95% {pct(xs, .95):8.1f} {unit}"
            f"   worst {max(xs):8.1f} {unit}")


def num(x, digits=0):
    return "" if x is None or x != x else f"{x:.{digits}f}"


async def main():
    procs = local_server() if server_is_here() else []
    use_docker = not procs and server_is_here() and shutil.which("docker") is not None
    if use_docker:
        try:
            docker_now.update(await docker_read())
        except Exception:                        # noqa: BLE001
            pass
        use_docker = bool(docker_now)
    where = ("docker stats on this PC" if use_docker else "the run.py process on this PC" if procs
             else "not measured from here - run cpu-log.ps1 on the server")

    async with httpx.AsyncClient(base_url=BASE, timeout=30,
                                 limits=httpx.Limits(max_connections=N + 50, max_keepalive_connections=N + 50)) as cl:
        h0 = (await cl.get("/api/health")).json()
        base_age = time.time() - h0["last_tick"]          # normal tick age + the clock offset between the PCs
        inv = (await cl.get("/api/inventory")).json()
        ids = ",".join(g["id"] for tab in inv["tabs"] for g in tab["groups"])
        out(f"SiteWatch load test {time.strftime('%Y-%m-%d %H:%M:%S')} from {socket.gethostname()}")
        out(f"Server {BASE}, SiteWatch {h0.get('version')} ({h0.get('mode')}), {len(ids.split(','))} groups on the Overview")
        out(f"{N} viewers arriving over {RAMP:.0f} s, then {STEADY:.0f} s steady. Server CPU / RAM: {where}.")
        out(f"Log: {STEM.with_suffix('.log')}")
        out(f"CSV: {STEM.with_suffix('.csv')}")
        out()
        out("  time      elapsed  viewers  live  requests  errors  resp 95%  charts 95%  behind   app CPU  app RAM   VM CPU   VM RAM")

        for p in procs:
            p.cpu_percent(None)
        dl = asyncio.create_task(docker_loop()) if use_docker else None
        cpu_app, cpu_vm, ram, health = [], [], [], []
        f = open(STEM.with_suffix(".csv"), "w", encoding="utf-8", newline="")
        w = csv.writer(f)
        w.writerow(COLS)
        t0 = time.time()
        tasks = [asyncio.create_task(viewer(i, cl, ids)) for i in range(N)]
        while time.time() < t0 + RAMP + STEADY:
            await asyncio.sleep(EVERY_S)
            calls, window[:] = list(window), []
            errs, window_err[0] = window_err[0], 0
            t = time.perf_counter()
            behind = hms = None
            try:
                hh = (await cl.get("/api/health")).json()
                hms = (time.perf_counter() - t) * 1000
                behind = max(time.time() - hh["last_tick"] - base_age, 0.0)
                health.append((hms, behind))
            except Exception as e:               # noqa: BLE001
                err("health", e)
            app = vm = (None, None)
            if procs:
                live = [p for p in procs if p.is_running()]
                vmp = [p for p in live[1:] if "victoria" in p.name().lower()]
                app = (live[0].cpu_percent(None) if live and live[0] is procs[0] else None,
                       procs[0].memory_info().rss / 2**20 if procs[0].is_running() else None)
                vm = (sum(p.cpu_percent(None) for p in vmp), sum(p.memory_info().rss for p in vmp) / 2**20) if vmp else (None, None)
            elif use_docker:
                app, vm = docker_now.get("app", (None, None)), docker_now.get("vm", (None, None))
            if app[0] is not None:
                cpu_app.append(app[0])
            if vm[0] is not None:
                cpu_vm.append(vm[0])
            if app[1] is not None:
                ram.append(app[1] + (vm[1] or 0))
            resp95 = pct([ms for _, ms in calls], .95) if calls else None
            ch95 = pct([ms for n, ms in calls if n == "charts"], .95) if any(n == "charts" for n, _ in calls) else None
            now = time.strftime("%H:%M:%S")
            w.writerow([now, round(time.time() - t0), started[0], live_open[0], len(calls), errs, num(resp95),
                        num(ch95), num(behind, 1), num(hms), num(app[0], 1), num(app[1]), num(vm[0], 1), num(vm[1])])
            f.flush()
            d = lambda x, digits=0: num(x, digits) or "-"     # noqa: E731 - a dash where there is no reading
            out(f"  {now}  {time.time() - t0:5.0f} s  {started[0]:7d}  {live_open[0]:4d}  {len(calls):8d}  {errs:6d}"
                f"  {d(resp95):>5s} ms  {d(ch95):>7s} ms  {d(behind, 1):>4s} s"
                f"  {d(app[0]):>6s} %  {d(app[1]):>4s} MB  {d(vm[0]):>5s} %  {d(vm[1]):>4s} MB")
        stop.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        if dl:
            await dl
        f.close()
        await asyncio.sleep(5)
        h1 = (await cl.get("/api/health")).json()

    out()
    out("Results")
    if cpu_app:
        out(f"  Server CPU, app (100 % = one core, the most it can use): average {statistics.mean(cpu_app):.0f} %, "
            f"highest {max(cpu_app):.0f} %")
    if cpu_vm:
        out(f"  Server CPU, VictoriaMetrics: average {statistics.mean(cpu_vm):.0f} %, highest {max(cpu_vm):.0f} %")
    if ram:
        out(f"  Server RAM (app + VictoriaMetrics): highest {max(ram):.0f} MB")
    if not (cpu_app or cpu_vm):
        out("  Server CPU / RAM: not measured from here - see cpu-log.ps1's file from the server.")
    out("  Response times:")
    for name in ("page", "meta", "inventory", "live", "charts", "events"):
        row(name, lat.get(name, []))
    row("live: first snapshot", snap_ms)
    if ws_lag:
        floor = min(ws_lag)                      # the fastest delivery: network + clock offset
        row("live: update delay", [x - floor for x in ws_lag])
    row("live: gap between updates", ws_gap, "s ")
    row("health check", [x[0] for x in health])
    behind = max((x[1] for x in health), default=0.0)
    out(f"  Device checking fell behind by up to {behind:.1f} s (a few seconds is the site's normal rhythm); "
        f"event-loop blocks over 250 ms in the server's last 10 minutes: {h1['stalls_250ms']} (longest {h1['stall_max_ms']} ms)")
    out(f"  History saving after the test: {'OK' if not h1.get('tsdb_error') else h1['tsdb_error']} "
        f"(waiting to be written: {h1.get('tsdb_buffer')})")
    out("  Errors: " + (", ".join(f"{k} x{v}" for k, v in sorted(errors.items())) or "none"))
    LOG.close()


asyncio.run(main())
