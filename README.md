# SiteWatch

A browser dashboard for one autonomous site. It shows whether the comms chain **Mobius Server ↔ Mobius Clients ↔ vehicles** is healthy. It also covers the infrastructure in between: Rajant, Celona, Starlink, Tachyon 60 GHz, Ubiquiti, the trailers' switches, and their solar and battery.

It has a **Live** view and up to **30 days of History**. It opens on the **Overview**: a panel each for Vehicles, Control Room and Infrastructure, with a few headline numbers and a chip per vehicle, desk and location, and the site map under them (0.9.9). New problems pop up at the top right for 30 seconds, and the **Errors** button lists everything that needs attention now. **Full screen** puts the Overview on the whole screen for a wall display. The three tabs show a card for every vehicle, desk and location, and each card opens a detail page. The **Map** shows the locations and every vehicle where its GPS last put it (parked ones faded at their last position; vehicles Mobius knows but the inventory doesn't in grey). Running vehicles move on it as they drive, pointing the way they go, with a line behind them for their last 2 minutes. The **Feedback** button sends a request, a problem or an idea to the admins, who track it on the Admin page.

> **Version 0.6.0** adds:
> - a **Map** of the site: a pin per location in its live status colour, the vehicles and the 60 GHz links (satellite images when online, a plain grid offline)
> - the first **real device checks**: in live mode every device with an address is pinged and its service ports are checked
> - **Report a problem**: an admin downloads one zip for whoever looks into an issue
>
> It still starts in simulated mode on the **real Mendon layout**. Next is 0.7.0, the device readers: Rajant SNMP v3, Tachyon read-only SNMP, switch SNMP, Cerbo GX and Mobius InfluxDB. See ARCHITECTURE.md → *Roadmap*.

Source: **github.com/Quesito350/SiteWatch** (public). Every version is a tagged GitHub Release with its zip and `.sha256`.

## Try it on this PC

1. Double-click `run_demo.bat`.
   - The first run installs the Python packages, which needs internet.
2. It builds 30 days of simulated history for the demo site. This takes about 15 s.
3. It then opens **http://127.0.0.1:8080**.
4. Close the window to stop it.

Command-line equivalent:

```
python run.py dev                                              # demo site
python run.py dev --inventory ..\sites\mendon\inventory.yaml   # the real Mendon layout
python run.py check-inventory ..\sites\mendon\inventory.yaml
```

**Admin page on this PC:** the console prints a one-time admin password at every start. It is never stored.

**History between runs:** run `python tools\fetch_vm.py` once. It downloads VictoriaMetrics v1.154.0 into `tools\vm\` with a checksum check. `dev` then starts it by itself and keeps 30 days of history in `%LOCALAPPDATA%\SiteWatch\`. A restart only fills the gap since the last run. Without it, history lives in memory and is rebuilt on each start.

## Test install from the published image (Docker Compose)

Every release is also published as a Docker image on GitHub: `ghcr.io/quesito350/sitewatch`. A test PC with Docker Desktop (or any Docker host) needs no Git, no build, no Ubuntu and no `install.sh`: two files and a `site` folder.

```
mkdir C:\SiteWatch; cd C:\SiteWatch
curl.exe -L -o compose.yaml https://raw.githubusercontent.com/Quesito350/SiteWatch/main/compose.yaml
curl.exe -L -o .env https://raw.githubusercontent.com/Quesito350/SiteWatch/main/.env.example
mkdir site                          (put the site's inventory.yaml in it; without one you get the demo)
docker compose up -d
```

- **Update:** `docker compose pull`, then `docker compose up -d`. Or, once, the PC's updater (1.0.0): copy `deploy/compose-updater.ps1` next to `compose.yaml` and run `powershell -ExecutionPolicy Bypass -File .\compose-updater.ps1 -Install` in Windows PowerShell - then **Admin → Updates** chooses how often to check and whether to install a new version by itself (pulled, restarted, health-checked, and put back when it isn't healthy).
- **Admin password:** a one-time password is printed by `docker compose logs app`. A fixed one and the other secrets can go in `dev-secrets\secrets.env`.
- **The image** is built on GitHub by `.github/workflows/image.yml` from `deploy/Dockerfile.dev` with each release: `build.bat` starts it and waits for the result. It is only pushed after a smoke test. It is the server image, with the release's Python packages, checked against `deploy/requirements.lock`.
- Without the PC's updater it has no in-app updates or rollback: the Admin page shows the update commands instead.
- **From a git checkout** (unreleased changes): `docker compose -f compose.yaml -f compose.build.yaml up -d --build`.

The full steps, with help for old installs and for "git is not recognized", are in `deploy/WINDOWS_TEST.md` → *Way A*.

## Install on a site server (Ubuntu, Docker)

You need an Ubuntu Server 22.04 or 24.04 machine (or a Proxmox VM) with Docker Engine and the compose plugin. A server without internet needs Docker installed beforehand: the Ubuntu packages `docker.io` and `docker-compose-v2`.

1. **On this PC:**
   - `build.bat` makes `..\SiteWatch_v<version>.zip`, which includes the Linux Python packages.
   - `python tools\fetch_images.py` writes `..\images\` with the two Docker images and `SHA256SUMS`.
2. Copy the zip, the `images` folder and the site's `..\sites\<site>\inventory.yaml` to the server.
3. **On the server:**
   ```bash
   python3 -m zipfile -e SiteWatch_v0.5.0.zip .
   cd SiteWatch_v0.5.0
   sudo bash deploy/install.sh --images ../images --inventory ../inventory.yaml
   ```

`install.sh` does the following:
- It checks the server.
- It loads the images.
- It asks for each secret with hidden input and stores them in `/opt/sitewatch/secrets/secrets.env` (mode 600). The secrets are the admin password, the Teams webhook and the mail login, plus an optional GitHub token (not needed: the repository is public).
- It builds the app image with no internet and starts it.

The dashboard then runs at `http://<server>:8080`. It starts in simulated mode, clearly marked; `--mode live` checks the real devices with ping and their ports (0.6.0). Re-run `install.sh` at any time: it keeps the data. `--secrets` asks for the secrets again.

**Never** remove the Docker volumes: they hold the history and the events. `deploy/HARDWARE_TEST.md` is the checklist for a first install.

**Updates:**
- Every morning at 06:00 (site time) the server checks GitHub for a newer release.
- A banner offers **Review update**. Only a signed-in admin can **Approve**, **Remind me tomorrow** or **Skip this version**.
- An approved update is checked, then built and installed by the server's own updater. If the new version is not healthy within a minute, the updater goes back to the previous one.
- **Sites without internet:** upload the zip and its `.sha256` on the **Admin** page.

**Morning report:**
- It is sent every day at 06:30 to Teams and/or e-mail, including when everything is green.
- Set it up on the Admin page. Preview it on the **Morning report** page.

## A site's devices: one spreadsheet

Site data lives **outside this folder and outside git**, in `..\sites\`. It holds IPs, names and serials of real sites.

```
python run.py import-ipam   "<site IPAM>.xlsx"             --sheet ..\sites\devices.xlsx --site mendon
python run.py import-rajant "<site snapshot>.mesh"         --sheet ..\sites\devices.xlsx --site mendon
python run.py import-devices ..\sites\extra-devices.csv    --sheet ..\sites\devices.xlsx --site mendon
python run.py build-inventory ..\sites\devices.xlsx --site mendon --out ..\sites\mendon\inventory.yaml
```

- **Import steps:**
  - **IPAM sheet:** trailers, COW, switch, Cerbo GX, Rajant, and the Tachyon pairs with their link name, master/slave end and install RSSI. The login rows at the top of that sheet are skipped and never read.
  - **BC|Commander snapshot:** reads serial, name, model, firmware, IP, MAC and DHCP/static for every BreadCrumb. It matches the IPAM rows by IP and adds vehicles and Tremonton. Mesh keys and passphrases in the snapshot are never read.
  - **devices.csv:** the V&V radio-monitor format (`name, site, type, ip, serial, model, firmware`), plus optional `group, kind, mobius_asset`.
- **`devices.xlsx`** has a **Sites** sheet, a **Groups** sheet (vehicles, trailers, COW, towers, stations) and a **Devices** sheet, with drop-down lists. Edit it freely: re-imports keep your edits and only refresh IPs, firmware, serials and MACs.
  - **Sites:** one row per site, with the name shown in the dashboard, the time zone, GPS (for the solar figures), the Mobius InfluxDB URL, *Mobius database* (optional - empty means the one holding the Mobius map's tables) and *Mobius vehicle tag* (the tag naming the vehicle, e.g. `Vehicle`), the site's *Subnets* (where the snapshot import puts a Rajant on that site) and its *Infrastructure subnet* (where an unnamed Rajant is a tower). `build-inventory` reads it. Without a row, it uses defaults and says so.
  - **Vehicles:** fill in their *Mobius asset* (the vehicle's name in Mobius) to get VCU and GNSS checks (set *Has VAI* for VAI).
  - **Mobius map:** where each Mobius value is - one row per value: Site (empty = every site), Type, Value (the dashboard's name, e.g. `vcu_comms_latency_ms`), Mobius table, Field (empty = `Value`), Text values (e.g. `Fixed=4, Float=5, (empty)=0, *=1`). The real table names stay in your devices.xlsx, never in this repository.
  - **Monitor = no:** marks spare or turned-off devices.
  - **No password columns.** Logins are named once per device type and typed on the server.

## Map, live checks and problem reports

- **Status tiles** (top of each tab): click Critical, Warning, OK, Offline or Unknown to show only those cards; click it again or **Show all** for everything. The address keeps the choice (`#/vehicles?show=critical`), so a refresh or a shared link shows the same.
- **What has gone quiet** drops off Live: a vehicle, station or location none of whose devices has answered for an hour (fresh Mobius data counts as an answer) leaves the Live cards, the tile counts and the map. Each tab says how many are hidden, with a **Show them** switch. History, the group's own page, alerts and the morning report keep it. **Admin → Live view** sets the time (0 = never) and the tabs it applies to.
- **Map** (the Map tab):
  - a pin per location in its live status colour, the vehicles where their GNSS (or the Mobius data) last put them, and the 60 GHz links as lines
  - hover for the reason, click for the location's page
  - positions: the **Lat / Lon** columns of the Groups sheet in `devices.xlsx`; `import-rajant` fills them from the radios' GPS (a typed position wins), then `build-inventory`
  - background: **Admin → Map** (satellite, street map or none). The viewer's browser loads the images straight from the provider; offline it is a plain grid, with the pins still placed by GPS
- **Live checks** (`SW_MODE=live`, or `install.sh --mode live`):
  - every device with an address is pinged (4 echoes: latency and loss), and its service ports are checked (`checks: ["tcp:18080"]` in the inventory, added by type for the Mobius server, InfluxDB and the GNSS base; Starlink through its `target`)
  - a device that answers nothing for 3 polls is Offline; the existing "Unreachable via" logic works as with the simulator
  - the device readers (below) add the devices' own values
  - the site firewall must let the server ping the device networks; when ICMP is filtered, the port checks still count
- **Vehicles from Mobius** (0.9.7): every vehicle Mobius knows gets its own card, pin and VCU / GNSS values by itself, with its Mobius type, model, IP (pinged) and MAC - no devices.xlsx row needed. A vehicle devices.xlsx has is linked by its Mobius name or by a device with the same IP; the Mobius simulator's vehicles are left out (a map layer, off). Needs the Mobius map's `vehicle` rows.
- **Map layers** (0.9.6): the **Layers** button, top left on the map, switches each kind of place, running / parked / grey vehicles, the 60 GHz links, the vehicle trails and the names on or off; each browser remembers its own choice.
- **Mobius clients** (0.9.6): the Control Room tab and the Mobius Server's page list every client PC Mobius reports, with its CPU, memory, disk, frame rate and Mobius uptime (values from the Mobius map's `mobius_client` rows).
- **Server speed** (0.9.6): **Admin → Server speed** shows how often the server was held up; ping and port times measured meanwhile are left out instead of raising latency alarms.
- **Feedback** (header, 0.9.5): anyone sends a request, a problem or an idea - no sign-in, the name is optional. Admins see the list on **Admin → Feedback** and set each one's status (New, Planned, In progress, Done, Won't do) and a note; every change is in Events, and the morning report lists the new and open ones.
- **Report a problem** (header, 0.10.0: anyone): say what's wrong and press Create ticket, then Copy the ticket and open the page - on the Support and Test Tickets page (it opens it as a Network problem), Paste from SiteWatch + Ctrl+V fills the form with the dashboard's error log attached; the person picks their team and submits it there. The full report (version, status, 7 days of events, log lines, the inventory, the page's errors - never secrets) stays on the server: Admin → Report a problem lists them and sets the page's link. Since 1.7.0 each kept report also has what SiteWatch read in the 2 hours before it, and the ticket names the report so it can be attached. A red dot on the button means the page caught an error.
- **Solar charger** (1.4.0): a Cerbo GX finds its solar charger's Modbus unit by itself (devices.xlsx's **Modbus unit** column is no longer needed); the charge state and daily yield follow, and Events says which unit. A Cerbo whose Modbus TCP is off reads nothing - turn it on (Settings → Services → Modbus TCP). Since 1.4.2 the load is worked out from the battery and the solar when the Cerbo's "Has DC system" is off, and a battery that reads more charging than the solar and chargers give (a stuck battery monitor) is a Warning after 30 minutes.
- **The vehicle's router** (1.4.0): the address a Mobius vehicle is pinged at is its **Router**, in the path between the radio and the VCU; over SNMPv3 (`VEHICLE_ROUTER_SNMP_USER` / `_AUTH` / `_PRIV`) its make and model, CPU, memory, WAN traffic and temperature. Routers get SNMP with Router Config Tool 3.28.0; until then they are pinged only and say so.
- **Celona cells** (1.4.0): the Sites sheet's **Celona customer ID** and `CELONA_API_KEY` in secrets.env give every Celona AP a card and a Map pin (Layers → Celona cells) from the Celona Orchestrator, the Edge a Control Room card. Down = Critical; a radio down, SAS not authorized or PTP not synced = Warning.
- **VCU settings check** (1.3.0): duplicate subsystem IDs and DKS values between vehicles' VCUs, and one vehicle name on two VCUs - a Warning on the VCU, the list on the Vehicles page, Events lines. Needs the Mobius map rows of Type `vcu_setting` (Setting column: `<tag> = <setting name>[, <name>]`).
- **E-Stop / All-Stop** (1.3.0): each vehicle's All-Stop broker and base E-stop from its VCU's settings, in a bubble below the VCU (and a dot on its card), pinged; a broker nobody added gets an All-Stop card. The All-Stop card shows Ignition's license (no login) and EMQX's when it has one. Since 1.5.0 the bubble shows only the system the VCU uses: **All-Stop** with its broker (and "connected since") when the VCU's All-Stop setting is on, **E-Stop** with its base E-stop when it is off (not in Mobius: the base E-stop if it has one); a vehicle in E-Stop mode no longer says "All-Stop: not connected". A subsystem-ID or DKS clash whose VCUs use one base E-stop says it is probably one vehicle under two Mobius names.
- **A vehicle's network** (1.3.0): as admin, set Rajant / Starlink / Cell / Celona on the vehicle's page; devices.xlsx's Access column takes the same.
- **Choose what to show** (1.2.0): on the Overview, pick the vehicles, servers and locations this browser shows - the panels, the Overview's map, the pop-ups and the Errors list follow it; the tab pages, alerts and reports keep everything.
- **Remove from SiteWatch** (1.2.0): as admin, remove any device or card (devices.xlsx's too) from its page; Admin → Found on the network → Removed from SiteWatch puts it back. devices.xlsx is not changed.
- **Tachyon link quality** (1.1.0): Excellent (blue), Good (green), Marginal (yellow, a Warning), Near drop (red, Critical) from RSSI, SNR and MCS - on the map's 60 GHz lines, the trailer pages and each Tachyon's values.
- **All-Stop** (1.1.0): add the All-Stop broker with **Add a device by address** (type *All-Stop broker (EMQX)*, ports 1883, 18083) and put an EMQX API key (EMQX dashboard → System → API Key) in secrets.env as `ALLSTOP_EMQX_KEY` / `ALLSTOP_EMQX_SECRET`. Its card lists the connected vehicles, base e-stops and Ignition and the messages a minute; each vehicle's card says whether it is on All-Stop. Only reads. Since 1.5.0 the scan finds the broker (EMQX's status page on port 18083), and one broker reached at two addresses (e.g. its WireGuard one, named by some VCUs) is **one card**: SiteWatch sees the same clients connected at the same moment on both, keeps the second address on the card ("WireGuard <address>, used by ...", read again every 10 minutes) and logs each connect / drop once. Admin → Secrets on this server lists secrets.env lines that were left out (line number and why, never a value) and which inventory file was loaded.
- **All-Stop RUN / STOP** (1.6.0): make an EMQX user that may only subscribe to `asi/stop_cmd` (EMQX dashboard → Access Control → Authentication, then Authorization: allow subscribe on that topic, deny everything else) and put it in secrets.env as `ALLSTOP_MQTT_USER` / `ALLSTOP_MQTT_PASSWORD`; this server must reach the broker's port 1883. The All-Stop card then shows **Unapplied** (green), **APPLIED since ...** (red, no alarm), **FAIL** or **No RUN** (red, Critical), and so do each All-Stop vehicle's line and bubble; each change is in Events. SiteWatch's client ("sitewatch-...") only listens - it never publishes.
- **groov RIO** (1.6.0): a groov RIO connected to the All-Stop broker gets a card by itself (or Add a device by address, type *groov RIO*; the scan finds it too): groov Manage answering and its broker connection, Critical after a minute down. Its buttons and LEDs need a read-only groov API key in secrets.env as `GROOV_RIO_API_KEY`.
- **Firmware and the link in use** (1.6.0): Infrastructure → **Firmware** lists each device type's versions and the devices not read. A vehicle's network bubble shows the link it is using ("Starlink · in use"), read from its router's default route - this needs the vehicle routers' SNMP (`VEHICLE_ROUTER_SNMP_*`).
- **Order** (1.1.0): By status or As listed, on the tab pages and the Overview.
- **A resizable Overview** (1.0.0): drag the handles between the panels (their widths) and the bar above the map (its height); **A−** / **A+** size the panels' text and chips; **Reset layout**. Each browser keeps its own, for the normal page and full screen apart.
- **All the data** (0.11.0): a vehicle's **Mobius data** lists every value Mobius has for it (every table, kept with its age after it parks), with a filter, CSV and a chart for any number; a Rajant's, Tachyon's or switch's page has **All SNMP values** - Read all values, then filter by name, number or section, or download the CSV.
- **Tower coverage** (0.10.0): Coverage m (and Antenna bearing / Beam width for a sector) on the Groups sheet; the map's Layers → Coverage shows each tower's planned range.

## How many viewers (1.7.0)

SiteWatch's device checks and its web pages share one work loop, so the app uses at most one CPU core whatever the server has; the Linux server's 2 CPUs / 4 GB are enough. What costs is the Overview's charts, which every open page asks for once a minute - since 1.7.0 they are worked out once and shared by everyone looking at the same thing, and the dashboard's files stay in each browser until the next update.

Measured on a laptop with the simulated Mendon site (80 devices) and VictoriaMetrics, the load test running on the same laptop; CPU is the app's, in % of one core:

| | 1.6.0 | 1.7.0 |
|---|---|---|
| 300 viewers arriving over 2 minutes, then 2 minutes watching | about 65%, no errors | 9% (15% at most), no errors; charts 12 ms (median) |
| 300 viewers opening it within 10 seconds | pages 5-37 s, device checks 108 s behind, history saving stuck until a restart | pages 12 ms (median), 95% within 2 s, the slowest 5.7 s; checks under 1 s behind; saving OK; no errors |
| Opening the page again | about 46 requests | 10 requests (the files come from the browser's cache) |

On the test PC with real data, 1.6.0 used about 23% of a core for 50 viewers (charts 167 ms median). The 1.7.0 numbers there are still to be measured (run 50, 100, 200 and 300).

**Run the load test** (`tools\loadtest.py`, Python 3.10+ with httpx and websockets; it only reads):

```powershell
python -I tools\loadtest.py http://<server>:8080 300 120 120
```

- the arguments: viewers, the seconds they arrive over (keep it 60 or more on a server people rely on), the seconds everyone keeps watching
- each run writes `tools\logs\<date_time>_<N>viewers.log` (a line every 5 s and the results) and `.csv` (the timeline, for Excel)
- run from another PC, start `tools\cpu-log.ps1 -Minutes 6` on the server at the same time for its CPU (it reads `docker stats`)
- on the test install itself, from the folder holding `loadtest.py`: `docker run --rm --network sitewatch-dev_sw -v ${PWD}:/load ghcr.io/quesito350/sitewatch:latest python -I /load/loadtest.py http://app:8080 50 60 120`

## Logs for a ticket (1.7.0)

**Admin → Logs → Download the logs** gives one zip for an admin or a ticket:

| File | What |
|---|---|
| `sitewatch.log` | the server's own messages: warnings, errors, updates, sign-ins (its newest 4 MB) |
| `reads.log` | what SiteWatch read, for the last hour, 24 hours (the default) or everything kept (about 10 days) |
| `devices-now.csv` | every device's status now: name, type, group, address, status and why, when it last answered, its last error, values and info |
| `about.txt` | version, health, notes, settings and which secrets are set (never their values) |

`reads.log` has a line per device check - how it was read (SNMP v2c / v3, HTTP, Modbus, Mobius, ping), the answer or the error, how long it took, the values and the info:

```
2026-12-18 14:02:11  CHECK  Trailer 1 · Rajant BreadCrumb (t1-bc) rajant 192.0.2.12 ping + SNMP v3  OK  41 ms  OK | ping_rtt_ms=4.1 rajant_peers=3 | firmware=11.31.1
```

- **Normal level** (always on): a full line for each device every 10 minutes, and a line whenever its status, its error or its firmware / address / link changes - so a failure is there when it starts and every 10 minutes while it lasts. Also the Mobius InfluxDB (a summary a minute; an error when it starts or changes, and every 10 minutes while it lasts), the All-Stop broker (connected, refused with the reason, lost; each RUN / STOP / FAIL change; messages a minute by sender) and VictoriaMetrics' saving.
- **Log every check for 30 minutes** (the button next to it): every check of every device, every All-Stop message and every Mobius query, then back to normal by itself. Turn it on while chasing a problem, then download the logs - or Report a problem, whose kept report has the last 2 hours.
- Never in them: passwords, keys and tokens (masked), GNSS positions, people's names, Mobius's own rows (only SiteWatch's values made from them, and query counts and ages).

## Discovery scan: find devices on the network (0.9.0)

1.1.0: a device the scan can't find (its firewall drops the server's ping and ports) can be added with **Add a device by address** - it gets a card of its own and shows Offline until one of its ports answers. **Scan one address** says what each check did. A Mobius server added from the scan gets a card of its own; **Added from the scan** has Own card and Remove.

In live mode the dashboard can look for the site's devices itself (**Admin → Found on the network**: **Scan now**, and every night at 02:00 site time).

- **Where:** the /24 around every address in the inventory, the Sites sheet's **Subnets**, and the networks in **Also scan these networks** on the Admin page (e.g. the Mobius server's network - saved at once, no rebuild). Private ranges only (10.x, 172.16-31.x, 192.168.x), at most 65,536 addresses per scan, about 300 a second.
- **How it tells what it found:**
  - **Who answers:** ping, or one of the Mobius ports; a server that blocks ping (Windows does by default) is also tried on Remote Desktop 3389, file sharing 445, SSH 22, web 443 / 80 and WinRM 5985 (1.0.0) - a connect only. The other hosts are listed with their open ports, and **Add…** watches one by its open port.
  - **Mobius servers** by port 18080, **InfluxDB** by its `/ping` answer on 8086, **NTRIP casters** (GNSS bases) by their sourcetable on 2101, **Cerbo GX** by Modbus. No login needed. Windows PCs give their name and MAC (NetBIOS).
  - **Radios, routers, modems, switches** by SNMP: first a request with no login (any SNMP device answers it), then only those devices get the site's own logins - the ones the inventory names. Logins are never guessed.
- **What happens:**
  - A device that **moved** (proven by its serial, MAC or name) is followed to its new address by itself - "Address changed" in Events.
  - A **new** device waits on the Admin page: **Add…** puts it on the dashboard at once (a group and a name; no restart), **Ignore** hides it. The site's devices.xlsx is not changed: **Download new ones for devices.xlsx** gives rows for `import-devices`.
  - An address that now **answers as something else** is listed, never followed.
- **One address** (1.0.0): Admin → Found on the network → **Scan one address** checks one device at once, without a whole network. A device outside the scanned networks is only found this way or after adding its network.
- **Tell IT before the first scan** - network security tools may notice it. Only reads; nothing on any device is changed.
- **Try it from a terminal first:** `python -m sitewatch scan` (on the test install: `docker compose exec app python -m sitewatch scan`) prints what answers, without keeping anything.

## Connecting the devices (live mode readers)

In live mode each device is pinged and its ports checked, and its **reader** asks the device itself for its values. The logins go in `secrets.env` by name (`install.sh --secrets` asks for every name the inventory uses; the test install: `dev-secrets\secrets.env`). They never go in the inventory.

| Devices | Reader | Needs | Login names (secrets.env) |
|---|---|---|---|
| Rajant BreadCrumbs | SNMP v3 authPriv (SHA1 / AES128): uptime, traffic, temperature, channel busy and noise per radio, dropped packets | the SNMP v3 user on the radios (the V&V change request), with this server as the source | `RAJANT_SNMP_USER`, `RAJANT_SNMP_AUTH`, `RAJANT_SNMP_PRIV` |
| Tachyon 60 GHz | SNMP v2c, read-only: the link's signal (both ends), SNR, MCS, PHY rate, radio temperature, CPU / memory | a read-only community | `TACHYON_SNMP_RO` |
| Trailer switches | SNMP v2c, read-only (ports up, PoE watts) | the RO community they already have | `SWITCH_SNMP_RO` |
| Cerbo GX | Modbus TCP (battery, solar, load - worked out from battery and solar when "Has DC system" is off, 1.4.2; the solar charger's state and daily yield - its unit found by itself since 1.4.0, or the **Modbus unit** column) | Settings → Services → Modbus TCP → on | none |
| Vehicle routers (1.4.0: a Mobius vehicle's pinged address, and Types `mikrotik` / `westermo`) | SNMP v3 authPriv (SHA1 / AES128): make and model, software, CPU, memory, uptime, WAN traffic; MikroTik temperature and supply voltage | the `sitewatch` SNMPv3 user and UDP 161 from this server - Router Config Tool 3.28.0's vehicle configs (or its `snippets\` for routers configured before) | `VEHICLE_ROUTER_SNMP_USER`, `VEHICLE_ROUTER_SNMP_AUTH`, `VEHICLE_ROUTER_SNMP_PRIV` |
| Celona APs and Edge (1.4.0) | the Celona Orchestrator's API (`cso.celona.io`, GET only): each AP's status, radios, SAS grant, PTP, connected-device count, software, uptime and map position; each Edge's status, CPU and memory. Never the device list (SIM numbers) | **Celona customer ID** on the Sites sheet; an Orchestrator API key (a user with the Restricted observer role) | `CELONA_API_KEY` |
| Cell modems (Type `cell_modem`; the **Model** column picks the reader) | Sierra **RV55 / RV50 / MP70**: SNMP. **MikroTik** (LtAP, Chateau …): SNMP. **OpenWrt**: SNMP + the small `deploy/openwrt/sw-cell.sh` script. Signal (RSRP, SINR, RSRQ, RSSI), network, operator, band | a read-only SNMP community on the modem | `CELL_SNMP_RO` |
| Sierra **XR80 / XR90** (no SNMP) | ALMS (AirVantage) cloud API, by the **Serial** column - only signal and network values are kept | an ALMS API client allowed to view systems (client credentials) | `ALMS_CLIENT_ID`, `ALMS_CLIENT_SECRET` |
| Starlink | the dish's own status API (latency, drop, obstruction, throughput, alerts) through the trailer router | a NAT on the router to the dish's **192.168.100.1:9201**; the Devices row's **API address** = router address:NAT port | none |
| WireGuard tunnels | the Netmaker gateway's API: online, last check-in (Pro servers also latency and uptime) | **Netmaker URL** on the Sites sheet, **Netmaker host** on each group with a tunnel; a dedicated Netmaker user's access token, with an expiry | `NETMAKER_TOKEN` |
| VCU, GNSS (vehicle positions), VAI | the Mobius InfluxDB (1.x, or 3.x through its 1.x API) | InfluxDB reachable on 8086 (the Mobius team's sign-off), then the **Mobius map** sheet of devices.xlsx: one row per value - the Mobius table it is in (`probe-influx` lists them) - and Sites → **Mobius vehicle tag** | none (or a user / password by name) |
| Mobius Server (communicating vehicles, connected clients), Mobius InfluxDB (newest data age) | the Mobius InfluxDB, through the same sheet (Type `mobius_server` / `influxdb`) | the same | none |
| **Everything else in Mobius** | the Mobius InfluxDB, read every minute, shown on each vehicle / location / desk page as **Mobius data**; the Mobius Server's page lists what Mobius knows that is not in the inventory | the same InfluxDB access - no mapping needed | none |

- **Firewall:** from the server, UDP 161 (SNMP), TCP 502 (Modbus), TCP 8086 (InfluxDB), the Starlink NAT port, plus ping; out to the internet on 443 for the Netmaker gateway, ALMS (`na.airvantage.net`) and the Celona Orchestrator (`cso.celona.io`).
- **The Netmaker token** can change the VPN on Community Edition (it has no read-only role): it lives only in secrets.env, the dashboard only reads with it, and an expiry date on the token is a good idea.
- **Rajant's SNMP has no peer count or input voltage**: those charts are filled by the simulator only. The Tachyon MIB does not give units for rx power and tx rate; `probe-snmp` shows the raw numbers to compare with the Tachyon's own page.
- **Mobius values:** Mobius writes many values only when they change, so the reader keeps each vehicle's last value (it looks back a day when it starts). A vehicle whose Mobius link is false is Offline, "not communicating with Mobius for 2 h". Every query asks for a limited time - InfluxDB 3 refuses queries over all of its data.
- **A device that answers ping but not its reader** is a Warning, "Device data (snmp): Not read", with the reason on its page.
- **Readers without their logins** are "not set up" (one note on the dashboard, no warning on every card); the device is still pinged. Adding the logins needs no restart.
- **Bring-up commands** (on the test install prefix them with `docker compose exec app`):
  - `python -m sitewatch probe-snmp <ip> --type rajant|tachyon|switch` - every value the reader gets (`--walk <OID>` dumps a subtree)
  - `python -m sitewatch probe-snmp <ip> --type cell_modem --model RV55` (or `MikroTik`, `OpenWrt`)
  - `python -m sitewatch probe-netmaker` - the Netmaker host names (for the Groups sheet) and each tunnel's status
  - `python -m sitewatch probe-starlink <router address>:<NAT port>` - what the dish gives
  - `python -m sitewatch probe-modbus <ip> [--mppt-unit N]`
  - `python -m sitewatch probe-influx --url http://<mobius server>:8086 --out influx-layout.txt` - the database layout, names only, with each table's newest time of the last 7 days: what goes in the **Mobius map** sheet

## Things to try

- **Mendon backhaul (redundant: Tachyon links + Rajant mesh):**
  - **Trailer goes dark:** inject an outage on Trailer 1846's **Switch**. Within about 30 s it is one Critical alarm, "No device at Trailer 1846 answers", and its devices show "Unreachable via Switch". Trailers 1849 and 1850 stay up on the mesh, with only a Warning that their 60 GHz link toward 1846 is down.
  - **Link drops:** on a Tachyon's own page choose **"60 GHz link down"**. Both ends turn Warning ("60 GHz link COW-T47 down") and the trailer stays OK on the mesh.
- **60 GHz links** (on a trailer page): both ends of each link, signal now against signal at install.
- **DHCP devices** (Tremonton radios) show a DHCP tag. When their address changes, it appears in Events as "Address changed".
- **Events** (top right): every health, address and firmware change. Click one to jump to that device at that time.

## Files

| Path | What |
|---|---|
| `sitewatch\` | the dashboard (Python package + web pages in `web\static\`) |
| `sitewatch\importers\` | IPAM / BC\|Commander / CSV importers, `devices.xlsx`, `build-inventory` |
| `sitewatch\rules_default.yaml` | health limits (starting values for ops to review) |
| `examples\inventory.example.yaml` | the demo site |
| `tools\fetch_vm.py` | downloads VictoriaMetrics for this PC |
| `deploy\` | the server: `install.sh`, `compose.yaml`, `Dockerfile`, the host updater `sw_updater.py` and its systemd units, `requirements.lock`, the hardware test checklist |
| `tools\fetch_wheels.py` | Linux Python packages for the server image (`deploy\wheels`, in the zip only) |
| `tools\fetch_images.py` | the Docker images for an offline server (`..\images\`) |
| `tools\loadtest.py`, `tools\cpu-log.ps1` | the load test (1.7.0): N simulated people with the Overview open, and the server's CPU while it runs - see *How many viewers* |
| `tests\` | `python -m pytest` (VictoriaMetrics tests run when `tools\vm\` has the exe) |
| `build.bat` | wheels, tests, then release zip, then publish to GitHub (`build.bat nopublish` to skip) |
| `ARCHITECTURE.md`, `REQUIREMENTS.md` | design and requirements, updated every version |
