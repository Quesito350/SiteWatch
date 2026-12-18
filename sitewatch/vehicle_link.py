"""1.6.0: which link a vehicle is using right now - named from its router's default route.

The vehicle router's reader (drivers/snmp_profiles.py `default_route`) gives the default route's next hop
(`wan_gateway`), its interface (`wan_route_if`) and that interface's address (`wan_address`). This names the link:

  1. a link device of that vehicle (Rajant, Celona AP, cell modem, Starlink) at the gateway's address, else one inside
     the WAN interface's subnet (never one at the router's own address - a Starlink read through the router's NAT is);
  2. a gateway inside the site's own networks (the /24 around each device outside the vehicles, the Sites sheet's
     Subnets and the Admin page's networks to scan): the vehicle's site network - its Access setting (Rajant mesh /
     Celona), else Rajant mesh when it has a Rajant, else "Site network";
  3. a gateway outside them with exactly one Starlink or cell modem on the vehicle: that one;
  4. else "WAN <interface> via <gateway>" as it is - add that device to SiteWatch, or set the vehicle's network.

The result goes into the router's info (`link_in_use` its name, `link_net`, `link_how`, `link_device`); the pipeline
logs a change as an Events line ("Link in use Rajant mesh → Starlink"). A vehicle without a readable router keeps the
network it was set to (or its only link device) - the bubble says so.
"""

from __future__ import annotations

import ipaddress

from .catalog import NETWORKS, norm_network

LINK_TYPES = {"rajant": "rajant", "celona_ap": "celona", "cell_modem": "cell", "starlink": "starlink"}
ORDER = ("rajant", "celona_ap", "cell_modem", "starlink")
KEYS = ("link_in_use", "link_net", "link_how", "link_device")
_CACHE: dict = {}


def _ip(text) -> ipaddress.IPv4Address | None:
    try:
        ip = ipaddress.ip_address(str(text or "").split(":")[0].strip())
    except ValueError:
        return None
    return ip if ip.version == 4 else None


def _hosts(c) -> list[ipaddress.IPv4Address]:
    out = [_ip(c.host)]
    if c.target:
        out.append(_ip(str(c.target).rpartition(":")[0] or c.target))
    return [x for x in out if x is not None]


def site_networks(inv, extra=()) -> list[ipaddress.IPv4Network]:
    """The site's own networks: the /24 around each device outside the vehicles, plus the Sites sheet's Subnets and
    the Admin page's networks to scan. Kept per inventory (it changes only when the inventory does)."""
    key = (id(inv), tuple(extra))
    if key in _CACHE:
        return _CACHE[key]
    nets = set()
    for c in inv.comps.values():
        if inv.group_tab.get(inv.comp_group.get(c.id, "")) == "vehicles":
            continue
        for ip in _hosts(c):
            if ip.is_private and not ip.is_loopback:
                nets.add(ipaddress.ip_network(f"{ip}/24", strict=False))
    for r in list(getattr(getattr(inv.data, "discovery", None), "ranges", None) or []) + list(extra):
        try:
            n = ipaddress.ip_network(str(r).strip(), strict=False)
        except ValueError:
            continue
        if n.version == 4:
            nets.add(n)
    out = list(ipaddress.collapse_addresses(sorted(nets)))
    _CACHE.clear()
    _CACHE[key] = out
    return out


def label(net: str, info: dict | None = None) -> str:
    if net in NETWORKS:
        return NETWORKS[net]
    if net == "site":
        return "Site network"
    i = info or {}
    return f"WAN {i.get('wan_route_if') or ''} via {i.get('wan_gateway') or '?'}".replace("WAN  via", "WAN via")


def name_link(inv, gid: str, router, info: dict, site_nets) -> dict | None:
    """{link_in_use, link_net, link_how, link_device} from the router's default route, or None without one."""
    gw = _ip(info.get("wan_gateway"))
    g = inv.groups.get(gid)
    if gw is None or g is None:
        return None
    try:
        wan = ipaddress.ip_interface(str(info.get("wan_address") or "")) if info.get("wan_address") else None
    except ValueError:
        wan = None
    own = {ip for ip in _hosts(router)} | ({wan.ip} if wan else set())
    links = sorted((c for c in g.components if c.type in LINK_TYPES), key=lambda c: ORDER.index(c.type))
    via = f"the router's default route goes via {gw}" + (f" ({info['wan_route_if']})" if info.get("wan_route_if") else "")

    def out(net: str, how: str, device=None) -> dict:
        return {"link_in_use": label(net, info), "link_net": net, "link_how": how[:200], "link_device": device}

    for c in links:                                        # 1. a device at the gateway's address
        if gw in _hosts(c):
            return out(LINK_TYPES[c.type], f"{via} - {c.label}", c.id)
    if wan is not None and wan.network.prefixlen < 32:     # ... or inside the WAN subnet (not at the router's own)
        for c in links:
            if any(ip in wan.network and ip not in own for ip in _hosts(c)):
                return out(LINK_TYPES[c.type], f"{via}, the network of {c.label}", c.id)
    if any(gw in n for n in site_nets):                    # 2. the site's own network
        access = norm_network(g.access)
        net = access if access in ("rajant", "celona") else "rajant" if any(c.type == "rajant" for c in g.components) \
            else "site"
        return out(net, f"{via}, on the site's own network")
    mine = [c for c in links if c.type in ("starlink", "cell_modem")]
    if len(mine) == 1:                                     # 3. its only Starlink / cell modem
        return out(LINK_TYPES[mine[0].type], f"{via}, not the site's network - {mine[0].label} is its only other link",
                   mine[0].id)
    return out("other", f"{via} - no device on SiteWatch at that address: add it, or set the vehicle's network")
