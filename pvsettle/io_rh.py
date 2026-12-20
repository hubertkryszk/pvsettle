"""Readers for trader settlement reports ('raport handlowy', RH) and PSE redispatch-compensation forms.

RH workbooks hold one sheet per quantity, each a day-by-quarter matrix (rows = days, columns = quarter-hour
start labels, including the repeated '2A:xx' hour on the autumn DST change), plus a 'Podsumowanie' sheet with the
invoice lines. Only the fields needed for auditing are read; no personal data are kept.
"""
from __future__ import annotations
import re, datetime as dt
from dataclasses import dataclass, field
from pathlib import Path
import numpy as np, pandas as pd

PL_MONTHS = {"styczeń": 1, "stycznia": 1, "luty": 2, "lutego": 2, "marzec": 3, "marca": 3, "kwiecień": 4, "kwietnia": 4,
             "maj": 5, "maja": 5, "czerwiec": 6, "czerwca": 6, "lipiec": 7, "lipca": 7, "sierpień": 8, "sierpnia": 8,
             "wrzesień": 9, "września": 9, "październik": 10, "października": 10, "listopad": 11, "listopada": 11,
             "grudzień": 12, "grudnia": 12}

# (sheet, block title prefix) -> column name. Blocks are found by title, so stacked tables never mix.
BLOCKS = {("Oddanie", "Oddanie"): "export_mwh",
          ("Ceny oddanie", "Ceny oddanie"): "export_price",
          ("Ceny oddanie", "Ceny odchylenie"): "imbalance_price",
          ("Wartość oddanie", "Wartość oddanie"): "export_value",
          ("Wartość oddanie", "Wartość kontrakt"): "contract_value",
          ("Wartość oddanie", "Wartość Erz > Emgs"): "surplus_value",
          ("Ilość energii", "Kontrakt Emgs"): "contract_emgs_mwh",
          ("Ilość energii", "Erz > Emgs"): "surplus_mwh",
          ("Ilość energii", "Erz < Emgs"): "shortfall_mwh",
          ("Kontrakt", "Kontrakt"): "contract_mwh",
          ("Pobór", "Pobór"): "import_mwh",
          ("Ceny pobór", "Ceny bazowe pobór"): "import_base_price",
          ("Ceny pobór", "Ceny pobór"): "import_price",
          ("Wartość pobór", "Wartość pobór"): "import_value"}


@dataclass
class RHReport:
    path: Path
    plant: str
    ppe: str
    period: pd.Period
    resolution: str = "15min"
    lines: dict = field(default_factory=dict)        # invoice lines {title: {qty, price, value}}
    q: pd.DataFrame | None = None                     # interval frame, index = local wall-clock start
    sheets: list = field(default_factory=list)


def _period_from_header(text: str) -> pd.Period:
    t = text.lower()
    m = next((v for k, v in PL_MONTHS.items() if k in t), None)
    y = re.search(r"(20\d\d)", t)
    if m is None or y is None:
        raise ValueError(f"cannot read period from '{text}'")
    return pd.Period(f"{y.group(1)}-{m:02d}", "M")


def _blocks(sh):
    """Yield (title, header_row, first_data_row, last_data_row) for each stacked table in a sheet."""
    starts = [r for r in range(sh.nrows - 1) if str(sh.cell_value(r + 1, 0)).strip() == "Data"
              and str(sh.cell_value(r, 0)).strip()]
    for i, r in enumerate(starts):
        stop = starts[i + 1] if i + 1 < len(starts) else sh.nrows
        yield str(sh.cell_value(r, 0)).strip(), r + 1, r + 2, stop


HEADER_WARNINGS: list = []


def _label_offset(lab):
    """Column label -> (offset from midnight, is_second_02h). Handles '00:15', '2A:45' and hourly 1..24."""
    if isinstance(lab, float) or (isinstance(lab, str) and lab.strip().isdigit()):
        h = int(float(lab))
        return (pd.Timedelta(hours=h - 1), False) if 1 <= h <= 25 else (None, False)
    m = re.match(r"^(\d{1,2}|2A):(\d\d)$", str(lab).strip())
    if not m:
        return None, False
    hh = 2 if m.group(1) == "2A" else int(m.group(1))
    return pd.Timedelta(hours=hh, minutes=int(m.group(2))), m.group(1) == "2A"


def _matrix(sh, hdr_row, r0, r1) -> tuple[pd.Series, str]:
    hdr = [sh.cell_value(hdr_row, c) for c in range(sh.ncols)]
    offs = [_label_offset(h) for h in hdr]
    hourly = any(isinstance(h, float) for h in hdr[1:5])
    valid = [i for i, (o, _) in enumerate(offs) if o is not None]
    keys = [(offs[i][0], offs[i][1]) for i in valid]
    plain = [i for i in valid if not offs[i][1]]           # columns other than the extra DST hour '2A'
    if len(set(keys)) < len(keys) and not hourly and len(plain) == 96:
        # malformed header (e.g. '01:00' written where '10:00' belongs): fall back to column order
        dup = [str(hdr[i]) for i in plain if keys.count((offs[i][0], offs[i][1])) > 1]
        HEADER_WARNINGS.append(f"{sh.name}: duplicated time label(s) {sorted(set(dup))}, columns read by position")
        for j, i in enumerate(plain):
            offs[i] = (pd.Timedelta(minutes=15 * j), False)
    out = {}
    for r in range(r0, r1):
        d = str(sh.cell_value(r, 0))[:10]
        if not re.match(r"\d{4}-\d\d-\d\d", d):
            continue
        day = pd.Timestamp(d)
        for c in range(1, sh.ncols):
            off, second = offs[c]
            v = sh.cell_value(r, c)
            if off is None or v in ("", None) or isinstance(v, str):
                continue
            key = day + off + (pd.Timedelta(microseconds=1) if second else pd.Timedelta(0))
            out[key] = float(v)
    return pd.Series(out, dtype=float).sort_index(), ("1h" if hourly else "15min")


def read_rh(path) -> RHReport:
    import xlrd
    path = Path(path)
    wb = xlrd.open_workbook(str(path))
    s = wb.sheet_by_name("Podsumowanie")
    period = _period_from_header(str(s.cell_value(0, 1)))
    plant_raw = str(s.cell_value(1, 0))
    m = re.match(r"(.*)\((\d{18})\)", plant_raw)
    plant, ppe = (m.group(1).strip(), m.group(2)) if m else (plant_raw.strip(), "")
    lines, title = {}, None
    for r in range(s.nrows):
        a = str(s.cell_value(r, 0)).strip()
        if a.startswith("Tytułem"):
            title = a.split(":", 1)[1].strip() or None
            if title: lines[title] = {}
        elif title and a.startswith("Ilość"):
            lines[title]["qty"] = _num(s.cell_value(r, 1))
        elif title and a.startswith("Cena netto"):
            lines[title]["price"] = _num(s.cell_value(r, 1))
        elif title and a.startswith("Wartość netto"):
            lines[title]["value"] = _num(s.cell_value(r, 1))
    HEADER_WARNINGS.clear()
    q, res = {}, "15min"
    for name in wb.sheet_names():
        sh = wb.sheet_by_name(name)
        for title, h, a, b in _blocks(sh):
            for (sheet, pref), col in sorted(BLOCKS.items(), key=lambda kv: -len(kv[0][1])):
                if sheet == name and title.startswith(pref) and col not in q:
                    q[col], res = _matrix(sh, h, a, b)
                    break
    q = pd.DataFrame(q)
    rep = RHReport(path=path, plant=plant, ppe=ppe, period=period, resolution=res, lines=lines, q=q,
                   sheets=wb.sheet_names())
    rep.warnings = list(dict.fromkeys(HEADER_WARNINGS))
    return rep


def _num(v):
    try:
        return float(v)
    except Exception:
        return np.nan


def read_redispatch_form(path) -> dict:
    """PSE 'Wniosek o rekompensatę' (PV redispatch). Returns only technical fields: date, plant, DC/AC capacity.
    Personal and bank data in the form are deliberately not read."""
    import openpyxl, warnings
    warnings.filterwarnings("ignore")
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    out = {"path": str(path)}
    ws = wb["Dane podstawowe"]
    rows = [r for r in ws.iter_rows(values_only=True)]
    for i, r in enumerate(rows):
        a = str(r[0] or "")
        if a.startswith("2.1."):
            out["date"] = pd.Timestamp(rows[i + 1][0]).normalize()
        elif a.startswith("2.2."):
            out["plant"] = str(rows[i + 1][0]).strip()
    p = wb["Parametry PV"]
    for r in p.iter_rows(values_only=True):
        if isinstance(r[0], dt.datetime) and isinstance(r[2], (int, float)):
            out["dc_kw"], out["ac_kw"] = float(r[2]), float(r[3]); break
    return out
