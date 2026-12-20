"""Audit checks on parsed settlement reports.

Every check returns plain pandas objects so that results can be written to CSV and cited.
Identity used throughout (verified to 0.005 PLN per interval on the test data):

    export_value = contract_emgs_mwh * export_price + (surplus_mwh - shortfall_mwh) * imbalance_price
    export_mwh   = contract_emgs_mwh + surplus_mwh - shortfall_mwh
"""
from __future__ import annotations
import re
from pathlib import Path
import numpy as np
import pandas as pd

SALE = "sprzedaż energii elektrycznej"
TOL_MWH, TOL_PLN = 0.001, 1.0


KINDS = ("original_report", "confirmed_correction", "suspected_correction",
         "discrepancy", "incomplete_report", "unknown")


def _volume_mismatch(report):
    inv = report.lines.get(SALE, {}).get("qty")
    tot = report.q["export_mwh"].sum() if "export_mwh" in report.q else np.nan
    if inv is None or not np.isfinite(tot):
        return None
    return abs(inv - tot) > max(TOL_MWH, 0.02 * tot)


def classify(path: str | Path, report, others_same_period: int = 0) -> str:
    """Document class. A volume mismatch alone never makes a correction: it needs a second piece of
    evidence (another original for the same period, or the word korekta/reklamacja in the file path).
    Without it the file is 'suspected_correction' (matrix total above invoice) or 'discrepancy'."""
    p = str(path).lower()
    if "export_mwh" not in report.q or report.q.empty:
        return "incomplete_report"
    mism = _volume_mismatch(report)
    named = any(w in p for w in ("korekt", "reklamac", "correction"))
    if mism is None:
        return "unknown"
    if not mism:
        return "incomplete_report" if "export_value" not in report.q else "original_report"
    if named or others_same_period > 0:
        return "confirmed_correction"
    inv = report.lines[SALE]["qty"]
    return "suspected_correction" if report.q.export_mwh.sum() > inv else "discrepancy"


def folder_period(path: str | Path) -> pd.Period | None:
    m = re.search(r"(20\d\d)[/\\_](\d\d)(?:[/\\_]|$)", str(path))
    return pd.Period(f"{m.group(1)}-{m.group(2)}", "M") if m else None


def inventory(items: list[tuple[str, object]]) -> pd.DataFrame:
    """items = [(path, RHReport)]. One row per file: period, folder month, filing lag, document class."""
    base = []
    for path, r in items:
        m = _volume_mismatch(r)
        base.append((path, r, str(r.period), m))
    clean = pd.Series([per for _, _, per, m in base if m is not None and not m]).value_counts()
    rows = []
    for path, r, per, m in base:
        fp = folder_period(path)
        kind = classify(path, r, others_same_period=int(clean.get(per, 0)) if m else 0)
        rows.append(dict(file=Path(path).name, period=per, folder=str(fp) if fp else None,
                         lag_months=(fp - r.period).n if fp else None, kind=kind,
                         resolution=r.resolution, sheets=len(r.sheets),
                         has_value="export_value" in r.q.columns))
    inv = pd.DataFrame(rows).sort_values("period")
    orig = inv[inv.kind.isin(["original_report", "incomplete_report"])]
    inv["duplicate_period"] = inv.period.isin(orig.period[orig.period.duplicated()])
    return inv


def missing_months(inv: pd.DataFrame) -> list[str]:
    p = pd.PeriodIndex(inv[inv.kind.isin(["original_report", "incomplete_report"])].period, freq="M")
    full = pd.period_range(p.min(), p.max(), freq="M")
    return [str(x) for x in full.difference(p)]


def reconcile(r) -> dict:
    """Matrix totals vs invoice line for energy sold, and the per-interval value identity."""
    q, line = r.q, r.lines.get(SALE, {})
    out = dict(period=str(r.period), export_mwh=q.export_mwh.sum(), invoice_mwh=line.get("qty"),
               invoice_value=line.get("value"))
    out["d_mwh"] = out["export_mwh"] - (out["invoice_mwh"] if out["invoice_mwh"] is not None else np.nan)
    if "export_value" in q:
        out["value"] = q.export_value.sum()
        out["d_value"] = out["value"] - (out["invoice_value"] if out["invoice_value"] is not None else np.nan)
        need = {"contract_emgs_mwh", "export_price", "imbalance_price"}
        if need <= set(q.columns):
            z = q.fillna(0)
            model = z.contract_emgs_mwh * z.export_price + (z.surplus_mwh - z.shortfall_mwh) * z.imbalance_price
            out["identity_max_resid"] = float((z.export_value - model).abs().max())
    else:
        out["value"] = out["d_value"] = np.nan
    out["energy_ok"] = abs(out["d_mwh"]) <= TOL_MWH if np.isfinite(out["d_mwh"]) else False
    out["value_ok"] = abs(out["d_value"]) <= TOL_PLN if np.isfinite(out.get("d_value", np.nan)) else False
    return out


def monthly(q: pd.DataFrame, market: pd.DataFrame | None = None) -> pd.DataFrame:
    """q: concatenated interval frame of original reports. market (optional, same index): columns
    sdac, cen (final imbalance price), pv_national. Returns one row per month."""
    z = q.copy()
    for c in ("surplus_mwh", "shortfall_mwh"):
        z[c] = z.get(c, 0).fillna(0) if c in z else 0.0
    if market is not None:
        z = z.join(market, how="left")
    z["m"] = z.index.to_period("M")
    rows = []
    for m, g in z.groupby("m"):
        net = g.surplus_mwh - g.shortfall_mwh
        exp = g.export_mwh.sum()
        val = g.export_value.sum() if "export_value" in g and g.export_value.notna().any() else np.nan
        row = dict(month=str(m), export_mwh=exp, value_pln=val, realised=val / exp if exp else np.nan,
                   forecast_mwh=g.contract_emgs_mwh.sum() if "contract_emgs_mwh" in g else np.nan,
                   abs_dev_mwh=(g.surplus_mwh + g.shortfall_mwh).sum(),
                   imbalance_pln=(net * g.imbalance_price).sum() if "imbalance_price" in g else np.nan,
                   # split: volume part (deviation at contract price) + price part (deviation x spread)
                   imbalance_volume_part=(net * g.export_price).sum() if "export_price" in g else np.nan,
                   imbalance_price_part=(net * (g.imbalance_price - g.export_price)).sum()
                   if {"imbalance_price", "export_price"} <= set(g.columns) else np.nan,
                   forecast_bias=(g.export_mwh.sum() - g.contract_emgs_mwh.sum()) / g.contract_emgs_mwh.sum()
                   if "contract_emgs_mwh" in g and g.contract_emgs_mwh.sum() else np.nan,
                   forecast_nmae=(g.export_mwh - g.contract_emgs_mwh).abs().sum() / g.contract_emgs_mwh.sum()
                   if "contract_emgs_mwh" in g and g.contract_emgs_mwh.sum() else np.nan,
                   export_negprice_mwh=g.export_mwh[g.export_price < 0].sum() if "export_price" in g else np.nan,
                   negprice_cost_pln=-(g.export_mwh * g.export_price)[g.export_price < 0].sum()
                   if "export_price" in g else np.nan)
        if market is not None and g.sdac.notna().any():
            s = g.sdac
            row["sdac_mean"] = s.mean()
            row["value_factor"] = row["realised"] / s.mean()          # kept for backward compatibility
            row["RRF"] = row["realised"] / s.mean()                    # realised revenue factor
            row["MVF"] = (s * g.export_mwh).sum() / g.export_mwh[s.notna()].sum() / s.mean()  # market value factor
            row["RRF_minus_MVF"] = row["RRF"] - row["MVF"]
            if "pv_national" in g:
                row["value_factor_pv_national"] = (s * g.pv_national).sum() / g.pv_national[s.notna()].sum() / s.mean()
            if "cen" in g and "imbalance_price" in g:
                row["final_price_gap_pln"] = (net * (g.cen - g.imbalance_price)).sum()
        rows.append(row)
    out = pd.DataFrame(rows)
    out["dev_ratio"] = out.abs_dev_mwh / out.export_mwh
    out["imbalance_per_mwh"] = out.imbalance_pln / out.export_mwh
    return out


def portfolio_outliers(df: pd.DataFrame, by="month", col="price", z=3.5) -> pd.DataFrame:
    """Robust z-score (median/MAD) of a monthly farm metric within each month; returns rows with |z| > z."""
    def rz(v):
        med = v.median(); mad = (v - med).abs().median() * 1.4826
        return (v - med) / mad if mad > 0 else v * 0
    out = df.copy(); out["robust_z"] = out.groupby(by)[col].transform(rz)
    return out[out.robust_z.abs() > z].sort_values("robust_z")


def performance_index(daily: pd.DataFrame, export="export", irradiance="gti",
                      reference=None, quantile=0.75, min_irr=2.0) -> pd.Series:
    """Daily export divided by what irradiance allows. The reference yield (export per unit of
    plane-of-array irradiance) is the given quantile over reference days of the same calendar month,
    days with irradiance below min_irr excluded. 1 = plant as productive as on good reference days."""
    d = daily.copy()
    y = d[export] / d[irradiance]
    ref = d.index.isin(pd.DatetimeIndex(reference)) if reference is not None else np.ones(len(d), bool)
    ok = ref & (d[irradiance] >= min_irr)
    k = y[ok].groupby(d.index[ok].month).quantile(quantile)
    pi = y / pd.Series(d.index.month, index=d.index).map(k)
    return pi.where(d[irradiance] >= min_irr)


def quality_report(items) -> pd.DataFrame:
    """Warnings per file: missing sheets, days with 92/100 quarters (DST), NaNs, negative prices."""
    rows = []
    for path, r in items:
        q = r.q
        def add(level, code, msg):
            rows.append(dict(file=Path(path).name, period=str(r.period), level=level, code=code, message=msg))
        for w in getattr(r, "warnings", []):
            add("warning", "malformed_header", w)
        for col in ("export_mwh", "export_price", "export_value", "contract_emgs_mwh", "imbalance_price"):
            if col not in q:
                add("warning", "missing_table", f"no table for {col}")
        if "export_mwh" in q and len(q):
            per_day = q.export_mwh.groupby(q.index.normalize()).size()
            step = 4 if r.resolution == "15min" else 1
            for day, n in per_day.items():
                if n not in (24 * step,):
                    add("info", "day_length", f"{day.date()}: {n} intervals")
            if q.export_mwh.isna().any():
                add("warning", "nan_values", f"{int(q.export_mwh.isna().sum())} empty export intervals")
        if "export_price" in q and (q.export_price < 0).any():
            add("info", "negative_price", f"{int((q.export_price < 0).sum())} intervals with negative contract price")
    return pd.DataFrame(rows, columns=["file", "period", "level", "code", "message"])


def flag_days(q: pd.DataFrame, redispatch_days=(), claimed_days=(), window=("09:00", "15:45"),
              min_forecast_mwh=1.5, ratio=0.4) -> pd.DataFrame:
    """Days on which midday export fell below `ratio` x schedule. Marks days with system PV redispatch
    and days already claimed. Returns candidates for checking, not proof of curtailment."""
    d = q.between_time(*window).copy()
    d["day"] = d.index.normalize()
    g = d.groupby("day").agg(export=("export_mwh", "sum"), forecast=("contract_emgs_mwh", "sum"),
                             shortfall=("shortfall_mwh", "sum"))
    g["ratio"] = g.export / g.forecast
    g["system_redispatch"] = g.index.isin(pd.DatetimeIndex(redispatch_days))
    g["claimed"] = g.index.isin(pd.DatetimeIndex(claimed_days))
    g["flag"] = (g.forecast > min_forecast_mwh) & (g.ratio < ratio)
    g["to_check"] = g.flag & g.system_redispatch & ~g.claimed
    return g
