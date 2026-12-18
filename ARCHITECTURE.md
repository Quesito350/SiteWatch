# SiteWatch: architecture

Current version: **1.7.1** (2026-12-18). Source: github.com/Quesito350/SiteWatch (public since 0.5.3). Bump `sitewatch/__init__.py` `__version__` and add a `sitewatch/changelog.py` entry with every change. Update this file and REQUIREMENTS.md every version.

## What it is

The dashboard is one Python 3.13 service. It polls the site's devices, works out a health status for every component, and serves a read-only web dashboard. It runs 24/7 in Docker on a site Ubuntu server or Proxmox VM, installed by `deploy/install.sh` (0.5.0). Anyone on the site network opens it in a browser. A signed-in admin can approve updates and set up the morning report. For development it also runs on Windows with simulated devices.

```
devices / Mobius InfluxDB ──► drivers (pollers) ──► Scheduler ──► Pipeline ──► LiveState ──► WebSocket ──► browser
                                                                    │   │
                                                                    │   └──► VictoriaMetrics (numbers, 31 days)
                                                                    └──────► SQLite (status changes, runs)
browser ──► REST /api/... (history charts, availability, path, events) ──► History ──► VictoriaMetrics + SQLite
```

## Decisions (and what was rejected)

- **Custom web app, not Grafana.**
  - Grafana can't do the vehicle path view or the drill-down Casey asked for without plugins, and it adds provisioning work.
  - The numbers are in VictoriaMetrics, which speaks PromQL, so Grafana can be pointed at them later.
- **VictoriaMetrics** single-node for the numbers.
  - `-retentionPeriod=31d` guarantees 30 visible days.
  - It needs little RAM and disk, and accepts Influx line protocol.
  - Rejected:
    - Prometheus: pull-only, and no backfill for the simulator.
    - InfluxDB 3: the query file limit restricts long ranges, and it is easy to confuse with Mobius's own Influx.
    - SQLite for the numbers: around 100M rows per 30 days.
- **SQLite** holds status changes and collector runs, and the feedback (0.9.5).
  - Availability and status strips are exact intervals computed from it.
  - Time when no collector was running counts as Unknown.
- **One process.** The asyncio collector and uvicorn share one loop and the live state stays in memory. Blocking libraries will run in threads (`asyncio.to_thread`).
- **The browser never sends queries.** It asks for a named chart of a component, and the server builds the query from the catalog.
- **No build step, no third-party JavaScript.**
  - Charts are hand-written SVG following the data-viz rules: thin marks, one axis, crosshair tooltip, a table view on every chart, and status colours always paired with an icon and a word.
  - Nothing loads from the internet, because sites are often offline. A test enforces this, and the CSP is `default-src 'self'`.
- **Read-only everywhere.** The dashboard has no control actions. Devices get read-only accounts, and secrets are referenced by name. The admin's only actions concern the tool itself: approving updates, report settings and test sends.
- **The container never controls Docker.** There is no Docker socket in the app container. An approved update is a file dropped in a shared folder; a root systemd unit on the host checks it again, builds the image and switches. The host takes `compose.yaml`, the Dockerfile and its own units only from `/opt/sitewatch` (install.sh), never from an update zip, so an update cannot change mounts or capabilities.
  - Rejected: the Docker socket in the container (root on the host); Watchtower-style auto-updates (no admin approval, needs a registry).
- **Nothing installs without an admin.** The daily check only offers a newer version. Approve, Remind me tomorrow and Skip this version need a signed-in admin (Casey's request).

## Source layout

| Module | Responsibility |
|---|---|
| `sitewatch/__init__.py` | `__version__`, `TOOL_NAME` |
| `__main__.py`, `run.py` | CLI: `dev` (simulator; starts `tools\vm\victoria-metrics*.exe` if present, `-search.latencyOffset=5s`, force-flush on exit), `serve`, `check-inventory`, `import-ipam`, `import-rajant`, `import-devices`, `build-inventory`, `version` |
| `resolve.py` | `AddressBook`: where each device is now (static / last-known / looked up), `find()` by serial → MAC → hostname |
| `importers/protowire.py` | tiny protobuf wire reader/writer (no protobuf library) |
| `importers/rajant_snapshot.py` | BC\|Commander `.mesh` → `RajantNode` (whitelisted tag paths only, see the module docstring) |
| `importers/ipam.py` | IPAM sheet rows (reading starts at the `IP \| Location \| …` header; rows above are skipped) |
| `importers/sheet.py` | `devices.xlsx` (Groups / Devices / Read me, drop-down lists), upserts that keep manual edits |
| `importers/build.py` | import → sheet, and sheet → inventory dict (ids, Mobius vehicle components, backhaul wiring, per-type `*_ref` defaults) |
| `tools/fetch_vm.py` | dev only: VictoriaMetrics v1.154.0 Windows exe with SHA-256 check (refuses the zstd-bug versions) |
| `config.py` | `Settings` (+ `deploy`: `dev` this PC, `docker` install.sh server, `compose` git checkout; `public_url`); `secret(name)` reads env vars, then the server's `secrets.env` (`SITEWATCH_SECRETS`, re-read when it changes), and remembers values; `mask()` removes them (and webhook `sig=` keys) from text 1.5.0: `load_secrets_file(path, skipped)` records each line left out ({line, kind: name / no_equals / empty / repeat / unreadable, name only when typed with spaces (`_shown_name`), guess}) - never a value; `secrets_file_report()` for `web/admin.py` `secrets_file()` (sentences) and `inventory_file()` (the inventory's "generated ... from ..." line, the VCU settings count), both in `GET /api/admin/status`. |
| `state.py` | small JSON files in `<data>/state/` (atomic writes, retried a moment while Windows holds the file) for settings, update and report state, so they survive restarts even when SQLite is in memory |
| `positions.py` | every Mobius vehicle's last position and link (0.9.3, the map), kept in `<data>/state/positions.json`; 0.9.5: its heading (saved) and its trail of the last 2 minutes (memory only) |
| `httpclient.py` | every HTTP client the server makes (0.9.6): one shared TLS context (certifi), so a client costs ~0.1 ms instead of ~200 ms of blocking certificate loading |
| `stalls.py` | the event loop's stall meter (0.9.6): a 100 ms sleep that wakes late = the loop was blocked; `METER.blocked(t0, t1)` (incl. a stall still ending), `summary()` for health / the problem report / Admin, `slow_steps(minutes)` (asyncio debug + `slow_callback_duration` 0.25 s, off by itself) |
| `mobius_vehicles.py` | vehicles straight from Mobius (0.9.7): every Mobius vehicle heard from in 7 days, not the simulator's, not matched to a devices.xlsx vehicle (by name, or by IP = one of its device addresses), becomes entries in added.json's shape (group `mobius-<slug>`: VCU, GNSS, an optional `Vehicle IP` host) merged by `found.load_site_inventory`; matched vehicles get the Mobius name, VCU / GNSS when missing and their Mobius IP; kept in `state/mobius_vehicles.json`; Events lines once (`told`). 1.3.0: `SAFETY` (the newest VCU's `allstop_on` / `allstop_ip` / `estop_ip` from `fleet.settings`) → the group fields `allstop` (address or "off") / `estop_base` (`found.GROUP_FIELDS`, `Group`, `public_tree`), an optional `<gid>-estop` device (type `estop`) for an address no device has (one per address), and an `allstop-<ip>` Control Room card (type `allstop`) for a broker no device has - `_safety_entries()`; `apply_removed()` still runs last 1.5.0: `stop_mode()` - the VCU's All-Stop on → `allstop` (the broker) only, off → `estop_base` + the E-Stop base device only, unknown → the base E-stop, else the broker ("off" is no longer written); `same_brokers()` (runtime, every 60 s): a card made here whose `allstop_ids` match another All-Stop card's folds into it (`brokers` in mobius_vehicles.json: address → {main, since}; main = a card of the site's, else the address more VCUs use), a second address with `different` ≥ 2 is split off; `entries()` makes no card for a folded address and gives `also_at` (main address → [{host, vehicles}]) for `found.apply_also_at()`; `broker_cards` (made here) for `Pipeline.auto_broker`. 1.6.0: `find_rios()` (runtime every 60 s; `_rios_from_allstop` on a site without Mobius): a client of kind estop whose id or user names rio / groov on an All-Stop card's list → `rios` in mobius_vehicles.json (address → {group, group_name, tab, kind, name, first, last}; none when a device has that address; dropped after KEEP_S unseen), one Events line; `entries()` adds a `groov_rio` component `rio-<address>` in that broker card's group. |
| `mobius_clients.py` | every Mobius client PC (0.9.6): newest values and last seen per PC name, connected = seen in 5 min, dropped after 24 h, matched to client desks; memory only |
| `feedback.py` | the Feedback button (0.9.5): kinds and statuses, `clean()` (limits, `config.mask()`), the per-address `RateLimit` (memory only), the morning report's line |
| `site_settings.py` | the admin page's settings (report time, channels, recipients, Graph / SMTP host, dashboard URL, update check time) with validation; nothing secret |
| `auth.py` | admin password (scrypt hash in `secrets.env`), in-memory sessions, sign-in throttling |
| `daily.py` | once-a-day jobs at a site-local HH:MM: DST-safe, catch-up after downtime, "done" decided by the owner's saved state |
| `github.py` | GitHub Releases client ported from the Router Config Tool's `updater.py` (redirects followed without the token, `.sha256` required) |
| `updates.py` | `UpdateManager`: the scheduled check (`update_every`: 1h / 6h / 1d / 1w / off, `next_check`), banner decisions, approve / remind / skip, automatic installs (`update_install` = auto, `AUTO_TRIES` per version), download or upload + `verify_release_zip`, the request file for the host (a zip on a site server, an image version for the test PC's updater), results back from it |
| `report.py`, `notify.py` | the morning report (build, text / HTML / Teams card) and `ReportService` (Teams webhook, Graph, SMTP; retries; per-day, per-channel state) |
| `web/admin.py` | `/api/admin/*`: sign-in, update actions, upload, settings, test report 1.7.0: `GET /log?range=` 1h / 24h / all - Download the logs (a zip, `problem_report.logs_head` on the loop + `logs_zip` in a thread), `POST /reads-detail {minutes 0-30}` (Log every check), `status.reads` |
| `deploy/` | `install.sh`, `compose.yaml`, `Dockerfile`, `sw_updater.py` (host updater, root, stdlib), the systemd units, `compose-updater.ps1` (the test PC's updater, 1.0.0), `requirements.lock`, `HOST_VERSION`, `HARDWARE_TEST.md`, `WINDOWS_TEST.md`; `Dockerfile.dev` (+ `.dockerignore`) for the developer install |
| `compose.yaml`, `.env.example` (top level) | the developer / test install from a git checkout (`docker compose up -d --build`, 0.5.2) |
| `tools/fetch_wheels.py`, `tools/fetch_images.py` | the Linux wheels for the image (`deploy/wheels`, zip only) and the Docker images for an offline server (`fetch_image` from the All-Stop Deploy Tool) |
| `catalog.py` | **one place per device type**: metric names and units, card headline metrics, chart specs, poll interval, typical solar load |
| `inventory.py` | pydantic models for `inventory.yaml`; groups (vehicle / location / station) holding components; default `depends_on`; schedules; `missing_secrets()` (names only) |
| `model.py` | `Status` (OK 0 < Unknown 1 < Offline 2 < Warning 3 < Critical 4), `Metric`, `CompResult` |
| `rules.py` + `rules_default.yaml` | thresholds (`warn/crit`, `low_warn/low_crit`, `enum`, `zero`, `for`), 5 % hysteresis, reasons text (a state metric's `Metric.note` follows its label, 1.1.0) |
| `link_quality.py` | 1.1.0: Tachyon link quality from Casey's table - `derive()` adds `tachyon_link_quality` (4 Excellent ... 1 Near drop, the worst of RSSI / SNR / MCS, with a note naming the value) in `Pipeline.ingest`; `public()` gives the browser the bands (`/api/meta` `link_quality`) |
| `pipeline.py` | per batch: raw status → escalation / suppression / staleness / caps → roll-up component → group → tab → SQLite changes → metric points (1.2.0: a component in `unchecked` - not mapped, no login, no ping - doesn't colour its group while another of the group is checked) 1.6.0: `WATCH_INFO` + `link_in_use`; `_link()` for router types (a full read without a route drops the link keys); `_rio_broker()` - a groov RIO's `groov_broker_connected` from the All-Stop cards' `allstop_clients` by address (none while no list is read) + info `broker` / `broker_card`; `allstop_changes` taken off the result and written by `_stop_events()` (not for a copy card; the card's name with two or more cards); `scan_extra` (runtime: the Admin networks to scan). |
| `scheduler.py` | poll loop: due pollers each second, one pipeline batch per tick, sweep every 10 s, run heartbeat every 30 s; `SimPoller` 1.7.0: after each batch `READS.checks(results, poller_of)`; `_poll` sets each result's `duration_ms` (the poller's time) when the reader gave none |
| `tsdb.py` | `VictoriaTSDB` (buffered line-protocol writes, `query_range` / `aggregate`) and `MemoryTSDB` (same semantics) 1.7.0: `query_range_many(name, comps)` (one `comp=~"…"` query for them all, ids `re.escape`d, the first series per comp; Memory loops `query_range`); VictoriaTSDB has two clients - `writer` (2 connections, saving only) and `client` (QUERIES_AT_ONCE + 2) - and `_queries` (a semaphore of QUERIES_AT_ONCE = 8 around every query); `_pool()` counts PoolTimeouts per client and after STUCK_AFTER (2) in a row builds that client again (the old one closed in the background, 5 s at most; `rebuilt`); `failing_since` (the first failed write while saving keeps failing), `queries` / `slowest_query_ms` (reset by the read log's minute line) |
| `events.py` | SQLite `runs`, `status_changes`, `meta`, `feedback` (0.9.5, never pruned); `intervals()`, `availability()`, `events()`, collector-gap overlay 1.7.0: `changed` (a counter bumped by every write and prune - part of the shared answers' keys) |
| `history.py` | chart queries from catalog `ChartSpec`s (step = range/600 rounded, min = poll interval; peak band; daily bars in site time), card sparklines, the vehicle path and its history (availability + p95 per link) 1.7.0: `sparklines()` groups the groups by headline metric and asks `query_range_many` once per metric (SPARK_POINTS 72) |
| `runtime.py` | wires everything: chooses the store, starts backfill + scheduler (sim) or the collector (live), housekeeping 1.7.0: `shared` (web/shared.py); `READS.configure()` at start, `set_inventory()` on a swap, `tick()` in housekeeping; `_history_note()` - saving failed for HISTORY_FAIL_S (300 s): an Info note (HISTORY_NOTE) + a system event (kind `server`, level 4), and one more when it is saved again; health `tsdb_failing_s` (`ok` unchanged, so a VictoriaMetrics restart during an update doesn't roll it back) |
| `sim/noise.py`, `sim/world.py`, `sim/backfill.py` | deterministic simulator and the 30-day fast-forward through the real pipeline |
| `web/app.py`, `web/api.py`, `web/ws.py` | FastAPI app, REST endpoints, WebSocket (snapshot, then 1 s deltas) 1.7.0: app - the files also under `/static/<asset_tag>/` (the version; `dev`: version-start time) with `Cache-Control: public, max-age=31536000, immutable`, `index.html` served with that address (`index_html`, no-store), `/static/...` kept (no-cache); `SecurityHeaders`, a plain ASGI middleware, replaces BaseHTTPMiddleware (same CSP / nosniff / no-referrer). api - `r.shared.get()` on sparklines (key: groups + window rounded to its step, kept one step), charts (comp, charts, window rounded to its step, at least 10 s), status strips / availability / path with a range / events (`_share_window`: 10 s rounding, keyed with `events.changed`), firmware (by pipeline version) and vcu-settings (10 s). ws - `LiveTexts`: the snapshot per (pipeline version, backfill %) and each delta per starting version built and dumped once, `send_text` to every viewer |
| `web/shared.py` | 1.7.0: `Shared.get(key, ttl, build)` - one answer for everyone asking the same: kept `ttl` seconds; while it is built the same key waits for it (single flight, the build its own task so a viewer leaving cancels only its own wait); an error isn't kept; MAX_ITEMS 500; `round_range()` |
| `readlog.py` | 1.7.0: `READS` - `data/logs/reads.log` (10 MB x 10, `RotatingFileHandler`, logger `sitewatch.reads`, not propagated): `checks()` per batch - a CHECK line per device when its (reachable, error, status, WATCH_INFO + READ_NOTES) changes, a full line every FULL_EVERY_S (600 s), every check while `detail(minutes ≤ 30, by)` is on; `how_read()` (the reader's label or HOW_BY_CLASS, "ping + ..."); `source()` / `count()` for shared sources (All-Stop MQTT link changes and RUN / STOP changes, a per-minute count by sender; `influx_query()` - FROM tables, rows, newest age, never values or WHERE values; each query only in detail mode; `source_error()` - an error when it starts or changes, then every FULL_EVERY_S, `source_ok()` once when it answers again), `tick()` the per-minute summaries + a VictoriaMetrics line (the store kept from the runtime's call); every line one line, through `config.mask()`, info / metric keys matching NEVER_KEYS (lat / lon, user / login / account / mail / person / operator, allstop_ids) left out; `text(since)` reads the files back by time; `devices_csv()` |
| `web/static/` | `index.html`, `css/app.css`, `js/app.js` (routing, header, drawer, modals), `js/views/*` (incl. `home.js` - the Overview, `map.js`, `mobius.js`), `js/widgets/*` (chart, path, small, `slippy.js` map), `js/problem.js` (Report a problem, caught page errors), `js/feedback.js` (the Feedback button, 0.9.5), `js/quiet.js` (Live's gone-quiet rule), `js/toasts.js` (problems now - the Errors button's count and drawer - and toasts for new ones, 0.9.9), `js/view.js` (1.2.0: Choose what to show - the groups this browser's Overview leaves out, `sw_view`; the Overview's panels and map, `problemRows()` and so the toasts and the Errors list follow it) 1.6.0: `js/link.js` (`vehicleNetwork`, `linkInUse`, `accessNow`, `refreshAccess`: the access hop follows the router's link in use; `path.js` and `miniPath` refresh it on each update), `js/allstop.js` `runState` / `runColour` / `inService` / `runPill` (the All-Stop card's pill, the vehicle's All-Stop line, the bubble: green Unapplied, red otherwise, red when in service but not connected), `views/firmware.js`; the device header leaves out info that is a list or table. |
| `drivers/reach.py` | live mode: ping (unprivileged ICMP socket on Linux, `IcmpSendEcho` on Windows) and TCP port checks; 0.9.6: a reply or connect timed while the loop was blocked (`stalls.METER`) gets no time (`None`), still counts as an answer |
| `drivers/snmp.py`, `snmp_profiles.py` | SNMP v2c / v3 (USM: SHA1 auth, AES-128 privacy) client; what each type is asked for, incl. the Rajant / Tachyon vendor values; 1.4.0: `_router` (vehicle routers: make / model from sysDescr, CPU, RAM, WAN traffic, MikroTik temperature and voltage) 1.6.0: one `firmware` info key - `_firmware()`: a Rajant's version + model from sysDescr (`rajant_firmware()`: the last "x.y.z MODEL-..." pair), a MikroTik LTE modem's RouterOS, Sierra `aleos_version` → "ALEOS x", an OpenWrt release; routers "RouterOS x" / "WeOS x" as `firmware` (was `software`) + MikroTik `routerboot` (mtxrFirmwareVersion / UpgradeVersion: "... can be installed"); `default_route()` - the IPv4 default route from inetCidrRouteTable, else ipCidrRouteTable, else ipRouteTable (lowest metric) → info `wan_gateway`, `wan_route_if`, `wan_address` (ipAddrTable address/prefix of that ifIndex). |
| `drivers/cellular.py`, `alms.py` | cell modems: the reader by model; Sierra ALEOS / MikroTik LTE / OpenWrt (snmpd extend) over SNMP; Sierra XR80 / XR90 from ALMS 1.6.0: ALMS `applications` → `firmware_of()` (the application naming firmware / ALEOS / AirLink OS: its revision) → info `firmware`. |
| `drivers/starlink.py` | the dish's gRPC-Web status call through the router's NAT, decoded with `importers/protowire.py` 1.6.0: the dish software is info `firmware` (was `dish_software`). |
| `drivers/allstop.py` | 1.1.0: the All-Stop broker (type `allstop`): its EMQX REST API with an API key (`ALLSTOP_EMQX_KEY` / `_SECRET`, Basic auth, read-only GETs) - `/api/v5/clients` (paged) and `/api/v5/metrics?aggregate=true`; clients sorted into vehicles (by an address of the vehicle or its name / Mobius asset in the client id), base e-stops, Ignition, others; `allstop_api_ok` (zero: critical, 1 min), counts, messages a minute; info `allstop_vehicles` / `allstop_clients`; `Pipeline._allstop_events` writes connect / drop-off Events. 1.3.0: `missing()` is empty - Ignition's `GET :<gateway_port 8088>/data/status/trial` (no login; `NoneInDemo` = licensed) is read every time → `allstop_ignition_license` 2 / 1 / 0 (enum ok / warning / critical, the time left as the note) + info `license_ignition`; with the key, EMQX `GET /api/v5/license` → `allstop_emqx_license_days` (low_warn 30, low_crit 0; 404 = open-source, none) + `license_emqx`; no key → `allstop_note` and `key_missing()` (still listed as not set up in `drivers/__init__`) 1.5.0: `fingerprint()` (12-character sha1 of each client's id + exact `connected_at`, at most 500) as info `allstop_ids` (pipeline `SERVER_ONLY`: never sent to the browser) and `same_server()` (one shared entry); the comp's `also_at` (`set_also()` when the inventory is built again) is read every `ALSO_EVERY_S` (600 s, page 1, 100 rows, the same key) → info `allstop_also` [{host, vehicles, same, checked, down_since, different, error}]; the no-key note says the file is read again within a minute. 1.6.0: RUN / STOP over MQTT - `watch()` (every read; started again when the login, host or port changed) keeps one `mqtt.Subscriber` to `asi/stop_cmd` with `ALLSTOP_MQTT_USER` / `_PASSWORD` (or `mqtt_user_ref` / `mqtt_password_ref`; `mqtt_port` 1883); `StopState` takes every message (command, sender, `offset_ms` = this clock - timeStamp) and `report()` gives `allstop_state` 0 Unapplied / 1 APPLIED / 2 FAIL / 3 No RUN (`RUN_GAP_S` 5 s; no metric while not read; rules enum 0/1 ok, 2/3 critical, for 10 s) + info `allstop_state` (text), `allstop_run` {state, since, last_at, sender, offset_ms, messages, other_messages, connected, connected_since, why} and `allstop_changes` [(ts, text, level)] (drained each poll) through `live()` (the DevicePoller overlay); `close()` (Scheduler prune / `close_all` on stop); `set_host()` (runtime.swap_inventory); clients `sitewatch-*` → kind `sitewatch`, left out of `allstop_clients`. |
| `drivers/mqtt.py` | 1.6.0: a minimal MQTT 3.1.1 subscriber (stdlib): `packet()` refuses every type but CONNECT / SUBSCRIBE / PINGREQ / DISCONNECT (never PUBLISH); `client_id()` "sitewatch-<server, 8>-<4 hex>" (23 at most, new each start); clean session, no will, QoS 0, keep-alive 30 s (a `_ping` task; nothing heard for 1.5x ends the session); `Subscriber.run()` connects again after 5 s doubling to 5 min, a refused login or subscription (`Refused`) waits at least 60 s; `on_state(why, up)` on SUBACK and on each drop; a packet over 64 KiB ends the session. |
| `drivers/groov.py` | 1.6.0: the groov RIO (type `groov_rio`, the All-Stop's base E-stop box): GETs over HTTPS, the RIO's own certificate not checked (`_tls()`, built once); the unprotected health check → `groov_manage_ok` (zero: critical, 1 min; no answer = 0, not a failed read); with `GROOV_RIO_API_KEY` (or `api_key_ref`; header `apiKey`, never in info) io/local/info → `firmware` / `model` when given, module 0's channel names and each named channel's digital state → info `channel_states` {name: bool} and `channels` ("STOP1 off · RUN1 on · LED1 on"); no key → a note. The broker connection comes from `Pipeline._rio_broker`. |
| `vehicle_link.py` | 1.6.0: `name_link()` names a vehicle's link from its router's `wan_gateway` / `wan_address`: a link device of that vehicle (rajant / celona_ap / cell_modem / starlink) at the gateway, else inside the WAN subnet (not at the router's own addresses); a gateway inside `site_networks()` (the /24 around each device outside the vehicles, `discovery.ranges`, the Admin networks to scan) → its Access (rajant / celona), else rajant when it has one, else "site"; else its only Starlink / cell modem; else "other" ("WAN <if> via <gw>") → info `link_in_use`, `link_net`, `link_how`, `link_device` on the router (`Pipeline._link`; `link_in_use` is in `WATCH_INFO`, label in `events.INFO_LABEL`). |
| `firmware.py` | 1.6.0: `table(inv, state, unchecked)` for `GET /api/firmware`: per type in `TYPES` each `firmware` value with its devices (newest first, `version_key()`) and the devices without one with why (`_why_not`: not set up, the read error, not answering, its reader gives none); shown by `js/views/firmware.js` on the Infrastructure tab. |
| `drivers/vcu_settings.py` | 1.3.0: `VcuSettings` - each VCU's settings from the Mobius map's `vcu_setting` values (`{measurement, field, key_tag, keys}`; devices.xlsx Setting column `<tag> = <name>[, <name>]`): every `EVERY_S` (600 s, from `MobiusPoller.poll`) the key tag's values (`SHOW TAG VALUES`, hourly), then `SELECT <fields> WHERE (<tag> = <key> OR ...) AND time > now() - 7d GROUP BY * ORDER BY time DESC LIMIT 1` - one VCU = one series' tags but the key tag. `matches()` takes the whole key or its end after "/" or "."; `NEVER` / `safe()` drops any user / pass / secret / token / credential / key / login name whatever the map says. `clashes()` (simulators left out, DKS 0 none) → `notes()` → `MobiusPoller._settings_metrics()` (`vcu_subsystem_dup` / `vcu_dks_dup` / `vcu_name_dup`, info `Subsystem_ID` / `DKS`); `_tell()` / `take_lines()` → Events (`runtime._vehicles_from_mobius`); `public()` → `GET /api/vcu-settings` (the Vehicles page's panel, `js/views/vcusettings.js`); `counts()` → the problem report 1.5.0: a subsystem-ID / DKS clash whose VCUs all name one base E-stop gets `same_base` and the "probably one vehicle under two Mobius names" text. |
| `drivers/celona.py` | 1.4.0: the Celona Orchestrator (`CelonaApi`: `X-API-Key` from `CELONA_API_KEY`, `customer_id`; one fetch a minute shared by every reader, under a lock). `allowed()` lets only `/v1/api/cfgm/enodebs` and `/v1/api/cfgm/pses/<cluster>/nodes` out - refused before sending, so the device list (IMSI / ICCID / IMEI) is never asked. `_ap()` / `_node()` keep whitelisted fields only (`map_lat` / `map_long` → `pos`, 0,0 = none). `ap_values()`: `celona_ap_state` (4 Up / 5 Down, its note the Orchestrator's reason), `celona_ues`; while Up `celona_radios_down`, `celona_sas_ok`, `celona_ptp_ok` (PTP time source only), `uptime_s`. `edge_values()`: state, APs up / all, CPU, memory. `CelonaReader` (an AP by serial, else by address; Orchestrator not reached → `NothingToRead`), `CelonaCloudReader` (the Orchestrator card: a non-quiet error) |
| `celona_cells.py` | 1.4.0: `CelonaCells` - the APs and Edges from the Orchestrator onto the dashboard, kept in `<data>/state/celona.json`; `entries(raw)` for `found.load_site_inventory` (after Mobius): an AP matched by serial (any device) or a `celona_ap` at its address is linked (its group gets `lat` / `lon` when it has none), otherwise a `celona-<serial>` group of kind `cell` with a `celona_ap`; each Edge a `celona_edge` in the group holding `celona_cloud` (else a "Celona" control group). One Events line per added / linked / removed AP or Edge (`told`). Refreshed by `runtime._cells_from_celona()` every 60 s (first after 5 s) |
| `drivers/netmaker.py` | WireGuard tunnels from the Netmaker gateway's REST API (GET only); the gateway card |
| `drivers/mobius_explore.py` | everything else in the Mobius InfluxDB, sorted onto the groups (never a status) |
| `drivers/modbus.py`, `victron.py` | Modbus TCP client; the Cerbo GX registers (Victron's register list rev 3.81); 1.4.0: `find_chargers()` (register 775 per unit, unit 100 skipped), several chargers read and summed |
| `drivers/influx.py`, `mobius.py`, `mobius_map.py` | InfluxDB client (InfluxQL: 1.x, 3.x through its 1.x API) + `probe-influx`; the Mobius reader and its map (devices.xlsx "Mobius map" → `mobius.map`) |
| `drivers/readers.py`, `device.py`, `drivers/__init__.py` | the per-device readers; one poller per device (ping + ports + reader); `live_pollers`. 1.2.0: `reads_site_db()` / `site_mobius_server()` - the site's own Mobius server and InfluxDB (at the InfluxDB URL's address, else the inventory's first) read `influx_url`, another one its own `<host>:8086` with its database looked up; another Mobius server whose InfluxDB fails raises `NothingToRead` (a note in `info.reader`, never `read_ok` 0); the Control Room's clients list and `/api/meta` `mobius_main` come from the site's server 1.6.0: `reader_for` → `GroovReader`; `DevicePoller` adds the reader's `live()` to every reachable result and `close()`s it (Scheduler `_close` on prune, `close_all` on stop). 1.7.1: `DevicePoller.outcome` - the last read's outcome, good `(metrics, info)` or the `ReadError`, applied to every check until the next read (before, only a good read was kept, so the checks between failed reads carried no `read_ok` and the status flipped OK / Warning); a cloud-only device repeats its reader's own error (not "no answer") and a quiet note stays Unknown between reads. |
| `maptiles.py`, `problem_report.py`, `logbuffer.py` | map backgrounds and their CSP origin; the problem-report zip; the last 2000 log lines in memory, and (0.10.0) `data/logs/sitewatch.log` (2 MB x 3) for Admin → Download the log 1.7.0: `summary_lines()` (report.txt and about.txt), the report adds `reads.log` (READS_HOURS = 2, read in a thread by the caller) and `devices-now.csv`; `logs_head()` / `logs_zip()` for Download the logs (sitewatch.log, reads.log for LOG_RANGES, devices-now.csv, about.txt) |
| `drivers/snmp_walk.py` | a device's All SNMP values (0.11.0): on demand, Rajant / Tachyon / switch only - system, interfaces (+ ifXTable), PoE, entity sensors, the entity table and the vendor subtree; 5,000 values / 90 s at most, one read at a time, kept 5 min, an address every 30 s; names from a built-in table (numbers and our names only); SIM-like text hidden, secrets masked |
| `problem_ticket.py` | Report a problem for anyone (0.10.0): `ReportStore` keeps each report's zip in `data/reports/` (30 days, 50 at most); the ticket for the Network Change Requests page (copied, pasted there) - `sw=` + base64url JSON (v, from, title, type, site, priority, description, justification, devices, log, swReport, swVersion, swSite) - with a masked error-log excerpt (8 KB at most: version, health, stalls, notes, the page's errors, the last 60 warning / error lines) |
| `discovery.py` | the discovery scan: ranges and limits, probes (ping, TCP, InfluxDB `/ping`, NTRIP, Modbus, NetBIOS, SNMP), matching 1.5.0: `Ports.allstop` 18083 in the identify step; `_emqx()` - `GET /status` (no login) naming emqx → role `allstop` ("All-Stop broker (EMQX)"). 1.6.0: `Ports.groov` 443: `_groov()` - the health check answers 200 and io/local/info asks for a login (401 / 403) → role `groov_rio` ("groov RIO"); `_same_kind` pairs a base E-stop (`estop`) with it. |
| `found.py` | the scan on the server: review list (incl. the other hosts with their open ports, 1.0.0), following moved devices, Add (hot-add; a host that blocks ping gets TCP checks), one address, the files in `/data/state`; 1.2.0: `removed.json` - devices and cards an admin removed (`remove_node()` / `put_back()`, `POST /api/admin/remove/{id}` / `put-back/{id}`), left out by `apply_removed()` last in `load_site_inventory()` (after the scan-added and Mobius vehicles), so a rebuilt inventory keeps them out |

## Status rules (pipeline)

1. **Raw status per component.**
   - Metrics go through the rules: the worst level wins, and a `zero: offline` rule overrides everything (the device is absent).
   - A failed poll keeps the previous status. After `offline_after_polls` (3) failures in a row the status is **Offline**.
2. **Effective status**, applied in this order:
   1. Stale (no poll for 4 intervals) → **Unknown**.
   2. The component is down and its `depends_on` upstream is down **or its last check failed** → **Unknown, "Unreachable via X"**, where X is the *first* failed device up the chain (e.g. "Trailer 1846 · Tachyon 2"). It is marked suppressed, so it is left out of alarms and the default event list. A group whose devices are all hidden this way takes that reason too.
      - "Last check failed" matters because devices are polled at different rates (a Rajant every 10 s, a Tachyon every 30 s). Without it, a downstream device could be declared Offline before the failed device in front of it.
      - **Parent re-check:** in the scheduler, a failed poll makes the device's `depends_on` due at once (at most every 5 s). The real failure is then confirmed in the same few seconds.
   3. Offline in a group whose `offline_severity` is `critical` (infrastructure, server), or inside its `expected_online` schedule → **Critical "Offline - …"**.
   4. `critical: false` caps the status at Warning.
3. **Roll-up:**
   - group = worst component;
   - tab = worst group, ignoring Offline groups (a parked truck doesn't colour the tab);
   - an Offline group's reason is "Offline - last seen HH:MM".
4. **Default dependencies:**
   - vehicle: router → radio; VCU/GNSS/VAI → router (or radio);
   - location: every device → the `uplink: true` device or the first Rajant;
   - server: NTRIP → Mobius service.
   - `depends_on` may point into another group, and cycles are rejected.
5. **Backhaul wiring** (by `build-inventory --backhaul`, recorded as `defaults.backhaul`):
   - **`redundant`** (default; **Mendon**, confirmed by Casey on 2026-10-15). Management traffic reaches each trailer over **both** the 60 GHz Tachyon links and the Rajant mesh, so no trailer depends on another.
     - Everything on a trailer depends on its **switch**, which powers the radios over PoE. The switch has no upstream: either backhaul reaches it.
     - A location with a switch gets this wiring by default.
     - Effects:
       - A dark trailer is one Critical alarm on its switch, with the group reason "No device at Trailer 1846 answers - power, or both backhauls down". Its other devices show "Unreachable via Switch".
       - A 60 GHz link that is down while its radios answer is a **Warning** on both ends ("60 GHz link COW-T46 down"; `tachyon_link_up: {zero: warning}`): redundancy lost, trailer still on the mesh.
       - A trailer whose Tachyon parent is dark only gets that link Warning. It stays monitored over its Rajant.
       - A trailer Rajant that is down stays **Critical**: it is a real device failure, and vehicles lose that mesh node.
   - **`tachyon`** (for sites where the 60 GHz links are the only path):
     - the trailer's **slave** Tachyon is its uplink and depends on the **master** at the far end of the same `link`;
     - switch → uplink; everything else → switch;
     - downstream trailers show "Unreachable via Trailer 1846 · Tachyon 2". Set `tachyon_link_up` back to `zero: critical` in the site's `rules.yaml` for such a site.
   - Mendon's 60 GHz tree is COW → T46 → T49 → T50 and COW → T47 → T48.
6. **Install signal:** a Tachyon with `install_rssi` gets per-device RSSI limits of install − 6 dB (warning) and install − 12 dB (critical).
7. **Availability** = (OK + Warning) ÷ (OK + Warning + Critical). Unknown and Offline (not in service) are excluded.

## Addressing: static now, DHCP later

IT already runs DHCP (Ubiquiti) without reservations. Tremonton's Rajants are on DHCP. The goal is a dynamic network.

- **Identity:** each component can carry `serial`, `mac` (normalised) and `hostname`. Duplicates and bad MACs are errors.
- **`address: dhcp`** marks a device whose IP can change. `host` is then only the last-known address. A DHCP device must have a serial, MAC or hostname, or it is an error.
- **History** is stored by component id, never by IP, so it carries on across address changes.
- **Events:** drivers (and the simulator) report the address they reached in `info.address`. A change becomes an `info_changes` event: "Address 10.200.4.81 → 10.200.4.97". Firmware changes are recorded the same way.
- **The discovery scan (0.9.0, below)** re-finds devices by serial / MAC / name and follows them.
- **Lookups (later):** `resolve.AddressBook` could also be fed by the UniFi client list (IT's DHCP), MikroTik DHCP leases / ARP, the Rajant mesh ARP table over SNMP (IP-MIB `ipNetToPhysicalTable`), passive MNDP (router identity = vehicle name) and DNS. Rule: confirm the device's identity (serial / identity / sysName) before trusting a looked-up address.
- **Simulator:** DHCP devices move to a new lease every few days and always after an injected outage.

## Site data

Real site files never go in git or a release zip; `.gitignore` and `release.py` both block them.

- **Location:** `..\sites\devices.xlsx` (all sites, `Site` column), `..\sites\<site>\inventory.yaml`, and `..\sites\extra-devices.csv` (Mobius server, InfluxDB, NTRIP, GNSS base for Mendon).
- **The Sites sheet** (0.5.3) holds what used to be in the code: each site's name, time zone, GPS, Mobius InfluxDB URL and vehicle tag, `Subnets` (a Rajant whose address is in another site's subnets is put on that site) and `Infrastructure subnet` (an unnamed Rajant there is a tower). No real address or location is in the source any more; a test only allows made-up private ranges.
- **Sources:**
  - the site's IPAM workbook
  - the newest BC|Commander snapshot (`.mesh`)
- **What is never read:**
  - the IPAM sheet's login rows
  - the snapshot's security, AP, SNMP, SSH, SSL, modem and imkey fields, and the JVM environment
- **Tests** use synthetic files with planted fake secrets, and check that those never come out.

## Source control and releases

- Git lives in this source folder, with `origin` = `Quesito350/SiteWatch`, branch `main`.
- **Public since 0.5.3**, as a fresh repository whose history starts at 0.5.3. Versions 0.4.0-0.5.2 (their history and release zips held real site addresses) stay in the private `Quesito350/SiteWatch-archive`. Nothing from a real site goes in: site data lives in `..\sites`, and `test_no_real_site_addresses` only allows made-up private ranges.
- One commit plus one annotated tag `v<version>` per version. No feature branches.
- `build.bat` runs the tests and `release.py --publish`, which:
  - zips the source
  - writes `.sha256`
  - runs the secret check over every file git would commit
  - commits, tags and pushes
  - runs `gh release create` with the zip + `.sha256` and the changelog entry as notes
- Use `build.bat nopublish` to build without publishing.
- Since 0.5.0:
  - `build.bat` first makes sure `deploy/wheels` matches `deploy/requirements.lock` (`tools/fetch_wheels.py`). The zip carries the wheels (about 5 MB); git does not.
  - The `.sha256` is written with LF line endings, for `sha256sum -c` on the server.
  - `.gitattributes` keeps the server files LF.
- It uses the PC's `gh` sign-in. No token is stored in the repo or the zip.

## Site server (Docker, 0.5.0)

```
/opt/sitewatch/            root-owned; written by install.sh (and .env by the host updater)
  compose.yaml  Dockerfile  HOST_VERSION   the server's own copies - never taken from an update zip
  .env                       SW_VERSION, SW_PREVIOUS (rollback), SW_MODE, SW_PORT, SW_SUBNET, SW_PUBLIC_URL; no secrets
  secrets/secrets.env        10001:10001, mode 600 in a 700 folder; KEY=VALUE read by the app itself
  site/inventory.yaml        (+ optional rules.yaml)
  bin/sw_updater.py          host updater (root, standard library, Python 3.10+)
  releases/<ver>/            unpacked releases; current and previous kept
/var/lib/sitewatch/updates/  the ONLY folder shared with the container (owned 10001, flat)
/etc/systemd/system/sitewatch-updater.{path,service}
```

- **compose project `sitewatch`:**
  - `app`: `sitewatch-app:${SW_VERSION}` (built on the server, `pull_policy: never`) on `:8080`. It runs as user 10001 with `cap_drop: [ALL]`, `no-new-privileges`, a read-only root filesystem and `ping_group_range` (unprivileged ICMP for 0.6.0). Volumes: `appdata:/data` (SQLite, state, backups) and the updates folder. `./site` and `./secrets` are mounted read-only.
  - `victoriametrics` v1.154.0: `-retentionPeriod=31d`, volume `vmdata`. It is published on `127.0.0.1:8428` only and runs with `cap_drop: [ALL]`.
  - Network `sw` uses subnet `172.29.250.0/24` (`SW_SUBNET`). `check-inventory` warns about a device inside it or inside 172.17/16.
  - Both services use `restart: unless-stopped` and json-file log rotation. Both start together after a reboot: on the server the app never falls back to in-memory history, and VictoriaMetrics writes are buffered until it answers.
- **Offline build:**
  - The base image `python:3.13-slim-trixie` and VictoriaMetrics come from `tools/fetch_images.py`: registry API on the PC, `docker load` tars with `SHA256SUMS`.
  - The Python packages come from `deploy/wheels` (in the zip; `tools/fetch_wheels.py`). They are installed with `pip --no-index --require-hashes -r deploy/requirements.lock`; the lock is in git.
  - `docker build --network none` uses the host Dockerfile. If the builder refuses (offline BuildKit), the same steps run in a plain container and are saved with `docker commit`.
- **`install.sh`:**
  1. Preflight: root, x86_64, Docker + compose v2, python3 ≥ 3.10, systemd, free port, subnet overlap, userns-remap.
  2. Makes sure a host account with the app's id 10001 exists: a locked `sitewatch` system account with no login and no home, the same as in the image. Ubuntu 25.10 and 26.04 ship the Rust coreutils, whose `install -o` and `chown` refuse a bare id nobody owns ("invalid user: '10001'"; added in 0.5.1). Then it writes the folders and the server files; old ones are kept as `.bak-<date>`.
  3. Enables `sitewatch-updater.path`.
  4. Loads and checks the images.
  5. Asks for the secrets with `IFS= read -rs`. The admin password goes through stdin to `sw_updater.py hash-password`. The file is written under `umask 077`, chowned, then moved into place.
  6. Runs `sw_updater.py install-local`, which builds the image, runs `check-inventory`, switches, health-checks and rolls back.

  Re-running it keeps every setting and the data. It never removes volumes and refuses a downgrade without `--force`.
- **`HOST_VERSION`:** a number plus a hash of the server-side files. A test fails if those files change without a new hash. Bump the number when installed servers need `install.sh` for the change; an update with a higher number is refused with "needs install.sh".
- **Database rule:** schema changes must be ADDITIVE (new tables, nullable columns). After a failed update the previous version runs again on the same database. A copy (`/data/backups/sitewatch-before-<ver>.db`) is taken before each update.

## Test install (the published image + docker compose; 0.5.2, image since 0.5.4)

For test PCs (Docker Desktop): `compose.yaml` + `.env` + a `site` folder, `docker compose up -d`, and `docker compose pull` + `up -d` to update. No Git or build is needed. Site servers keep `install.sh`.

- **The image** `ghcr.io/quesito350/sitewatch:<version>` / `:<major.minor>` / `:latest` (public, linked to the repository) is made by `.github/workflows/image.yml`. **release.py starts it** on the new tag right after publishing the release (`gh workflow run image.yml --ref v<version>`), follows the run and ends with an ERROR if the image did not get published; it then checks anonymously that anyone can pull it. (In 0.5.4 the tag push did not start a tag-triggered workflow, and this repository shows no push events, so the workflow has only `workflow_dispatch`.)
  - It builds `deploy/Dockerfile.dev` for linux/amd64.
  - **Smoke test:** the image runs locked down like compose (user 10001, read-only, `cap_drop ALL`, no-new-privileges, the ping sysctl, `SITEWATCH_DEPLOY=compose`, no site folder, so the demo) and must answer `/api/health` within 3 minutes. Only then is it pushed with the workflow's own `GITHUB_TOKEN` (permissions `contents: read`, `packages: write`); no secret is stored.
  - Every action is pinned to a commit. The one-time password is filtered out of the public log.
  - `release.py`'s secret check treats `${{ … }}` expressions as placeholders.
- **`compose.build.yaml`** is an override for a git checkout: it builds the same Dockerfile locally (`-f compose.yaml -f compose.build.yaml up -d --build`).

- **`compose.yaml` at the top of the repository**, project `sitewatch-dev`, so it never mixes with an install.sh install (`sitewatch`):
  - The app service has the same lock-down as `deploy/compose.yaml`: user 10001, read-only root, tmpfs /tmp, `cap_drop: [ALL]`, no-new-privileges, the ping sysctl, the healthcheck and the log limits. A test compares the two files.
  - `SITEWATCH_DEPLOY=compose`. `./site` is mounted read-only at `/site` like on a server (`inventory.yaml`, optional `rules.yaml`); without an inventory there, `serve` shows the built-in example, which the image carries (a site server still stops with an error). The optional secrets are in `./dev-secrets/secrets.env` (git-ignored), mounted read-only at `/run/sitewatch`.
  - VictoriaMetrics is the same image and retention, with **no published port**. The subnet is `172.29.251.0/24`, one above the servers', so both kinds can run on one Docker host.
  - Settings come from `.env` next to it (git-ignored; `.env.example` lists every `SW_` variable, and a test checks that).
- **`deploy/Dockerfile.dev`** is the server Dockerfile without `deploy/wheels` and `VERSION.txt`, which are not in git:
  - `pip download --only-binary=:all: --no-deps --require-hashes` with the same `--platform` list as `tools/fetch_wheels.py`, against `deploy/requirements.lock`, then the same `pip install --no-index --require-hashes`. The packages are the release's, byte for byte. It needs internet while building.
  - `deploy/Dockerfile.dev.dockerignore` lets in only `sitewatch/`, the lock and the example inventory, never `.git`, `.env`, `site/` or `dev-secrets/`.
- **The app in `compose` mode:**
  - It counts as a container (`Runtime.docker`): events on /data, it waits for VictoriaMetrics, and only an admin may inject faults.
  - With no `SITEWATCH_ADMIN_PASSWORD_HASH`, `serve` prints a one-time admin password to the log at each start, the same as `run.py dev`.
  - Without the PC's updater, `UpdateManager` refuses Approve and Upload with the update commands (`docker compose pull`, then `up -d`). The check still runs, so a new release still shows its banner as a reminder. With it (`SITEWATCH_UPDATER=host`), Approve - or the automatic install - writes an image request for it; Upload stays a site-server thing.
- **The PC's updater** (1.0.0, `deploy/compose-updater.ps1`, Windows PowerShell): `-Install` registers the at-sign-in scheduled task "Dashboard updater", sets `.env` `SW_UPDATER=host` (the app gets `SITEWATCH_UPDATER=host`) and recreates the app once. The task looks at `./updates/update-request.json` (the app's `/data/updates`) every 15 s: only `{request_id: hex, version: N.N.N, kind: image}` is taken; it sets `SW_TAG`, runs `docker compose pull app` + `up -d app`, waits for the health check (180 s) and otherwise puts the previous `SW_TAG` back and starts that; `update-result.json` (installed / rolled_back / failed / rejected) is read by the app like the site server's. The app never gets the Docker socket. (A sidecar container with the socket was rejected: compose inside a container gets Docker Desktop's relative bind paths wrong.)
- `HOST_VERSION` does not cover these files: they never reach a server.

## Updates: a scheduled check; the admin decides, or it installs by itself

- **When** (1.0.0): Admin → Updates → Check for a new version: every hour, every 6 hours, every day at the check time (default), every week (Mondays at the check time) or never (`site_settings.update_every`). `next_check(every, hhmm, tz, last_at, now)` gives the next time; `UpdateManager.loop` ticks every 30 s. A day or week that was missed (the server was off) is checked at once.
- **Install it:** Ask an admin first (the banner and Approve, as below) or Automatically (`update_install`). Automatic hands the new version on by itself - `approve("automatic update")` - at most `AUTO_TRIES` (3) times per version, only where it can be installed (`can_install`: a site server, or the test PC with its updater).

```
06:00 site time   app: GitHub releases/latest (Quesito350/SiteWatch, public; a token from secrets.env only if set)
                  newer? -> banner for everyone: "SiteWatch X is available · Review update"
admin Approve     app: download zip + .sha256 (redirects without the token) -> size, sha256, verify_release_zip
                  (paths, no links, entry/size caps, __version__ = VERSION.txt = tag, newer, Dockerfile present)
                  -> /data/updates/SiteWatch_vX.zip + update-request.json {request_id, version, zip, sha256, ...}
host              sitewatch-updater.path -> sw_updater.py run (root, flock):
                  rename request -> .processing; read with O_NOFOLLOW|O_NONBLOCK, regular file, <= 4 KB, < 24 h old,
                  newer than .env SW_VERSION; copy the zip into a root-only folder, sha256 again, the same zip checks;
                  HOST_VERSION; build; .env SW_PREVIOUS=cur SW_VERSION=new; compose up -d --no-deps app;
                  /api/health ok + version 3x in a row within 60 s -> installed (prune to 2 tags; never the base image)
                  else SW_VERSION back, up again, failed image removed -> rolled_back
                  update-status.json / update-result.json written with mkstemp + fchown(fd) + replace
app               result (matched by request_id, each consumed once) -> system event + banner; page reloads on a new version
```

- **Remind me tomorrow** hides the banner until the next day's check time. **Skip this version** hides it until a newer version appears.
- **No token:** the check runs without one (public repository; 60 calls an hour). **No internet:** "Can't check for updates (no internet: …)". Both show on the Admin page and in the footer, never as a banner.
- **Offline sites:** on the Admin page, upload the zip with its `.sha256` (raw body, 300 MB cap). It goes through the same checks and the same request file.
- **On a PC** (`deploy=dev`), Approve stops at "downloaded and checked".
- **Watchdogs:**
  - If the host has not picked up a request after 2 min, an event says so.
  - A download killed by a restart is reset.
  - A `.processing` file left by a reboot becomes an "interrupted" result.
  - The path unit cannot loop: the request always ends as `.done` or `.rejected`.
- **Hardware test:** `/opt/sitewatch/test-fail-next-update` forces one health-check failure, to try the rollback. `sw_updater.py rollback` swaps back by hand.

## Admin sign-in

- One admin password, stored as `scrypt:32768:8:1:<salt>:<hash>` in `secrets.env` (install.sh). The app and `sw_updater.py` write the same format, and a test checks they agree.
- **Sessions:** `POST /api/admin/login {password, name}` creates a random token kept in memory (8 h idle, 24 h maximum). The `sw_admin` cookie is HttpOnly, SameSite=Strict and Path=/. The name goes into events ("Approved by Casey").
- **Request checks:** every admin change needs the header `X-Requested-With: sitewatch`, and, when the browser sends `Origin`, the same host. The CSP keeps `form-action 'none'`, so sign-in uses fetch.
- **Throttling:** after 3 wrong passwords from one address it waits 10 s, then 60 s, then 5 min. Failed sign-ins are system events; the password is never stored.
- **No hash set:** admin actions are off. `run.py dev` prints a one-time password and never stores it.
- **Plain HTTP** on the site LAN for 0.5.0 (Casey, 2026-10-15). HTTPS is on the 1.0.0 list.

## Morning report

- **Schedule:** daily at `report_time` (default 06:30, after the 06:00 check) through `daily.DailyJob`.
  - It waits for real numbers: the end of the backfill in sim mode, the first collector minute in live mode.
  - **Catch-up:** if the server was down at the set time, it is sent within 6 h, marked late.
  - What was sent is saved per channel and site-local date immediately after each send, so a restart never sends twice.
- **Content** (`report.build_report`):
  - Subject: `[SIMULATED]` in sim mode, then counts per status.
  - **Needs attention now:** Critical, then Warning, using the overview's rule (suppressed devices are counted, not listed).
  - **Changes since the same time yesterday:** transitions to or from Warning/Critical, grouped per device; a group only when none of its devices changed; at most 30.
  - Address and firmware changes.
  - 24 h availability per tab, the number of parked devices, the update status and the dashboard link.
  - "all clear" only when every in-service device is OK; "no data from any device" when everything is Unknown (live 0.5.0).
  - **Always sent.**
- **Formats:**
  - text
  - HTML (inline styles; every status is a symbol plus a word)
  - Teams Adaptive Card 1.4 (`attachments[0].contentType = application/vnd.microsoft.card.adaptive`, Open the dashboard action, under 28 KB)
- **Channels:**
  - Teams Workflows webhook: a 202 means "accepted"; the flow posts afterwards.
  - E-mail through Microsoft Graph (client credentials, `/users/{sender}/sendMail`) or SMTP (STARTTLS/SSL with certificate checks; no sign-in over an unencrypted line).
  - 3 tries, 5 min apart. Results are system events with secrets masked.
  - If no channel is set up, a daily warning event says the report was built but not sent.
- **Preview:** `#/report` shows the e-mail HTML in a shadow root, plus the text version. `/report/preview.html` serves the same page with its own CSP (`default-src 'none'`). An admin can send a test (`[TEST]` in the subject).

## Metric storage

- Influx line protocol goes to VictoriaMetrics `POST /write` with measurement `sw`, so VictoriaMetrics names the series `sw_<metric>`.
- Labels are `site`, `comp` and `type`, plus a bounded sub-label where needed.
- Hierarchy is **not** in labels. It comes from the inventory, so moving a device between trailers keeps its history.
- A `status` series is written for every node each batch, so Grafana can use it later.
- Queries use `<agg>_over_time(sw_x{comp="…"}[step])` with `nocache=1`.
- `MemoryTSDB` returns the same points: the value at t = agg over (t − step, t].
- 1.7.0: saving has its own connections (`writer`); queries share at most 8 at a time; a pool stuck twice in a row is built again. The cards' sparklines are one query per metric (`comp=~"…"`).

## Web API

| Endpoint | Purpose |
|---|---|
| `GET /api/meta` | version, site, mode, notes (to-dos: the banners) and info (`model.Info` notes: the footer's "What's checked", 0.9.4), backfill %, catalog, thresholds, enum rules, `started`, `hide_quiet` {min, tabs}, `mobius_explore` |
| `GET /api/admin/discovery` | the scan's state and review list (admin) |
| `POST /api/admin/discovery/scan`, `/add`, `/ignore`; `GET …/export.csv` | Scan now (409 while running or outside live mode), Add a found device, Ignore / show again, rows for `import-devices` (admin) |
| `GET /api/mobius/clients` | every Mobius client PC (0.9.6): `{enabled, columns, clients: [{name, connected, last, values, group}], connections: [{address, connected, since}] (0.9.7)}` - live mode with the map's `mobius_server.mobius_clients` |
| `GET /api/mobius/vehicles` | what Mobius says each vehicle is (0.9.7): `{enabled, groups: {group: {name, ip, mac, make, model, type, comms, last, simulated, auto}}, others: [...]}` |
| `POST /api/admin/slow-steps` | `{minutes}` 1-30: log each step that blocks the loop over 0.25 s (admin; an `admin` event) |
| `GET /api/mobius/summary` | per group the newest Mobius data time and map positions (the cards, the gone-quiet rule) |
| `GET /api/map/vehicles` | every Mobius vehicle's last position: its inventory vehicle or none, live or not (0.9.3; live mode with a Mobius map); its `heading` and, live, its `trail`, and `every_s` (0.9.5). Asking marks the Map as open (`MobiusPoller.watch`) |
| `POST /api/feedback` | anyone (0.9.5): `{kind, text, name, page}` - same origin, 20 per hour per address, masked; returns `{id}` |
| `GET /api/admin/feedback?show=open\|closed\|all`, `PUT /api/admin/feedback/{id}` | the admins' list; status and note (admin + same origin; each change is an `admin` system event) |
| `GET /api/mobius`, `/api/mobius/{group}` | everything the Mobius explorer has: matched groups, "not in the inventory", site-wide values; one group's newest values |
| `GET /api/inventory` | tabs → groups → components, with no `*_ref` and no sim knobs |
| `GET /api/firmware` | 1.6.0: `firmware.table()` - per device type its firmware versions with the devices on each, and the devices not read with why |
| `GET /api/live`, `/api/live/{id}` | snapshot of every node |
| `WS /ws/live` | snapshot, then deltas every 1 s, heartbeat every 15 s |
| `GET /api/history/charts/{comp}?from&to&primary&keys` | catalog charts |
| `GET /api/history/sparklines?ids&from&to` | card sparklines (about 72 points) |
| `GET /api/history/status?ids&from&to` | status intervals |
| `GET /api/availability?ids&from&to` | availability % and seconds per status |
| `GET /api/path/{vehicle}[?from&to]` | path hops, and in History each hop's availability + p95 latency |
| `GET /api/events?from&to&node&min_status&suppressed&kinds&info&system&limit` | status changes, newest first; `info=true` merges in address / firmware changes, `system=true` updates / reports / sign-ins (`kinds=system`: only those) |
| `POST /api/sim/fault` | simulator only: `{target, kind: outage\|degrade\|link, minutes}`; admin only on a server |
| `GET /api/health` | self check: `ok` (false when a runtime task died), `version`, `tsdb`, collector state, the stall meter (`stall_max_ms`, `stalls_250ms`, 0.9.6) - the host updater's health check |
| `GET /api/update/status` | the update banner(s), last check, newest release, job and last result (no secrets) |
| `GET /api/report/preview`, `GET /report/preview.html` | the morning report as it would be sent now |
| `GET /api/admin/session` | configured / signed in / name |
| `POST /api/admin/login`, `/logout` | sign-in (cookie `sw_admin`) |
| `GET /api/admin/status` | updates, report state, settings, which secrets are set (names only) |
| `POST /api/admin/update/{check,approve,remind,skip,dismiss}` | admin update actions |
| `POST /api/admin/update/upload?name=` | offline update: raw zip body, `X-Update-Sha256` header |
| `PUT /api/admin/settings` | report and check times, channels, recipients, Graph / SMTP host, dashboard URL, map background, `hide_quiet_min` / `hide_quiet_tabs`, `discovery_time`, `discovery_ranges` |
| `POST /api/admin/report/test` | send a test report now |

Every `/api/admin/*` change needs the admin cookie and `X-Requested-With: sitewatch`.

Ranges are capped at 32 days.

## Simulator

- **Determinism:** every value is a function of (seed, time), using hash-based value noise and hourly episode slots. Live data continues exactly where the backfill ended.
- **Trailer batteries:** integrated every 5 min from an anchor 40 days back, so battery state is consistent too. The model covers:
  - sun height from the site latitude, plus shared weather spells
  - a 24 V LiFePO4 voltage curve
  - MPPT Off / Bulk / Absorption / Float, with rare Fault episodes
  - low-voltage disconnect at 5 %, which takes the whole trailer off the air until 20 %
- **Vehicles:** weekday shifts with daily variation and random parked days, plus `always_on`. Routes loop past the towers, so latency rises with distance. Bad-link spells and outages scale with `flaky`.
- **Correlated faults:** NTRIP outages push correction age up and degrade RTK on every vehicle. A Mobius restart silences all Mobius-sourced data.
- **Backfill:** 5-min steps, with 60 s steps for the last 6 h. It runs through the real pipeline (with `fast=True`, so one failed poll counts as Offline). 30 days for 63 components takes about 12 s.

## Testing

- Run `python -m pytest`. `build.bat` runs it before packaging. There are 160 tests; 2 are skipped on Windows (a symlinked zip and a FIFO request; they run on Linux).
  - 0.5.0 added:
    - `test_updates`: a fake GitHub (`http.server`).
      - newer / same / older release
      - no token: the check still runs and sends no Authorization header
      - no internet and 401 both give "can't check"
      - a release without a `.sha256` is not offered
      - the token never reaches the CDN, including through a relative redirect
      - bad checksum, wrong version inside, zip-slip, symlink, missing Dockerfile and size mismatch are each refused, with nothing staged
      - remind / skip
      - host results: one event each; an old `request_id` is ignored
      - the pickup watchdog
      - upload runs the same checks
    - `test_admin_auth`:
      - scrypt round-trip, and the host updater's hash is accepted
      - lockout steps
      - cookie flags
      - a missing header or another site's `Origin` gets 403
      - a non-admin gets 401 on every admin action
      - on a server, the sim fault needs an admin
      - settings validation
      - secrets status shows names only
      - no hash: admin off
    - `test_report`:
      - red before yellow, hidden devices counted
      - all-green and all-Unknown wording
      - changes since yesterday
      - HTML and the Teams card shape
      - Teams through `httpx.MockTransport`
      - SMTP through a fake class (TLS context, login, headers)
      - Graph through MockTransport
      - 3 tries, then a masked event
      - no double send after a restart
      - catch-up / too late / waits for data
      - DST days
      - no channel set up
      - the preview's own CSP and `no-cache` on `/static`
    - `test_deploy`:
      - static checks of `compose.yaml`, the Dockerfile and `install.sh`, including `bash -n`
      - LF line endings
      - the `HOST_VERSION` hash
      - Python 3.10 syntax
      - `sw_updater.py` against a fake Docker:
        - install
        - rollback; both versions unhealthy
        - forced failure
        - failed build; the builder-free fallback; missing base image
        - 7 kinds of bad request
        - needs install.sh
        - interrupted
        - `fchown` of the result
        - first install; same-version re-run
        - manual rollback
        - `hash-password`
    - `test_static_and_config`:
      - the `secrets.env` parser and its reload
      - `missing_secrets` reads the file
      - webhook masking
      - the release check refuses GitHub tokens, webhook URLs, password hashes and a bare `.env`
      - the release ships the deploy files
      - wheels vs lock
  - **Not testable on the PC** (no Docker / WSL): `install.sh`, systemd, real builds, rollback on a server, real Teams and e-mail. `deploy/HARDWARE_TEST.md` is the checklist.
  - 0.4.1 added: redundant wiring stays local; a dead trailer leaves the next one up with only a link Warning; the simulator's link fault keeps both radios up.
  - 0.4.0 added:
  - `test_vm_e2e` against the real VictoriaMetrics exe: same answers as `MemoryTSDB`, restart keeps history and fills only the gap, `--fresh` rebuilds
  - `test_site_data`: IPAM and snapshot imports with planted secrets, backhaul wiring and suppression, `devices.csv`, identity rules, DHCP address-change events, the scheduler's parent re-check

  The earlier tests cover:
  - inventory validation and dependencies
  - rules (thresholds, hysteresis, `for`, enum/zero, overrides)
  - events (intervals, availability, collector gaps)
  - tsdb (bucket semantics, line-protocol escaping, VictoriaMetrics queries through `httpx.MockTransport`)
  - pipeline (roll-up, Offline after 3, parked-vehicle suppression, `expected_online`, staleness)
  - simulator (determinism, catalog coverage, faults, 1-day backfill)
  - API end-to-end with a 1-day sim (every endpoint, WebSocket, fault → Critical)
  - offline guarantee, secret masking, changelog = version, release refuses secrets
- **Browser check:** `.claude\launch.json` has two entries:
  - `sitewatch-mendon` (port 8080, the real Mendon layout)
  - `sitewatch-sim` (port 8081, the demo)

  Checked: every tab; a trailer with its power panel and 60 GHz links; a Tachyon outage on T46 that hides T49 and T50; History 7 d / 30 d; the events drawer.

  0.5.0 checked against a fake GitHub on this PC:
  - the banner
  - Review signed out, then signed in
  - a wrong password
  - Approve, then staged
  - bad uploads refused
  - a failed banner and Dismiss
  - settings validation and the test send
  - the report preview
  - System events
  - light and dark themes, phone width

## Live checks, map and problem report (0.6.0)

- **`drivers/reach.py`** (standard library): one `ReachPoller` per component that has a `host` (pinged when its type is pingable) or ports (`checks: ["tcp:PORT"]`, a `target: host:port`).
  - Ping: 4 echoes 0.2 s apart. Linux uses an unprivileged ICMP datagram socket (the `ping_group_range` sysctl both compose files set, user 10001, no capabilities); Windows uses `IcmpSendEcho` from iphlpapi in a thread. The image workflow's smoke test pings inside the locked-down container.
  - Ports: `tcp_ms` (connect time) and `port_up` (rule `zero: warning`); a Mobius server's port is `mobius_up` (`zero: critical`). A refused port counts as the device answering.
  - Reachable when any ping reply or port answers; when every ping is lost but a port answers, the ping numbers are left out (ICMP filtered) instead of showing 100 % loss.
  - Components with nothing to check get a reason through `Pipeline.unchecked` ("Not checked yet - needs the Mobius reader (0.7.0)"). Without ICMP permission there is one note and only port checks.
  - `build_inventory` adds `checks` by type (`TYPE_CHECKS`: Mobius server 18080, InfluxDB 8086, GNSS base 2101).
- **Map:** groups carry `lat`/`lon` (Groups sheet Lat / Lon, filled by `import_rajant` from the snapshot GPS for non-vehicles, only when empty; validated by `build_inventory`; sent by `public_tree`).
  - Vehicles (0.9.3): `/api/map/vehicles` (0.9.5: polled every 3 s; it marks the Map as open, and while it is the runtime's `_track_vehicles` loop calls `MobiusPoller.poll_positions` every 3 s - only the position table(s), the last 30 s, never a status, on its own task so a slow device poll never holds it up; the browser glides each pin over one interval with requestAnimationFrame, moving only the vehicles and their trails, turns the arrow to `heading` and draws the trail as fading segments) - every vehicle Mobius has a position for, from `positions.py` - else their GNSS component's `info.lat/lon` (the simulator drives them round the located pins, `SimWorld.veh_pos`), else the explorer's lat / lon. A parked vehicle (Offline, link false, or quiet) stays at its last position, faded; a Mobius name with no inventory vehicle gets a grey pin while its position is under 7 days old. "Hide them" (browser-local) takes parked ones off; locations keep the gone-quiet rule.
  - `js/widgets/slippy.js`: Web Mercator, 256-px tiles, drag/wheel/keys, scale bar, plain-grid fallback after the first tiles fail. `js/views/map.js`: status pins by kind, link lines between `partner` components, side lists: parked vehicles, in Mobius but not in the inventory, no position.
  - Background: `map_background` setting (satellite / street / none, `maptiles.py`). The CSP `img-src` gets only that provider's origin (`web/app.py csp()`); tiles are loaded by the browser, never the server.
- **Report a problem:** `POST /api/admin/problem-report` (admin + same origin) returns a zip built in memory by `problem_report.build`: report.txt, status.json, events.json (7 days), log.txt (`logbuffer`), browser-errors.json (from `js/problem.js`), updates.json, morning-report.json, inventory.yaml. Every text goes through `config.mask()`; secrets.env, hashes and session tokens are never read into it. Downloading is an admin event.

## Device readers (0.7.0)

- **One poller per device** (`drivers/device.py DevicePoller`): ping + ports (`ReachPoller`) and the type's reader in one `CompResult` - the pipeline takes a component's metrics from one result. The reader runs at most every 30 s (`READ_EVERY_S`); between reads its last values go out again.
  - A read that fails on a device that answers is `read_ok{via=snmp|modbus|influx}` = 0 (rule `zero: warning`, reason "Device data (snmp): Not read") with `info.read_error`. A device that answers its reader but not ping (ICMP filtered) is reachable.
  - Logins: the component's `*_ref` names (from `defaults.types`, or `importers/build.py TYPE_DEFAULTS` for a hand-written inventory), read through `config.secret()` on every read - adding them needs no restart. Missing ones: "not set up", no read, one dashboard note (`live_pollers`).
- **SNMP** (`drivers/snmp.py`, standard library + `cryptography` for AES): BER, GET / GETBULK walks over UDP with retries; v2c; v3 USM per RFC 3414 / 3826 (engine discovery, password-to-key localisation - tested with the RFC 3414 A.3.2 vector - HMAC-SHA1-96, AES-128-CFB, one time-window resync), the usmStats reports as readable errors. `snmp_profiles.py`: sysUpTime / sysName / sysDescr; IF-MIB 64-bit (else 32-bit) octet rates over up, non-loopback interfaces with counter-wrap handling; switch ports up (Ethernet types, oper up) and POWER-ETHERNET-MIB consumption. `VENDOR` functions for Rajant / Tachyon and the cell modems (0.8.0, below).
- **Modbus** (`drivers/modbus.py`, standard library): function 3 with exception codes. `victron.py`: unit 100 (com.victronenergy.system) 817-819, 840-843, 850, 855, 860, 866 (855 / 866 since 1.4.2, a refusal counts as 0; the load and the battery check: `load_metrics`); the solar charger's unit (`mppt_unit`, Devices sheet "Modbus unit") 775 / 784 - checked against Victron's register list rev 3.81.
- **Mobius** (`drivers/influx.py`, `mobius.py`, `mobius_map.py`; 0.9.2): InfluxQL over httpx - InfluxDB 1.x, and 3.x through its 1.x API. **Every query has a time limit**: InfluxDB 3 refuses (or works hard on) queries over all its files. `probe-influx` writes the layout (names, types, vehicle tag values - never user-name tags - and newest times of the last 7 days; no data values); a failing query is noted, the probe goes on.
  - **The database** (0.9.3, `influx.find_database`): `mobius.database` (Sites "Mobius database") when set; else the database of `SHOW DATABASES` (without `_internal`) holding the most of the map's tables (`SHOW MEASUREMENTS` each) - a Mobius InfluxDB can have several (Mendon: two). Remembered per URL, picked again after an InfluxDB error; the poller, both readers and the explorer use it. (0.9.2 sent no `db` when the inventory named none: "must specify a 'db' parameter".)
  - **The map** is per value - `{type: {metric: {measurement, field = Value, values: {text: number, "*": n}}}}` - because Mobius keeps one table per signal (field `Value`, the vehicle in a tag, `mobius.asset_tag` = Sites "Mobius vehicle tag"). It comes from the site: devices.xlsx's **Mobius map** sheet (`sheet.MAP_COLS`; Site empty = every site, a site's own row wins) → `build._mobius_map` → `mobius.map`. `DEFAULT_MAP` stays empty: the repo carries no Mobius table names. The 0.7.0 per-type shape is still read (`normalise`).
  - **`MobiusPoller`** (one for all mapped components, every 15 s) asks per mapped table `SELECT <fields> ... WHERE time > now() - 2m GROUP BY "<tag>" ORDER BY time DESC LIMIT 1`; the first ask of each table (and after an outage) looks back 24 h, because Mobius writes many values only when they change. It keeps the last value per (vehicle, value); text through `values`, true / false as 1 / 0; lat / lon become info. Every vehicle name's position and link also go to `VehiclePositions` (0.9.3) - matched or not - and the position table's first ask looks back 7 days (8 s limit; 24 h when InfluxDB refuses), so parked vehicles have a place; the poller runs for that alone when the map has lat / lon or the link and no VCU / GNSS component exists. A vehicle is live while its newest `vcu_communicating` is true and something of it came in the last 10 min (without a link value: the last 60 s); not live → Offline "not communicating with Mobius for X" / "no Mobius data for X". Vehicle names match `mobius_asset` (or the group name) exactly, then normalised.
  - **`MobiusServerReader`** (`mobius_server`): `mobius_assets` = vehicles whose newest link value of the last day is true; `mobius_clients` = distinct values of the clients table's field in the last 5 min. **`InfluxAgeReader`** (`influxdb`): the newest point of `influx_write_age_s`'s table in the last hour, else of the last 7 days (asked at most every 10 min).
  - **The explorer** reads the mapped tables first (then the rest, up to 60); on 3.x `SHOW TAG VALUES` gets a 1-day limit; a user-name tag is never taken as the "who" tag, and a point without the who tag is site-wide.
  - Unmapped types: "Not mapped yet". Not in Mobius's data (Mendon): VAI heartbeat age, NTRIP corrections, the server's CPU / memory.
- **Bring-up:** `probe-snmp`, `probe-modbus`, `probe-influx` (logins from secrets.env only). `install.sh --secrets` asks for every `*_ref` name in the site's inventory (stdlib text scan, comments ignored).

## Readers 2 and the Live view (0.8.0)

- **Rajant vendor values** (enterprise 34861, OIDs from Rajant's MIB and Zabbix template; the agent answers on the bare OIDs, so the reader walks the subtree and accepts both forms): temperature (hundredths of a degree), per radio frequency / noise / channel busy (busy time / active time between reads), InstaMesh dropped packets per second, serial and free memory as info. Cards show the busiest radio and the noisiest; no rules on them yet. No peer count or input voltage in this MIB (simulator only).
- **Tachyon vendor values** (57344.1): the peer table walked by its string index (the weakest peer: rx power, SNR, MCS, tx rate, distance, link uptime), peer count → `tachyon_link_up`, the radio table (temperature, channel), system (model, serial, firmware, CPU / memory). `tachyon_remote_rssi_dbm` is the other end's own reading, shared through `readers.LINK_RSSI` by link name. Units the MIB leaves open are taken in their plausible range (tenths when beyond it).
- **Cell modems** (`cellular.kind(model)`): Sierra ALEOS scalars under 20542.9.1.1 (from Sierra's published MIB - to confirm with `probe-snmp --walk` at a site); the MikroTik LTE table 14988.1.1.16.1.1 (index found with a 2-step walk so the IMEI / IMSI / SIM columns 11-13 are never fetched); OpenWrt through NET-SNMP-EXTEND-MIB `nsExtendOutputFull."swcell"` (`deploy/openwrt/sw-cell.sh`: mmcli or uqmi, key=value lines); XR80 / XR90 from ALMS (`alms.py`: client-credentials token, `GET /api/v1/systems` every 5 min shared by all modems, matched by serial, a whitelist of data keys; RSRP / RSRQ tenths converted). Unknown model: ping only and one note. `build_inventory` gives each modem the logins of its reader (`CELL_DEFAULTS`).
- **Starlink** (`starlink.py`): `POST /SpaceX.API.Device.Device/Handle` (gRPC-Web, `00 00000003 e23e00` = `get_status`) to the `target`; no Origin / Referer (the dish answers empty to a foreign one); response field 2004 decoded with `protowire` (proto3: a missing number is 0, a missing alert off). Alerts that are notices (heating, roaming, power save, install pending, map reset) are listed but not counted.
- **WireGuard** (`netmaker.py`): `/api/hosts` + `/api/nodes` (+ `/api/metrics` on Pro; a 403 / 404 switches it off for an hour) with `Authorization: Bearer`, cached 20 s and shared by `NetmakerPoller` (every `wireguard` component, matched by `netmaker_host`) and the gateway's `NetmakerReader`. Online = connected, not offline, checked in within 10 min. Keys are never kept. Sheet: Sites "Netmaker URL" (→ `netmaker:` block + a "Netmaker gateway" group), Groups "Netmaker host" (→ a `wireguard` component).
- **Mobius explorer** (`mobius_explore.py`, a runtime task, not a poller): the layout every 30 min with a "who" tag per measurement (asset_tag, else the tag whose values match inventory names, else an asset-like tag); every 60 s `SELECT * ... WHERE time > now() - 10m GROUP BY * ORDER BY time DESC LIMIT 3` per measurement; newest value per field and series; unmatched "who" values listed; lat / lon fields → vehicle map positions. Secret-like field names dropped, text cut to 200, the problem report gets counts only.
- **Live view** (`js/quiet.js`): a group is quiet when no component was seen (and no Mobius data came - 1.1.0: only for a group nothing else checks, since Mobius keeps writing rows for parked machines) for `hide_quiet_min` - counted from the dashboard's start when it never answered, and never for a group nothing checks. Quiet groups leave the Live overview, its tiles and issues and the map (a per-tab switch shows them faded); History, pages, alerts and the report are unchanged. Status tiles are buttons that filter the cards (`?show=` in the address).

## The discovery scan (0.9.0)

- **Ranges** (`Discovery.nets()` → `discovery.ranges`): the /24 of every private inventory address + `discovery.ranges` (Sites sheet Subnets, written by `build_inventory`) + the admin setting `discovery_ranges` (Admin → Found on the network → "Also scan these networks", 0.9.1; validated in `site_settings._scan_ranges`); private only, `MAX_ADDRESSES` 65,536.
- **Scanner:** at most `RATE` (300) addresses started a second, 200 in flight, 1 s timeouts, 30 min cap. Who answers: ping (when ICMP is allowed) + TCP 18080 / 8086 on every address (Windows drops ping); 1.0.0: an address silent on both is tried on `Ports.alive_extra` (3389, 445, 22, 443, 80, 5985 - a connect only, nothing sent), and `Found.ping` says whether it answered ping. Then, only for those: TCP 2101 / 502 / 22 / 80 / 443; InfluxDB `/ping` header; NTRIP sourcetable; Modbus unit 100 register 800 (Victron "Serial (System)" = the GX's MAC); NetBIOS NBSTAT (UDP 137: name + MAC); SNMP: `snmp.engine_probe` (a v3 discovery request, no login) first, then the inventory's own logins (`site_logins`: v3 users first, then the communities) only to agents that answered; sysObjectID enterprise → type; vendor serial (Rajant 34861.1.1, Tachyon 57344.1.3.2.0, MikroTik mtxrSerialNumber 14988.1.1.7.3.0); a MikroTik whose LTE table answers is also a cell modem. Reverse DNS for recognised hosts without a name.
- **Matching** (`match`): identity (serial > MAC > name, incl. identities learned from earlier scans) → known or **moved**; else the address: same type → known (its missing identity is learned), an SNMP device of another type → **changed**; else **new**. Unrecognised hosts are only counted ("other hosts").
- **Server** (`found.Discovery`, live mode): Scan now + a nightly `DailyJob` (`discovery_time`, default 02:00). Moved → `comp.host` and the poller's `retarget()`; `addresses.json` keeps it (dropped when the inventory catches up). Pollers report `info.address`, so the move is an "Address changed" event. **Add** writes `added.json` and hot-adds: `load_site_inventory` (file + added + overlay), `Runtime.swap_inventory` → `Pipeline.swap_inventory` (new nodes), `live_pollers(only=…)`, `Scheduler.add()`. At start an added device the sheet now has (serial / MAC / address) is left out with a note. Results are admin-only; scans are system events.
- **Other hosts** (1.0.0): listed with their open ports (key `other:<address>`, inventory hosts left out); **Add…** makes one a `host` with TCP checks on those ports when it blocks ping (`PING_FREE` order), and takes it off the list. **Scan one address** (`POST /api/admin/discovery/scan {address}`, private IPv4 only) scans a /32; when nothing answers, the result says which checks were tried.
- **CLI:** `python -m sitewatch scan [--range CIDR] [--only]` - one scan, printed, nothing kept.

## Roadmap

| Ver | What | Verify where |
|---|---|---|
| 0.5.0 ✓ | Docker install + **daily update check with admin approval** + **morning report** (details below). Built 2026-10-15; the hardware test (`deploy/HARDWARE_TEST.md`) is still to do | site VM |
| 0.6.0 ✓ | ping/TCP live checks, the site map, Report a problem (details in *Live checks, map and problem report*) | test PC / Mendon LAN |
| 0.7.0 ✓ | the device readers: SNMP (standard MIBs), Modbus (Cerbo GX), `probe-influx` + the mapping-driven Mobius reader (details in *Device readers*) | test PC / Mendon LAN |
| 0.8.0 ✓ | Rajant / Tachyon vendor values (MIB files), cell modems (Sierra RV55 / XR80, MikroTik, OpenWrt), Starlink, WireGuard from Netmaker, the Mobius explorer, status tiles as filters, hiding what has gone quiet (details in *Readers 2 and the Live view*) | Mendon LAN |
| 0.9.0 ✓ | the discovery scan: find Mobius servers and devices, follow moved ones, Add from a review list (details in *The discovery scan*) | Mendon LAN |
| 0.9.2 ✓ | the Mobius mapping from Mendon's InfluxDB (one table per value, the Mobius map sheet), InfluxDB 3 (details in *Device readers*) | Mendon LAN |
| 0.9.3 ✓ | the Mobius database found by itself; every Mobius vehicle on the map (parked ones at their last position, unmatched ones grey); the Overview tab | Mendon LAN |
| 0.9.4 ✓ | banners only for to-dos ("What's checked" for the rest); scan-added copies the inventory has cleared into Events | test PC |
| 0.9.7 ✓ | vehicles straight from Mobius (cards by themselves, linked by name or IP, IPs pinged, the simulator's left out); the site-area Fit; client connections | test PC |
| 0.9.6 ✓ | false latency alarms fixed (shared TLS context, SNMP AES imports once, stall meter, stalled times left out, slow-step finder); the Mobius clients list; map layers | test PC |
| 0.9.5 ✓ | the Feedback button (admins track requests; the morning report lists them); vehicles that move on the map (3 s, gliding, heading, a 2-minute trail) | test PC |
| 0.9.x | unit checks of the Tachyon and Sierra values against the devices | Mendon LAN |
| 0.10.0 | readers 3: MikroTik REST (GET only), Celona Orchestrator, airMAX SNMP, UniFi API, Westermo SNMP, windows_exporter; address lookups for DHCP (UniFi clients, MikroTik leases/ARP, Rajant ARP over SNMP, MNDP, DNS) | each device type |
| 1.0.0 | thresholds reviewed with ops, optional view password, HTTPS (admin sign-in is plain HTTP on the LAN in 0.5.0), second-site offline install | site |
| later | Rajant BCAPI (live "via tower X"), Helm direct (`WAN:21443`), 30-day backfill from Mobius Influx, vehicle tracks on the map (from history), control-room kiosk mode | |

**0.5.0 in more detail** (as planned; built as described in *Site server*, *Updates*, *Admin sign-in* and *Morning report* above):
- **Docker install:**
  - compose project `sitewatch`: app on :8080, VictoriaMetrics on 127.0.0.1 only, subnet 172.29.250.0/24, `ping_group_range`, cap_drop ALL
  - vendored Linux wheels; image tars via the All-Stop Deploy Tool's `netassist.fetch_image`
  - `install.sh`: secrets typed with hidden input, an admin password stored hashed, never `down -v`, rollback tag
- **Daily update check with admin approval:**
  - GitHub releases/latest is checked (a read-only token from `secrets.env` was required until 0.5.3; now optional).
  - A banner reads "update available"; only a signed-in admin can Approve, Remind tomorrow or Skip.
  - The app downloads the zip and checks its `.sha256`. A host-side systemd updater (no Docker socket in the container) rebuilds the image, health-checks it, and rolls back if the check fails.
  - Offline sites upload the zip on the admin page.
- **Morning report** to Teams (Workflows webhook) and email (SMTP, Graph optional):
  - always sent, even when all green, so a missing report means the tool is broken
  - red and yellow first, then what changed since yesterday

**Device readers, as planned** (built in 0.7.0, see *Device readers*): Rajant SNMP v3 authPriv (SHA1/AES128, one user for all radios; v1/2c is locked to "public"); Tachyon read-only SNMP (TACHYON-MIB), not the REST login, which can change settings; trailer switch SNMP (port state, PoE watts); Cerbo GX Modbus TCP (read-only); `probe-influx` + the Mobius InfluxDB reader. MikroTik REST moved to 0.8.0.

**Ideas taken from the V&V team's "Radio network health monitor" plan:** the morning report and its rules, SNMP v3 for Rajant, read-only SNMP for Tachyon, and treating a down Celona Orchestrator as one problem (a data-source component that its APs depend on). Its "3 tries, 1 minute apart" retry rule is already the Offline rule (3 missed polls). Its SNMP change request for the 8 Rajants should list the SiteWatch server as the source IP.

### Needed from Casey / other teams before the real drivers

1. **Mobius InfluxDB:** reachable from the dashboard server. v1 listens on 127.0.0.1 with no auth, so this means a binding change plus a Windows Firewall rule allowing only the dashboard IP on 8086. The Mobius team must sign off.
2. **Vehicle routers:** an input-accept rule for the dashboard IP and a read-only REST user in the Router Config Tool templates (a separate Router Config Tool version). Done in 1.4.0 as SNMPv3 instead: Router Config Tool 3.28.0 puts the `sitewatch` user and a UDP 161 rule from the address list `sitewatch` in the vehicle configs; still to see on the bench which source address arrives over WireGuard. Vehicle WAN IPs need DHCP reservations. At Celona or uplink-NAT sites, vehicles are Mobius-only.
3. **Starlink:** every dish is 192.168.100.1. Give each trailer a dst-nat to the dish's gRPC-Web port (`<trailer-router>:<port> → 192.168.100.1:9201`), and put `<trailer-router>:<port>` in the Devices row's API address.
3a. **WireGuard:** the Netmaker gateway's API URL and an access token of a dedicated Netmaker user (with an expiry; Community Edition has no read-only role), and each tunnel's host name on the Groups sheet.
3b. **Cell modems:** a read-only SNMP community on the RV55s, MikroTik and OpenWrt modems (and the sw-cell script on OpenWrt); an ALMS API client (client credentials, view systems) for the XR80s.
4. **Rajant:** SNMP v3 on the 8 infrastructure radios (the V&V change request), with the SiteWatch server as the source. Per-peer data needs Rajant's BCAPI SDK.
5. **Tachyon and trailer switches:** a read-only SNMP community on each (the switches already have an RO community configured).
6. **No GitHub token is needed** since the repository went public (0.5.3). A site may still set a read-only one (fine-grained: only SiteWatch, Contents read-only).
   - Needed for 0.5.0.
6a. **Morning report channels** (0.5.0):
   - **Teams:** a Workflows flow "When a Teams webhook request is received" that posts to the ops channel. Its URL goes into `secrets.env`.
   - **E-mail through Microsoft 365:** an Entra app registration with the **Mail.Send** application permission, limited to one sender mailbox (an application access policy). IT provides the tenant ID, the app ID and a client secret, plus the sender mailbox. SMTP AUTH is often switched off in Microsoft 365, so Graph is the expected path; SMTP stays for relays.
7. **Cerbo GX:** enable Modbus TCP on each unit (1.4.0: the solar charger's unit is found by itself; the trailer Cerbos still have Modbus TCP off).
8. **windows_exporter** on the Mobius PCs, if IT allows it.
9. **Celona** (1.4.0): an Orchestrator API key of a user with the Restricted observer role (`CELONA_API_KEY`), the customer ID on the Sites sheet, and the server allowed out to `https://cso.celona.io`.

## Version history

- **1.7.1** (2026-12-18): the OK / Warning flipping found in the 1.7.0 lab run, planned and fixed on Casey's ask. Cause: `DevicePoller` kept only a good read between reads (`cached`); a failed read set it to None, so the ping-only checks between reads (Rajant and Mobius server every 10 s, All-Stop broker / groov RIO / Starlink every 15 s, any device re-checked early as a parent) carried no `read_ok`, and the rules (`read_ok: zero: warning, for: 5m`), which only judge the metrics present, gave Warning on the read checks and OK on the others once the 5 minutes were up. Fix: `outcome` keeps the last read, good or failed, and `merge()` applies it to every check until the next read - `read_ok` 0 and `read_error` go out on each check while the device answers (no answer: Offline as before); a cloud-only device repeats its reader's error between reads instead of "no answer"; a quiet note (`NothingToRead`) stays Unknown between reads instead of counting as a miss. Not changed: the 5-minute rule, the 30 s reads, `READ_NOTES`, the read log. `read_ok` 0 is now saved every check (not every 30 s), and the status strip is one Warning bar. Checked: `test_171.py` (failed read repeated between reads, a good read after it, ping lost, cloud-only error and quiet note, the parent re-check, and end to end a Rajant checked every 10 s whose reader fails 10 minutes: Warning once at 5 minutes, OK once when read - four of the five tests fail on 1.7.0), the full suite, and the live lab's t9-bc (pings, its SNMP doesn't answer; `t9ok.flag` makes it answer): Events in 11 minutes - OK at the start, Warning once 5 minutes after the first failed read, OK once 21 s after its SNMP answered (3 lines; the 1.7.0 run had a flip every 10-20 s); the status strip Unknown / OK / one Warning bar / OK; the read log 4 lines (the first, Warning, OK, the new traffic values), none alternating. Not checked on real devices yet (the test PC's Rajants without the SNMPv3 user).
- **1.7.0** (2026-12-18): asked whether 300+ people can watch at once, and for a log with what SiteWatch read (SNMP, InfluxDB, the rest) to give an admin or attach to a ticket. Measured first (`tools/loadtest.py`): the app is one asyncio loop, so one core at most; on the test PC with real data 50 viewers took about 23% of a core; on the laptop's simulated Mendon 300 viewers arriving over 2 minutes took about 65%, 11% without the charts; 300 within 10 s made pages take 5-37 s, put the checks 108 s behind and left the VictoriaMetrics connection pool stuck (every save and chart a PoolTimeout until a restart, health still ok). Causes: one VictoriaMetrics query per group for the Overview's sparklines (49 per viewer a minute at Mendon), each viewer's answers built apart, one httpx pool for saving and queries, each viewer's WebSocket text built apart, ~42 static files revalidated per page opening through a BaseHTTPMiddleware, Mobius charts queried once per viewer. Part A: `web/shared.py` (single flight + a short cache, keys with the times rounded) on sparklines, charts, status strips, availability, path, events, firmware, vcu-settings; `query_range_many` (one `comp=~` query per metric); VictoriaTSDB `writer` / `client`, a semaphore of 8 queries, a stuck pool built again after 2 PoolTimeouts in a row, `failing_since` → after 5 minutes a note and a system event (and one when saved again), health `tsdb_failing_s`; `LiveTexts` (one snapshot / delta text per version for every viewer); the files under `/static/<version>/` with immutable caching and a plain ASGI headers middleware; Mobius history single flight and at most 2 at a time. Part B: `readlog.py` (`data/logs/reads.log`, 10 MB x 10): CHECK lines from the Scheduler (a full line per device every 10 minutes, a line on a change of reachability, error, status or a watched fact, every check for up to 30 minutes on request), All-Stop MQTT lines (link changes, RUN / STOP / FAIL changes, messages a minute by sender, every message in detail), Mobius InfluxDB (tables, rows, newest age, never values; a summary a minute, every error, each query in detail), VictoriaMetrics a minute; masked, one line per entry, no positions / people / fingerprint; Admin → Logs (Download the logs: sitewatch.log, reads.log for 1 h / 24 h / all, devices-now.csv, about.txt; Log every check for 30 minutes with the time left), the problem report adds reads.log (2 h) and devices-now.csv, the ticket's log names the report. Deliberately not per failed check: a failure (a device's or a shared source's) is logged when it starts or changes and every 10 minutes while it lasts. The scheduler now times each check (`duration_ms` when a reader gives none). Not done: the web pages in their own process (only if checks still fall behind), Map viewers in the load test. Checked: `test_170.py` (shared cache, sparklines per metric = the per-group answer, the regex escaping, writer / client and the 8-query cap, the stuck-pool rebuild, the note and events, live texts, static caching and headers, Mobius single flight, the read log's levels / masking / rotation / MQTT / InfluxDB lines, the download, the every-check button, the report and ticket), the full suite, and on the laptop's simulated Mendon: 300 viewers arriving over 2 minutes took 9% of a core on average (15% at most; 65% before), charts 12 ms median, no errors; 300 within 10 s: pages 12 ms median, 95% within 2 s, the slowest 5.7 s (the load test on the same laptop), checks under 1 s behind, saving OK afterwards with nothing waiting, no errors; opening the page again: 10 requests, the 36 files from the browser's cache; the Admin Logs panel (every check on / off, the time left) and the zip for each range. The live lab (44 fake devices: SNMP v2c / v3, Modbus, ALMS, Celona, Netmaker, Mobius InfluxDB, the All-Stop broker): every reader named in the CHECK lines with its time, the Tachyon refusing SNMPv2 logged when it started, the broker refusing the MQTT login ("refused this user (not authorized)"), RUN -> STOP and STOP -> RUN from IGNITION, an unreachable Mobius InfluxDB said once and not every 33 s; the normal level wrote 26.6 KB in 12 minutes (about 3.2 MB a day for 44 devices - Mendon's 80-120 with longer lines: about 6-10 MB a day, so 10-15 days in 100 MB), every check 110 KB in 2 minutes; the zip for each range had the four files, no lab secret and no position. Found in the lab and fixed: the readers' labels (a property, not a method), checks without a time (the scheduler times them now), and a device whose reader runs less often than its ping logging a line every check (its watched facts are kept between the reader's reads; numbers don't make an error new). Seen in the lab and left as it was (it is 0.9.8's; fixed in 1.7.1): a device that answers ping but not its reader goes Warning on the reader's checks and OK on the ping-only ones between them, so its status - and Events - flip every 10-20 s. Live on the simulated Mendon with VictoriaMetrics stopped for 5 minutes: the note under "What's checked" and the Critical Events line, then with it started again the 6,751 waiting points saved, the note gone and "History is being saved again" - no restart. Not checked live: a real PoolTimeout (tests only), the test PC.
- **1.6.0** (2026-12-17): asked for the firmware of the Rajants, routers, Starlinks and cell modems, which link each vehicle is using (in its bubble), the All-Stop as unapplied (green) / applied (red) / red on an error, and the groov RIO's state. Firmware: one info key `firmware` on every reader - a Rajant's from its SNMP description (`rajant_firmware`, the last version + model pair), RouterOS plus RouterBOOT (with an upgrade waiting) on a MikroTik, WeOS from the description, the dish software, ALEOS / RouterOS / OpenWrt on a cell modem, ALMS's firmware field when the record has one of the usual names (not seen on a real record yet), the groov RIO's; `firmware.py`, `GET /api/firmware` and the Infrastructure tab's Firmware panel (per type and version, newest first; only versions of one family - RouterOS, ALEOS, a bare number - are older or newer than each other; a device not read says why). Link in use: the router reads its default route (inetCidrRouteTable, else ipCidrRouteTable, else ipRouteTable) and its WAN interface's address (`default_route`); `vehicle_link.name_link` names the link (a vehicle device at the gateway or in the WAN subnet, the site's own networks, its only Starlink / modem, else "WAN <interface> via <gateway>"), kept in the router's info and logged when it changes (`WATCH_INFO`); the bubble shows "<link> · in use" and the path leaves out the vehicle's other link devices; without a readable router it keeps the set network, marked not checked. All-Stop: `drivers/mqtt.py`, a standard-library MQTT 3.1.1 subscriber that can only send CONNECT / SUBSCRIBE / PINGREQ / DISCONNECT (its own client id `sitewatch-…`, clean session, no will, back-off 5 s to 5 min, at least 60 s after a refused login), one per broker card on `asi/stop_cmd` with the ALLSTOP_MQTT_USER / ALLSTOP_MQTT_PASSWORD login; `StopState` gives `allstop_state` 0 Unapplied, 1 APPLIED (a red pill and bubble, not an alarm), 2 FAIL, 3 no RUN for 5 s (both Critical by the rules), the time-stamp gap and the message count, and each change as a system event; no login, a refused one or 1883 not reachable = "RUN / STOP not read" with the reason and no metric; the reader is closed when its card goes (`Scheduler._close`); SiteWatch's own client is left out of the counts; a vehicle in service with no client on the broker is red ("not connected - it talks to Mobius"). groov RIO: type `groov_rio`, `drivers/groov.py` (GETs only, its self-signed certificate allowed): the no-login health check (Critical when it fails), the broker connection from the All-Stop card's client list (Critical when not connected for 1 minute), and with GROOV_RIO_API_KEY the firmware, model and each named digital channel on / off - the key goes only to the RIO; a RIO connected to a broker gets a card of its own (`mobius_vehicles.find_rios`), and the scan names it on port 443. Connection and STOP times older than 20 hours carry their date. Checked: tests (`test_160.py`, the updated router / reader tests, the full suite) and the live lab - a fake broker sending RUN, STOP x10, FAIL and silence and refusing a wrong login, a fake RIO over HTTPS, a router whose default route goes via the vehicle's dish or an unknown gateway: the pill, the bubbles, the card's status (APPLIED kept it, FAIL and no RUN made it Critical), the Events lines and the Firmware panel as described. Not checked on real devices yet: the EMQX `sitewatch` user, a groov Manage API key and the vehicle routers' SNMP logins don't exist yet.
- **1.5.0** (2026-12-17): Casey, after All-Stop started working on the test PC: two All-Stop cards for one broker (two tractors name it by its WireGuard address, so a VCU-made card read the same five clients and every connect / drop was logged twice); the E-Stop / All-Stop bubble showed both addresses although a VCU uses one; and the other things that cost time on 12-15/16 (secrets.env lines with wrong names skipped without a word, the card asking for a restart that isn't needed, the scan not finding the broker, no way to see which inventory file was loaded, a subsystem-ID clash that is one truck under two Mobius names). Built: the client fingerprint and `same_server()` (`drivers/allstop.py`), `MobiusVehicles.same_brokers()` / `brokers` / `also_at` + `found.apply_also_at()` + `inventory.public_tree` `also_at`, the second-address re-check (`check_also()`, `set_also()` from `runtime.swap_inventory`), `Pipeline._allstop_main()` (a copy logs no connect / drop; note `allstop_same_as`), `stop_mode()` in `_safety_entries` with `history.safety_hop` / `common.js` `safetyHop` (one part: All-Stop with `main` when it names a second address, or E-Stop base) and `by_address` / `byAddress` matching `also_at`, `path.js` "connected since", the Overview's All-Stop line only for All-Stop vehicles, the broker page's second-address list, the secrets.env report and the inventory line on Admin, the EMQX scan probe, the clash `same_base` hint. Not checked on a real broker from the laptop (it can't reach port 18083 there); the mode logic was run against the site's real VCU settings, read-only.
- **1.4.2** (2026-12-14): Casey: a trailer Cerbo's Load read 0 W while the trailer's gear was sending data. Found (a read-only check of that Cerbo and its history on the test PC): its DC system power (860) and AC consumption read 0 - "Has DC system" is off, so the Cerbo doesn't work DC loads out - while the battery's discharge at night gave about 47 W; and its battery monitor had read about +16 A "charging" day and night for two days while the voltage fell each night and the SOC stayed at 100 %. `victron.read` now also reads 855 (DC charger power) and 866 (VE.Bus charge power, negative while inverting; a refusal of either counts as 0). `load_metrics` uses 860 when it isn't 0, else works the DC load out as solar + DC chargers + VE.Bus - battery power (what "Has DC system" does), plus the AC consumption as before. Below -`BATT_SLACK_W` (50 W), from either, the battery reading doesn't add up: no `power_load_w` for that read (a gap, not a made-up 0) and `power_batt_check` 1 with the figures in its note; rules_default makes that a Warning after `for: 30m`, and a site with a charger the Cerbo can't see turns it off per component (`rules: {power_batt_check: {enum: {"*": ok}}}`). `info.load_from` / `info.batt_check` give the power panel's line (left out of the page's facts). Not covered: a reading stuck at a discharging value (it only shows as too high a load), and a Cerbo with no battery monitor (its battery current comes from the charger, so the load works out at about 0, as before).
- **1.4.1** (2026-12-11): the test PC after a trailer Cerbo's Modbus TCP was switched on: the Cerbo read OK at 15:54, its charger was found only at 16:53. `ModbusReader._look` ran before every read, so the sweep had started while Modbus was refused, failed with `ModbusError` and waited `SWEEP_AGAIN_S`. Now `_look` runs only after a read worked, and a sweep a `ModbusError` broke off waits `wait_s` = `SWEEP_RETRY_S` (120 s), doubling per failure up to `SWEEP_AGAIN_S` (`retry_s`), back to the hour once a sweep ends (found or none). Test `test_charger_141`.
- **1.4.0** (2026-12-04): Casey: "get info from the Celona system and get the GPS coordinates from the cell", "why is the charger state and daily solar yield not showing data", and "vehicle routers ... SNMP ... show the router on the vehicle". Found: every Cerbo was read without a solar charger unit (devices.xlsx's Modbus unit empty; a read-only check on one Cerbo found its charger by asking the units), some Cerbos refuse Modbus TCP (off on the units), and the vehicle configs had SNMP off with WAN input dropped. Charger: `victron.find_chargers()` asks register 775 on every unit but 100 (a Cerbo answers "gateway path unavailable" at once for a missing unit; the whole sweep ~7.5 s), `ModbusReader` runs it in the background (`SWEEP_AGAIN_S` hourly while none), several chargers summed, `solar_chargers` lists each state, `Pipeline._charger_event` writes "solar charger found on Modbus unit N" once; `ModbusRefused` names a Cerbo with Modbus TCP off. Router: type `vehicle_router` ("Router", `VEHICLE_ROUTER_TYPES` with `mikrotik` / `westermo`), the Mobius vehicle's IP entry becomes it (same id, so its history carries on), `history` path Router step, `snmp_profiles._router` (sysDescr make / model, hrProcessorLoad, hrStorage RAM, the WAN interface by name, MikroTik health OIDs), `build.TYPE_DEFAULTS` `_ROUTER_SNMP` (`VEHICLE_ROUTER_SNMP_*` refs); a router that doesn't answer SNMP raises `NothingToRead(NO_SNMP_YET)` - quiet, never a Warning. SNMP on the routers is Router Config Tool 3.28.0's (secrets baked in at build time, never in git). Celona: `drivers/celona.py`, `celona_cells.py`, Sites column "Celona customer ID" (`build` adds the "Celona" control group with the `celona_cloud` card, `cso.celona.io` tcp:443, and `data["celona"]`), `GROUP_FIELDS` gain `lat` / `lon`, a host-less reader-only component whose reader is quiet is reachable with `cloud_ok{via}` = 0 (rule `zero: unknown`), so an Orchestrator outage makes the cloud-only APs Unknown, not Offline; map glyph and layer `cell`. `app.js` `checkNewCards()`: a live id the page's inventory doesn't have fetches `/api/inventory` again (at most every 10 s; ids still missing are never asked for again) and redraws the page (not Admin) at its scroll position - before, an open page showed new Mobius vehicles, Celona APs and scan adds only after a reload. Tests: `test_power_140`, `test_router_140`, `test_celona_140` (a fake Orchestrator, made-up serials and positions).
- **1.3.0** (2026-12-04): Casey's list with the test PC's report (1.2.0): duplicate subsystem IDs and DKS values, an E-Stop / All-Stop bubble beside the VCU, the All-Stop's license, a trailer's coverage Range not saving, and Starlink vehicles shown on Rajant. Found: both IDs and each VCU's All-Stop broker / base E-stop are in Mobius's VCU settings table (one row per setting per VCU, a few writes a day; the same table holds the All-Stop login, never read); one subsystem ID on two vehicles' VCUs and two VCUs under one vehicle name; the map's side panel rebuilt itself every 5 s (`fillSide()`), so Save sent an empty range = Clear; the path showed Rajant for every vehicle not marked Celona. Built: `drivers/vcu_settings.py`, map type `vcu_setting` (sheet Setting column), the dup metrics and rules, the Vehicles page panel, `mobius_vehicles._safety_entries()` + type `estop` + the `estop` branch hop (`history.safety_hop()`, `path.js` `.hop-stack`, the mini path's `.mp-branch`), `AllStopReader.ignition_license()` / `emqx_license()`, `map.js` `makeCoverageEditor()` kept across refreshes, `catalog.NETWORKS` / `vehicle_network()` + `PUT /api/admin/vehicle-network` (settings `vehicle_network`, `found.apply_networks()`).
- **1.2.0** (2026-12-03): Casey's list with the test PC's report (1.1.0 installed by the updater, health check passed): choose what the Overview shows; the Mobius Server card Unknown with no address and no way to remove it (its devices.xlsx NTRIP client row: no Mobius table mapped for it, and one Unknown row coloured the card; only scan-added devices had a Remove). Found in the report: every Mobius server card showed the site's assets and clients (`_MobiusDb.client()` let the site's `influx_url` win). Built: the roll-up skips `unchecked` components, `found.apply_removed()` + `removed.json` + Remove on the device / card pages (admin) + Admin's Removed list, `reads_site_db()` / `NothingToRead` / `site_mobius_server()` (+ the server card's address and note), `js/view.js` (`sw_view`).
- **1.1.0** (2026-12-02): Casey's list with the test PC's report: the Tachyon table (blue / green / yellow / red), two Windows servers not found (the nightly scan covers their network and found a third server there; the two answer nothing from the test PC), coverage by tower (none set), All-Stop status, Rajant warnings (a vehicle's radio flapped 207 times in 24 h on `read_ok`), hiding that didn't (a read-only check of the Mendon InfluxDB: three parked vehicles had fresh rows only in two server-written tables), order by color, Mobius servers without cards of their own (the Add dialog pre-selected the Mobius Server card; one server was added 4 times). Built: `link_quality.py` (+ `Metric.note`, the install-RSSI rule dropped), `read_ok` `for: 5m`, `quiet.js` (Mobius time only for unchecked groups; quiet vehicles leave the map; the Overview's map follows `sw_show_hidden_overview`), `js/order.js` (`sw_order`), `found.own_cards()` (once, flag `own_cards` in added.json) + `own_card()` / `remove_added()` / `add_address()` / `port_report()` (`ONE_TIMEOUT_S` 3 s), `PUT /api/admin/coverage` + site setting `coverage` (wins in `/api/inventory`, `coverage_from: "map"`), `drivers/allstop.py` + type `allstop` + `views/allstop.js` + `js/allstop.js`.
- **1.0.0** (2026-11-13): Casey: "the docker can check for an update, let the admin choose daily, weekly, hourly", "the tiles are fluid and size can be modified by each user on the overview tab especially when in full screen mode", a Windows server reachable by Remote Desktop that neither ping nor the scan found, and the new name SiteWatch with nothing of the old one left. The test PC's log: `KeyError` on a removed auto vehicle in every Mobius update (`swap_inventory` only handled additions: now `MobiusPoller.prune(inv)` + `Scheduler.prune(comp_ids)` + the pipeline's unchecked list; `_link` skips a missing group) and `RuntimeError: File descriptor … is used by transport` (a timed-out ping closed its socket while its cancelled `sock_recv` was still registered: now `loop.add_reader` with `remove_reader` before `close`). VictoriaMetrics write errors name their type when the text is empty. Updates: `update_every` / `update_install`, `next_check`, the automatic install, `deploy/compose-updater.ps1` + `SITEWATCH_UPDATER`, `compose.yaml` mounts `./updates`. Scan: `alive_extra`, open ports for other hosts, Add for them, one address. Overview: `widgets/splitter.js` (pointer + arrow keys), `home.js` layout in `localStorage` `sw_home_layout` (`{normal: {cols, mapVh, size}, wall: {cols, panelsVh, size}}`), `--home-scale` and em-based panel sizes, full screen `--home-base: clamp(14px, 0.9vw, 28px)`, one column below 900 px. The name: the package `sitewatch`, `SITEWATCH_*` and `SW_*` settings, `sw_` browser keys, the `sw=` ticket (`swReport`, `swVersion`, `swSite`, `SW-YYMMDD-XXXX` ids), the measurement `sw` (series `sw_<metric>`), the network `sw`, `sw_updater.py` and `sitewatch-updater.*` (`HOST_VERSION` 2), the image `ghcr.io/quesito350/sitewatch`, a new repository from one commit; `tests/test_name_100.py` fails the build on any spelling of the old name or its short form, in a file or a file name.
- **0.11.0** (2026-11-12): Casey: "pull all the SNMP data and let the user filter it" and "pull all the VCU telemetry data from influx". Mendon's Mobius InfluxDB (read-only check): 760 measurements, 708 with the Vehicle tag, 1,579 fields - the explorer read the first 60, the last 10 minutes, 300 per group. `mobius_explore`: up to 1,000 measurements, a pass every 2 min one query at a time with a 0.1 s pause (the first pass looks back 24 h: 137 s on Mendon), each field's last value kept for a week (`kept`, 3,000 per group: Mendon's busiest vehicle has 1,947 values in 243 tables), `history()` = `SELECT mean(...) GROUP BY time(...)` for a value it has seen (`GET /api/mobius/{group}/history`, 1 h - 7 d, 400 points, cached 60 s; 0.05 s for 6 h on Mendon). `views/mobius.js`: Fresh / Everything kept, count, CSV (`js/csv.js`), click-to-chart. `drivers/snmp_walk.py` + `GET/POST /api/snmp/{comp}/all` + `views/snmpall.js` on the device pages.
- **0.10.1** (2026-11-10): the change request page was renamed "Support and Test Tickets" and gained request types (another writer, while 0.10.0 was built); its SiteWatch paste opens a ticket as a Network problem (`NET-` number, no approval step) unless the ticket names a `kind`. SiteWatch's wording follows; the setting keys stay `ncr_url` / `ncr_location`.
- **0.10.0** (2026-11-10): Casey: "make the Report a problem button so that any person can press it and it creates a ticket for the network change request dashboard", a log download on the Admin page, the error log attached to the ticket, and "selectable area coverage maps to show signal range by tower". The change request page is a Claude page whose requests live in its own database - only a signed-in person can write there, so SiteWatch can't. `POST /api/problem` (anyone, same origin, 10 an hour per address) keeps the full zip (`problem_ticket.ReportStore`) and returns the ticket; one click copies it (`sw=<value>`) and opens the page (Admin setting `ncr_url`), where "Paste from SiteWatch" + Ctrl+V fills the form and the person submits - claude.ai doesn't hand a link's `#` part to the page (checked live on the page's runtimes 0.2.75 and 0.2.96), so the clipboard carries it. `/api/admin/problem-reports[/{id}]`, `/api/admin/log`. Coverage: Groups sheet `Coverage m`, `Antenna bearing`, `Beam width` -> group `coverage_m`, `bearing`, `beamwidth` (`build._coverage` checks them) -> `map.js` draws circles / sectors (flat-earth offsets, three bands) under the links, a Layers section with All / None (`cov:<id>` layers, off by default). Tests: the history test reads a healthy trailer (t48's worn battery goes dark on long nights), and the two "TEST-NET never answers" checks skip on a network whose web filter accepts every connection.
- **0.9.9** (2026-11-10): Casey: a map at the bottom of the Overview, the errors as toasts that show for 30 s instead of the list, an Errors button next to Map, a full-screen Overview, and "when you go to map view it changes from live to history" (opening an event goes to History for its hour - `eventLink` - and `nav()` kept that mode on the Map, which only shows the live state). `map.js` `embedded` (no title or side list) under `home.js`'s panels; `toasts.js`: `problemRows()` = `attentionRows` over every tab's groups less the quiet ones; toasts from the live updates - new or worse only, one summary while the page settles (10 s), the same key again after 5 min unless worse, 4 at most + "+N more", hover / focus pauses; `app.js`: the Errors tab button and drawer (`fillAttention`), the wall layout (`body.wall`, the Fullscreen API when allowed, `#/overview?full=1`, Esc / `fullscreenchange` leave), the Map route always Live (`parseHash`, `nav`) with the Live / History buttons hidden. Browser-only; checked in the lab (a hidden Browser pane never runs requestAnimationFrame, so the lab page ran in a same-origin frame with a timer-driven one).
- **0.9.8** (2026-11-10): Casey turned on SNMPv3 on a Tachyon and could not see it; the report said `SNMP error: no access (item 1)` - the radio refused the v2c read (SNMPv2 off, or another community). `SnmpReader.hint()` adds what to change, by SNMP version and type: v2c refused / no answer name the community entry (never its value), a Tachyon adds 'SNMPv2 on in its SNMP settings'; v3 unchanged. `FakeSnmpAgent(refuse_v2=True)`. Fixed: `Pipeline.ingest` merged each result's info into the old one, so `read_error` / `vendor_error` / `reader` stayed after a good read (the COW Cerbo showed a stale Modbus timeout beside its values) - a result with `read_ok` = 1 now drops those it does not carry (`READ_NOTES`). The same report showed the event loop stalling again (174 over 250 ms in 10 min, longest 6.4 s) - waiting for the slow-step finder's report.
- **0.9.7** (2026-11-10): Casey: Fit the site zoomed out (one Mendon vehicle's last GPS fix was 4,600 km away) and "can you not get client info and vehicle IPs/names from the Influx database". `map.js`: the site area = the places' median, radius max(2 km, 1.5 x the farthest place); Fit and the first view fit what is inside, a 'Far from the site' list for the rest; simulator vehicles a default-off layer (`sw_map_layers` gains `on`). Mobius map: type `vehicle` (text values `vehicle_ip/mac/make/model/type/comms`, `mobius_map.TEXT_VALUES`) and mobius_server `client_address` / `client_state`. `MobiusPoller` reads the identity every 10 min (7 d first), `simulated()` (SIM_ name, loopback IP, zero MAC), `extend()` takes on added components (no second reader), `_link` / `_build_tables` split out. `mobius_vehicles.py` + `found.merge_added` (group fields `mobius_asset`, `model`; link-only entries) + `load_site_inventory(mobius=)`; `Runtime._vehicles_from_mobius` every 60 s rebuilds and `swap_inventory`s (the Mobius reader extended; a changed address retargets its poller). Component `optional`: its Offline never makes its group Offline (the Vehicle IP: the VCU says whether a vehicle runs). `MobiusServerReader` reads the connections (24 h first, then 5 min; fields only - never the UserName tag). `test_vm_e2e` counts a mains-powered radio's points: the example's worn-battery trailer Cerbo goes dark on short November days. Mendon (read-only check): identity for 23 vehicles in 2.2 s; 14 added, 5 linked (2 by IP), 4 simulated; 7 open client connections.
- **0.9.6** (2026-11-06): the test PC's problem report showed every device at 0.7-2 s ping (3-8 ms from a laptop) and static files taking up to 3 s: the event loop was blocked. Measured causes: `httpx.AsyncClient()` loads the certificate bundle (~200 ms, synchronous) and the readers made one per poll - now `httpclient.client()` with one shared `ssl` context (~0.1 ms); SNMP v3 `aes_cfb` imported `cryptography` modules per packet (1.2 ms -> 0.003 ms). `stalls.METER` (a runtime task) records stalls; `reach` leaves out ping / connect times that overlap one (a reply still counts); health, the problem report, an Info note (10+ stalls over 0.25 s in 10 min) and Admin → Server speed show them; Admin's finder turns on asyncio's slow-callback log for 5 minutes. httpx's per-request INFO log lines are off (they filled the problem report's log). Mobius clients: `MobiusServerReader` reads the mapped `mobius_client` values from the clients table with its count (`mobius_clients.py`, `/api/mobius/clients`, `views/clients.js` on the Control Room tab and the Mobius Server page; new Mobius map type `mobius_client`, metrics `host_disk_used_pct`, `client_fps`, `client_uptime_s`). Map layers: `map.js` Layers panel (places by kind, running / parked / grey vehicles, links, trails, names) in `localStorage` `sw_map_layers` (the old `sw_map_hide_parked` = the parked layer); Fit the site fits what is shown.
- **0.9.5** (2026-11-06): Feedback - `feedback.py`, SQLite `feedback` (additive, never pruned), `POST /api/feedback` (anyone, same origin, rate limited per address in memory, text and note masked), the admin list and `PUT` (each change an `admin` event), `js/feedback.js` + Admin → Feedback, the morning report's line and newest New ones (the Teams card without markdown from the sender), problem reports counts only. The moving map - `positions.py` heading (saved, after 2 m) and a 2-minute trail (memory; a jump over 500 m starts a new one), `MobiusPoller.poll_positions` / `watch`, `Runtime._track_vehicles` (every 3 s while watched, 15 s after an error, logged once), `/api/map/vehicles` `every_s`; `map.js` glides, turns and draws trails; a hidden tab stops asking. Measured on Mendon's InfluxDB 3: the 30-second position query takes 20-210 ms.
- **0.9.4** (2026-10-28): dashboard notes are to-dos (banners) or `model.Info` (a `str` subclass: the `live_pollers` summary, "No VictoriaMetrics configured") shown under the footer's "What's checked" (`/api/meta` `notes` / `info`; the problem report marks "(info)"); `found.merge_added` returns the kept entries and `load_site_inventory` removes added devices the inventory has itself from `added.json` (like `apply_overlay`), reported once as `discovery` system events instead of a note at every start; `Discovery.add` passes its own `StateFile`.
- **0.9.3** (2026-10-28): the Mobius database found by itself (`influx.find_database`, + Sites "Mobius database"; 0.9.2 read nothing when the inventory named none); `positions.py` + `/api/map/vehicles`: every Mobius vehicle's last position and link, kept in `state/positions.json`, the position table's first ask 7 days back; the map: parked vehicles faded at their last position (Hide / Show), grey pins for Mobius names not in the inventory; the Overview tab (`views/home.js`, the start page; "Needs attention now" shared in `common.js`); problem reports: position counts only, `status.json` without GNSS lat / lon; the fake InfluxDB wants a database, as the real one.
- **0.9.2** (2026-10-27): the Mobius mapping - per-value map from devices.xlsx's Mobius map sheet (+ Sites "Mobius vehicle tag"), `MobiusPoller` keeps last values (24 h first pass, then 2 min) and knows who is not communicating, `MobiusServerReader`, a time limit on every InfluxDB query (InfluxDB 3: `probe-influx`, the age reader, the explorer's tag values); the explorer reads the mapped tables first and never takes a user-name tag; `vcu_supply_v` 11.5 / 10.5 V; Scan now saves the typed networks first.
- **0.9.1** (2026-10-27): Admin → Found on the network → "Also scan these networks" (`discovery_ranges` setting: private IPv4 only, at most 32 networks and 65,536 addresses; used by Scan now and the nightly scan).
- **0.9.0** (2026-10-27): the discovery scan (`discovery.py`, `found.py`): Mobius servers / InfluxDB / NTRIP casters by port, Cerbo GX by Modbus, Windows PCs by NetBIOS, SNMP devices with the site's own logins only after a no-login probe; moved devices followed (`retarget`, `addresses.json`), new ones on Admin → Found on the network with Add (hot-add, `added.json`), Ignore and a CSV for `import-devices`; nightly at `discovery_time`; `scan` command; Sites sheet Subnets → `discovery.ranges`.
- **0.8.0** (2026-10-21): Rajant / Tachyon vendor values; cell modem readers (Sierra ALEOS SNMP, ALMS for XR80 / XR90, MikroTik LTE, OpenWrt + `sw-cell.sh`); Starlink gRPC-Web status; WireGuard tunnels from Netmaker (+ gateway group, sheet columns Netmaker URL / host / API address); the Mobius explorer and the Mobius data sections; status tiles filter the cards; Live hides what has gone quiet (Admin → Live view); `probe-netmaker`, `probe-starlink`, `probe-snmp --type cell_modem`; the admin page lists the inventory's device logins (set or not).
- **0.7.0** (2026-10-21): device readers - SNMP v2c / v3 (Rajant, Tachyon, switches; standard MIBs), Modbus TCP (Cerbo GX), the Mobius InfluxDB reader driven by a mapping + `probe-influx`; one `DevicePoller` per device with `read_ok`; probe commands; `install.sh --secrets` asks for the inventory's login names; new dependency `cryptography` (AES for SNMP v3).
- **0.6.0** (2026-10-21): live mode pings every device and checks its service ports (`drivers/reach.py`); the Map page (`slippy.js`, `map.js`, Lat / Lon on the Groups sheet, `map_background` + CSP); Report a problem (admin zip, page error capture, log buffer). Device readers moved to 0.7.0.
- **0.5.5** (2026-10-21): release.py starts the image workflow itself and waits for it (`build_image`), so each release also publishes the test-install image; the workflow is `workflow_dispatch` only.
- **0.5.4** (2026-10-21): the test-install image on GitHub's registry (`ghcr.io/quesito350/sitewatch`), built and smoke-tested by a workflow on each tag. The root `compose.yaml` pulls it (a `site` folder replaces `SW_INVENTORY`, demo without one); `compose.build.yaml` builds from a checkout. `WINDOWS_TEST.md` Way A uses the image, with help for old installs and "git is not recognized".
- **0.5.3** (2026-10-20): public repository (fresh history; 0.4.0-0.5.2 in the private archive). Site details out of the code: `SITE_DEFAULTS` and the two subnet rules became the Sites sheet of devices.xlsx. Made-up addresses (10.200/16), serials, MACs and a neutral location (Salt Lake City) in the example, tests and docs, plus a test that allows only made-up private ranges. The update check and download work without a GitHub token.
- **0.5.2** (2026-10-20): developer / test install from git: top-level `compose.yaml` + `deploy/Dockerfile.dev` (the release's packages from PyPI, hash-checked), `SITEWATCH_DEPLOY=compose` (one-time admin password in the log, Approve/Upload refused with the git commands). `WINDOWS_TEST.md` Way A. `secrets.env` with a byte-order mark is read.
- **0.5.1** (2026-10-20): `install.sh` creates the host account for id 10001, so it works on Ubuntu 26.04 (Rust coreutils). Added `deploy/WINDOWS_TEST.md` for Docker Desktop test PCs.
- **0.5.0** (2026-10-15):
  - Docker install for a site Ubuntu server, offline-capable: vendored wheels with a hash lock, image tars, hidden-input secrets, a hashed admin password, a rollback tag.
  - Daily update check (06:00 site time) with admin approval. A host-side systemd updater builds, switches, health-checks and rolls back. Offline zip upload.
  - Admin sign-in and the Admin page.
  - Morning report (06:30) to Teams / Graph / SMTP, always sent, with a preview page.
  - System events (updates, reports, sign-ins).
  - `secrets.env` read by the app.
  - Docker mode never falls back to in-memory history.
  - The release check refuses tokens, webhook URLs and hashes, and needs the wheels.

- **0.4.1** (2026-10-15):
  - Redundant backhaul (Tachyon + Rajant mesh) is the default wiring; a link down is a Warning.
  - Location-level "No device answers" reason.
  - Simulator "60 GHz link down" fault.
  - `--backhaul tachyon` keeps the chain.

- **0.4.0** (2026-10-15):
  - Renamed to SiteWatch; git + GitHub Releases.
  - VictoriaMetrics on this PC (`tools\fetch_vm.py`), plus its end-to-end test.
  - Real Mendon layout via `import-ipam` / `import-rajant` / `import-devices` / `build-inventory`.
  - `switch` type, Tachyon link pairs with install RSSI, and backhaul dependencies across groups.
  - The root cause is named in "Unreachable via" reasons; the last failed check counts as down; the scheduler re-checks the parent.
  - DHCP-ready identity (serial / MAC / hostname / address), `AddressBook`, address and firmware change events.
  - A 60 GHz links panel; a DHCP tag in tables.

- **0.3.0** (2026-10-14):
  - Web UI: three tabs, overview cards, detail pages for vehicles (path chain), locations (power panel) and stations, plus a component page.
  - Live/History with 1 h, 24 h, 7 d, 30 d and custom ranges.
  - Events drawer, What's new, help, light/dark, simulator fault box.
- **0.2.0** (2026-10-14): rules, pipeline, events, stores, simulator + backfill, REST + WebSocket.
- **0.1.0** (2026-10-14): inventory, catalog, `check-inventory`.
