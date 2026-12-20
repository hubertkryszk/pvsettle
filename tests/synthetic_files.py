"""Writes small synthetic input files (trader report .xls, PSE form .xlsx, PSE market .csv) for tests and examples.
All values are invented; no real settlement data are shipped."""
from __future__ import annotations
import datetime as dt
from pathlib import Path
import numpy as np, pandas as pd

LABELS = [f"{h:02d}:{m:02d}" for h in range(24) for m in (0, 15, 30, 45)]


def frame(days=3, start="2026-05-01", seed=1, low_day=None):
    idx = pd.date_range(start, periods=96 * days, freq="15min")
    rng = np.random.default_rng(seed)
    h = idx.hour + idx.minute / 60
    emgs = np.round(np.clip(np.asarray(np.sin((h - 5) / 14 * np.pi)), 0, None) * 0.2, 4)
    act = np.round(emgs * rng.uniform(0.6, 1.3, len(idx)), 4)
    if low_day is not None:
        act[idx.normalize() == pd.Timestamp(low_day)] *= 0.1
        act = np.round(act, 4)
    sur, sho = np.clip(act - emgs, 0, None), np.clip(emgs - act, 0, None)
    px, ip = np.round(rng.normal(400, 80, len(idx)), 2), np.round(rng.normal(420, 150, len(idx)), 2)
    noon = np.asarray((h >= 12) & (h < 13)); ip[noon] = -50.0; px[noon] = -20.0
    val = np.round(emgs * px + (sur - sho) * ip, 2)
    return pd.DataFrame(dict(export_mwh=act, contract_emgs_mwh=emgs, surplus_mwh=sur, shortfall_mwh=sho,
                             export_price=px, imbalance_price=ip, export_value=val), index=idx)


def _block(ws, row, title, s: pd.Series):
    ws.write(row, 0, title); ws.write(row + 1, 0, "Data")
    for j, lab in enumerate(LABELS):
        ws.write(row + 1, j + 1, lab)
    days = sorted(set(s.index.normalize()))
    for i, d in enumerate(days):
        ws.write(row + 2 + i, 0, d.strftime("%Y-%m-%d"))
        v = s[s.index.normalize() == d].values
        for j, x in enumerate(v):
            ws.write(row + 2 + i, j + 1, float(x))
    return row + 2 + len(days) + 1


def write_rh(path, q: pd.DataFrame, month_text="maj 2026", invoice_mwh=None, with_values=True):
    import xlwt
    wb = xlwt.Workbook()
    s = wb.add_sheet("Podsumowanie")
    s.write(0, 0, "Raport handlowy"); s.write(0, 1, month_text)
    s.write(1, 0, "Farma syntetyczna (590000000000000001)")
    s.write(3, 0, "Tytułem: sprzedaż energii elektrycznej")
    qty = float(q.export_mwh.sum()) if invoice_mwh is None else invoice_mwh
    s.write(4, 0, "Ilość"); s.write(4, 1, qty)
    s.write(5, 0, "Cena netto"); s.write(5, 1, 400.0)
    s.write(6, 0, "Wartość netto"); s.write(6, 1, float(q.export_value.sum()))
    _block(wb.add_sheet("Oddanie"), 0, "Oddanie", q.export_mwh)
    ws = wb.add_sheet("Ilość energii"); r = _block(ws, 0, "Kontrakt Emgs", q.contract_emgs_mwh)
    r = _block(ws, r, "Erz > Emgs", q.surplus_mwh); _block(ws, r, "Erz < Emgs", q.shortfall_mwh)
    if with_values:
        ws = wb.add_sheet("Ceny oddanie"); r = _block(ws, 0, "Ceny oddanie", q.export_price)
        _block(ws, r, "Ceny odchylenie", q.imbalance_price)
        _block(wb.add_sheet("Wartość oddanie"), 0, "Wartość oddanie", q.export_value)
    wb.save(str(path))
    return Path(path)


def write_form(path, day="2026-05-02", plant="Farma syntetyczna", dc=1000.0, ac=800.0):
    import openpyxl
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Dane podstawowe"
    ws.append(["1. Wnioskodawca"]); ws.append(["(dane pominięte)"])
    ws.append(["2.1. Data"]); ws.append([dt.datetime.fromisoformat(day)])
    ws.append(["2.2. Instalacja"]); ws.append([plant])
    p = wb.create_sheet("Parametry PV"); p.append(["Data", "Nazwa", "DC", "AC"])
    p.append([dt.datetime.fromisoformat(day), plant, dc, ac])
    wb.save(str(path)); return Path(path)


def write_market(path, q: pd.DataFrame, redispatch_day="2026-05-02"):
    loc = q.index.tz_localize("Europe/Warsaw")
    end_utc = (loc + pd.Timedelta(minutes=15)).tz_convert("UTC")
    red = np.where(q.index.normalize() == pd.Timestamp(redispatch_day), -120.0, 0.0)
    m = pd.DataFrame({"dtime_utc": end_utc.strftime("%Y-%m-%d %H:%M:%S"),
                      "csdac_pln__csdac_pln": q.export_price.values * 0.95,
                      "crb_rozl__cen_cost": q.imbalance_price.values,
                      "his_wlk_cal__pv": (q.contract_emgs_mwh.values * 5000),
                      "poze_redoze__pv_red_a": red})
    m.to_csv(path, index=False); return Path(path)
