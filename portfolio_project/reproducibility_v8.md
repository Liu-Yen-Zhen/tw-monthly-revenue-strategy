# V8 Reproducibility and Data-Lineage Guide

## Scope

V8 is a hardening layer over the legacy monthly-revenue research. It does not search a parameter grid and does not overwrite the earlier V6/V7 artifacts. Its main goals are:

- estimate SUR and momentum thresholds from each training slice only;
- use delayed close execution, fixed holding, and explicit costs;
- report inactive months as cash;
- add calendar-time daily portfolio diagnostics;
- replace event-level IID inference with revenue-month clustered block bootstrap;
- record hashes and coverage of every core input.

## Frozen specification

```text
config/v8_locked_research_spec.json
```

Changing the specification after examining V8 results creates a new research version and must not be described as the same OOS test.

## Required inputs

The current V6 delivery repository intentionally does not duplicate the large legacy input files. By default, the script reads:

```text
../tw_monthly_revenue/data/processed/historical_monthly_revenue_mops_static.csv
../tw_monthly_revenue/data/processed/daily_market_history_2023_present.csv
../tw_monthly_revenue/scripts/sur_factor_tests.py
```

Use a different source root with either:

```bash
python3 scripts/research_hardening_v8.py --source-root /absolute/path/to/source_project
```

or:

```bash
TW_MONTHLY_REVENUE_SOURCE_ROOT=/absolute/path/to/source_project \
python3 scripts/research_hardening_v8.py
```

The output manifest records absolute paths, byte sizes, SHA-256 hashes, row counts, date ranges, and per-market coverage:

```text
data/processed/v8_data_manifest.json
```

## Reproduction command

From the V6 repository root:

```bash
PYTHONPYCACHEPREFIX=/tmp/twrev_v8_pycache \
MPLCONFIGDIR=/tmp/twrev_v8_mpl \
python3 scripts/research_hardening_v8.py
```

The core analysis uses the Python standard library. `matplotlib` is optional and only creates the dashboard; the numerical outputs are still written when plotting is unavailable.

## Verification

```bash
PYTHONPYCACHEPREFIX=/tmp/twrev_v8_pycache \
python3 -m unittest discover -s tests -v

PYTHONPYCACHEPREFIX=/tmp/twrev_v8_pycache \
python3 -m py_compile scripts/research_hardening_v8.py tests/test_research_hardening_v8.py
```

The tests cover quantile interpolation, train-only threshold isolation, Top-N and industry-cap selection, inactive-cash treatment, benchmark filtering, compounding, drawdown, Sharpe annualization, and finite-bootstrap p-value handling.

## Main outputs

```text
reports/phase5_v8_research_hardening_report.md
reports/charts/phase5_v8_hardening_dashboard.png
data/processed/v8_strict_walkforward_thresholds.csv
data/processed/v8_strict_oos_trades.csv
data/processed/v8_strict_oos_monthly.csv
data/processed/v8_strict_oos_metrics.csv
data/processed/v8_calendar_daily_portfolio.csv
data/processed/v8_clustered_event_rows.csv
data/processed/v8_clustered_event_summary.csv
data/processed/v8_promotion_gates.csv
data/processed/v8_data_manifest.json
```

## Interpretation constraints

V8 results must be described as proxy-timed and OTC-heavy because:

- all 106,785 revenue rows use `monthly_summary_no_company_timestamp`;
- the local daily-price source contains 814 OTC dates but only 48 TWSE dates;
- all 178 strict OOS selections therefore come from OTC;
- the universe is not a complete point-in-time security master;
- prices are not fully corporate-action adjusted;
- the same-market equal-weight common-stock benchmark is a research proxy, not a tradable total-return index.

These are formal failed promotion gates, not footnotes. The next research version should first repair TWSE daily coverage and exact announcement timestamps; it should not add new signal or exit parameters.
