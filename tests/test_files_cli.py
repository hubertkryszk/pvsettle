"""End-to-end tests on synthetic files: reader, document classes, reconciliation, market loader and command line."""
import json, sys
from pathlib import Path
import numpy as np, pandas as pd, pytest
sys.path.insert(0, str(Path(__file__).parent))
pytest.importorskip("xlwt")
import synthetic_files as sf
from pvsettle import audit
from pvsettle.io_rh import read_rh, read_redispatch_form
from pvsettle.cli import load_market, main


def test_read_rh_roundtrip(tmp_path):
    q = sf.frame()
    r = read_rh(sf.write_rh(tmp_path / "2026_05__rh.xls", q))
    assert str(r.period) == "2026-05" and r.ppe == "590000000000000001" and r.resolution == "15min"
    for c in q.columns:
        assert np.allclose(r.q[c].values, q[c].values), c
    assert r.warnings == []
    rec = audit.reconcile(r)
    assert rec["energy_ok"] and rec["value_ok"] and rec["identity_max_resid"] < 0.01


def test_inventory_classes_and_missing_month(tmp_path):
    a = sf.frame(start="2026-05-01"); c = sf.frame(start="2026-07-01", seed=3)
    files = [sf.write_rh(tmp_path / "2026_05__a.xls", a),
             sf.write_rh(tmp_path / "2026_08__korekta_lipiec.xls", c, "lipiec 2026",
                         invoice_mwh=float(c.export_mwh.sum()) + 5),
             sf.write_rh(tmp_path / "2026_07__c.xls", c, "lipiec 2026"),
             sf.write_rh(tmp_path / "2026_09__d.xls", sf.frame(start="2026-09-01", seed=4), "wrzesień 2026",
                         with_values=False)]
    items = [(str(f), read_rh(f)) for f in files]
    inv = audit.inventory(items).set_index("file")
    assert inv.loc["2026_05__a.xls", "kind"] == "original_report"
    assert inv.loc["2026_08__korekta_lipiec.xls", "kind"] == "confirmed_correction"
    assert inv.loc["2026_09__d.xls", "kind"] == "incomplete_report"
    assert audit.missing_months(inv.reset_index()) == ["2026-06", "2026-08"]
    qr = audit.quality_report(items)
    assert {"negative_price", "missing_table"} <= set(qr.code)


def test_redispatch_form_reads_only_technical_fields(tmp_path):
    f = read_redispatch_form(sf.write_form(tmp_path / "wniosek.xlsx"))
    assert f["date"] == pd.Timestamp("2026-05-02") and f["dc_kw"] == 1000.0 and f["ac_kw"] == 800.0
    assert set(f) == {"path", "date", "plant", "dc_kw", "ac_kw"}


def test_market_loader_shifts_to_local_start(tmp_path):
    q = sf.frame()
    m = load_market(sf.write_market(tmp_path / "pse.csv", q))
    assert m.index[0] == q.index[0]
    assert np.allclose(m.sdac.values, q.export_price.values * 0.95)
    assert (m.pv_redispatch[m.index.normalize() == pd.Timestamp("2026-05-02")] > 0).all()


def test_monthly_with_market_value_factors():
    q = sf.frame(); idx = q.index
    mk = pd.DataFrame(dict(sdac=q.export_price * 0.95, cen=q.imbalance_price, pv_national=q.contract_emgs_mwh * 5000),
                      index=idx)
    m = audit.monthly(q, mk).iloc[0]
    assert 0 < m.value_factor < 2 and np.isfinite(m.RRF_minus_MVF)
    assert m.export_negprice_mwh > 0 and m.negprice_cost_pln > 0


def test_command_line_end_to_end(tmp_path):
    q = sf.frame(low_day="2026-05-02")
    rep = tmp_path / "rep"; rep.mkdir(); forms = tmp_path / "forms"; forms.mkdir()
    sf.write_rh(rep / "2026_05__rh.xls", q)
    sf.write_form(forms / "w.xlsx", day="2026-05-03")
    cfg = tmp_path / "c.yaml"; cfg.write_text("ratio: 0.4\nmin_forecast_mwh: 0.1\nwindow: ['09:00', '15:45']\n")
    out = tmp_path / "out"
    main([str(rep), "--forms", str(forms), "--market", str(sf.write_market(tmp_path / "pse.csv", q)),
          "--config", str(cfg), "--out", str(out)])
    for f in ("inventory.csv", "quality_report.csv", "reconciliation.csv", "monthly.csv", "days.csv"):
        assert (out / f).exists(), f
    days = pd.read_csv(out / "days.csv", index_col=0, parse_dates=True)
    assert bool(days.loc["2026-05-02", "to_check"]) and not bool(days.loc["2026-05-01", "to_check"])
