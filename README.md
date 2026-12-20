# PVSettle 0.2.0

Audit of PV plant settlement reports ("raport handlowy", 15-min or hourly) issued by energy traders
in Poland: document inventory and classification, data-quality report, invoice reconciliation,
decomposition of the imbalance settlement into a volume effect and a price effect, market value
factor (MVF) and realised revenue factor (RRF) against public day-ahead prices, and days on which
production fell well below schedule or below what irradiance allows while the TSO reported PV
redispatch (days to check for a compensation claim).

## Install and run

    pip install .
    pvsettle path/to/reports --forms path/to/claims --market PSE_15min.csv --config pvsettle.example.yaml --out results

Outputs: inventory.csv, quality_report.csv, reconciliation.csv, monthly.csv, days.csv.

## Try it without real data

    python examples/make_demo_inputs.py      # writes demo/ with a synthetic report, claim form and PSE file
    pvsettle demo/reports --forms demo/forms --market demo/pse.csv --config pvsettle.example.yaml --out demo/out
    python examples/demo_synthetic.py        # decomposition example with asserted results

Expected (demo/out/monthly.csv): export 14.04 MWh, imbalance settlement -2481 PLN = volume effect
-2602 PLN + price effect +120 PLN; days.csv flags 2026-05-02 (PSE redispatch, no claim).

## Tests

    pip install .[test]
    pytest tests                      # 18 synthetic tests
    PVSETTLE_DATA=/path/to/data pytest tests   # + full run on real reports

No settlement data are distributed with the package.
