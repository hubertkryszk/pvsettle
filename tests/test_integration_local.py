"""Runs only where confidential reports are available (PVSETTLE_DATA points to them)."""
import os, pathlib, pytest, pandas as pd
D = os.environ.get("PVSETTLE_DATA")
pytestmark = pytest.mark.skipif(not D, reason="no local settlement data")

def test_full_pipeline(tmp_path):
    from pvsettle.cli import main
    main([f"{D}/rh", "--forms", f"{D}/forms", "--out", str(tmp_path)])
    rec = pd.read_csv(tmp_path / "reconciliation.csv"); inv = pd.read_csv(tmp_path / "inventory.csv")
    assert (inv.kind == "confirmed_correction").sum() >= 1
    ok = rec[rec.energy_ok]; assert len(ok) >= 25
