# SiteWatch: requirements

"Since" = the version that first met the requirement. "Planned" = not met yet.

| # | Requirement | Since |
|---|---|---|
| R1 | Show the health of the devices on the path between the Mobius Server, the Mobius Clients and the vehicles | 0.3.0 (simulated) |
| R2 | Show the health of the infrastructure: Rajant, Celona private cellular, Starlink, Tachyon mmWave, Ubiquiti (airMAX/UISP and UniFi) | 0.3.0 (simulated) |
| R3 | Vehicle components: MikroTik, Westermo Viper, ASI VCU, ASI VAI (plus the vehicle's radio and the VCU's GNSS) | 0.3.0 (simulated) |
| R4 | Control-room components: Mobius Server (incl. its InfluxDB and NTRIP client) and Mobius Clients | 0.3.0 (simulated) |
| R5 | A Live view that updates by itself | 0.3.0 |
| R6 | A History view covering up to the past 30 days (1 h / 24 h / 7 d / 30 d / custom) | 0.3.0 |
| R7 | Tabs: Vehicles, Control Room, Infrastructure | 0.3.0 |
| R8 | Each tab has an overview of every component; clicking one drills down to its detail page; every device has its own page | 0.3.0 |
| R9 | Battery and solar panel stats for the infrastructure (Victron Cerbo GX): state of charge, voltage, current, solar W vs load W, charger state, daily solar yield | 0.3.0 (simulated) |
| R10 | Runs 24/7 in Docker on a site server; anyone on the site network opens it in a browser | 0.5.0 (hardware test pending: deploy/HARDWARE_TEST.md) |
| R11 | Works at sites with no internet (no external web assets; offline install path) | 0.3.0 for the pages; offline install and update upload 0.5.0 |
| R12 | Read-only: no control actions on any device; read-only device accounts | 0.3.0 |
| R13 | No credentials in files we write or ship: inventory uses `*_ref` names, values only in the server's `secrets.env` (typed with hidden input, mode 600), masked in logs and API output, release refuses to package secrets (GitHub tokens, webhook URLs and password hashes too since 0.5.0); no real site addresses, locations or file names in the public repository (a test allows only made-up private ranges) | 0.3.0; repository 0.5.3 |
| R14 | Statuses never rely on colour alone (icon + word); light and dark display | 0.3.0 |
| R15 | Parked vehicles / idle desks are grey Offline, not alarms, unless an `expected_online` schedule says they should be up | 0.3.0 |
| R16 | Devices behind a failed upstream device show "unreachable via …" instead of extra alarms | 0.3.0 |
| R17 | Every health change is recorded with its reason and listed in Events; a click opens that device at that time | 0.3.0 |
| R18 | Thresholds live in one editable file with site and per-device overrides; defaults follow Mobius's own bands where they exist | 0.3.0 (values to review with ops) |
| R19 | A simulator so the dashboard can be shown and tested without hardware | 0.3.0 |
| R20 | Real data: Mobius InfluxDB, ping/TCP, Rajant SNMP v3, Tachyon read-only SNMP, switch SNMP, MikroTik REST, Victron Modbus | Planned 0.6.0 |
| R21 | Real data: Celona Orchestrator, Starlink, Westermo, airMAX, UniFi, Windows hosts | Planned 0.7.0 |
| R22 | Same conventions as the other tools: version bump per change, What's new on the version link, ARCHITECTURE.md + REQUIREMENTS.md per version, release zip one level up with 5 kept | 0.3.0 |
| R23 | Named **SiteWatch**; source in GitHub `Quesito350/SiteWatch`; every version a tagged GitHub Release with zip + `.sha256` | 0.4.0 |
| R24 | Checks GitHub for a new version daily and **asks the admin** before updating (approve / remind tomorrow / skip); offline sites can upload the update zip; no GitHub token needed (public repository, 0.5.3) | 0.5.0 (host updater hardware test pending) |
| R25 | Real site layout from the site's own files: IPAM sheet, BC\|Commander snapshot, devices.csv → one `devices.xlsx` → inventory; manual edits kept on re-import; logins in those files never read | 0.4.0 |
| R26 | Ready for DHCP / a dynamic network: devices identified by serial / MAC / hostname, IP treated as a looked-up fact, address changes recorded, history unbroken | 0.4.0 (lookup sources 0.7.0) |
| R27 | 60 GHz backhaul aware: Tachyon pairs shown end-to-end against their install signal. At Mendon the Tachyon links and the Rajant mesh are **redundant** paths: a link down is a Warning (redundancy lost) and never hides other trailers; a dark trailer is one alarm | 0.4.0, redundancy 0.4.1 |
| R28 | Morning report to Teams and email, sent every day even when all green; red/yellow first, then changes since yesterday | 0.5.0 (delivery to the real Teams channel / mailbox to be confirmed on site) |
| R29 | History kept across restarts (VictoriaMetrics), verified end-to-end | 0.4.0 |
| R30 | Only a signed-in admin changes anything (approve / postpone / skip updates, report settings, test sends); every such action and failed sign-in is recorded with who did it | 0.5.0 |
| R31 | A failed update never leaves the site without a dashboard: health-checked for 60 s, previous version restored automatically, the result shown on the dashboard | 0.5.0 (hardware test pending) |
| R32 | A test install runs from the published image (`ghcr.io/quesito350/sitewatch`, built and smoke-tested on GitHub for each release) with only `compose.yaml` + `.env` (`docker compose pull` + `up -d` to update), or from a git checkout with `compose.build.yaml`, with the same container lock-down and the same hash-checked packages as a site server, and never mixes with an install.sh install | 0.5.2; image 0.5.4 (test PC run pending: deploy/WINDOWS_TEST.md Way A) |
| R33 | A map of the site: every location as a pin in its live status, vehicles where their GNSS last put them, the 60 GHz links; satellite images when online, a plain map by GPS offline; positions from the spreadsheet (Rajant GPS fills them) | 0.6.0 |
| R34 | An admin can download a problem report (status, events, logs, inventory, page errors) for whoever looks into an issue; never any secret | 0.6.0 |
| R35 | Live mode shows real reachability (ping latency/loss, service ports) for every device with an address, without logins; the device readers follow; a time measured while the server itself was busy is left out, never an alarm (0.9.6) | 0.6.0 (test PC / site run pending) |
| R36 | Live mode reads the devices' own values: Rajant SNMP v3 (authPriv), Tachyon and switch read-only SNMP, Cerbo GX Modbus TCP, the Mobius InfluxDB (VCU, GNSS positions, VAI); logins only by name from secrets.env; a device that answers but cannot be read is a Warning with the reason | 0.7.0, Rajant / Tachyon vendor values 0.8.0 (Mobius mapping: after the Mendon probe; site run pending) |
| R37 | Cell modems (private Celona and public carrier: Sierra RV55 / XR80, MikroTik, OpenWrt), Starlink (through the router's NAT) and the WireGuard tunnels (cloud Netmaker gateway) are shown where they are in use, with their signal / link values; nothing for a site without them; no IMEI / IMSI / SIM numbers or keys read or kept | 0.8.0 (site run pending) |
| R38 | Everything the Mobius InfluxDB has for a vehicle, location or client desk is visible on its page without a mapping, and what Mobius knows that is not in the inventory is listed | 0.8.0 |
| R39 | The status tiles (Critical, Warning, OK, Offline, Unknown) filter the cards; Live leaves out what has gone quiet (no answer for an hour, admin-set) with a switch to show it, while History, alerts and the report keep it | 0.8.0 |
| R41 | Anyone viewing can send feedback (a request, a problem or an idea) without signing in; admins track each one (status and a note), every change is logged, and the morning report lists the new and open ones; a pasted secret is never kept | 0.9.5 |
| R55 | A Tachyon link's quality follows Casey's table (RSSI, SNR, MCS - the worst of the three): Excellent blue, Good green, Marginal yellow (Warning), Near drop red (Critical), on its values, the trailer pages and the map's 60 GHz lines | 1.1.0 |
| R56 | A reader's missed answer is a Warning only when it lasts 5 minutes | 1.1.0 |
| R57 | A vehicle gone quiet (no VCU talking to Mobius, no radio answering) is hidden from Live, the Overview and the map after the hide time, with a Show button | 1.1.0 (test PC run pending) |
| R58 | Cards and chips can be ordered by status or as listed, per browser | 1.1.0 |
| R59 | Each Mobius server has a card of its own; a device the scan can't find can be added by its address; one address's scan says what each port did; a device is never added twice | 1.1.0 |
| R60 | An admin sets a tower's planned coverage on the map; the All-Stop broker's card shows which vehicles and base e-stops are connected and its activity, and each vehicle shows whether it is on All-Stop | 1.1.0 (All-Stop on the real broker pending) |
| R61 | Each browser chooses which vehicles, stations and locations its Overview shows - the panels, their numbers, its map, the pop-ups and the Errors list - without hiding them from the tab pages, alerts or reports | 1.2.0 |
| R62 | A device that can't be checked doesn't change its card's status while the card's other devices are checked; an admin removes any device or card from SiteWatch and puts it back, without editing devices.xlsx | 1.2.0 |
| R63 | Each Mobius server shows its own assets and clients (or says they aren't read); the site's Mobius numbers come from the site's server; each server card shows its address | 1.2.0 (test PC run pending) |
| R64 | A subsystem ID or DKS on two vehicles' VCUs, or one vehicle name on two VCUs, is flagged on the VCU, listed on the Vehicles page and said in Events; the simulator's vehicles never count; no login setting is ever read | 1.3.0 (test PC run pending) |
| R65 | A vehicle shows its All-Stop broker and base E-stop (from its VCU's settings) beside the VCU, pinged; an All-Stop broker nobody added gets a card | 1.3.0 (test PC run pending) |
| R66 | The All-Stop's Ignition license (licensed, trial, expired) and EMQX license end date are shown, read without the gateway password; a trial or a license ending within a month is a Warning, expired Critical | 1.3.0 (test PC run pending) |
| R67 | An admin sets a vehicle's network (Rajant, Starlink, cell, Celona); the path follows it; a vehicle with none set says so | 1.3.0 |
| R68 | A Cerbo GX's solar charger is found without typing its Modbus unit; its charge state and daily yield are shown (several chargers summed), and the Cerbo's page says why when none is found | 1.4.0 (test PC run pending) |
| R69 | Each vehicle shows its router in the path and on its card, with the router's make, model and load read over a read-only SNMPv3 user; a router without SNMP yet is pinged only and never a Warning; the SNMP passwords are only in secrets.env and the Router Config Tool's build | 1.4.0 (bench run pending) |
| R71 | A Cerbo GX's load is shown when the Cerbo doesn't work it out itself ("Has DC system" off), worked out from the battery and the solar; a battery reading more charging than the solar and chargers give is a Warning after 30 minutes and shows no made-up load | 1.4.2 |
| R70 | Every Celona AP is on the map at its position in the Celona Orchestrator, with its status, radios, SAS grant, PTP and connected-device count, and the Celona Edge's health; an AP already in devices.xlsx is never added twice; the Orchestrator being unreachable never makes an AP Offline; the connected devices' SIM numbers are never read | 1.4.0 (real Orchestrator run pending: needs the API key) |
| R72 | One All-Stop broker reached at two addresses (e.g. its WireGuard one) is one card, with the second address and the vehicles that use it shown on it; its connects and drops are logged once; a second address that answers as a different broker gets its own card again | 1.5.0 |
| R73 | A vehicle's safety bubble shows only the system its VCU uses: All-Stop (its broker, connected or not) when All-Stop is on, the base E-stop when it is off | 1.5.0 |
| R74 | secrets.env lines that SiteWatch skipped (wrong name, no '=', empty, repeated) are listed on the Admin page by line number and reason, never with a value; the page says which inventory file is loaded and whether it has the VCU settings | 1.5.0 |
| R75 | The discovery scan names an All-Stop broker (EMQX) so it can be added from the scan | 1.5.0 |
| R76 | A subsystem-ID or DKS clash whose VCUs all use one base E-stop says it is probably one vehicle under two Mobius names | 1.5.0 |
| R77 | The firmware version of every device that gives one (Rajant, router, Starlink, cell modem, Tachyon, groov RIO) is shown on its page and, per device type, in one list with how many devices run each version and which devices could not be read and why; a changed version is an event | 1.6.0 |
| R78 | A vehicle's network bubble shows the link the vehicle is using now, from its router's default route; a change of link is an event; without that reading it shows the set network marked as not checked | 1.6.0 |
| R79 | The All-Stop's state is shown on its card, its page and each All-Stop vehicle: green while unapplied, red while applied (no alarm), red and Critical on FAIL or when RUN stops coming; each change is an event; SiteWatch only listens on MQTT and never publishes | 1.6.0 |
| R80 | A groov RIO (the All-Stop's base E-stop box) has a card of its own - made by itself when it connects to the All-Stop broker - showing whether it answers, whether it is connected to the broker, and its buttons and LEDs with a read-only key | 1.6.0 |
| R81 | 300 or more people can have the dashboard open at once on the 2-CPU / 4 GB server without slowing the device checks or stopping the history being saved - even when they all open it within a few seconds | 1.7.0 (simulated) |
| R82 | When the history has not been saved for 5 minutes the dashboard says so and an event is logged, and another when it is saved again; saving that gets stuck recovers without a restart | 1.7.0 |
| R83 | What SiteWatch read from each device and shared source (how it was read, the answer or error, how long it took, the values) is logged - each device at least every 10 minutes and on every change or failure - for about 10 days, never with passwords, keys, positions or people's names | 1.7.0 |
| R84 | An admin can download the logs (the server's log, the read log for the last hour / 24 hours / everything, every device's status now) in one file for a ticket, and log every check for up to 30 minutes while chasing a problem; a problem report carries the read log's last 2 hours and the ticket names the report | 1.7.0 |
| R85 | A device that answers but can't be read turns Warning once, 5 minutes after its first failed read, and stays so until it can be read again - one Events line each way, never OK and Warning in turn | 1.7.1 |
| R86 | SiteWatch's reads of the Mobius InfluxDB stay light: short look-backs (an hour at most after a restart), at most 4 queries a second, only new tables' layout looked up, and one table the server can't answer never restarts the work | 1.7.2 |
| R51 | An admin chooses how often the dashboard checks for a new version (hourly, every 6 hours, daily, weekly, never) and whether a new version is installed by itself (pulled, restarted, health-checked, rolled back when unhealthy) or waits for an admin | 1.0.0 (test PC run pending) |
| R52 | Each viewer can resize the Overview's panels and the map's share and make its text bigger or smaller, kept in their browser for the normal page and full screen apart | 1.0.0 |
| R53 | A server that blocks ping is found by the scan by its open ports and can be watched by them; one address can be scanned on its own | 1.0.0 (test PC run pending) |
| R54 | The program carries the name SiteWatch only: no file, file name, setting or text with the name it had before, checked by a test on every build | 1.0.0 |
| R49 | Every SNMP value a Rajant, Tachyon or switch offers can be read on demand and filtered on its page (never a cell modem's SIM numbers) | 0.11.0 |
| R50 | Every value Mobius has for a vehicle is on its page with its age, filterable, downloadable, and any number can be charted from the Mobius InfluxDB | 0.11.0 |
| R47 | Anyone can report a problem; it becomes a ticket on the Network Change Requests page with the dashboard's error log attached (secrets masked), and the full report stays on the server for the admins; admins can download the server's log | 0.10.0 (the page's side with Casey's OK) |
| R48 | Each tower's planned coverage (range, and a sector's bearing and width, from devices.xlsx) can be shown on the map per tower | 0.10.0 |
| R45 | Every vehicle Mobius knows is a vehicle of the dashboard by itself (card, map pin, Mobius values, what Mobius says it is, its IP pinged) without a devices.xlsx row; one devices.xlsx has is linked by name or IP, never doubled; the Mobius simulator's vehicles are left out | 0.9.7 (test PC run pending) |
| R46 | The Mobius client connections are listed by address (connected, or since when not), never with the user of a connection; Fit the site fills the window with the site, a vehicle with a far-off GPS fix listed instead | 0.9.7 |
| R43 | Every Mobius client PC Mobius reports is listed (connected or last seen, its CPU, memory, disk, frame rate, Mobius uptime) without having to be in the inventory | 0.9.6 |
| R44 | Each viewer can switch the map's layers (each kind of place, running / parked / unknown vehicles, links, trails, names) on and off, remembered in their browser | 0.9.6 |
| R42 | Vehicles move on the map as they drive (positions every few seconds while the map is open, pointing the way they drive, with their last 2 minutes as a line), without extra load on Mobius when nobody has the map open | 0.9.5 (test PC run pending) |
| R40 | The dashboard finds the site's devices itself (a nightly scan and Scan now): Mobius servers, InfluxDB and NTRIP casters by their ports, the other devices by SNMP with only the site's own logins; a device that moved is followed by itself, a new one waits for an admin to add or ignore it; private ranges only, nothing on a device is changed | 0.9.0 (site run pending) |
