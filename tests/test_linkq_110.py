"""1.1.0: Tachyon link quality from Casey's table (worst of RSSI, SNR, MCS; Marginal = Warning, Near drop =
Critical, held 2 min) and a reader's missed answers that warn only after 5 minutes."""

from sitewatch import link_quality as LQ
from sitewatch.model import Metric, Status
from sitewatch.rules import RuleMemory, RuleSet, load_rules

from .test_pipeline import make, results


def test_band_edges_follow_the_table():
    b = LQ.band
    assert [b("tachyon_rssi_dbm", v) for v in (-64, -65, -72, -73, -78, -79, -85)] == [4, 3, 3, 2, 2, 1, 1]
    assert [b("tachyon_snr_db", v) for v in (16, 15, 10, 9, 5, 4.9)] == [4, 3, 3, 2, 2, 1]
    assert [b("tachyon_tx_mcs", v) for v in (12, 10, 9, 8, 7, 4, 3, 0)] == [4, 4, 3, 3, 2, 2, 1, 1]


def test_the_worst_value_sets_the_quality():
    q = LQ.derive([Metric("tachyon_rssi_dbm", -60), Metric("tachyon_snr_db", 13), Metric("tachyon_tx_mcs", 9)])
    assert q[0].name == LQ.METRIC and q[0].value == 3 and q[0].note == ""            # COW Tachyon-2: Good
    q = LQ.derive([Metric("tachyon_rssi_dbm", -66), Metric("tachyon_snr_db", 7), Metric("tachyon_tx_mcs", 4)])
    assert q[0].value == 2 and q[0].note == "SNR 7 dB (Marginal is 5-10 dB)"                 # T1846 Tachyon 1
    q = LQ.derive([Metric("tachyon_rssi_dbm", -80), Metric("tachyon_snr_db", 12)])
    assert q[0].value == 1 and q[0].note == "RSSI -80 dBm (Near drop is below -78 dBm)"
    assert LQ.derive([Metric("tachyon_link_up", 0), Metric("tachyon_rssi_dbm", -90)]) == []   # down: the link rule says it
    assert LQ.derive([Metric("tachyon_cpu_pct", 5)]) == []
    assert LQ.public()["bands"]["tachyon_snr_db"][0] == [15.0, True, 4]


def test_marginal_is_a_warning_after_two_minutes(mini_inv):
    p, _ = make(mini_inv)
    marginal = {"t1-60g": {"tachyon_rssi_dbm": -66, "tachyon_snr_db": 7, "tachyon_tx_mcs": 4}}
    p.ingest(results(10, marginal), now=10)
    assert p.state["t1-60g"].status == Status.OK                         # held: a dip doesn't flap
    assert p.state["t1-60g"].metrics["tachyon_link_quality"] == 2
    p.ingest(results(140, marginal), now=140)
    assert p.state["t1-60g"].status == Status.WARNING
    assert p.state["t1-60g"].reasons[0].startswith("Link quality: Marginal - ")
    good = {"t1-60g": {"tachyon_rssi_dbm": -60, "tachyon_snr_db": 13, "tachyon_tx_mcs": 9}}
    p.ingest(results(150, good), now=150)
    assert p.state["t1-60g"].status == Status.OK                         # SNR 13 is Good - no alarm any more


def test_near_drop_is_critical(mini_inv):
    p, _ = make(mini_inv)
    bad = {"t1-60g": {"tachyon_rssi_dbm": -82, "tachyon_snr_db": 3, "tachyon_tx_mcs": 2}}
    p.ingest(results(10, bad), now=10)
    p.ingest(results(200, bad), now=200)
    assert p.state["t1-60g"].status == Status.CRITICAL and "Near drop" in p.state["t1-60g"].reasons[0]


def test_a_missed_read_warns_only_after_five_minutes():
    rs, mem = RuleSet(load_rules()), RuleMemory()
    bad, good = [Metric("read_ok", 0, {"via": "snmp"})], [Metric("read_ok", 1, {"via": "snmp"})]
    assert rs.evaluate(bad, 0, mem).status == Status.OK
    for t in range(30, 600, 60):                                         # flapping, as a moving vehicle's radio did
        assert rs.evaluate(good, t, mem).status == Status.OK
        assert rs.evaluate(bad, t + 30, mem).status == Status.OK
    for t in range(1000, 1300, 30):
        ev = rs.evaluate(bad, t, mem)
    assert ev.status == Status.WARNING and "Not read" in ev.reasons[0]   # 5 min straight
