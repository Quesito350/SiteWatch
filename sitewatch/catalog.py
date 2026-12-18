"""What every component type reports, how its numbers are labelled, and which charts it gets.

Sim drivers and real drivers both produce the metric names below, so the rules, the
cards and the charts work the same either way. Adding a device type = one TypeSpec here
(+ a driver); the UI needs no change.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class MetricSpec:
    label: str
    unit: str = ""                 # ms, %, °C, V, A, W, kWh, dBm, dB, bps, s, m, Mbps, or "" (count)
    dec: int = 0                   # decimals shown
    enum: dict[int, str] | None = None   # value -> text (state metrics)


METRICS: dict[str, MetricSpec] = {
    # reachability (our own probes)
    "ping_rtt_ms": MetricSpec("Ping RTT", "ms", 0),
    "ping_loss_pct": MetricSpec("Packet loss", "%", 0),
    "tcp_ms": MetricSpec("TCP connect", "ms", 0),
    "port_up": MetricSpec("Port", "", 0, {1: "Open", 0: "Closed"}),
    "read_ok": MetricSpec("Device data", "", 0, {1: "Read", 0: "Not read"}),     # labelled via=snmp|modbus|...
    "uptime_s": MetricSpec("Uptime", "s", 0),
    "mobius_radio_rtt_ms": MetricSpec("Mobius ping", "ms", 0),
    # Rajant
    "rajant_temp_c": MetricSpec("Temperature", "°C", 0),
    "rajant_input_v": MetricSpec("Input voltage", "V", 1),
    "rajant_peers": MetricSpec("Mesh peers", "", 0),
    "rajant_busy_pct": MetricSpec("Channel busy", "%", 0),         # the busiest radio
    "rajant_noise_dbm": MetricSpec("Noise floor", "dBm", 0),       # the noisiest radio
    "rajant_drop_pps": MetricSpec("Dropped packets", "/s", 1),
    "if_rx_bps": MetricSpec("Rx", "bps", 1),
    "if_tx_bps": MetricSpec("Tx", "bps", 1),
    # vehicle routers
    "router_cpu_pct": MetricSpec("CPU", "%", 0),
    "router_mem_used_pct": MetricSpec("Memory used", "%", 0),
    "router_temp_c": MetricSpec("Temperature", "°C", 0),
    "router_supply_v": MetricSpec("Supply voltage", "V", 1),
    "wan_rx_bps": MetricSpec("WAN Rx", "bps", 1),
    "wan_tx_bps": MetricSpec("WAN Tx", "bps", 1),
    "wg_handshake_age_s": MetricSpec("WireGuard handshake age", "s", 0),
    # WireGuard tunnels on the Netmaker gateway
    "wg_checkin_age_s": MetricSpec("Last Netmaker check-in", "s", 0),
    "wg_latency_ms": MetricSpec("Tunnel latency", "ms", 0),
    "wg_up_pct": MetricSpec("Tunnel up", "%", 1),
    "netmaker_nodes": MetricSpec("Nodes", "", 0),
    # All-Stop broker (1.1.0, drivers/allstop.py)
    "allstop_api_ok": MetricSpec("EMQX API", "", 0, {1: "Answering", 0: "Not answering"}),
    "allstop_vehicles": MetricSpec("Vehicles connected", "", 0),
    "allstop_estops": MetricSpec("Base e-stops connected", "", 0),
    "allstop_clients": MetricSpec("Clients connected", "", 0),
    "allstop_msgs_per_min": MetricSpec("Messages a minute", "", 0),
    # 1.3.0: the All-Stop's licenses - Ignition's (no login: its trial status) and EMQX's when it has one
    "allstop_ignition_license": MetricSpec("Ignition license", "", 0, {2: "Licensed", 1: "Trial", 0: "Expired"}),
    "allstop_emqx_license_days": MetricSpec("EMQX license days left", "", 0),
    # 1.6.0: RUN / STOP from Ignition over MQTT (drivers/allstop.py StopState)
    "allstop_state": MetricSpec("All-Stop", "", 0, {0: "Unapplied", 1: "APPLIED", 2: "FAIL", 3: "No RUN"}),
    # 1.6.0: groov RIO (drivers/groov.py; the broker connection from the All-Stop card's client list)
    "groov_manage_ok": MetricSpec("groov Manage", "", 0, {1: "Answering", 0: "Not answering"}),
    "groov_broker_connected": MetricSpec("All-Stop broker", "", 0, {1: "Connected", 0: "Not connected"}),
    "netmaker_nodes_online": MetricSpec("Nodes online", "", 0),
    # cell modem (private Celona LTE or a public carrier)
    "cell_connected": MetricSpec("Cell network", "", 0, {1: "Connected", 0: "Not connected"}),
    "cell_rssi_dbm": MetricSpec("RSSI", "dBm", 0),
    "cell_rsrp_dbm": MetricSpec("RSRP", "dBm", 0),
    "cell_rsrq_db": MetricSpec("RSRQ", "dB", 1),
    "cell_sinr_db": MetricSpec("SINR", "dB", 0),
    "cell_supply_v": MetricSpec("Supply voltage", "V", 1),
    "cell_temp_c": MetricSpec("Temperature", "°C", 0),
    # ASI VCU (from Mobius)
    "vcu_communicating": MetricSpec("Mobius link", "", 0, {1: "Communicating", 0: "Silent"}),
    "vcu_comms_latency_ms": MetricSpec("Comms latency", "ms", 0),
    "vcu_comms_drop_pct": MetricSpec("Comms drop", "%", 1),
    "vcu_cpu_temp_c": MetricSpec("CPU temp", "°C", 0),
    "vcu_temp_c": MetricSpec("Board temp", "°C", 0),
    "vcu_supply_v": MetricSpec("Supply voltage", "V", 1),
    "vcu_cpu_pct": MetricSpec("CPU", "%", 0),
    # 1.3.0: the VCU's settings in Mobius (drivers/vcu_settings.py) - shared with another vehicle's VCU?
    "vcu_subsystem_dup": MetricSpec("Subsystem ID", "", 0, {0: "Unique", 1: "Shared"}),
    "vcu_dks_dup": MetricSpec("DKS", "", 0, {0: "Unique", 1: "Shared"}),
    "vcu_name_dup": MetricSpec("VCUs with this name", "", 0, {0: "One", 1: "More than one"}),
    # GNSS (from Mobius)
    "gnss_mode": MetricSpec("GNSS fix", "", 0,
                            {4: "RTK fixed", 5: "RTK float", 2: "DGPS", 1: "Autonomous", 0: "No fix"}),
    "gnss_sats": MetricSpec("Satellites", "", 0),
    "gnss_hdop": MetricSpec("HDOP", "", 1),
    "gnss_corr_age_s": MetricSpec("Correction age", "s", 1),
    "gnss_rms_m": MetricSpec("Position RMS", "m", 2),
    # ASI VAI (from Mobius)
    "vai_connected": MetricSpec("VAI link", "", 0, {1: "Connected", 0: "Disconnected"}),
    "vai_heartbeat_age_s": MetricSpec("Heartbeat age", "s", 1),
    # Victron Cerbo GX
    "power_soc_pct": MetricSpec("Battery", "%", 0),
    "power_batt_v": MetricSpec("Battery voltage", "V", 1),
    "power_batt_a": MetricSpec("Battery current", "A", 1),
    "power_batt_w": MetricSpec("Battery power", "W", 0),
    "power_pv_w": MetricSpec("Solar", "W", 0),
    "power_load_w": MetricSpec("Load", "W", 0),
    "power_mppt_state": MetricSpec("Charger", "", 0,
                                   {0: "Off", 2: "Fault", 3: "Bulk", 4: "Absorption", 5: "Float",
                                    6: "Storage", 7: "Equalize", 11: "Other (Hub-1)", 245: "Wake-up",
                                    252: "External control"}),        # Victron register 775
    "power_yield_today_kwh": MetricSpec("Solar yield today", "kWh", 2),
    # 1.4.2: the battery reads more charging than solar and chargers can give (victron.load_metrics)
    "power_batt_check": MetricSpec("Battery reading", "", 0, {0: "Adds up", 1: "Doesn't add up"}),
    # Starlink
    "starlink_state": MetricSpec("Dish state", "", 0, {1: "Connected", 0: "Searching"}),
    "starlink_pop_latency_ms": MetricSpec("PoP latency", "ms", 0),
    "starlink_pop_drop_pct": MetricSpec("PoP drop", "%", 1),
    "starlink_obstructed_pct": MetricSpec("Obstructed", "%", 1),
    "starlink_down_bps": MetricSpec("Download", "bps", 1),
    "starlink_up_bps": MetricSpec("Upload", "bps", 1),
    "starlink_alerts": MetricSpec("Active alerts", "", 0),
    "starlink_power_w": MetricSpec("Dish power", "W", 0),
    # Tachyon 60 GHz
    "tachyon_link_up": MetricSpec("60 GHz link", "", 0, {1: "Up", 0: "Down"}),
    "tachyon_link_quality": MetricSpec("Link quality", "", 0, {4: "Excellent", 3: "Good", 2: "Marginal", 1: "Near drop"}),
    "tachyon_rssi_dbm": MetricSpec("RSSI", "dBm", 0),
    "tachyon_remote_rssi_dbm": MetricSpec("Remote RSSI", "dBm", 0),
    "tachyon_snr_db": MetricSpec("SNR", "dB", 0),
    "tachyon_tx_mcs": MetricSpec("Tx MCS", "", 0),
    "tachyon_phy_rate_mbps": MetricSpec("PHY rate", "Mbps", 0),
    "tachyon_radio_temp_c": MetricSpec("Radio temp", "°C", 0),
    "tachyon_cpu_pct": MetricSpec("CPU", "%", 0),
    "tachyon_mem_pct": MetricSpec("Memory", "%", 0),
    # Ubiquiti airMAX
    "airmax_signal_dbm": MetricSpec("Signal", "dBm", 0),
    "airmax_noise_dbm": MetricSpec("Noise floor", "dBm", 0),
    "airmax_quality_pct": MetricSpec("airMAX quality", "%", 0),
    "airmax_capacity_pct": MetricSpec("airMAX capacity", "%", 0),
    # Ubiquiti UniFi
    "unifi_cpu_pct": MetricSpec("CPU", "%", 0),
    "unifi_mem_pct": MetricSpec("Memory", "%", 0),
    "unifi_uplink_rx_bps": MetricSpec("Uplink Rx", "bps", 1),
    "unifi_uplink_tx_bps": MetricSpec("Uplink Tx", "bps", 1),
    # managed PoE switch on a trailer
    "switch_ports_up": MetricSpec("Ports up", "", 0),
    "switch_poe_w": MetricSpec("PoE power", "W", 0),
    # Celona
    "celona_ues": MetricSpec("Connected devices", "", 0),
    "celona_aps_up": MetricSpec("APs up", "", 0),
    # 1.4.0: from the Celona Orchestrator (drivers/celona.py)
    "celona_ap_state": MetricSpec("Celona status", "", 0, {4: "Up", 5: "Down", 0: "Unknown", 1: "New", 2: "Pending",
                                                          3: "Provisioned", 6: "Deployed"}),
    "celona_edge_state": MetricSpec("Edge status", "", 0, {4: "Up", 5: "Down", 0: "Unknown", 1: "New", 2: "Pending",
                                                          3: "Provisioned", 6: "Deployed"}),
    "celona_radios_down": MetricSpec("Radios down", "", 0),
    "celona_sas_ok": MetricSpec("SAS grant", "", 0, {1: "Authorized", 0: "Not authorized"}),
    "celona_ptp_ok": MetricSpec("PTP sync", "", 0, {1: "Synced", 0: "Not synced"}),
    "celona_aps": MetricSpec("APs", "", 0),
    "celona_cpu_pct": MetricSpec("CPU", "%", 0),
    "celona_mem_pct": MetricSpec("Memory", "%", 0),
    "cloud_ok": MetricSpec("Cloud API", "", 0, {1: "Read", 0: "Not reached"}),     # labelled via=celona
    # Mobius server / InfluxDB / NTRIP / clients
    "mobius_up": MetricSpec("Mobius service", "", 0, {1: "Up", 0: "Down"}),
    "mobius_clients": MetricSpec("Connected clients", "", 0),
    "mobius_assets": MetricSpec("Communicating assets", "", 0),
    "mobius_clock_skew_s": MetricSpec("Clock skew", "s", 2),
    "influx_write_age_s": MetricSpec("Newest data age", "s", 0),
    "ntrip_connected": MetricSpec("RTK corrections", "", 0, {1: "Connected", 0: "Disconnected"}),
    "client_connected": MetricSpec("Mobius session", "", 0, {1: "Connected", 0: "Not connected"}),
    "host_cpu_pct": MetricSpec("CPU", "%", 0),
    "host_mem_used_pct": MetricSpec("Memory used", "%", 0),
    "host_disk_free_pct": MetricSpec("Disk free", "%", 0),
    "host_disk_used_pct": MetricSpec("Disk used", "%", 0),            # 0.9.6: the Mobius clients list
    "client_fps": MetricSpec("Frame rate", "fps", 0),
    "client_uptime_s": MetricSpec("Mobius client uptime", "s", 0),
    # written by the pipeline for every node
    "status": MetricSpec("Status", "", 0),
}


@dataclass(frozen=True)
class SeriesSpec:
    metric: str
    label: str = ""


@dataclass(frozen=True)
class ChartSpec:
    key: str
    title: str
    series: tuple[SeriesSpec, ...]
    kind: str = "line"             # line | area | state | daily
    primary: bool = False          # shown on group pages (vehicle / location / control room)
    ymin: float | None = None
    ymax: float | None = None


def C(key, title, *series, kind="line", primary=False, ymin=None, ymax=None) -> ChartSpec:
    return ChartSpec(key, title, tuple(SeriesSpec(m, lbl) for m, lbl in series), kind, primary, ymin, ymax)


@dataclass(frozen=True)
class TypeSpec:
    key: str
    label: str                     # "Rajant BreadCrumb"
    short: str                     # 2-4 letters for device dots
    interval: float                # seconds between polls
    headline: tuple[str, ...]      # metrics shown on cards / tables
    charts: tuple[ChartSpec, ...]
    source: str = "device"         # device = polled directly; mobius = Mobius InfluxDB; netmaker = Netmaker API
    ping: bool = True              # gets the implicit ping probe when it has a host
    load_w: float = 0.0            # typical draw on a solar trailer (simulator)


RTT = C("rtt", "Round-trip time", ("ping_rtt_ms", "Ping"), primary=True, ymin=0)
LOSS = C("loss", "Packet loss", ("ping_loss_pct", "Loss"), ymin=0, ymax=100)

TYPES: dict[str, TypeSpec] = {t.key: t for t in [
    TypeSpec("rajant", "Rajant BreadCrumb", "BC", 10,
             ("ping_rtt_ms", "rajant_busy_pct", "rajant_temp_c"),
             (C("rtt", "Round-trip time", ("ping_rtt_ms", "Dashboard ping"), ("mobius_radio_rtt_ms", "Mobius ping"),
                primary=True, ymin=0),
              LOSS,
              C("busy", "Channel busy (busiest radio)", ("rajant_busy_pct", "Busy"), ymin=0, ymax=100),
              C("noise", "Noise floor (noisiest radio)", ("rajant_noise_dbm", "Noise")),
              C("temp", "Temperature", ("rajant_temp_c", "Temperature")),
              C("traffic", "Traffic", ("if_rx_bps", "Rx"), ("if_tx_bps", "Tx"), ymin=0),
              C("drops", "Dropped packets", ("rajant_drop_pps", "Dropped"), ymin=0),
              C("peers", "Mesh peers (simulator only - not in Rajant's SNMP)", ("rajant_peers", "Peers"), ymin=0),
              C("volt", "Input voltage (simulator only - not in Rajant's SNMP)", ("rajant_input_v", "Input voltage"))),
             load_w=18),
    TypeSpec("mikrotik", "MikroTik router", "MT", 30,
             ("ping_rtt_ms", "router_cpu_pct", "router_temp_c"),
             (RTT,
              C("cpu", "CPU and memory", ("router_cpu_pct", "CPU"), ("router_mem_used_pct", "Memory"), ymin=0, ymax=100),
              C("traffic", "WAN traffic", ("wan_rx_bps", "Rx"), ("wan_tx_bps", "Tx"), ymin=0),
              C("temp", "Temperature", ("router_temp_c", "Temperature")),
              C("volt", "Supply voltage", ("router_supply_v", "Supply voltage")),
              C("wg", "WireGuard handshake age", ("wg_handshake_age_s", "Handshake age"), ymin=0),
              LOSS)),
    # 1.4.0: a Mobius vehicle's IP is its router (the VCU sits behind it); read over SNMPv3 once the router has it
    TypeSpec("vehicle_router", "Vehicle router", "RTR", 30,
             ("ping_rtt_ms", "router_cpu_pct", "router_temp_c"),
             (RTT,
              C("cpu", "CPU and memory", ("router_cpu_pct", "CPU"), ("router_mem_used_pct", "Memory"), ymin=0, ymax=100),
              C("traffic", "WAN traffic", ("wan_rx_bps", "Rx"), ("wan_tx_bps", "Tx"), ymin=0),
              C("temp", "Temperature", ("router_temp_c", "Temperature")),
              C("volt", "Supply voltage", ("router_supply_v", "Supply voltage")),
              LOSS)),
    TypeSpec("westermo", "Westermo Viper", "WV", 30,
             ("ping_rtt_ms", "router_cpu_pct", "router_temp_c"),
             (RTT,
              C("cpu", "CPU and memory", ("router_cpu_pct", "CPU"), ("router_mem_used_pct", "Memory"), ymin=0, ymax=100),
              C("traffic", "WAN traffic", ("wan_rx_bps", "Rx"), ("wan_tx_bps", "Tx"), ymin=0),
              C("temp", "Temperature", ("router_temp_c", "Temperature")),
              LOSS)),
    TypeSpec("cell_modem", "Cellular modem", "LTE", 30,
             ("ping_rtt_ms", "cell_rsrp_dbm", "cell_sinr_db"),
             (RTT,
              C("rsrp", "Signal (RSRP)", ("cell_rsrp_dbm", "RSRP"), primary=True),
              C("sinr", "SINR", ("cell_sinr_db", "SINR")),
              C("rsrq", "Signal quality (RSRQ)", ("cell_rsrq_db", "RSRQ")),
              C("rssi", "RSSI", ("cell_rssi_dbm", "RSSI")),
              C("net", "Cell network", ("cell_connected", "Network"), kind="state"),
              C("volt", "Supply voltage", ("cell_supply_v", "Supply")),
              C("temp", "Temperature", ("cell_temp_c", "Temperature")),
              LOSS)),
    TypeSpec("wireguard", "WireGuard tunnel", "WG", 30,
             ("wg_checkin_age_s", "wg_latency_ms"),
             (C("checkin", "Last Netmaker check-in", ("wg_checkin_age_s", "Age"), primary=True, ymin=0),
              C("latency", "Tunnel latency (Netmaker Pro)", ("wg_latency_ms", "Latency"), ymin=0),
              C("up", "Tunnel up (Netmaker Pro)", ("wg_up_pct", "Up"), ymin=0, ymax=100)),
             source="netmaker", ping=False),
    TypeSpec("allstop", "All-Stop broker (EMQX)", "AS", 15,
             ("allstop_vehicles", "allstop_estops", "allstop_msgs_per_min", "allstop_ignition_license"),
             (C("vehicles", "Vehicles connected to All-Stop", ("allstop_vehicles", "Vehicles"), primary=True, ymin=0),
              C("clients", "Base e-stops and all clients", ("allstop_estops", "Base e-stops"), ("allstop_clients", "All clients"), ymin=0),
              C("msgs", "Messages a minute (activity)", ("allstop_msgs_per_min", "Messages"), ymin=0),
              C("state", "RUN / STOP (1.6.0)", ("allstop_state", "State"), kind="state"),
              C("api", "EMQX API", ("allstop_api_ok", "API"), kind="state"),
              C("license", "Ignition license (1.3.0)", ("allstop_ignition_license", "License"), kind="state"),
              C("emqx_license", "EMQX license days left", ("allstop_emqx_license_days", "Days")),
              RTT)),
    TypeSpec("netmaker", "Netmaker gateway", "NM", 30,
             ("netmaker_nodes_online", "tcp_ms"),
             (C("nodes", "Nodes online", ("netmaker_nodes_online", "Online"), ("netmaker_nodes", "All"),
                primary=True, ymin=0),
              C("tcp", "API connect time (port 443)", ("tcp_ms", "Connect"), ymin=0),
              RTT)),
    TypeSpec("vcu", "ASI VCU", "VCU", 10,
             ("vcu_comms_latency_ms", "vcu_comms_drop_pct", "vcu_cpu_temp_c"),
             (C("latency", "Mobius comms latency", ("vcu_comms_latency_ms", "Latency"), primary=True, ymin=0),
              C("drop", "Mobius comms drop", ("vcu_comms_drop_pct", "Drop"), primary=True, ymin=0),
              C("link", "Mobius link", ("vcu_communicating", "Link"), kind="state"),
              C("temp", "Temperatures", ("vcu_cpu_temp_c", "CPU"), ("vcu_temp_c", "Board")),
              C("volt", "Supply voltage", ("vcu_supply_v", "Supply voltage")),
              C("cpu", "CPU load", ("vcu_cpu_pct", "CPU"), ymin=0, ymax=100)),
             source="mobius", ping=False),
    TypeSpec("gnss", "GNSS (VCU)", "GPS", 10,
             ("gnss_mode", "gnss_corr_age_s", "gnss_sats"),
             (C("mode", "GNSS fix", ("gnss_mode", "Fix"), kind="state", primary=True),
              C("corr", "RTK correction age", ("gnss_corr_age_s", "Correction age"), primary=True, ymin=0),
              C("sats", "Satellites", ("gnss_sats", "Satellites"), ymin=0),
              C("hdop", "HDOP", ("gnss_hdop", "HDOP"), ymin=0),
              C("rms", "Position RMS", ("gnss_rms_m", "RMS"), ymin=0)),
             source="mobius", ping=False),
    TypeSpec("vai", "ASI VAI", "VAI", 10,
             ("vai_connected", "vai_heartbeat_age_s"),
             (C("link", "VAI link", ("vai_connected", "Link"), kind="state", primary=True),
              C("hb", "Heartbeat age", ("vai_heartbeat_age_s", "Heartbeat age"), ymin=0)),
             source="mobius", ping=False),
    TypeSpec("victron_cerbo", "Victron Cerbo GX", "PWR", 30,
             ("power_soc_pct", "power_pv_w", "power_load_w"),
             (C("soc", "Battery state of charge", ("power_soc_pct", "SOC"), primary=True, ymin=0, ymax=100),
              C("pv", "Solar vs load", ("power_pv_w", "Solar"), ("power_load_w", "Load"), kind="area",
                primary=True, ymin=0),
              C("battv", "Battery voltage", ("power_batt_v", "Voltage")),
              C("batta", "Battery current", ("power_batt_a", "Current")),
              C("mppt", "Charger state", ("power_mppt_state", "Charger"), kind="state", primary=True),
              C("yield", "Daily solar yield", ("power_yield_today_kwh", "Yield"), kind="daily", primary=True)),
             load_w=3),
    TypeSpec("starlink", "Starlink", "SL", 15,
             ("starlink_pop_latency_ms", "starlink_pop_drop_pct", "starlink_obstructed_pct"),
             (C("lat", "PoP latency", ("starlink_pop_latency_ms", "Latency"), primary=True, ymin=0),
              C("drop", "PoP drop rate", ("starlink_pop_drop_pct", "Drop"), primary=True, ymin=0),
              C("obs", "Obstructed", ("starlink_obstructed_pct", "Obstructed"), ymin=0),
              C("tput", "Throughput", ("starlink_down_bps", "Download"), ("starlink_up_bps", "Upload"), ymin=0),
              C("state", "Dish state", ("starlink_state", "State"), kind="state"),
              C("alerts", "Active alerts", ("starlink_alerts", "Alerts"), ymin=0),
              C("power", "Dish power (simulator only - not in the dish's status)", ("starlink_power_w", "Power"),
                ymin=0)),
             ping=False, load_w=60),
    TypeSpec("tachyon", "Tachyon 60 GHz", "60G", 30,
             ("tachyon_link_quality", "tachyon_rssi_dbm", "tachyon_snr_db", "tachyon_tx_mcs"),
             (C("rssi", "Signal", ("tachyon_rssi_dbm", "Local"), ("tachyon_remote_rssi_dbm", "Remote"), primary=True),
              C("link", "60 GHz link", ("tachyon_link_up", "Link"), kind="state"),
              C("quality", "Link quality", ("tachyon_link_quality", "Quality"), kind="state"),
              C("snr", "SNR", ("tachyon_snr_db", "SNR")),
              C("mcs", "Tx MCS", ("tachyon_tx_mcs", "MCS"), ymin=0),
              C("rate", "PHY rate", ("tachyon_phy_rate_mbps", "PHY rate"), ymin=0),
              C("temp", "Radio temperature", ("tachyon_radio_temp_c", "Temperature")),
              C("cpu", "CPU and memory", ("tachyon_cpu_pct", "CPU"), ("tachyon_mem_pct", "Memory"), ymin=0, ymax=100),
              RTT),
             load_w=10),
    TypeSpec("airmax", "Ubiquiti airMAX", "AM", 30,
             ("airmax_signal_dbm", "airmax_quality_pct", "airmax_capacity_pct"),
             (C("signal", "Signal and noise", ("airmax_signal_dbm", "Signal"), ("airmax_noise_dbm", "Noise floor"),
                primary=True),
              C("quality", "airMAX quality and capacity", ("airmax_quality_pct", "Quality"),
                ("airmax_capacity_pct", "Capacity"), ymin=0, ymax=100),
              RTT),
             load_w=8),
    TypeSpec("unifi", "Ubiquiti UniFi", "UF", 60,
             ("ping_rtt_ms", "unifi_cpu_pct", "unifi_mem_pct"),
             (RTT,
              C("cpu", "CPU and memory", ("unifi_cpu_pct", "CPU"), ("unifi_mem_pct", "Memory"), ymin=0, ymax=100),
              C("uplink", "Uplink traffic", ("unifi_uplink_rx_bps", "Rx"), ("unifi_uplink_tx_bps", "Tx"), ymin=0)),
             load_w=15),
    TypeSpec("switch", "Managed PoE switch", "SW", 30,
             ("ping_rtt_ms", "switch_ports_up", "switch_poe_w"),
             (RTT,
              C("poe", "PoE power to devices", ("switch_poe_w", "PoE"), primary=True, ymin=0),
              C("ports", "Ports up", ("switch_ports_up", "Ports up"), ymin=0),
              LOSS),
             load_w=8),
    TypeSpec("celona_ap", "Celona AP", "CEL", 30,
             ("celona_ap_state", "celona_ues", "ping_rtt_ms"),
             (C("ues", "Connected devices", ("celona_ues", "Devices"), primary=True, ymin=0),
              C("radios", "Radios down (Celona Orchestrator)", ("celona_radios_down", "Down"), ymin=0),
              RTT,
              LOSS),
             load_w=25),
    TypeSpec("celona_edge", "Celona Edge", "EDGE", 30,
             ("celona_edge_state", "celona_aps_up", "ping_rtt_ms"),
             (C("aps", "APs up", ("celona_aps_up", "APs up"), ("celona_aps", "All"), primary=True, ymin=0),
              C("cpu", "CPU and memory (Celona Orchestrator)", ("celona_cpu_pct", "CPU"), ("celona_mem_pct", "Memory"),
                ymin=0, ymax=100),
              RTT,
              LOSS)),
    TypeSpec("celona_cloud", "Celona Orchestrator", "CSO", 60,         # 1.4.0: the cloud API every Celona card reads
             ("celona_aps_up", "tcp_ms"),
             (C("aps", "Celona APs up", ("celona_aps_up", "Up"), ("celona_aps", "All"), primary=True, ymin=0),
              C("tcp", "API connect time (port 443)", ("tcp_ms", "Connect"), ymin=0)),
             ping=False),
    TypeSpec("mobius_server", "Mobius Server", "MOB", 10,
             ("mobius_clients", "mobius_assets", "host_cpu_pct"),
             (C("clients", "Connected clients", ("mobius_clients", "Clients"), primary=True, ymin=0),
              C("assets", "Communicating assets", ("mobius_assets", "Assets"), primary=True, ymin=0),
              C("host", "Server CPU and memory", ("host_cpu_pct", "CPU"), ("host_mem_used_pct", "Memory"),
                primary=True, ymin=0, ymax=100),
              C("svc", "Mobius service (port 18080)", ("mobius_up", "Service"), kind="state"),
              C("skew", "Clock skew", ("mobius_clock_skew_s", "Skew")),
              C("tcp", "Port 18080 connect time", ("tcp_ms", "Connect"), ymin=0))),
    TypeSpec("influxdb", "Mobius InfluxDB", "DB", 30,
             ("tcp_ms", "influx_write_age_s"),
             (C("age", "Newest data age", ("influx_write_age_s", "Age"), primary=True, ymin=0),
              C("tcp", "Port 8086 connect time", ("tcp_ms", "Connect"), ymin=0),
              RTT)),
    TypeSpec("mobius_ntrip", "NTRIP client (RTK)", "RTK", 10,
             ("ntrip_connected",),
             (C("ntrip", "RTK corrections", ("ntrip_connected", "Corrections"), kind="state", primary=True),),
             source="mobius", ping=False),
    TypeSpec("mobius_client", "Mobius Client", "PC", 30,
             ("client_connected", "host_cpu_pct", "host_mem_used_pct"),
             (C("session", "Mobius session", ("client_connected", "Session"), kind="state", primary=True),
              C("host", "CPU and memory", ("host_cpu_pct", "CPU"), ("host_mem_used_pct", "Memory"),
                primary=True, ymin=0, ymax=100),
              C("disk", "Disk free", ("host_disk_free_pct", "Disk free"), ymin=0, ymax=100),
              C("disk_used", "Disk used", ("host_disk_used_pct", "Disk used"), ymin=0, ymax=100),
              C("fps", "Mobius client frame rate", ("client_fps", "Frame rate"), ymin=0),
              C("client_uptime", "Mobius client uptime", ("client_uptime_s", "Uptime"), ymin=0),
              RTT)),
    TypeSpec("gnss_base", "GNSS base station", "BASE", 30,
             ("ping_rtt_ms", "tcp_ms"),
             (RTT,
              C("tcp", "NTRIP caster connect time", ("tcp_ms", "Connect"), primary=True, ymin=0),
              LOSS),
             load_w=6),
    TypeSpec("host", "Network device", "NET", 10,
             ("ping_rtt_ms", "ping_loss_pct"),
             (RTT, LOSS)),
    # 1.3.0: a vehicle's base E-stop, from its VCU's settings in Mobius (pinged; the E-Stop / All-Stop bubble)
    TypeSpec("estop", "Base E-stop", "ES", 10,
             ("ping_rtt_ms", "ping_loss_pct"),
             (RTT, LOSS)),
    # 1.6.0: the All-Stop's base E-stop box (drivers/groov.py) - groov Manage, its broker connection, buttons / LEDs
    TypeSpec("groov_rio", "groov RIO (All-Stop base)", "RIO", 15,
             ("groov_broker_connected", "groov_manage_ok", "ping_rtt_ms"),
             (C("broker", "Connected to the All-Stop broker", ("groov_broker_connected", "Connected"), kind="state",
                primary=True),
              C("manage", "groov Manage", ("groov_manage_ok", "Answering"), kind="state"),
              RTT, LOSS)),
]}

# Path view: which component types count as each hop of a vehicle's chain.
VEHICLE_RADIO_TYPES = ("rajant", "cell_modem")
VEHICLE_ROUTER_TYPES = ("mikrotik", "westermo", "vehicle_router")
ACCESS_TYPES = {"rajant": ("rajant",), "celona": ("celona_ap", "celona_edge")}
# 1.3.0: a vehicle's network - set on its page (admin), or devices.xlsx's Access column. Rajant / Celona: the site's
# own mesh / LTE nodes; Starlink / cell: the vehicle's own dish or modem (else its IP's ping) is the link.
NETWORKS = {"rajant": "Rajant mesh", "celona": "Celona private LTE", "starlink": "Starlink", "cell": "Cell modem"}
OWN_LINK_TYPES = {"starlink": ("starlink",), "cell": ("cell_modem",)}
_NETWORK_WORDS = {"rajant": "rajant", "mesh": "rajant", "rajant mesh": "rajant", "celona": "celona",
                  "celona lte": "celona", "celona private lte": "celona", "starlink": "starlink", "cell": "cell",
                  "cellular": "cell", "cell modem": "cell", "modem": "cell"}


def norm_network(text) -> str | None:
    """'Starlink', 'cell modem', 'Rajant' -> starlink / cell / rajant; None for anything else."""
    return _NETWORK_WORDS.get(" ".join(str(text or "").lower().split()))


def vehicle_network(g) -> str | None:
    """A vehicle's network: its own setting, else the device that is the link (a Rajant, a cell modem, a Starlink),
    else None - "Network not set" (1.3.0: no longer "Rajant mesh" for a vehicle with no Rajant)."""
    net = norm_network(getattr(g, "access", None))
    if net:
        return net
    types = {c.type for c in g.components}
    return "rajant" if "rajant" in types else "cell" if "cell_modem" in types else "starlink" if "starlink" in types else None


def metric_spec(name: str) -> MetricSpec:
    return METRICS.get(name) or MetricSpec(name)


def type_spec(key: str) -> TypeSpec:
    return TYPES.get(key) or TYPES["host"]


def catalog_json() -> dict:
    """The catalog as plain JSON for the browser."""
    return {
        "metrics": {k: {"label": m.label, "unit": m.unit, "dec": m.dec,
                        "enum": {str(a): b for a, b in (m.enum or {}).items()} or None}
                    for k, m in METRICS.items()},
        "types": {k: {"label": t.label, "short": t.short, "headline": list(t.headline),
                      "source": t.source,
                      "charts": [{"key": c.key, "title": c.title, "kind": c.kind, "primary": c.primary,
                                  "ymin": c.ymin, "ymax": c.ymax,
                                  "series": [{"metric": s.metric, "label": s.label} for s in c.series]}
                                 for c in t.charts]}
                  for k, t in TYPES.items()},
    }
