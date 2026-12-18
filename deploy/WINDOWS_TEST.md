# SiteWatch on a Windows test PC (Docker Desktop)

The real deployment is a Linux server (see `HARDWARE_TEST.md`). This page is for trying SiteWatch on a Windows PC that is on the site network and has **Docker Desktop**. There are two ways:

| | **Way A: the image from GitHub** | **Way B: the release with `install.sh`** |
|---|---|---|
| Good for | Trying each new version quickly | Testing the real site-server install |
| Runs from | PowerShell, in one folder with two files | An Ubuntu window (WSL) |
| Update | `docker compose pull`, then `docker compose up -d` | Admin page: Approve (or upload the zip) |
| Needs | Docker Desktop and internet (no Git, no build) | The release zip, Ubuntu in WSL |
| Not included | In-app updates, the updater, rollback | (everything) |

Run only one of them at a time on port 8080 (or give Way A another port, see A3).

## Way A: the image from GitHub (simplest)

Each release builds the image on GitHub and publishes it as `ghcr.io/quesito350/sitewatch`. The PC only downloads it.

### A1. Docker Desktop

**Docker Desktop → General:** *Use the WSL 2 based engine* and *Start Docker Desktop when you sign in* are on. No Ubuntu and no Git are needed for Way A.

### A2. The folder and its two files

In PowerShell:

```powershell
mkdir C:\SiteWatch -Force
cd C:\SiteWatch
curl.exe -L -o compose.yaml https://raw.githubusercontent.com/Quesito350/SiteWatch/main/compose.yaml
curl.exe -L -o .env https://raw.githubusercontent.com/Quesito350/SiteWatch/main/.env.example
mkdir site -Force
```

Then copy the site's `inventory.yaml` (from `Documents\SiteWatch\sites\<site>\` on the build PC) into `C:\SiteWatch\site\`. If it's already in `C:\SiteWatch`, move it: `move inventory.yaml site\`.

- It holds the site's real addresses: keep it off anything public. It is never in git or in the image.
- Without it, the dashboard shows the built-in demo site.

Find the PC's address with `ipconfig` (its IPv4 address on the site network).

### A3. Settings

```powershell
notepad .env
```

Set the address other PCs open (used for the link in the morning report):

```
SW_PUBLIC_URL=http://<PC-IP>:8080/
```

- `.env` holds no secrets.
- `SW_TAG` empty means the newest version. Set a version (for example `0.6.0`) to stay on it.
- `SW_MODE=live` checks the **real devices** with ping and their ports (then `docker compose up -d`). The site firewall must let this PC ping the device networks; if ping is blocked, the port checks still count. VCU, GNSS and VAI stay Unknown until the Mobius reader (0.7.0).
- If Way B is installed and running on this PC, either stop it (see *Old installs on this PC* below) or set `SW_PORT=8081`.

### A4. Start it

```powershell
docker compose up -d
```

- The first start downloads the SiteWatch image and VictoriaMetrics (about a minute on a normal connection).
- After about a minute, `docker compose ps` shows `sitewatch-dev-app-1` as **healthy**, plus `sitewatch-dev-victoriametrics-1`.
- The containers have the same lock-down as on a site server (user 10001, read-only, no capabilities). VictoriaMetrics has no port on the PC at all.

### A5. Open it

- **On the test PC:** http://localhost:8080
- **From another PC:** `http://<PC-IP>:8080`
- If Windows asks whether to allow *Docker Desktop Backend*, allow it on domain and private networks.
- If another PC still can't connect, run this in PowerShell as administrator:

```powershell
New-NetFirewallRule -DisplayName "SiteWatch 8080" -Direction Inbound -Protocol TCP -LocalPort 8080 -Action Allow
```

### A5b. Real devices (live mode)

Set `SW_MODE=live` in `.env` (then `docker compose up -d`). For the devices' own values, put their logins in `C:\SiteWatch\dev-secrets\secrets.env` (see A6 for the file), one per line:

```
RAJANT_SNMP_USER=...
RAJANT_SNMP_AUTH=...
RAJANT_SNMP_PRIV=...
TACHYON_SNMP_RO=...
SWITCH_SNMP_RO=...
CELL_SNMP_RO=...
ALMS_CLIENT_ID=...
ALMS_CLIENT_SECRET=...
NETMAKER_TOKEN=...
VEHICLE_ROUTER_SNMP_USER=sitewatch
VEHICLE_ROUTER_SNMP_AUTH=...
VEHICLE_ROUTER_SNMP_PRIV=...
CELONA_API_KEY=...
```

Only the lines for devices the site has are needed (the Admin page lists every name the inventory uses, set or not): `CELL_SNMP_RO` for Sierra RV55 / MikroTik / OpenWrt modems, the two `ALMS_...` for Sierra XR80 / XR90 modems, `NETMAKER_TOKEN` for the WireGuard tunnels, the three `VEHICLE_ROUTER_SNMP_...` for the vehicle routers (1.4.0: the same two passwords the Router Config Tool's build has in `.rct_snmp_secrets`), `CELONA_API_KEY` for the Celona Orchestrator (1.4.0).

Then try one device of each kind before looking at the dashboard:

```powershell
docker compose exec app python -m sitewatch probe-snmp <switch IP> --type switch
docker compose exec app python -m sitewatch probe-snmp <Rajant IP> --type rajant
docker compose exec app python -m sitewatch probe-modbus <Cerbo IP>
docker compose exec app python -m sitewatch probe-snmp <modem IP> --type cell_modem --model RV55
docker compose exec app python -m sitewatch probe-starlink <trailer router IP>:<NAT port>
docker compose exec app python -m sitewatch probe-netmaker --url https://<netmaker api address>
docker compose exec app python -m sitewatch probe-influx --url http://<Mobius server>:8086 --out /data/influx-layout.txt
docker compose cp app:/data/influx-layout.txt .
```

- Each probe prints the values it got, or why it could not (wrong login, no answer, port closed).
- `probe-influx` lists the Mobius database's names only (with each table's newest time of the last 7 days). The VCU, GNSS and VAI values come from the **Mobius map** sheet of devices.xlsx - one row per value, the Mobius table it is in - and Sites → **Mobius vehicle tag**; after changing it, build the inventory again and copy it to `C:\SiteWatch\site\` (then `docker compose restart app`). Without the map, each vehicle's page already shows everything Mobius has for it (**Mobius data**), and the Mobius Server's page lists the names Mobius uses that are not in the inventory.
- **1.7.0:** **Admin → Logs → Download the logs** (the last 24 hours): the zip has `reads.log` with a CHECK line per device ("SNMP v2c" / "SNMP v3" / "Modbus" / "Mobius data" / "ping", the answer or the error, the time it took), the Mobius InfluxDB and All-Stop MQTT lines (after the EMQX `sitewatch` user is in secrets.env: "connected, subscribed to asi/stop_cmd" and a count a minute by sender), and `devices-now.csv`; no position numbers and no password in any file. **Log every check for 30 minutes** shows the time left and goes back by itself. Then the load test from the test PC itself (README → How many viewers): 50, 100, 200 and 300 viewers with `cpu-log.ps1` running; history saving OK after each.
- **1.6.0:** Infrastructure → **Firmware**: the Rajants' and Tachyons' versions with how many run each; routers "not read" until `VEHICLE_ROUTER_SNMP_*` is in secrets.env, then RouterOS / WeOS and each vehicle's network bubble "<link> · in use" (hover: "the router's default route goes via <address>"). With `ALLSTOP_MQTT_USER` / `ALLSTOP_MQTT_PASSWORD` in secrets.env (an EMQX user that may only subscribe to asi/stop_cmd), within a minute the All-Stop card shows **All-Stop: Unapplied** in green and the broker page lists a "SiteWatch" client; press a base E-stop: **APPLIED since ...** in red on the card and the vehicles' bubbles (the card stays green - no alarm), Events has "All-Stop APPLIED - STOP from ..." and, on release, "All-Stop released". The groov RIO gets a card in the All-Stop group (Events: "groov RIO ... - a card of its own"); with `GROOV_RIO_API_KEY` its page lists the buttons and LEDs.
- **1.5.0:** one All-Stop card: "All-Stop <WireGuard address>" goes within a few minutes with one Events line ("... is the same broker as ... (its WireGuard address) - shown on one card"); the All-Stop card's page lists "WireGuard <address> - used by ..." with "the same server, checked HH:MM", and each connect / drop is in Events once. A vehicle whose VCU has All-Stop on shows one All-Stop bubble ("connected since HH:MM"); one with All-Stop off shows an E-Stop bubble and no "All-Stop: not connected" line. Admin → Secrets on this server: "Inventory: generated ... from ... · VCU settings: read (N VCUs)" and any skipped secrets.env lines. The scan lists the broker as "All-Stop broker (EMQX)". To check the scan by hand, open http://<broker>:18083/status on the test PC - it should say emqx is running.
- **1.4.2:** a trailer's page: under the solar figures, "Load worked out by SiteWatch from battery and solar ('Has DC system' is off on the Cerbo)" and a Load that isn't 0 at night. A Cerbo whose battery reads charging with no solar (a stuck battery monitor) turns its trailer Warning after 30 minutes - "Battery reading: Doesn't add up - ..." with the figures - and Load now shows "–".
- **1.4.1:** switch a Cerbo's Modbus TCP on: within a minute its page says Solar charger "Modbus unit N (found by itself)" and Events has the line (1.4.0 could take an hour).
- **1.4.0:** a Cerbo's page: Solar charger "Modbus unit N (found by itself)" within a minute, Events "solar charger found on Modbus unit N", then the charge state and the daily yield chart fill in (a Cerbo with Modbus TCP off once it is on). A vehicle's page: the path has a **Router** between the radio and the VCU (pinged; "SNMP not answering - configured before Router Config Tool 3.28.0?" until a router has 3.28.0 and the three `VEHICLE_ROUTER_SNMP_...` lines are in `dev-secrets\secrets.env`). Celona: put the customer ID in the Sites sheet's **Celona customer ID**, rebuild and copy the inventory, `CELONA_API_KEY` in `dev-secrets\secrets.env`, `docker compose restart app`: the Control Room's **Celona** card (Orchestrator, then the Edge), Events "Added from Celona: ..." for each AP, Map → Layers → Celona cells shows the pins (an AP with no position in the Orchestrator has a card and no pin).
- **1.3.0:** copy the rebuilt `inventory.yaml` first (the new Mobius map rows). Vehicles page → **VCU settings check**: the duplicates Mobius has (two vehicles' VCUs with one subsystem ID, two VCUs under one name), and those VCUs Warning while on. A vehicle's page: the **E-Stop / All-Stop** bubble below the VCU with its addresses; the cards have an E-Stop dot. Control Room → **All-Stop** (the broker the VCUs use) → Licenses: Ignition's state. Signed in: a Starlink vehicle's page → Network → Starlink; its path says Starlink. Map → Coverage: a trailer, 200 m, Enter → "Saved".
- **1.2.0:** the Mobius Server card is green (its NTRIP client row stays grey, "Not mapped yet") and each server card shows its address; the other Mobius servers show their own assets / clients or "Assets and clients not read". Overview → **Choose what to show**. Signed in: a device's or card's page → **Remove from SiteWatch**; Admin → Found on the network → **Removed from SiteWatch** → Put back.
- **1.1.0:** the trailer pages and the map's 60 GHz lines in blue / green / yellow / red (the trailer Tachyons that were red are yellow or green now). The Vehicles page: parked vehicles hidden after the hide time (Show them), and the Order buttons. Admin → Found on the network → **Added from the scan**: each Mobius server has its own card now; **Add a device by address** for a server the scan can't find (e.g. a Mobius server, port 18080) - Offline until the firewall lets the test PC in. Map (signed in): Coverage in the side panel. All-Stop: Add a device by address, type All-Stop broker (EMQX), the broker's address, ports 1883, 18083; then `ALLSTOP_EMQX_KEY` / `ALLSTOP_EMQX_SECRET` in `dev-secrets\secrets.env`.
- **1.0.0:** the header and tab say **SiteWatch**. **Admin → Updates**: pick *Check for a new version* (Every hour … Never) and *Install it* (Ask an admin first / Automatically) and Save; *Next check* shows when. *Automatically* is greyed out until the PC's updater is installed: copy `compose-updater.ps1` (from the release's `deploy` folder) to `C:\SiteWatch`, run `powershell -ExecutionPolicy Bypass -File .\compose-updater.ps1 -Install` in Windows PowerShell, then `Get-ScheduledTask -TaskName "Dashboard updater"` shows *Running*. **Overview**: drag the handles between the panels and the bar above the map, A− / A+, Reset layout; reload (it stays), then Full screen (its own layout). **Admin → Found on the network → Scan one address** with a Windows server's address: it is listed with its open ports and "(no ping)"; Add… it and its card shows up by its port.
- **0.11.0:** a vehicle's page → **Mobius data**: far more values than before (every table), parked vehicles keep theirs (faded, with their age); click a number for its chart. A Rajant's or switch's page → **All SNMP values** → Read all values (up to a minute over the radio links), then filter. Tachyons answer once SNMPv2 is on.
- **0.10.1:** the wording says **Support and Test Tickets** (the page's new name); a pasted ticket opens there as a **Network problem**.
- **0.10.0:** Admin → **Report a problem**: paste the ticket page's (Support and Test Tickets) link and Save. Press **Report a problem** (no sign-in needed), write a line, press **Create ticket**, then **Copy the ticket and open the page**; on that page click **Paste from SiteWatch** and press Ctrl+V - the form fills in with the error log attached; pick a team and Submit (or leave it unsent for a test). The report is listed on the Admin page; **Download the log** gives the server's log. For coverage, fill **Coverage m** for the towers on the Groups sheet, rebuild and copy the inventory, then Map → Layers → Coverage.
- **0.9.9:** the **Overview** has the map under the panels and no "Needs attention now" list. Something that turns Warning or Critical pops up at the top right and is gone after 30 seconds (hover keeps it); **Errors** (next to Map) lists everything now. **Full screen** on the Overview hides the header and tabs (Esc leaves). Open an event, then the Map: it says Live.
- **0.9.8:** a Tachyon with SNMPv2 off says what to change on its page ("the device refused the read…"); once SNMPv2 is on with the right community its values come back and the read error goes away.
- **0.9.7:** copy the rebuilt inventory (its Mobius map has the vehicle and connection rows). Within a minute the **Vehicles** tab has a card for every vehicle Mobius knows (Events → "Added from Mobius: …", and "… is … in Mobius (the same IP …)" where devices.xlsx already had it); each vehicle's page shows its Mobius type, model, IP and MAC. Two cards for one machine mean devices.xlsx has it under another name and another address: put the Mobius name in Groups → **Mobius asset**. The **Map** opens filled with the site (far-off GPS fixes listed under "Far from the site"). The **Control Room**'s Mobius clients list has **Client connections** under it.
- **0.9.6:** ping and port times on the device cards should be tens of milliseconds again (not 1-2 s), and the Mobius Server green. **Admin → Server speed** shows how often the server was held up in the last 10 minutes; if it is often, press **Find what slows the dashboard**, wait 5 minutes, then download a problem report. The **Control Room** tab lists every **Mobius client** PC (copy the rebuilt inventory first: its Mobius map has the client values). The Map's **Layers** button (top left) switches what is shown.
- **Feedback and the moving map (0.9.5):** **Feedback** (top right) sends a request, a problem or an idea without signing in; it shows on **Admin → Feedback** (sign in), where each one gets a status and a note, and in the morning report (**Admin → Preview the report**). On the **Map**, a running vehicle glides along as it drives, its arrow pointing the way it goes, with a light-blue line for its last 2 minutes; positions are read every 3 s only while someone has the Map open.
- **Notes (0.9.4):** a yellow note at the top is something to do (e.g. "Device readers not set up (add these to secrets.env)"). What the dashboard checks and reads is under **What's checked** at the bottom of the page. A device added from the network scan that the inventory now has is cleared by itself - one line in **Events** (tick "Updates, reports & sign-ins").
- **Overview and Map (0.9.3):** the dashboard opens on **Overview** - a panel each for Vehicles, Control Room and Infrastructure and one "Needs attention now" list. The **Map** shows every vehicle Mobius has a position for: running ones in their status colour, parked ones faded at their last position (hover for when; it is kept across a restart), and vehicles Mobius knows but the inventory doesn't as grey pins with their Mobius name - put that name in Groups → **Mobius asset** and rebuild to give it its cards. The Mobius InfluxDB and Mobius Server cards should read (InfluxDB data age, assets, clients); the Mobius database is found by itself, or set it in Sites → **Mobius database**.
- `probe-netmaker` lists the Netmaker host names: type each one into the **Netmaker host** column of its vehicle / location on the Groups sheet (and the API address into Sites → **Netmaker URL**), then rebuild the inventory.
- `probe-starlink` needs the router's dst-nat to the dish's **192.168.100.1:9201**; that `router IP:port` goes into the Starlink row's **API address**.
- Send the `probe-snmp` output of one Rajant and one Tachyon (it has no logins in it): the Tachyon file does not say the units of rx power and tx rate, so they are checked against the Tachyon's own page.
- On the Cerbo GX, switch Modbus TCP on (Settings → Services → Modbus TCP) and note the solar charger's unit ID for the **Modbus unit** column of the Devices sheet.
- **Find devices (0.9.0):** tell IT first, then `docker compose exec app python -m sitewatch scan` lists what answers around the inventory's addresses (Mobius servers, InfluxDB, NTRIP casters, Cerbos, SNMP devices) and whether each is known, moved or new - nothing is kept. Then **Admin → Found on the network → Scan now** keeps the list: Add or Ignore each new one. A network with nothing from the inventory in it (e.g. the Mobius server's) goes in **Also scan these networks** there (Save, then Scan now) - no rebuild needed. Docker Desktop reaches the site network through the PC, so the PC must be on it (or on its VPN).

### A6. Admin sign-in

```powershell
docker compose logs app
```

The log shows "Admin page: one-time password for this start". It is never stored, and there is a new one each time the app starts (after an update or a restart).

**A fixed password, or the Teams / e-mail secrets (optional):**

```powershell
mkdir dev-secrets -Force
curl.exe -L -o dev-secrets\secrets.env https://raw.githubusercontent.com/Quesito350/SiteWatch/main/deploy/secrets.env.example
docker compose run --rm app python -m sitewatch hash-password
notepad dev-secrets\secrets.env
```

- `hash-password` asks for the password twice (hidden) and prints its hash. Paste the hash after `SITEWATCH_ADMIN_PASSWORD_HASH=`. Never put the password itself in the file.
- Fill in only what you want to test, for example the Teams webhook URL for the morning report. A GitHub token is not needed.
- The app reads the file again within seconds; no restart is needed.
- `dev-secrets\` is a plain-text file on this PC. Use it only on a test PC, and delete it when the testing is done.

### A7. Update

```powershell
cd C:\SiteWatch
docker compose pull
docker compose up -d
```

- `pull` downloads the newest image; `up -d` restarts the app on it.
- The history and the events stay: they are in the Docker volumes.
- The Admin page shows these commands instead of Approve and Upload. A newer release still shows its banner as a reminder.
- Once in a while `compose.yaml` itself changes (the release notes say so). Then download it again with the `curl.exe` line from A2 before `pull`.

### A8. Stop, start, change settings

| To | Run |
|---|---|
| Stop | `docker compose stop` |
| Start again | `docker compose start` |
| See the logs | `docker compose logs -f app` |
| After changing `site\inventory.yaml` | `docker compose restart app` |
| After editing `.env` | `docker compose up -d` |

**Never run `docker compose down -v`:** the volumes hold the history and the events. Plain `docker compose down` keeps them.

### A9. Testing: `HARDWARE_TEST.md` with Way A

| Checklist section | With Way A |
|---|---|
| 1. Install | Not used. A2-A6 replace it |
| 2. What runs | The names are `sitewatch-dev-app-1` and `sitewatch-dev-victoriametrics-1`. VictoriaMetrics has no published port. The network is `sitewatch-dev_sw` (`172.29.251.0/24`) |
| 3. Persistence | Restart Windows instead of `sudo reboot`. For the port and mode steps, change `SW_PORT` / `SW_MODE` in `.env` and run `docker compose up -d` |
| 4. Admin page | Same, with the password from A6 |
| 5. Updates, 6. Offline site | Need Way B: Way A refuses Approve and Upload on purpose |
| 7. Morning report | Same, after putting the secrets in `dev-secrets\secrets.env` |

**Done when:** `docker compose ps` shows the app healthy, the dashboard opens from a second PC at `http://<PC-IP>:8080` with the site's layout, the Admin sign-in works, and `docker compose pull` + `docker compose up -d` brings in the next version.

### Old installs on this PC

You don't need to delete anything for Way A: it uses its own names (`sitewatch-dev-…`), its own data volumes and its own network.

- **An old git clone** (`C:\SiteWatch`, from 0.5.2 or 0.5.3) is no longer needed for Way A. You can delete it: `Remove-Item -Recurse -Force C:\SiteWatch`. Developers who still want a clone: see the next section.
- **An old `install.sh` install (Way B)** also wants port 8080. Check with `docker ps --format "{{.Names}}"`: `sitewatch-app-1` (no "dev" in the name) is the old one. Stop it with `docker compose -p sitewatch stop`, or give Way A `SW_PORT=8081`.
- **Optional clean-up** if you won't test Way B again: `docker compose -p sitewatch down -v`. This deletes the old test install's own (simulated) data, not Way A's.
- **The old release zip** in `C:\SiteWatch` is harmless: delete it or leave it.

### Developers: building the image from a git checkout

Only needed to try changes that are not released yet.

```powershell
cd C:\
git clone https://github.com/Quesito350/SiteWatch.git
cd SiteWatch
copy .env.example .env
docker compose -f compose.yaml -f compose.build.yaml up -d --build
```

The site's inventory goes in `site\` inside the checkout (git-ignored). To update: `git pull`, then the same `docker compose … --build` command.

**"git is not recognized"** means Git isn't installed, or PowerShell can't find it:

1. Close every PowerShell window and open a new one: a window opened before Git was installed can't see it. Try `git --version`.
2. Not installed? Run `winget install --id Git.Git -e --source winget`, or use the installer from https://git-scm.com/download/win with the default choices (ask IT if it needs admin rights).
3. Installed, but still not recognized? Find it:
   ```powershell
   Get-ChildItem "C:\Program Files\Git\cmd\git.exe", "C:\Program Files (x86)\Git\cmd\git.exe", "$env:LOCALAPPDATA\Programs\Git\cmd\git.exe" -ErrorAction SilentlyContinue | Select-Object FullName
   ```
   Then add that folder (without `git.exe`) to your PATH and open a new window:
   ```powershell
   [Environment]::SetEnvironmentVariable("Path", [Environment]::GetEnvironmentVariable("Path", "User") + ";C:\Program Files\Git\cmd", "User")
   ```
4. Or use the full path for now: `& "C:\Program Files\Git\cmd\git.exe" clone https://github.com/Quesito350/SiteWatch.git`.

## Way B: the release with `install.sh` (the real server install)

This tests what runs on a site server, including the admin-approved updates and rollback.

### How it fits together

- The installer, `deploy/install.sh`, needs Linux with systemd, because the update service is a systemd unit. So it runs inside an **Ubuntu window (WSL)** and uses Docker Desktop's Docker through *WSL integration*.
- **Ports:**
  - Docker Desktop publishes the dashboard port (8080) on Windows itself, so other PCs reach it at the Windows PC's address. WSL mirrored networking is not needed, and is best left off with Docker Desktop.
  - VictoriaMetrics (8428) stays on `127.0.0.1` only.
- **Link address:** the installer's default dashboard link (used in the morning report) would be WSL's internal 172.x address. Always give the PC's real address with `--url`.
- **Updater:** it lives in Ubuntu and only runs while Ubuntu is running. The containers themselves run whenever Docker Desktop runs.
- **Licence:** Docker Desktop is free only for companies under 250 people and under $10M revenue. Above that it needs a paid subscription.

### B1. Docker Desktop settings

- **General:** *Use the WSL 2 based engine* is on.
- **General:** *Start Docker Desktop when you sign in* is on, so the containers come back after a restart.
- **Resources → WSL integration:** turn it on for **Ubuntu-24.04** (after B2), then *Apply & restart*.
- If `C:\Users\<you>\.wslconfig` has `networkingMode=mirrored`, remove that line.

### B2. Ubuntu in WSL

In PowerShell as administrator (skip this if Ubuntu-24.04 is already there):

```powershell
wsl --install -d Ubuntu-24.04
```

Open **Ubuntu** from the Start menu and create a Linux user. Then turn on systemd:

```bash
printf '[boot]\nsystemd=true\n' | sudo tee /etc/wsl.conf
```

In PowerShell run `wsl --shutdown`, then reopen Ubuntu. Run `docker version`: it must show **Server: Docker Desktop**.

### B3. Files

Put these in `C:\SiteWatch` on the test PC:

- `SiteWatch_v<version>.zip`, from the GitHub release or `Documents\SiteWatch\` on the build PC
- the site's `inventory.yaml`, from `Documents\SiteWatch\sites\<site>\`

Find the PC's address with `ipconfig` (its IPv4 address on the site network).

### B4. Install

In the Ubuntu window, with the version and address filled in:

```bash
mkdir -p ~/sw && cp /mnt/c/SiteWatch/SiteWatch_v<version>.zip /mnt/c/SiteWatch/inventory.yaml ~/sw/ && cd ~/sw && python3 -m zipfile -e SiteWatch_v<version>.zip . && cd SiteWatch_v<version>
sudo bash deploy/install.sh --inventory ../inventory.yaml --url http://<PC-IP>:8080/
```

- Docker Desktop's Docker is found, so there is no Docker install question.
- The two images are pulled from Docker Hub.
- **GitHub token:** press Enter to skip it (the repository is public, so the update check needs none).
- **Admin password:** at least 10 characters, typed twice.
- **Teams / e-mail:** Enter to skip, unless you want to test the morning report.
- It ends with "running and healthy".

### B5. Open it

- **On the test PC:** http://localhost:8080
- **From another PC:** `http://<PC-IP>:8080`
- If Windows asks whether to allow *Docker Desktop Backend*, allow it on domain and private networks.
- If another PC still can't connect, run this in PowerShell as administrator:

```powershell
New-NetFirewallRule -DisplayName "SiteWatch 8080" -Direction Inbound -Protocol TCP -LocalPort 8080 -Action Allow
```

### B6. Testing: `HARDWARE_TEST.md` with these changes

| Checklist says | On Windows |
|---|---|
| `sudo reboot` | Restart Windows and sign in (Docker Desktop starts the containers), then open Ubuntu |
| `sudo ss -tlnp` | `docker ps` (Ports column), or `netstat -ano \| findstr :8080` in PowerShell; 8428 must be `127.0.0.1` only |
| `journalctl -u sitewatch-updater -f` | Same, in the Ubuntu window |
| Update, rollback and "reboot during an update" steps | Keep the Ubuntu window open (minimised is fine), because the updater runs inside Ubuntu |
| Offline (★) steps | Turn the PC's network off; Docker Desktop keeps the loaded images |

Checks that are not meaningful on Windows: the `/var/lib/docker` free-space check (Docker Desktop keeps its data in its own disk image) and the subnet-overlap warning (WSL routes differ from a real server's).

### Done when

- `docker ps` shows `sitewatch-app-1` (healthy) and `sitewatch-victoriametrics-1`.
- The dashboard opens from a second PC at `http://<PC-IP>:8080`, with the Mendon layout ("Simulated data" in sim mode).
- **Admin** sign-in works.

### Stop or remove

- **Stop:** in Ubuntu, `sudo docker compose --project-directory /opt/sitewatch -f /opt/sitewatch/compose.yaml stop`.
- **Never run `down -v`:** the volumes hold the history and the events.
