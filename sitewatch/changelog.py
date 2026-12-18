"""
SiteWatch - what changed in each version (shown when the version is clicked)
==========================================================================================
Newest first. Written for the people who use the dashboard; the technical history is in
ARCHITECTURE.md. Add an entry with every version (the version must match
sitewatch.__version__ - release.py refuses to package otherwise).
"""

CHANGES = [
    ("1.7.2", "2026-12-18", [
        "Gentler on the Mobius server: the Mobius explorer (Mobius → Everything) asks at most 4 questions a second "
        "and starts a round at most every 5 minutes. After a restart it looks back an hour at most (was a day), "
        "and only to when it last saved what it had learned - the tables' layout and the values it keeps are kept "
        "on the server across restarts, and only new tables are looked up (all of them once a day). A table Mobius "
        "can't answer is left out for 30 minutes (longer if it keeps failing) and the round goes on; if Mobius "
        "refuses three in a row or can't be reached, the round stops and the next one goes on from there. The VCU "
        "settings ask for the last day after the first week's read.",
        "User names are no longer masked in the logs and reports - a login's user name that is also a word in device "
        "names (an SNMP user named after the radio, say) turned that word into \"*****\" everywhere. Passwords, keys "
        "and communities are still masked, and so is a user name that is an email address.",
        "RTK correction age warns only when it stays at 5 s or more for 30 s - an age moving between 4 and 5 s no "
        "longer turns a vehicle Warning and OK every check.",
    ]),
    ("1.7.1", "2026-12-18", [
        "A device that answers but can't be read (for example a Rajant without its SNMP login) stays Warning "
        "instead of going OK and back to Warning every few seconds - it turns Warning once, 5 minutes after its first "
        "failed read, and OK once it can be read again, so Events has one line each way and its status history is one "
        "Warning bar instead of stripes.",
    ]),
    ("1.7.0", "2026-12-18", [
        "Many people can watch at once: the Overview's charts are worked out once and shared by everyone looking at "
        "the same thing (one history query per kind of chart instead of one per card), live updates are built once "
        "for every open page, and the dashboard's files are kept by each browser until the next update - opening "
        "the page again asks the server for about 10 things instead of about 50. Tested with 300 simulated viewers, including 300 "
        "opening the page within 10 seconds.",
        "Saving the history can't be held up by people watching: it has its own connections to VictoriaMetrics, at "
        "most 8 chart queries run at a time, and connections that get stuck are built again by themselves. If the "
        "history still isn't saved for 5 minutes, \"What's checked\" says so and Events has a line - and another "
        "when it is saved again.",
        "Mobius charts: many people opening the same chart at the same moment make one query, and at most 2 run on "
        "Mobius's InfluxDB at a time.",
        "A log of what SiteWatch read (reads.log): each device check - how it was read (SNMP v2c / v3, HTTP, "
        "Modbus, Mobius, ping), the answer or the error and how long it took, its values and info - as a full line "
        "for every device every 10 minutes and a line whenever a device's status, error, firmware, address or link "
        "changes; the Mobius InfluxDB queries (a summary a minute, and its errors as a device's); the All-Stop broker (connected, "
        "refused, lost, each RUN / STOP / FAIL change, messages a minute by sender); VictoriaMetrics' saving. "
        "About 10 days are kept. Passwords and keys are masked; GNSS positions and people's names are never in it.",
        "Admin → Logs: Download the logs gives one zip - the server's log, the read log for the last hour, 24 "
        "hours or everything kept, every device's status now (devices-now.csv) and about.txt - for an admin or a "
        "ticket. \"Log every check for 30 minutes\" logs every check of every device, every All-Stop message and "
        "every Mobius query while a problem is being chased, then goes back by itself.",
        "Report a problem: the kept report also has the read log's last 2 hours and devices-now.csv, and the ticket "
        "says which report it is (Admin → Report a problem → Kept reports) so it can be attached.",
    ]),
    ("1.6.0", "2026-12-17", [
        "Firmware on every device that gives one: Rajants (from their SNMP description), MikroTik routers (RouterOS, "
        "and RouterBOOT - with \"... can be installed\" when an upgrade waits for a reboot), Westermo (WeOS), Starlink "
        "(the dish software), Sierra modems (ALEOS; XR80 / XR90 through ALMS), MikroTik LTE (RouterOS), OpenWrt modems, "
        "Tachyons and the groov RIO. A new Firmware panel on the Infrastructure tab lists each kind's versions, newest "
        "first, with how many devices run each and which ones (mixed versions marked), and the devices not read with "
        "why. A changed version is an Events line.",
        "The vehicle's network bubble shows the link it is using right now, e.g. \"Starlink · in use\": read from the "
        "vehicle router's default route - the vehicle's Starlink or cell modem at that address, the site's own network "
        "(its Rajant mesh or Celona), or \"WAN ether1 via ...\" when no device on SiteWatch has that address. Hover "
        "for how it was found and what the vehicle is set to; the path follows that link. A change is an Events line "
        "(\"Link in use Rajant mesh → Starlink\"). It needs the routers' SNMP (VEHICLE_ROUTER_SNMP_*); until then the "
        "bubble shows the set network, marked \"not checked\".",
        "All-Stop RUN / STOP: with a read-only MQTT login (ALLSTOP_MQTT_USER / ALLSTOP_MQTT_PASSWORD - an EMQX user that "
        "may only subscribe to asi/stop_cmd) SiteWatch listens to Ignition: green \"Unapplied\" while RUN comes every "
        "second, red \"APPLIED since 13:02:11\" while a STOP is held (red, but no alarm), red \"FAIL\" and red \"No "
        "RUN\" (both Critical - the vehicles stop). On the All-Stop card, its page (the last message, its sender, how "
        "far its time stamp is from this server's clock), each vehicle's All-Stop line and bubble. Each change is an "
        "Events line. A vehicle that talks to Mobius but isn't connected to the broker is red in its bubble. "
        "SiteWatch's MQTT client can only listen - it never publishes - and has an id of its own (\"sitewatch-...\"), "
        "shown on the broker page and left out of the counts.",
        "groov RIO card: a groov RIO connected to the All-Stop broker gets a card by itself in the broker's group (or "
        "Add a device by address, type groov RIO; the scan finds it too): whether groov Manage answers (no login "
        "needed) and whether it is connected to the broker - either one down for a minute is Critical. With a "
        "read-only groov API key (GROOV_RIO_API_KEY) its buttons and LEDs are listed (\"STOP1 off · RUN1 on · LED1 "
        "on\") and its firmware read. The broker page links each RIO to its card.",
        "The All-Stop card on the Overview shows its own numbers (vehicles connected, base e-stops, messages a minute, "
        "Ignition license) instead of empty Mobius cells.",
    ]),
    ("1.5.0", "2026-12-17", [
        "One All-Stop card per broker: when some VCUs name the broker by its WireGuard address, SiteWatch sees the same "
        "clients connected at the same moment on both addresses and shows one card - the second address is on it "
        "(\"WireGuard ..., used by ...\", checked again every 10 minutes) and Events says so once. Each vehicle "
        "connecting or dropping off is logged once, not twice. Two cards both added by hand are not merged: the second "
        "one says it is the same server, logs nothing twice, and one of them can be removed.",
        "The bubble below the VCU shows the system the VCU uses: All-Stop with its broker (\"connected since 06:59\" or "
        "\"not connected\") when the VCU's All-Stop setting is on, E-Stop with its base E-stop when it is off; an "
        "address the VCU doesn't use is no longer shown or pinged. Vehicles on the base E-stop no longer say "
        "\"All-Stop: not connected\" on their card.",
        "Admin → Secrets on this server lists the secrets.env lines that were left out - by line number and why (a name "
        "that isn't capital letters, digits and _, no '=', nothing after '=', a name given twice) - never a value; and "
        "says which inventory file is loaded (\"generated ... from devices.xlsx\") and whether it has the VCU settings. "
        "The All-Stop card no longer asks for a restart after adding the key: secrets.env is read again within a minute.",
        "The scan finds an All-Stop broker (EMQX, port 18083) and lists it as \"All-Stop broker (EMQX)\", ready to add.",
        "A subsystem ID or DKS on two vehicles whose VCUs use the same base E-stop says it is probably one vehicle under "
        "two Mobius names (the old name can be retired in Mobius).",
    ]),
    ("1.4.2", "2026-12-14", [
        "A Cerbo GX's Load is shown even when the Cerbo doesn't work it out itself: with its \"Has DC system\" "
        "setting off it read 0 W. SiteWatch now works it out from the battery and the solar (as the Cerbo would) "
        "and the page says so.",
        "A battery reading that can't be right - the battery reads more charging than the solar and chargers give, "
        "e.g. a battery monitor stuck at a charging value while the battery runs down - is a Warning after 30 "
        "minutes, with the figures; no load is shown meanwhile. While it lasts, the charge level can't be trusted.",
    ]),
    ("1.4.1", "2026-12-11", [
        "A Cerbo GX whose Modbus TCP was just switched on finds its solar charger within a minute; in 1.4.0 its "
        "charge state and daily yield could wait up to an hour (it had looked while Modbus was still off). A search "
        "the connection breaks off is tried again after 2 minutes, then 4, 8 ... up to every hour.",
    ]),
    ("1.4.0", "2026-12-04", [
        "Solar charger found by itself: a Cerbo GX with no Modbus unit in devices.xlsx is asked once which units have "
        "a solar charger (a few seconds, one value each), and from then on its charge state and daily solar yield "
        "are read - one Events line says which unit. Two or more chargers: the yield is their sum and the Cerbo's "
        "page lists each one's state. If none answers it asks again every hour and the page says so; a unit typed "
        "in devices.xlsx still wins. A Cerbo whose Modbus TCP is off (Settings → Services → Modbus TCP) still reads "
        "nothing at all - turn it on there.",
        "The vehicle's router: the address SiteWatch pings for a Mobius vehicle is now its Router (the same history), "
        "shown in the path between the radio and the VCU and on the card. Read over SNMPv3 (the same user on every "
        "vehicle, VEHICLE_ROUTER_SNMP_USER / _AUTH / _PRIV in secrets.env): make and model (e.g. MikroTik "
        "RB941-2nD · RouterOS 7), CPU, memory, uptime, WAN traffic, and temperature / supply voltage where the "
        "board has them. A router without SNMP yet stays pinged as before and its page says why - never a "
        "Warning. Routers get SNMP with Router Config Tool 3.28.0.",
        "Celona cells on the Map: with the Celona customer ID on the Sites sheet and an Orchestrator API key in "
        "secrets.env (CELONA_API_KEY), every Celona AP gets a card and a Map pin at its position in the Orchestrator "
        "(Map → Layers → Celona cells), added by itself with one Events line; an AP devices.xlsx already has (same "
        "serial or address) is linked instead and its card gets the pin. An AP that is Down is Critical; a radio "
        "down, a SAS grant that isn't authorized or PTP not synced is a Warning. Its page shows the connected "
        "devices, both radios, software and uptime. The Celona Edge gets a Control Room card (up, CPU, memory) and "
        "the Celona Orchestrator a card of its own; when the Orchestrator can't be reached the APs are Unknown, "
        "never Offline. Only the AP and Edge lists are read - never the connected phones' SIM numbers.",
        "A page left open (a wall screen) now shows a card the server adds by itself - a Mobius vehicle, a Celona AP, "
        "a device added from the scan - within seconds, without a reload.",
    ]),
    ("1.3.0", "2026-12-04", [
        "VCU settings check: SiteWatch reads each VCU's subsystem ID and DKS from Mobius and flags a subsystem ID or a "
        "DKS used by two vehicles' VCUs, and a vehicle name reported by two VCUs. The VCU turns Warning with the other "
        "vehicle's name while it is on; the Vehicles page lists every duplicate (vehicles that are off too) and every "
        "VCU's IDs; Events says when one appears and when it clears. Mobius's simulator vehicles are left out and DKS 0 "
        "counts as none. It needs devices.xlsx's Mobius map rows of Type vcu_setting.",
        "E-Stop / All-Stop bubble: a vehicle's page shows a bubble on a line below the VCU with its All-Stop broker and "
        "base E-stop addresses (from the VCU's settings in Mobius), coloured by their pings, or \"All-Stop off on this "
        "VCU\". The vehicle card shows an E-Stop dot under the VCU dot. Each base E-stop is pinged as the vehicle's "
        "E-Stop base device (it never makes the vehicle Offline), and an All-Stop broker no device has yet gets an "
        "All-Stop card in the Control Room.",
        "All-Stop licenses: the All-Stop card and page show Ignition's license - Licensed, Trial (a Warning, with the "
        "time left) or Expired (Critical: All-Stop isn't sending RUN) - read without a login, and EMQX's license end "
        "date when it has one (a Warning within 30 days). This works before the EMQX API key is in secrets.env; the "
        "connected-clients list then says the key is missing.",
        "Map: the coverage Range you type is kept (the side panel no longer clears it every 5 seconds), Enter saves, "
        "and Save with no range asks for one instead of clearing the coverage.",
        "A vehicle's network: as admin, set it on the vehicle's page (Rajant mesh, Starlink, Cell modem, Celona LTE) - "
        "Mobius can't tell. The path's network bubble follows it (Starlink and cell are coloured by the vehicle's own "
        "dish, modem or IP), and a vehicle with no Rajant and nothing set shows \"Network not set\" instead of Rajant "
        "mesh. devices.xlsx's Access column also takes starlink and cell.",
    ]),
    ("1.2.0", "2026-12-03", [
        "Choose what to show on the Overview: pick the vehicles, servers and locations this browser's Overview shows. "
        "The panels, their numbers, the Overview's map, the pop-ups and the Errors list follow it, and each panel says "
        "how many are not in your view (Edit). The Vehicles, Control Room and Infrastructure pages, alerts and reports "
        "still have everything; anything new shows until you uncheck it.",
        "A device SiteWatch can't check at all (no Mobius values mapped for it, no login yet, ping not allowed) no longer "
        "makes its card Unknown - its row stays grey and says why. The Mobius Server card was Unknown only because of "
        "its NTRIP client row.",
        "Remove from SiteWatch (admin): any device or card - devices.xlsx's too - from its page. It stops being checked "
        "and leaves every page; its history stays. Admin → Found on the network → Removed from SiteWatch puts it back. "
        "devices.xlsx itself is not changed.",
        "Each Mobius server shows its own numbers: the site's Mobius server reads the site's InfluxDB as before, another "
        "Mobius server reads its own InfluxDB (port 8086) or says \"Assets and clients not read\" (not a warning) - "
        "before, every Mobius server card showed the site's assets and clients. The Overview's Mobius numbers come from "
        "the site's server, and each server card shows its address.",
    ]),
    ("1.1.0", "2026-12-02", [
        "Tachyon links follow your table: Excellent (blue), Good (green), Marginal (yellow, a Warning) and Near drop "
        "(red, Critical) from RSSI, SNR and MCS - the worst of the three, held 2 minutes so a dip doesn't flap. The "
        "60 GHz lines on the map, the trailer pages and each Tachyon's values show the colours. It replaces the "
        "separate RSSI / SNR / MCS warnings and the alarm 6 dB below the install signal.",
        "Calmer warnings: a device whose readings can't be read is a Warning only after 5 minutes in a row - one missed "
        "answer from a moving radio no longer is (a vehicle's Rajant went Warning and back about 200 times a day).",
        "Parked vehicles hide again: Mobius keeps writing a few rows for parked machines, and those counted as an "
        "answer. Now a vehicle counts as heard while its VCU talks to Mobius or its radio answers. A vehicle gone quiet "
        "leaves the map too. The Overview's panels have Show N hidden (and Hide the quiet ones).",
        "Order: By status (red first, then yellow, grey, green) or As listed - on the Control Room, Infrastructure and "
        "Vehicles pages and on the Overview. Each browser remembers its choice.",
        "Mobius servers found by the scan get a card of their own in the Control Room: the ones added into the Mobius "
        "Server card before move once by themselves (and the extra copies of one added several times go). Admin → "
        "Found on the network → Added from the scan: Own card or Remove. The same device can't be added twice.",
        "Add a device by address (Admin → Found on the network): for a server the scan can't find because its "
        "firewall drops this server - it gets its own card and shows Offline until one of its ports answers. Scan one "
        "address now says what each check did (open, refused, no answer) and waits 3 seconds a port.",
        "Coverage on the map: as admin, set a tower's range (and a sector's bearing and beam width) in the Map's side "
        "panel - no devices.xlsx edit. Layers → Coverage shows it.",
        "All-Stop status: add the All-Stop broker (Add a device by address, type All-Stop broker (EMQX), ports 1883, "
        "18083) and put an EMQX API key in secrets.env (ALLSTOP_EMQX_KEY, ALLSTOP_EMQX_SECRET). Its card lists who "
        "is connected - vehicles, base e-stops, Ignition - and the messages a minute; each vehicle's card says "
        "All-Stop: connected or not connected; the Overview counts them; a vehicle connecting or dropping off is an "
        "Events line. The RUN / STOP state is not read yet.",
    ]),
    ("1.0.0", "2026-11-13", [
        "The dashboard is called SiteWatch now. The site's history, events and settings carry over. Each browser "
        "forgets its saved choices once (the theme, map layers, the Overview's layout): set them again, and admins "
        "sign in again.",
        "Updates by themselves: Admin → Updates has how often to check for a new version (every hour, 6 hours, day "
        "or week, or never) and whether to install it automatically or ask an admin first (as before). Every install "
        "is an Events line and a banner. On the test PC, automatic installs need the PC's updater, set up once "
        "(compose-updater.ps1 -Install): it pulls the new version, restarts the dashboard, waits for its health "
        "check and goes back to the version before if the new one isn't healthy.",
        "The Overview is resizable: drag the handles between the three panels to change their widths, and the bar "
        "above the map to give the map more or less of the page. A− and A+ make the panels' text and chips smaller "
        "or bigger; Reset layout puts it back. Each browser keeps its own layout, for the normal page and full "
        "screen apart, so a wall screen and a laptop each keep theirs. In full screen the text also grows with the "
        "screen.",
        "Servers that block ping: the network scan also tries Remote Desktop, file sharing, SSH, web and WinRM "
        "ports on an address that doesn't answer ping, and lists which are open. Add… watches such a server by its "
        "open port, so it shows as up. Admin → Found on the network has Scan one address, for a quick check of one device "
        "without scanning a whole network.",
        "Fixed: after a vehicle from Mobius left the dashboard (devices.xlsx got it, or it was quiet for a week), "
        "the vehicles' Mobius values stopped updating until a restart.",
        "Fixed: a ping that timed out could disturb the next connection - an error in the log, and sometimes a "
        "false packet loss on the next ping.",
    ]),
    ("0.11.0", "2026-11-12", [
        "All of a vehicle's Mobius telemetry: its page's Mobius data now lists every table Mobius has (not the first "
        "60), and each value stays with its age after the vehicle parks (kept for a week). Fresh (10 min) or "
        "Everything kept, the filter, a count and Download CSV - and a click on a number charts its last hour, "
        "6 h, day or week straight from the Mobius InfluxDB.",
        "All SNMP values: a Rajant's, Tachyon's or switch's page has Read all values - everything the device offers "
        "(system, interfaces, PoE, sensors, hardware and the vendor's own values), named where the dashboard knows "
        "the name, with a filter, sections and Download CSV. It reads once when you ask, not on every check. A cell "
        "modem is never read in full (its SIM numbers stay unread), and anything that looks like one is hidden.",
    ]),
    ("0.10.1", "2026-11-10", [
        "Report a problem now names the page its tickets go to by its new name, Support and Test Tickets. A ticket "
        "pasted there opens as a Network problem: it goes straight to Support, no approval step.",
    ]),
    ("0.10.0", "2026-11-10", [
        "Report a problem is for everyone now. Say what's wrong and press Create ticket, then Copy the ticket and open "
        "the page: on the Network Change Requests page click Paste from SiteWatch and press Ctrl+V - the form fills "
        "in with this dashboard's error log attached. Pick your team and press Submit request (signed in to Claude). "
        "The full report stays on this server for the admins.",
        "Admin → Report a problem: the change request page's link and the ticket's location, the reports people sent "
        "(each downloadable), and Download the log - the server's log, now kept across restarts and updates.",
        "Tower coverage on the map: give a tower a range (and, for a sector antenna, a bearing and a beam width) in "
        "devices.xlsx, and Layers → Coverage draws it - strong, fair and edge bands, one colour per tower, dashed grey "
        "while the tower is down. It's the planned range, not a measurement.",
        "Fixed: a test counted a simulated trailer whose worn battery goes dark on long nights.",
    ]),
    ("0.9.9", "2026-11-10", [
        "The Overview has the site map under its three panels - the same pins, 60 GHz links, moving vehicles and "
        "Layers as the Map page; click a pin to open it.",
        "New problems pop up at the top right for 30 seconds, on every page: the device or place, why, and since when. "
        "Hover to keep one, click it to open it. When the page opens, one note says how many need attention; the same "
        "device pops up again only after 5 minutes, unless it gets worse.",
        "The 'Needs attention now' list is off the Overview. The new Errors button (next to Map) shows how many things "
        "are Warning or Critical now and lists them all.",
        "Full screen on the Overview: the panels and the map fill the screen, for a wall display. Esc or 'Exit full "
        "screen' leaves it. A TV browser can open the same view at #/overview?full=1.",
        "Fixed: after you opened an event (which shows History around it), the Map said History. The map is always "
        "the live state, so it now always opens in Live and has no History buttons.",
    ]),
    ("0.9.8", "2026-11-10", [
        "A Tachyon or switch that will not give its values now says what to change on it. 'Refused' means SNMPv2 is "
        "off on it (v3 only) or its community is not the one in secrets.env; 'no answer' adds that SNMP may be off "
        "or UDP 161 blocked. A Tachyon's page says to turn SNMPv2 on in its SNMP settings - the dashboard reads "
        "Tachyons with v2 (v3 can stay on).",
        "Fixed: a device page kept showing an old 'read error' after the device was read fine again (seen on the "
        "COW Cerbo: values shown, and a Modbus timeout from earlier still listed).",
    ]),
    ("0.9.7", "2026-11-10", [
        "Vehicles straight from Mobius: every vehicle Mobius knows gets its own card, map pin and VCU / GNSS values by "
        "itself - no devices.xlsx row needed - with what Mobius says it is (type, make, model, IP, MAC). Its IP is "
        "pinged. A vehicle devices.xlsx already has is linked instead - by its Mobius name, or because one of its "
        "devices has the same IP (Events says which). The Mobius simulator's vehicles are left out.",
        "A vehicle's page shows its Mobius type, model, IP and MAC; the cards show its type and model, and so does "
        "the map when you hover.",
        "Fit the site fills the window with the site: a vehicle whose last GPS position is far away (often a bad fix) "
        "no longer zooms the map out - it is listed under 'Far from the site'. The map opens the same way.",
        "The Mobius simulator's vehicles are a map layer of their own, off unless you switch it on.",
        "Mobius clients: the list also shows the client connections - each address that connected to Mobius in the "
        "last day, connected or since when it is not.",
    ]),
    ("0.9.6", "2026-11-06", [
        "Fixed: false 'Ping RTT' and 'TCP connect' alarms (the Mobius Server and every other device read 1-2 s when "
        "they answer in a few ms). The server held itself up for up to seconds at a time - setting up each "
        "connection to the Mobius database, and the SNMP v3 encryption - and those stalls were counted in every "
        "ping and port time. Both are fast now, and a time measured while the server was busy is left out.",
        "Admin → Server speed shows how often the server was held up in the last 10 minutes, with a 5-minute "
        "'Find what slows the dashboard' that writes the slow steps into the next problem report.",
        "Mobius clients: the Control Room tab and the Mobius Server's page list every client PC Mobius reports - "
        "connected or when it was last seen, its CPU, memory, disk, frame rate and Mobius uptime - also PCs that "
        "are not desks in devices.xlsx.",
        "Map layers: the Layers button (top left on the map) switches each kind of place, running, parked and grey "
        "vehicles, the 60 GHz links, the vehicle trails and the names on or off. Your browser remembers the choice.",
    ]),
    ("0.9.5", "2026-11-06", [
        "New Feedback button (top right): anyone viewing the dashboard can send a request, a problem or an idea - "
        "no sign-in needed, the name is optional. Admins track them on the Admin page (status New, Planned, In "
        "progress, Done or Won't do, and a note); every status change is in Events.",
        "The morning report lists the feedback: how many came in since yesterday, how many are open, and the newest "
        "new ones.",
        "Vehicles move on the map as they drive: while the Map is open their positions are read every 3 seconds, each "
        "pin glides to its new place, its arrow points the way it is driving, and a fading line shows its last 2 "
        "minutes. A parked vehicle keeps pointing the way it last drove.",
    ]),
    ("0.9.4", "2026-10-28", [
        "The yellow notes at the top are only things to do now (for example device logins to add). What the "
        "dashboard checks and reads - and that history is kept in memory - moved to 'What's checked' at the bottom "
        "of the page.",
        "A device added from the network scan that the site inventory now has itself is cleared by itself, with one "
        "line in Events - no more 'the copy added from the network scan is left out' note at every start.",
    ]),
    ("0.9.3", "2026-10-28", [
        "New Overview tab, now the start page: a panel each for Vehicles, Control Room and Infrastructure - their "
        "status, a few headline numbers (vehicles in service, worst comms latency, Mobius assets and clients, "
        "InfluxDB data age, lowest battery, 60 GHz links down) and a chip per vehicle, station and location - and "
        "one 'Needs attention now' list for the whole site. Click a panel's title for its tab, a chip for its page.",
        "The Map shows every vehicle where its GPS last put it, read from Mobius. A parked vehicle stays at its last "
        "position, faded (hover for when); the map keeps it across a restart. 'Hide them' takes parked ones off.",
        "Vehicles Mobius knows but the inventory does not get a grey pin with their Mobius name, and a list on the "
        "map's side: put the name in Groups → Mobius asset of devices.xlsx and they get their own cards.",
        "Fixed: the Mobius InfluxDB, the Mobius Server's counts and the VCU / GNSS cards said 'Not read' when the "
        "inventory did not name the Mobius database. The dashboard now finds it by itself (the one holding the "
        "Mobius map's tables); the Sites sheet has an optional 'Mobius database' column to set it.",
    ]),
    ("0.9.2", "2026-10-27", [
        "The vehicles' VCU, GNSS and VAI cards show Mobius's own values: comms latency and drop, the Mobius link, "
        "temperatures, supply voltage and CPU; GNSS fix, satellites, correction age and HDOP, and the map position. "
        "Which Mobius table holds each value is set per site in the new Mobius map sheet of devices.xlsx.",
        "A vehicle Mobius says is not communicating shows Offline with how long ('not communicating with Mobius for "
        "2 h'). Values Mobius writes only when they change keep their last value.",
        "The Mobius Server card counts the communicating vehicles and the connected clients; the Mobius InfluxDB card "
        "shows how old its newest data is.",
        "Works with InfluxDB 3 (Mendon's new Mobius server): every question to the database is for a limited time, "
        "and probe-influx works there too.",
        "Supply voltage now warns below 11.5 V and is critical below 10.5 V, for 12 V and 24 V vehicles alike.",
        "Admin → Found on the network: Scan now first saves what is typed in 'Also scan these networks'.",
        "The Mobius Server's list of names Mobius knows no longer shows user names.",
    ]),
    ("0.9.1", "2026-10-27", [
        "Admin → Found on the network has an 'Also scan these networks' box: type the networks the scan should "
        "cover too (for example the Mobius server's network, 10.x.y.0/24), Save, then Scan now. No spreadsheet "
        "change or restart needed. Private ranges only.",
    ]),
    ("0.9.0", "2026-10-27", [
        "The dashboard can find the site's devices itself: Admin → Found on the network → Scan now, and every night "
        "at 02:00. It looks around the addresses the inventory has (and the Sites sheet's Subnets) for Mobius "
        "servers, InfluxDB and NTRIP casters (by their ports), Cerbo GX units, and radios, routers, modems and "
        "switches (by SNMP, with only the site's own logins).",
        "A device that moved - recognised by its serial number, MAC or name - is followed to its new address by "
        "itself, and Events shows 'Address changed'. Ready for the move to DHCP.",
        "A new device waits on the Admin page: Add puts it on the dashboard at once (pick a group, give it a name), "
        "Ignore hides it, and 'Download new ones for devices.xlsx' gives rows to bring it into the spreadsheet.",
        "New command: scan - prints what answers on the site's networks, without keeping anything. Tell IT before "
        "the first scan: network security tools may notice it.",
    ]),
    ("0.8.0", "2026-10-21", [
        "The status tiles now filter: click Critical, Warning, OK, Offline or Unknown to see only those cards, "
        "click again (or Show all) for everything. The choice stays in the address, so a refresh keeps it.",
        "Live forgets what has gone away: a vehicle, desk or location none of whose devices has answered for an "
        "hour drops off the Live cards and the map, with a 'Show them' switch. History, its own page, alerts and "
        "the morning report keep it. Admin → Live view sets the time and the tabs it applies to.",
        "Everything Mobius has: each vehicle, location and desk page shows every value the Mobius InfluxDB has "
        "for it (Mobius data), cards say how fresh it is, vehicles with a position in Mobius move on the map, and "
        "the Mobius Server's page lists what Mobius knows that is not in the inventory yet.",
        "Rajant and Tachyon values from their MIB files: Rajant temperature, channel busy and noise per radio, "
        "dropped packets; the Tachyon link's signal at both ends, SNR, MCS, PHY rate, radio temperature and CPU.",
        "Cell modems, Starlink and WireGuard where a site has them: Sierra RV55 (SNMP) and XR80 (through ALMS), "
        "MikroTik and OpenWrt modems with their signal and operator (Celona or a carrier); the Starlink dish's "
        "latency, drop, obstruction and alerts through the trailer router; each WireGuard tunnel's state from the "
        "Netmaker gateway. New sheet columns: Netmaker URL (Sites), Netmaker host (Groups), API address (Devices).",
        "New bring-up commands: probe-netmaker, probe-starlink and probe-snmp --type cell_modem. The Admin page "
        "lists every device login the inventory names, set or not.",
    ]),
    ("0.7.0", "2026-10-21", [
        "Device readers in live mode: the Rajants (SNMP v3), Tachyons and trailer switches (read-only SNMP) and "
        "the Cerbo GX units (Modbus TCP) now report their own values - uptime and traffic, switch ports and PoE "
        "watts, battery, solar and load. A device that answers ping but cannot be read shows a Warning with the "
        "reason (for example a wrong SNMP login).",
        "The logins go in secrets.env by name; install.sh --secrets asks for each one the inventory uses. A "
        "reader without its logins is 'not set up' (one note on the dashboard) and the device is still pinged.",
        "New bring-up commands: probe-snmp, probe-modbus and probe-influx show what each device gives. probe-influx "
        "lists the Mobius database's names (no data) for the Mobius mapping, which brings the VCU, GNSS (real "
        "vehicle positions on the map) and VAI values in the next build.",
        "Devices sheet: a 'Modbus unit' column for the Cerbo's solar charger (charger state and daily yield).",
    ]),
    ("0.6.0", "2026-10-21", [
        "New Map page (the Map tab): a pin for every site location in its live status colour, the vehicles where "
        "their GNSS last put them, and the 60 GHz links as lines. Hover for the reason, click for the location. "
        "Satellite images when the PC has internet, a plain grid without (Admin → Map chooses satellite, street "
        "map or none).",
        "Positions come from new Lat / Lon columns on the Groups sheet of devices.xlsx; importing the Rajant "
        "snapshot fills them from the radios' GPS (a typed position always wins).",
        "First real device checks: in live mode every device with an address is pinged and its service ports are "
        "checked, so the cards show real up/down and latency. The device readers (SNMP, Modbus, Mobius) follow in "
        "0.7.0; until then VCU, GNSS and VAI say 'Not checked yet'.",
        "Report a problem (header): a signed-in admin downloads one zip with the version, status, the last 7 days "
        "of events, recent log lines, the inventory and any errors the page caught - never passwords or tokens. "
        "The button shows a red dot when the page has caught an error.",
    ]),
    ("0.5.5", "2026-10-21", [
        "Every release now also updates the test-install image on GitHub by itself: build.bat starts the image "
        "build, waits for it and says when ghcr.io/quesito350/sitewatch has the new version (and that anyone "
        "can pull it). A test PC gets it with 'docker compose pull' and 'docker compose up -d'.",
    ]),
    ("0.5.4", "2026-10-21", [
        "Each release is now also a Docker image on GitHub (ghcr.io/quesito350/sitewatch), built and "
        "tested there. A test PC needs only Docker Desktop and two small files: 'docker compose up -d' to start, "
        "'docker compose pull' and 'docker compose up -d' to update. No Git and no build on the PC.",
        "The site's inventory.yaml goes in a 'site' folder next to compose.yaml. Without one, the test install "
        "shows the demo site.",
        "deploy/WINDOWS_TEST.md: the new steps, what to do with older installs on the PC, and help when "
        "PowerShell says 'git is not recognized'.",
    ]),
    ("0.5.3", "2026-10-20", [
        "The source is public on GitHub (Quesito350/SiteWatch), starting fresh at this version. The "
        "daily update check and the download now work without a GitHub token (one is still used if set).",
        "Site details are no longer in the program: each site's name, time zone, location, Mobius InfluxDB "
        "address and subnets are on a new Sites sheet in devices.xlsx, which build-inventory reads.",
        "The demo site and the examples use made-up addresses.",
    ]),
    ("0.5.2", "2026-10-20", [
        "New: a developer / test install straight from the git repository. On a PC with Docker Desktop: git "
        "clone, then 'docker compose up -d --build' in the folder; to update, 'git pull' and the same command "
        "again. No release zip, Ubuntu or install.sh needed, with the same lock-down and the same checked "
        "Python packages as a site server. Steps: deploy/WINDOWS_TEST.md, Way A. Site servers keep install.sh "
        "and the admin-approved updates.",
        "In that install the Admin page shows the two update commands instead of Approve and Upload, and the "
        "sign-in uses a one-time password from its log (docker compose logs app), unless you set your own in "
        "dev-secrets/secrets.env.",
        "A secrets.env saved by Notepad (with a byte-order mark) is now read correctly.",
    ]),
    ("0.5.1", "2026-10-20", [
        "Fixed: installing on Ubuntu 26.04 stopped with \"install: invalid user: '10001'\". The installer now "
        "creates the locked 'sitewatch' account (id 10001, no login, no home) that the app runs as, the same "
        "as inside the container. Ubuntu 26.04 needs it because its new system tools refuse a bare user id.",
        "New guide deploy/WINDOWS_TEST.md: trying a release on a Windows PC with Docker Desktop (installed "
        "from an Ubuntu WSL window), with the few hardware-test steps that differ on Windows.",
    ]),
    ("0.5.0", "2026-10-15", [
        "Runs on a site server: install.sh sets it up in Docker on an Ubuntu server - also without internet "
        "(the images and Python packages come along). Secrets are typed on the server with hidden input and kept "
        "in secrets.env, readable only by SiteWatch. Until the real device drivers arrive (0.6.0) the server "
        "shows simulated data on the real layout, clearly marked.",
        "Daily update check that asks first: at 06:00 (site time) the server looks for a newer release. Everyone "
        "sees a banner; only a signed-in admin can Approve, Remind me tomorrow or Skip this version.",
        "An approved update installs itself: the download is checked (checksum and version), the server rebuilds "
        "and restarts the dashboard, watches it for a minute and goes back to the previous version if it is not "
        "healthy. The result shows as a banner and in Events, and the page reloads by itself.",
        "Sites without internet: upload the update zip and its .sha256 on the Admin page - the same checks run. "
        "When the server cannot check, the footer and the Admin page say why.",
        "Morning report every day (06:30 by default) to Teams and e-mail (Microsoft 365 or SMTP): red and yellow "
        "first, then what changed since yesterday, with a link to the dashboard. It is sent even when everything "
        "is green, so a missing report means the server needs a look. See it on the Morning report page; an "
        "admin can send a test.",
        "New Admin page (header): sign-in, updates, the report settings, which secrets are set (never their "
        "values), and a history of updates, reports and sign-ins. Events has an 'Updates, reports & sign-ins' "
        "filter.",
    ]),
    ("0.4.1", "2026-10-15", [
        "Mendon's trailers are reached over BOTH the 60 GHz Tachyon links and the Rajant mesh, so one "
        "backhaul failing no longer makes the trailers behind it look unreachable.",
        "A 60 GHz link that is down while its radios still answer is now a Warning ('60 GHz link COW-T46 "
        "down'): redundancy is lost, the trailer is still on the mesh. The links panel says so.",
        "A trailer where nothing answers is one Critical alarm: 'No device at Trailer 1846 answers - power, "
        "or both backhauls down'; its devices show 'Unreachable via Switch'.",
        "Simulator: new '60 GHz link down' fault on a Tachyon (both radios stay up) to try this out.",
        "build-inventory --backhaul tachyon keeps the old chained wiring for a site without a mesh path.",
    ]),
    ("0.4.0", "2026-10-15", [
        "New name: SiteWatch. The source lives in GitHub (Quesito350/SiteWatch); every version is a "
        "tagged GitHub Release with its zip and checksum.",
        "Real Mendon layout: trailers 1846-1850 (switch, Cerbo GX, Rajant, Tachyon pair), the COW and its "
        "60 GHz backhaul, the towers, buildings and repeater, the Rajant vehicles, the Mobius server, built "
        "from the IPAM sheet and the BC|Commander snapshot. Logins in those files are never read.",
        "New commands: import-ipam, import-rajant and import-devices fill one devices.xlsx per site set; "
        "build-inventory turns it into the dashboard's inventory. Edits in the sheet are kept on re-import.",
        "60 GHz links: each Tachyon knows its far end. A location page shows both ends side by side against "
        "the install signal (warning 6 dB below it, critical 12 dB).",
        "Backhaul-aware alarms: when a trailer's link fails, that one radio is the alarm and everything behind "
        "it shows 'Unreachable via Trailer 1846 · Tachyon 2' instead of a wall of red. The device in front of a "
        "failed one is re-checked at once, so the real failure is always found first.",
        "Ready for DHCP: devices carry their serial and MAC; an address that changes is shown (with a DHCP tag) "
        "and recorded as an event, and history carries on. Address and firmware changes appear in Events.",
        "History is kept in VictoriaMetrics on this PC (survives restarts; only the gap is filled).",
    ]),
    ("0.3.0", "2026-10-14", [
        "The dashboard pages: Vehicles, Control Room and Infrastructure tabs with a card for every "
        "vehicle, desk/server and site location. Click a card for its detail page.",
        "Vehicle pages show the path from the Mobius Server to the truck (site network, Rajant mesh or "
        "Celona, the truck's radio, router, VCU and VAI) with the health and latency of each hop.",
        "Trailer and repeater pages show the solar and battery picture from the Victron Cerbo GX: "
        "battery %, solar vs load, charger state and daily solar yield for 30 days.",
        "Live / History switch with 1 h, 24 h, 7 d, 30 d or a custom range. In History, cards show "
        "availability % and a status strip; charts cover the chosen range.",
        "Events list (top right): every change of health, newest first. Click one to jump to that "
        "device at that time.",
        "Light and dark display, following your Windows setting or the button in the header.",
    ]),
    ("0.2.0", "2026-10-14", [
        "Health rules for every device type (thresholds in rules_default.yaml, starting values to "
        "review with ops), with Offline vs Critical, parked vehicles shown grey, and devices behind a "
        "failed radio shown as 'unreachable via ...' instead of extra alarms.",
        "Simulator: a demo Mendon site with trailers, towers, vehicles on shifts and a Mobius control "
        "room, with 30 days of history built at start-up.",
    ]),
    ("0.1.0", "2026-10-14", [
        "First version: inventory file (inventory.yaml) for the site, control room, vehicles and "
        "infrastructure, with a check command that lists any missing setting by name.",
    ]),
]


def _index(version):
    return next((i for i, (v, _d, _x) in enumerate(CHANGES) if v == version), None)


def split_since(version, before):
    """(entries newer than `before` up to and including `version`, all the other entries).
    An unknown or not-older `before` means: since the previous release."""
    cur = _index(version) or 0
    b = _index(before) if before else None
    if b is None or b <= cur:
        b = cur + 1
    newer = CHANGES[cur:b]
    return newer, [e for e in CHANGES if e not in newer]


def as_json():
    return [{"version": v, "date": d, "items": items} for v, d, items in CHANGES]


def as_text() -> str:
    lines = ["SiteWatch - what's new", ""]
    for version, date, items in CHANGES:
        lines.append(f"Version {version} ({date})")
        lines += [f"  - {i}" for i in items]
        lines.append("")
    return "\n".join(lines)
