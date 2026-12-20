"""Writes a synthetic demo set (one report, one PSE form, PSE market file, config) into demo/ so that
the command line can be tried without real data:  pvsettle demo/reports --forms demo/forms --market demo/pse.csv --config pvsettle.example.yaml --out demo/out"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
import synthetic_files as sf

d = Path("demo"); (d / "reports").mkdir(parents=True, exist_ok=True); (d / "forms").mkdir(exist_ok=True)
q = sf.frame(low_day="2026-05-02")
sf.write_rh(d / "reports" / "2026_05__rh.xls", q)
sf.write_form(d / "forms" / "wniosek_2026-05-03.xlsx", day="2026-05-03")
sf.write_market(d / "pse.csv", q)
print("demo inputs written to", d.resolve())
