"""Synthetic tests: no real settlement data are shipped."""
import numpy as np, pandas as pd
from pvsettle import audit
from pvsettle.io_rh import _period_from_header, _label_offset

def _q():
    idx = pd.date_range("2026-05-01", periods=96 * 3, freq="15min")
    rng = np.random.default_rng(1)
    h = idx.hour + idx.minute / 60
    emgs = np.clip(np.sin((h - 5) / 14 * np.pi), 0, None) * 0.2
    act = emgs * rng.uniform(0.6, 1.3, len(idx))
    sur, sho = np.clip(act - emgs, 0, None), np.clip(emgs - act, 0, None)
    px, ip = rng.normal(400, 80, len(idx)), rng.normal(420, 150, len(idx))
    return pd.DataFrame(dict(export_mwh=act, contract_emgs_mwh=emgs, surplus_mwh=sur, shortfall_mwh=sho,
                             export_price=px, imbalance_price=ip,
                             export_value=emgs * px + (sur - sho) * ip), index=idx)

def test_identity_and_month():
    q = _q(); m = audit.monthly(q)
    assert len(m) == 1 and abs(m.export_mwh[0] - q.export_mwh.sum()) < 1e-9
    assert abs(m.value_pln[0] - (q.contract_emgs_mwh * q.export_price).sum() - m.imbalance_pln[0]) < 1e-6

def test_flag_days():
    q = _q(); day = pd.Timestamp("2026-05-02")
    q.loc[q.index.normalize() == day, "export_mwh"] *= 0.1
    g = audit.flag_days(q, redispatch_days=[day], claimed_days=[], min_forecast_mwh=0.1)
    assert g.loc[day, "to_check"]

def test_labels_and_period():
    assert _period_from_header("październik 2024") == pd.Period("2024-10", "M")
    assert _period_from_header("10-31 stycznia 2024") == pd.Period("2024-01", "M")
    assert _label_offset("2A:45")[1] and _label_offset(24.0)[0] == pd.Timedelta(hours=23)

def test_decomposition_adds_up():
    q = _q(); m = audit.monthly(q)
    assert abs(m.imbalance_volume_part[0] + m.imbalance_price_part[0] - m.imbalance_pln[0]) < 1e-6

def test_portfolio_outliers():
    df = pd.DataFrame(dict(month=["2026-01"] * 6, price=[400, 410, 395, 405, 398, 8925]))
    o = audit.portfolio_outliers(df)
    assert list(o.price) == [8925]


# ---- parser tests on synthetic sheets (no xls writer needed) ----
class _Sheet:
    def __init__(self, rows): self.rows = rows; self.nrows = len(rows); self.ncols = max(len(r) for r in rows)
    def cell_value(self, r, c): return self.rows[r][c] if c < len(self.rows[r]) else ""

def _quarter_labels(extra_2a=False, skip_02=False):
    labs = []
    for h in range(24):
        if skip_02 and h == 2: continue
        labs += [f"{h:02d}:{m:02d}" for m in (0, 15, 30, 45)]
        if extra_2a and h == 2: labs += [f"2A:{m:02d}" for m in (0, 15, 30, 45)]
    return labs

def test_dst_days_92_96_100():
    from pvsettle.io_rh import _blocks, _matrix
    for kw, n in ((dict(), 96), (dict(skip_02=True), 92), (dict(extra_2a=True), 100)):
        labs = _quarter_labels(**kw)
        rows = [["Oddanie [MWh]"], ["Data"] + labs, ["2025-10-26"] + [0.01] * len(labs)]
        sh = _Sheet(rows); (title, h, a, b), = list(_blocks(sh))
        s, res = _matrix(sh, h, a, b)
        assert len(s) == n and s.index.is_unique and res == "15min"

def test_stacked_blocks_do_not_mix():
    from pvsettle.io_rh import _blocks
    labs = _quarter_labels()
    rows = [["Ilość energii"], ["Data"] + labs, ["2025-05-01"] + [1.0] * 96,
            ["Erz > Emgs"], ["Data"] + labs, ["2025-05-01"] + [2.0] * 96]
    titles = [t for t, *_ in _blocks(_Sheet(rows))]
    assert titles == ["Ilość energii", "Erz > Emgs"]

def test_hourly_labels():
    from pvsettle.io_rh import _label_offset
    assert _label_offset(1.0)[0] == pd.Timedelta(0) and _label_offset("00:45")[0] == pd.Timedelta(minutes=45)

class _R:
    def __init__(self, qty, tot, value=True, period="2025-07"):
        self.q = pd.DataFrame({"export_mwh": [tot]}); self.period = pd.Period(period, "M")
        if value: self.q["export_value"] = [1.0]
        self.lines = {audit.SALE: {"qty": qty}}; self.sheets = ["a"]; self.resolution = "15min"

def test_document_classes():
    assert audit.classify("x/2025_07/rh.xls", _R(10, 10)) == "original_report"
    assert audit.classify("x/2025_07/rh.xls", _R(10, 10, value=False)) == "incomplete_report"
    assert audit.classify("x/Reklamacja/rh.xls", _R(3, 10)) == "confirmed_correction"
    assert audit.classify("x/2025_07/rh.xls", _R(3, 10), others_same_period=1) == "confirmed_correction"
    assert audit.classify("x/2025_07/rh.xls", _R(3, 10)) == "suspected_correction"
    assert audit.classify("x/2025_07/rh.xls", _R(12, 10)) == "discrepancy"

def test_negative_prices_and_quality_report():
    q = _q(); q.loc[q.index[40:44], "export_price"] = -50
    class R: pass
    r = R(); r.q = q; r.period = pd.Period("2026-05", "M"); r.resolution = "15min"
    rep = audit.quality_report([("f.xls", r)])
    assert (rep.code == "negative_price").any()
    m = audit.monthly(q); assert m.export_negprice_mwh[0] == q.export_mwh[q.export_price < 0].sum()

def test_performance_index():
    idx = pd.date_range("2024-06-01", periods=30)
    d = pd.DataFrame({"gti": 5.0, "export": 4.0}, index=idx); d.iloc[5, 1] = 1.0
    pi = audit.performance_index(d)
    assert abs(pi.iloc[0] - 1) < 1e-9 and pi.iloc[5] < 0.3

def test_duplicated_header_label_read_by_position():
    from pvsettle.io_rh import _blocks, _matrix, HEADER_WARNINGS
    labs = _quarter_labels(); labs[5] = "01:00"          # 01:15 mislabelled, as in a real report
    sh = _Sheet([["Oddanie [MWh]"], ["Data"] + labs, ["2024-06-01"] + list(range(96))]); sh.name = "Oddanie"
    (t, h, a, b), = list(_blocks(sh)); HEADER_WARNINGS.clear()
    s, _ = _matrix(sh, h, a, b)
    assert len(s) == 96 and s.iloc[5] == 5 and HEADER_WARNINGS
