"""pvsettle command line: pvsettle REPORT_DIR [--forms DIR] [--market CSV] [--out DIR]"""
from __future__ import annotations
import argparse
from pathlib import Path
import pandas as pd
from .io_rh import read_rh, read_redispatch_form
from . import audit


def load_market(path) -> pd.DataFrame:
    """PSE 15-min export (dtime_utc = interval end, UTC) -> local wall-clock start index."""
    p = pd.read_csv(path)
    p["t"] = pd.to_datetime(p.dtime_utc, format="mixed", utc=True)
    p = p.groupby("t").first().sort_index()
    loc = (p.index - pd.Timedelta(minutes=15)).tz_convert("Europe/Warsaw").tz_localize(None)
    loc = pd.Series(loc)
    dup = loc.duplicated()
    loc[dup] = loc[dup] + pd.Timedelta(microseconds=1)
    p.index = pd.DatetimeIndex(loc.values)
    m = pd.DataFrame(index=p.index)
    m["sdac"] = p.get("csdac_pln__csdac_pln")
    m["cen"] = p.get("crb_rozl__cen_cost")
    m["pv_national"] = p.get("his_wlk_cal__pv")
    red = p[[c for c in p.columns if c.startswith("poze_redoze__pv_red")]].fillna(0).abs().sum(axis=1)
    m["pv_redispatch"] = red
    return m.sort_index()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="pvsettle", description="Audit PV settlement reports")
    ap.add_argument("reports"); ap.add_argument("--forms"); ap.add_argument("--market")
    ap.add_argument("--out", default="pvsettle_out")
    ap.add_argument("--config", help="YAML/JSON file with thresholds (ratio, min_forecast_mwh, window)")
    a = ap.parse_args(argv)
    cfg = dict(ratio=0.4, min_forecast_mwh=1.5, window=["09:00", "15:45"])
    if a.config:
        import yaml
        cfg.update(yaml.safe_load(open(a.config, encoding="utf-8")) or {})
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    items = [(str(f), read_rh(f)) for f in sorted(Path(a.reports).rglob("*.xls"))]
    inv = audit.inventory(items); inv.to_csv(out / "inventory.csv", index=False)
    audit.quality_report(items).to_csv(out / "quality_report.csv", index=False)
    rec = pd.DataFrame([audit.reconcile(r) for _, r in items]); rec.to_csv(out / "reconciliation.csv", index=False)
    keep = set(inv[inv.kind.isin(["original_report", "incomplete_report"])].file)
    orig = [r for p, r in items if Path(p).name in keep]
    q = pd.concat([r.q for r in orig]).sort_index(); q = q[~q.index.duplicated()]
    market = load_market(a.market) if a.market else None
    mon = audit.monthly(q, market[["sdac", "cen", "pv_national"]] if market is not None else None)
    mon.to_csv(out / "monthly.csv", index=False)
    claimed = [read_redispatch_form(f)["date"] for f in Path(a.forms).rglob("*.xlsx")] if a.forms else []
    red = market.pv_redispatch[market.pv_redispatch > 0].index.normalize().unique() if market is not None else []
    if "contract_emgs_mwh" in q:
        audit.flag_days(q, red, claimed, window=tuple(cfg["window"]), min_forecast_mwh=cfg["min_forecast_mwh"],
                        ratio=cfg["ratio"]).to_csv(out / "days.csv")
    print(f"{len(items)} reports, missing months: {audit.missing_months(inv)}; results in {out}/")


if __name__ == "__main__":
    main()
