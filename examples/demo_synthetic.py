"""Synthetic demonstration: builds three days of 15-min settlement data with known answers and runs the audit.
Run: python examples/demo_synthetic.py  -> writes demo_monthly.csv and demo_days.csv next to this file."""
from pathlib import Path
import numpy as np, pandas as pd
from pvsettle import audit

idx = pd.date_range("2026-05-01", periods=96 * 3, freq="15min")
h = np.asarray(idx.hour + idx.minute / 60)
sched = np.asarray(np.clip(np.sin((h - 5) / 14 * np.pi), 0, None) * 0.2)  # MWh per quarter
act = sched.copy(); act[(np.asarray(idx.day) == 2) & (h >= 10) & (h < 15)] *= 0.2   # day 2: curtailment 10-15 h
price = np.full(len(idx), 400.0); price[(h >= 12) & (h < 13)] = -20.0   # negative-price hour
ip = price + 50.0                                                        # imbalance 50 PLN above contract
sur, sho = np.clip(act - sched, 0, None), np.clip(sched - act, 0, None)
q = pd.DataFrame(dict(export_mwh=act, contract_emgs_mwh=sched, surplus_mwh=sur, shortfall_mwh=sho,
                      export_price=price, imbalance_price=ip,
                      export_value=sched * price + (sur - sho) * ip), index=idx)
m = audit.monthly(q)
days = audit.flag_days(q, redispatch_days=[pd.Timestamp("2026-05-02")], min_forecast_mwh=0.5)
out = Path(__file__).parent
m.to_csv(out / "demo_monthly.csv", index=False); days.to_csv(out / "demo_days.csv")
# expected: price part = -50 PLN x shortfall volume; day 2 flagged and not claimed
assert abs(m.imbalance_price_part[0] - (-50 * sho.sum())) < 1e-6
assert days.loc["2026-05-02", "to_check"] and not days.loc["2026-05-01", "flag"]
print(m[["export_mwh", "imbalance_pln", "imbalance_volume_part", "imbalance_price_part"]].round(3).to_string(index=False))
print(days[["export", "forecast", "ratio", "to_check"]].round(3).to_string())
