"""Tachyon 60 GHz link quality (1.1.0): Casey's table, in one place.

    Quality      RSSI              SNR          MCS     Colour   Status
    Excellent    above -65 dBm     above 15 dB  10-12   blue     OK
    Good         -65 to -72 dBm    10-15 dB     8-9     green    OK
    Marginal     -72 to -78 dBm    5-10 dB      4-7     yellow   Warning
    Near drop    below -78 dBm     below 5 dB   0-3     red      Critical

A link's quality is the worst of its three values; `derive()` adds it to a Tachyon's readings as
`tachyon_link_quality` (4 Excellent ... 1 Near drop), with a note that names the value that set it, and the
pipeline's rule (rules_default.yaml) turns Marginal into a Warning and Near drop into Critical after 2 min.
`public()` sends the same table to the browser, which colours each value and the 60 GHz lines with it.
"""

from __future__ import annotations

from .model import Metric

METRIC = "tachyon_link_quality"
NAMES = {4: "Excellent", 3: "Good", 2: "Marginal", 1: "Near drop"}
KEYS = {4: "excellent", 3: "good", 2: "marginal", 1: "neardrop"}
# per value: (bound, strictly above?, quality) from the best down; below the last bound = Near drop (1)
BANDS: dict[str, tuple[tuple[float, bool, int], ...]] = {
    "tachyon_rssi_dbm": ((-65.0, True, 4), (-72.0, False, 3), (-78.0, False, 2)),
    "tachyon_snr_db": ((15.0, True, 4), (10.0, False, 3), (5.0, False, 2)),
    "tachyon_tx_mcs": ((10.0, False, 4), (8.0, False, 3), (4.0, False, 2)),
}
RANGES = {   # the table's wording, for the reasons and the page's legend
    "tachyon_rssi_dbm": {4: "above -65 dBm", 3: "-65 to -72 dBm", 2: "-72 to -78 dBm", 1: "below -78 dBm"},
    "tachyon_snr_db": {4: "above 15 dB", 3: "10-15 dB", 2: "5-10 dB", 1: "below 5 dB"},
    "tachyon_tx_mcs": {4: "MCS 10-12", 3: "MCS 8-9", 2: "MCS 4-7", 1: "MCS 0-3"},
}
LABEL = {"tachyon_rssi_dbm": ("RSSI", "dBm"), "tachyon_snr_db": ("SNR", "dB"), "tachyon_tx_mcs": ("Tx MCS", "")}


def band(name: str, value: float) -> int:
    for bound, strict, q in BANDS[name]:
        if value > bound or (not strict and value == bound):
            return q
    return 1


def derive(metrics: list[Metric]) -> list[Metric]:
    """The link's quality from a Tachyon's readings - nothing when the link is down or no value is there."""
    if any(m.name == "tachyon_link_up" and m.value == 0 for m in metrics):
        return []
    got = [(m.name, m.value) for m in metrics if m.name in BANDS and not m.labels]
    if not got:
        return []
    q, name, value = min(((band(n, v), n, v) for n, v in got), key=lambda x: x[0])
    label, unit = LABEL[name]
    shown = f"{value:.0f}" + (f" {unit}" if unit else "")
    note = f"{label} {shown} ({NAMES[q]} is {RANGES[name][q]})" if q < 3 else ""
    return [Metric(METRIC, float(q), note=note)]


def bands_of(metrics: list[Metric]) -> dict[str, int]:
    """Each value's own band, for the page."""
    return {m.name: band(m.name, m.value) for m in metrics if m.name in BANDS and not m.labels}


def public() -> dict:
    return {"metric": METRIC, "names": NAMES, "keys": KEYS, "ranges": RANGES,
            "bands": {k: [list(b) for b in v] for k, v in BANDS.items()}}
