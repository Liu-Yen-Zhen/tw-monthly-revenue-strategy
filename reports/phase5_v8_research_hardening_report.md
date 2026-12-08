# Phase 5 — V8 research hardening report

> Research / paper-trading only. No live trading and no investment recommendation.

## Executive conclusion

V8 intentionally freezes one simple S1 specification and removes the search-selected trailing-stop headline. Signal thresholds are estimated from each training slice only; test years use next-trading-day close entry, fixed 20-day exit, and 1.0% round-trip cost.

Combined strict OOS cohort result: return **51.75%**, Sharpe proxy **0.84**, MDD **-32.15%**. The monthly excess-mean block-bootstrap 95% CI is **[-1.15%, 3.48%]**.

This is a harder and more defensible estimate than the earlier IS 2.40 headline, but it is still not a production claim because exact announcement timestamps, point-in-time universe membership, and corporate-action-adjusted prices remain unavailable.

The year split is unstable: 2024 is negative while 2025 is strongly positive. In addition, all selected OOS trades come from OTC because the local TWSE daily history has only 48 dates. V8 therefore cannot support a broad listed-and-OTC claim.

## Frozen specification

```json
{
  "version": "V8 research hardening",
  "status": "frozen_before_oos_recalculation",
  "research_question": "Does persistent monthly-revenue surprise retain incremental return after train-only thresholds, delayed close execution, costs, sector stress, and clustered inference?",
  "signal": {
    "sur_3m_quantile_min": 0.6666666666666666,
    "momentum_120_20_quantile_max": 0.6666666666666666,
    "ranking_score": "score_sur_core",
    "top_n": 8,
    "industry_cap": 3,
    "min_avg_turnover_20d_twd": 50000000
  },
  "execution": {
    "entry": "signal_proxy_date_plus_1_trading_day_close",
    "holding_days": 20,
    "round_trip_cost": 0.01,
    "entry_cost_share": 0.005,
    "exit_cost_share": 0.005,
    "stop_or_trailing_rule": "none"
  },
  "walk_forward": [
    {
      "name": "train_2023_test_2024",
      "train_years": [
        2023
      ],
      "test_year": 2024
    },
    {
      "name": "train_2023_2024_test_2025",
      "train_years": [
        2023,
        2024
      ],
      "test_year": 2025
    }
  ],
  "inference": {
    "bootstrap_iterations": 5000,
    "monthly_block_length": 3,
    "random_seed": 20260728,
    "event_cluster": "revenue_month"
  },
  "promotion_gates": {
    "both_oos_splits_positive_total_return": true,
    "combined_oos_remove_top5_sharpe_positive": true,
    "combined_oos_no_semiconductor_sharpe_positive": true,
    "combined_oos_excess_mean_ci_low_positive": true,
    "complete_daily_market_coverage_required": true,
    "exact_company_announcement_timestamp_required": true,
    "point_in_time_universe_required": true,
    "adjusted_price_and_corporate_actions_required": true
  }
}
```

## Data lineage and timing audit

- Source root: `../tw_monthly_revenue`
- Revenue rows: `106785`; announcement quality: `{'monthly_summary_no_company_timestamp': 106785}`
- Exact company timestamp rows: `0`
- Daily price rows: `715136`; range `2023-01-03` to `2026-05-22`
- Daily market coverage: `{'listed': {'rows': 47748, 'unique_dates': 48, 'min_date': '2023-01-03', 'max_date': '2026-01-08'}, 'otc': {'rows': 667388, 'unique_dates': 814, 'min_date': '2023-01-03', 'max_date': '2026-05-22'}}`
- Selected OOS market counts: `{'otc': 178}`
- Main execution uses the close one trading day after the conservative proxy signal. This avoids same-close signal/execution, but it is not exact announcement timing.

## Strict walk-forward thresholds

| Split | Train years | Test year | Train candidates | SUR3 min | Momentum max | Selected trades | Test months |
|---|---:|---:|---:|---:|---:|---:|---:|
| train_2023_test_2024 | 2023 | 2024 | 250 | 0.6288 | 35.49% | 90 | 12 |
| train_2023_2024_test_2025 | 2023+2024 | 2025 | 1108 | 0.5223 | 32.92% | 88 | 12 |

Threshold differences across splits are expected: each split is fitted using training candidates only. No test-year value is used to define the SUR or momentum cut.

## OOS performance

| Variant | Return | Ann. return | Sharpe | MDD | Active months | Avg positions | Excess Sharpe | Sharpe bootstrap 95% CI |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| train_2023_test_2024 | -5.71% | -5.71% | -0.17 | -20.72% | 12/12 | 7.50 | -1.10 | [-1.98, 2.05] |
| train_2023_2024_test_2025 | 60.94% | 60.94% | 1.51 | -23.15% | 12/12 | 7.33 | 2.68 | [0.07, 5.39] |
| combined_strict_oos | 51.75% | 23.19% | 0.84 | -32.15% | 24/24 | 7.42 | 0.88 | [-0.36, 2.89] |
| combined_remove_top5 | 11.66% | 5.67% | 0.33 | -37.66% | 24/24 | 7.21 | -0.03 | [-0.82, 1.84] |
| combined_no_semiconductor | -5.66% | -2.87% | 0.05 | -39.28% | 24/24 | 5.08 | -0.49 | [-1.41, 1.37] |
| combined_non_electronics | -1.01% | -0.50% | 0.07 | -18.24% | 16/24 | 1.08 | -0.62 | [-1.18, 1.12] |

### Calendar-time daily portfolio diagnostic

Equal-weight active-position daily NAV: return **37.63%**, annualized return **18.05%**, daily Sharpe **0.68**, daily MDD **-41.74%** over `485` calendar trading days (including zero-return cash days).

The daily portfolio is a diagnostic: it equal-weights all active positions each day and splits the 1.0% cost between entry and exit. It is more realistic than monthly cohort MDD, but still lacks order-book fills and corporate actions.

## Revenue-month clustered event study

| Window | Events | Cluster months | Mean abnormal return | 95% block-bootstrap CI | Two-sided bootstrap p |
|---|---:|---:|---:|---:|---:|
| pre_-10_-1 | 178 | 24 | 1.41% | [0.05%, 2.67%] | 0.04 |
| announcement_proxy_0 | 178 | 24 | 0.79% | [0.31%, 1.32%] | 0.00 |
| post_1_3 | 178 | 24 | 0.93% | [0.26%, 1.56%] | 0.01 |
| post_1_20 | 178 | 24 | 2.56% | [0.45%, 4.53%] | 0.02 |

T=0 remains the conservative proxy signal date, not a company announcement timestamp. P-values therefore describe proxy-date clustering only and must not be presented as proof of causal post-announcement alpha.

## Promotion gates

| Gate | Pass | Evidence |
|---|---:|---|
| both_oos_splits_positive_total_return | FAIL | train_2023_test_2024=-5.71%, train_2023_2024_test_2025=60.94% |
| combined_oos_remove_top5_sharpe_positive | PASS | Sharpe=0.33 |
| combined_oos_no_semiconductor_sharpe_positive | FAIL | return=-5.66%, Sharpe=0.05 |
| combined_oos_excess_mean_ci_low_positive | FAIL | 95% CI=[-1.15%, 3.48%] per month |
| complete_daily_market_coverage_required | FAIL | listed=48 dates, otc=814 dates |
| exact_company_announcement_timestamp_required | FAIL | exact rows=0 |
| point_in_time_universe_required | FAIL | historical listing/delisting/security-status master is not present |
| adjusted_price_and_corporate_actions_required | FAIL | daily source contains unadjusted close and turnover only |

Overall: **1/8 gates passed**. Status remains **research candidate / forward-paper-trading only**.

## What V8 fixes

- Removes full-sample SUR/momentum cutoffs from OOS tests.
- Removes the same-close trailing-stop headline from the locked evaluation.
- Counts inactive months as cash.
- Adds calendar-time daily drawdown and return diagnostics.
- Replaces event-level IID t-stat language with revenue-month clustered block bootstrap.
- Uses an explicit same-market equal-weight common-stock benchmark because the local 0050/TWSE series is incomplete.
- Hashes core inputs and records external data lineage.

## Remaining limitations and next action

1. Obtain actual company announcement date/time and rebuild `earliest_tradable_session`.
2. Build a point-in-time security master including delisted, suspended, full-delivery, and non-common instruments.
3. Add corporate-action-adjusted research prices while retaining raw prices for fill simulation.
4. Freeze this specification and collect 2026+ forward signals without parameter changes.
5. Do not add new K-line or exit grids until the three data gates above are resolved.

## Interpretation

- Do say: `After train-only thresholds, one-day delayed close execution, fixed 20D holding, and 1% cost, the OTC-only strict OOS cohort Sharpe is about 0.84; the calendar-time daily diagnostic is about 0.68.`
- Do say: `The excess-return bootstrap interval crosses zero, 2024 is negative, and removing semiconductor exposure turns total return negative.`
- Do say: `V8 passed only one of eight promotion gates, so the result remains a forward-paper-trading hypothesis.`
- Do not use the earlier IS 2.40 as the latest expected Sharpe.
- Do not describe the current OOS test as a full TWSE+TPEx study; all selected trades are OTC because TWSE price coverage is incomplete.
- Do not interpret proxy-date event p-values as causal proof of post-announcement drift.

## Outputs

- `data/processed/v8_strict_walkforward_thresholds.csv`
- `data/processed/v8_strict_oos_trades.csv`
- `data/processed/v8_strict_oos_monthly.csv`
- `data/processed/v8_strict_oos_metrics.csv`
- `data/processed/v8_calendar_daily_portfolio.csv`
- `data/processed/v8_clustered_event_rows.csv`
- `data/processed/v8_clustered_event_summary.csv`
- `data/processed/v8_promotion_gates.csv`
- `data/processed/v8_data_manifest.json`
- `reports/charts/phase5_v8_hardening_dashboard.png`
- `reports/phase5_v8_research_hardening_report.md`
