#!/usr/bin/env python3
"""V8 hardening study for the Taiwan monthly-revenue project.

This script deliberately does not search a parameter grid.  It reads a frozen
specification, estimates signal thresholds on each training slice only, and
evaluates a fixed rule on the following year.  It produces:

* strict train-only-threshold walk-forward results;
* monthly cohort and calendar-time daily portfolio diagnostics;
* remove-winner and sector stresses;
* revenue-month clustered event-study inference;
* input hashes and explicit unresolved data gates.

The historical revenue source still lacks company-level announcement
timestamps.  Results therefore remain proxy-timed research, not a production
claim or investment recommendation.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.util
import json
import math
import os
import random
import statistics
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Callable, Iterable


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SPEC = ROOT / "config" / "v8_locked_research_spec.json"
OUT_DIR = ROOT / "data" / "processed"
REPORT_DIR = ROOT / "reports"


def parse_args() -> argparse.Namespace:
    default_source = os.environ.get(
        "TW_MONTHLY_REVENUE_SOURCE_ROOT",
        str(ROOT.parent / "tw_monthly_revenue"),
    )
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source-root", type=Path, default=Path(default_source))
    p.add_argument("--spec", type=Path, default=DEFAULT_SPEC)
    p.add_argument("--bootstrap-iterations", type=int, default=None)
    return p.parse_args()


def fnum(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def quantile(values: Iterable[float], p: float) -> float:
    clean = sorted(float(v) for v in values if math.isfinite(float(v)))
    if not clean:
        raise ValueError("quantile requires at least one finite value")
    idx = (len(clean) - 1) * p
    lo, hi = int(math.floor(idx)), int(math.ceil(idx))
    if lo == hi:
        return clean[lo]
    return clean[lo] * (hi - idx) + clean[hi] * (idx - lo)


def compound(returns: Iterable[float]) -> float:
    nav = 1.0
    for r in returns:
        nav *= 1.0 + float(r)
    return nav - 1.0


def max_drawdown(returns: Iterable[float]) -> float:
    nav = peak = 1.0
    worst = 0.0
    for r in returns:
        nav *= 1.0 + float(r)
        peak = max(peak, nav)
        worst = min(worst, nav / peak - 1.0)
    return worst


def metrics(returns: list[float], periods_per_year: int) -> dict[str, Any]:
    if not returns:
        return {
            "periods": 0,
            "total_return": None,
            "annualized_return": None,
            "sharpe": None,
            "mdd": None,
            "win_rate": None,
        }
    total = compound(returns)
    n = len(returns)
    sd = statistics.stdev(returns) if n >= 2 else None
    ann = (1.0 + total) ** (periods_per_year / n) - 1.0 if total > -1 else -1.0
    return {
        "periods": n,
        "total_return": total,
        "annualized_return": ann,
        "mean_return": statistics.mean(returns),
        "median_return": statistics.median(returns),
        "volatility": sd,
        "sharpe": statistics.mean(returns) / sd * math.sqrt(periods_per_year)
        if sd and sd > 1e-12
        else None,
        "mdd": max_drawdown(returns),
        "win_rate": sum(1 for r in returns if r > 0) / n,
        "best_period": max(returns),
        "worst_period": min(returns),
    }


def circular_block_sample(values: list[float], block_length: int, rng: random.Random) -> list[float]:
    if not values:
        return []
    n = len(values)
    b = max(1, min(block_length, n))
    out: list[float] = []
    while len(out) < n:
        start = rng.randrange(n)
        out.extend(values[(start + j) % n] for j in range(b))
    return out[:n]


def bootstrap_distribution(
    values: list[float],
    statistic: Callable[[list[float]], float | None],
    iterations: int,
    block_length: int,
    seed: int,
) -> list[float]:
    rng = random.Random(seed)
    out: list[float] = []
    for _ in range(iterations):
        sample = circular_block_sample(values, block_length, rng)
        value = statistic(sample)
        if value is not None and math.isfinite(value):
            out.append(float(value))
    return out


def ci95(values: list[float]) -> tuple[float | None, float | None]:
    if not values:
        return None, None
    return quantile(values, 0.025), quantile(values, 0.975)


def bootstrap_p_two_sided(values: list[float]) -> float | None:
    if not values:
        return None
    # Add-one smoothing prevents a finite bootstrap from reporting p=0.
    le = (sum(1 for v in values if v <= 0) + 1) / (len(values) + 1)
    ge = (sum(1 for v in values if v >= 0) + 1) / (len(values) + 1)
    return min(1.0, 2.0 * min(le, ge))


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    fields: list[str] = []
    seen: set[str] = set()
    for row in rows:
        for key in row:
            if key not in seen:
                seen.add(key)
                fields.append(key)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def load_source_module(source_root: Path) -> Any:
    module_path = source_root / "scripts" / "sur_factor_tests.py"
    if not module_path.exists():
        raise FileNotFoundError(f"Missing source module: {module_path}")
    spec = importlib.util.spec_from_file_location("v8_source_sur_factor_tests", module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot import {module_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def entry_year(row: dict[str, Any]) -> int:
    return int(str(row["entry_date"])[:4])


def build_train_thresholds(scored: list[dict[str, Any]], train_years: set[int], spec: dict[str, Any]) -> dict[str, Any]:
    rows = [r for r in scored if entry_year(r) in train_years]
    signal_spec = spec["signal"]
    sur_values = [float(r["sur_3m"]) for r in rows if fnum(r.get("sur_3m")) is not None]
    mom_values = [float(r["momentum_120_20"]) for r in rows if fnum(r.get("momentum_120_20")) is not None]
    return {
        "train_rows": len(rows),
        "sur_3m_min": quantile(sur_values, float(signal_spec["sur_3m_quantile_min"])),
        "momentum_120_20_max": quantile(mom_values, float(signal_spec["momentum_120_20_quantile_max"])),
    }


def select_signals(
    scored: list[dict[str, Any]],
    test_year: int,
    thresholds: dict[str, Any],
    spec: dict[str, Any],
) -> list[dict[str, Any]]:
    s = spec["signal"]
    eligible = [
        r
        for r in scored
        if entry_year(r) == test_year
        and float(r["sur_3m"]) >= float(thresholds["sur_3m_min"])
        and float(r["momentum_120_20"]) <= float(thresholds["momentum_120_20_max"])
    ]
    by_month: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in eligible:
        by_month[str(row["revenue_month"])].append(row)
    selected: list[dict[str, Any]] = []
    for month in sorted(by_month):
        industry_counts: Counter[str] = Counter()
        ranked = sorted(by_month[month], key=lambda r: float(r[s["ranking_score"]]), reverse=True)
        for row in ranked:
            industry = str(row.get("industry", ""))
            if industry_counts[industry] >= int(s["industry_cap"]):
                continue
            selected.append(dict(row))
            industry_counts[industry] += 1
            if sum(industry_counts.values()) >= int(s["top_n"]):
                break
    return selected


def available_test_months(scored: list[dict[str, Any]], prices: dict[Any, Any], test_year: int, hold: int) -> list[str]:
    months: set[str] = set()
    for row in scored:
        if entry_year(row) != test_year:
            continue
        pr = prices.get((row["market"], row["stock_id"]))
        idx = int(row["price_idx"])
        if pr and idx + 1 + hold < len(pr):
            months.add(str(row["revenue_month"]))
    return sorted(months)


def window_return(prices: list[dict[str, Any]], start_idx: int, end_idx: int) -> float | None:
    if start_idx < 0 or end_idx >= len(prices) or start_idx >= end_idx:
        return None
    p0 = fnum(prices[start_idx].get("close"))
    p1 = fnum(prices[end_idx].get("close"))
    return p1 / p0 - 1.0 if p0 and p1 and p0 > 0 else None


def same_market_equal_weight_return(
    date_map: dict[str, dict[tuple[str, str], float]],
    market: str,
    start_date: str,
    end_date: str,
) -> float | None:
    """Equal-weight return of same-market common-stock identifiers.

    The source's 0050/TWSE history is sparse, so a single ETF benchmark would
    silently turn most OOS benchmark returns into missing values.  This
    cross-sectional benchmark is explicit, reproducible, and stays within the
    available market.  Four-digit identifiers beginning with zero are excluded
    to remove most ETFs and bond products.
    """
    start = date_map.get(start_date, {})
    end = date_map.get(end_date, {})
    values: list[float] = []
    for key in set(start).intersection(end):
        key_market, sid = key
        sid = str(sid)
        if key_market != market or len(sid) != 4 or not sid.isdigit() or sid.startswith("0"):
            continue
        p0, p1 = float(start[key]), float(end[key])
        if p0 > 0 and p1 > 0:
            values.append(p1 / p0 - 1.0)
    return statistics.mean(values) if values else None


def build_trades(
    signals: list[dict[str, Any]],
    prices: dict[Any, Any],
    date_map: dict[str, dict[tuple[str, str], float]],
    spec: dict[str, Any],
    split_name: str,
) -> list[dict[str, Any]]:
    execution = spec["execution"]
    hold = int(execution["holding_days"])
    cost = float(execution["round_trip_cost"])
    out: list[dict[str, Any]] = []
    for sig in signals:
        key = (sig["market"], sig["stock_id"])
        pr = prices.get(key)
        if not pr:
            continue
        signal_idx = int(sig["price_idx"])
        exec_idx = signal_idx + 1
        exit_idx = exec_idx + hold
        if exit_idx >= len(pr):
            continue
        entry_rec, exit_rec = pr[exec_idx], pr[exit_idx]
        entry_price = float(entry_rec["close"])
        exit_price = float(exit_rec["close"])
        gross = exit_price / entry_price - 1.0
        bm_gross = same_market_equal_weight_return(
            date_map,
            str(sig["market"]),
            str(entry_rec["date"]),
            str(exit_rec["date"]),
        )
        out.append(
            {
                "split": split_name,
                "revenue_month": sig["revenue_month"],
                "signal_proxy_date": sig["entry_date"],
                "entry_date": entry_rec["date"],
                "exit_date": exit_rec["date"],
                "market": sig["market"],
                "stock_id": sig["stock_id"],
                "stock_name": sig["stock_name"],
                "industry": sig.get("industry", ""),
                "sur_3m": sig["sur_3m"],
                "momentum_120_20": sig["momentum_120_20"],
                "score_sur_core": sig["score_sur_core"],
                "avg_turnover_20d": sig["avg_turnover_20d"],
                "entry_price": entry_price,
                "exit_price": exit_price,
                "gross_return": gross,
                "net_return": gross - cost,
                "benchmark_return": bm_gross,
                "excess_return": gross - cost - bm_gross if bm_gross is not None else None,
                "signal_price_idx": signal_idx,
                "entry_price_idx": exec_idx,
                "exit_price_idx": exit_idx,
            }
        )
    return out


def is_electronics(industry: str) -> bool:
    return any(token in industry for token in ("電子", "半導體", "資訊", "光電", "通信", "電腦"))


def monthly_rows(
    trades: list[dict[str, Any]],
    all_months: list[str],
    variant: str,
    keep: Callable[[dict[str, Any]], bool] | None = None,
    remove_keys: set[tuple[str, str, str]] | None = None,
) -> list[dict[str, Any]]:
    by_month: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for trade in trades:
        key = (str(trade["revenue_month"]), str(trade["stock_id"]), str(trade["entry_date"]))
        if keep and not keep(trade):
            continue
        if remove_keys and key in remove_keys:
            continue
        by_month[str(trade["revenue_month"])].append(trade)
    out: list[dict[str, Any]] = []
    nav = benchmark_nav = 1.0
    for month in all_months:
        rows = by_month.get(month, [])
        ret = statistics.mean(float(r["net_return"]) for r in rows) if rows else 0.0
        bm_values = [float(r["benchmark_return"]) for r in rows if r.get("benchmark_return") is not None]
        bm = statistics.mean(bm_values) if bm_values else 0.0
        nav *= 1.0 + ret
        benchmark_nav *= 1.0 + bm
        out.append(
            {
                "variant": variant,
                "revenue_month": month,
                "return": ret,
                "benchmark_return": bm,
                "excess_return": ret - bm,
                "positions": len(rows),
                "nav": nav,
                "benchmark_nav": benchmark_nav,
            }
        )
    return out


def daily_calendar_portfolio(
    trades: list[dict[str, Any]],
    prices: dict[Any, Any],
    trading_dates: list[str],
    spec: dict[str, Any],
) -> list[dict[str, Any]]:
    entry_cost = float(spec["execution"]["entry_cost_share"])
    exit_cost = float(spec["execution"]["exit_cost_share"])
    per_date: dict[str, list[float]] = defaultdict(list)
    active_count: Counter[str] = Counter()
    for trade in trades:
        pr = prices[(trade["market"], trade["stock_id"])]
        entry_idx = int(trade["entry_price_idx"])
        exit_idx = int(trade["exit_price_idx"])
        per_date[pr[entry_idx]["date"]].append(-entry_cost)
        active_count[pr[entry_idx]["date"]] += 1
        for j in range(entry_idx + 1, exit_idx + 1):
            prev = float(pr[j - 1]["close"])
            cur = float(pr[j]["close"])
            r = cur / prev - 1.0
            if j == exit_idx:
                r -= exit_cost
            per_date[pr[j]["date"]].append(r)
            active_count[pr[j]["date"]] += 1
    nav = 1.0
    out: list[dict[str, Any]] = []
    if not per_date:
        return out
    first_date, last_date = min(per_date), max(per_date)
    calendar = [d for d in trading_dates if first_date <= d <= last_date]
    for date in calendar:
        ret = statistics.mean(per_date[date]) if per_date.get(date) else 0.0
        nav *= 1.0 + ret
        out.append({"trade_date": date, "return": ret, "nav": nav, "active_positions": active_count[date]})
    return out


def event_window_return(
    trade: dict[str, Any],
    prices: dict[Any, Any],
    date_map: dict[str, dict[tuple[str, str], float]],
    start_rel: int,
    end_rel: int,
) -> tuple[float | None, float | None, float | None]:
    pr = prices[(trade["market"], trade["stock_id"])]
    t0 = int(trade["signal_price_idx"])
    start = t0 + start_rel - 1
    end = t0 + end_rel
    stock = window_return(pr, start, end)
    if stock is None:
        return None, None, None
    start_date, end_date = pr[start]["date"], pr[end]["date"]
    market = same_market_equal_weight_return(
        date_map,
        str(trade["market"]),
        str(start_date),
        str(end_date),
    )
    return stock, market, stock - market if market is not None else None


def event_study(
    trades: list[dict[str, Any]],
    prices: dict[Any, Any],
    date_map: dict[str, dict[tuple[str, str], float]],
    inference: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    windows = [
        ("pre_-10_-1", -10, -1),
        ("announcement_proxy_0", 0, 0),
        ("post_1_3", 1, 3),
        ("post_1_20", 1, 20),
    ]
    event_rows: list[dict[str, Any]] = []
    summary: list[dict[str, Any]] = []
    iterations = int(inference["bootstrap_iterations"])
    block = int(inference["monthly_block_length"])
    seed = int(inference["random_seed"])
    for wi, (name, start, end) in enumerate(windows):
        by_month: dict[str, list[float]] = defaultdict(list)
        for trade in trades:
            stock, market, abnormal = event_window_return(trade, prices, date_map, start, end)
            if abnormal is None:
                continue
            event_rows.append(
                {
                    "window": name,
                    "revenue_month": trade["revenue_month"],
                    "stock_id": trade["stock_id"],
                    "stock_name": trade["stock_name"],
                    "industry": trade["industry"],
                    "stock_return": stock,
                    "market_return": market,
                    "abnormal_return": abnormal,
                }
            )
            by_month[str(trade["revenue_month"])].append(abnormal)
        month_means = [statistics.mean(by_month[m]) for m in sorted(by_month)]
        dist = bootstrap_distribution(
            month_means,
            lambda xs: statistics.mean(xs) if xs else None,
            iterations,
            block,
            seed + wi,
        )
        low, high = ci95(dist)
        summary.append(
            {
                "window": name,
                "events": sum(len(v) for v in by_month.values()),
                "cluster_months": len(month_means),
                "mean_abnormal_return_month_clustered": statistics.mean(month_means) if month_means else None,
                "median_month_abnormal_return": statistics.median(month_means) if month_means else None,
                "bootstrap_ci_low": low,
                "bootstrap_ci_high": high,
                "bootstrap_p_two_sided": bootstrap_p_two_sided(dist),
            }
        )
    return event_rows, summary


def metric_row(name: str, monthly: list[dict[str, Any]], inference: dict[str, Any]) -> dict[str, Any]:
    returns = [float(r["return"]) for r in monthly]
    excess = [float(r["excess_return"]) for r in monthly]
    result = metrics(returns, 12)
    excess_metrics = metrics(excess, 12)
    iterations = int(inference["bootstrap_iterations"])
    block = int(inference["monthly_block_length"])
    seed = int(inference["random_seed"])
    mean_dist = bootstrap_distribution(excess, lambda xs: statistics.mean(xs) if xs else None, iterations, block, seed + 100)
    sharpe_dist = bootstrap_distribution(
        returns,
        lambda xs: metrics(xs, 12).get("sharpe"),
        iterations,
        block,
        seed + 200,
    )
    mean_low, mean_high = ci95(mean_dist)
    sharpe_low, sharpe_high = ci95(sharpe_dist)
    return {
        "variant": name,
        **result,
        "excess_total_return": excess_metrics.get("total_return"),
        "excess_sharpe": excess_metrics.get("sharpe"),
        "active_months": sum(1 for r in monthly if int(r["positions"]) > 0),
        "avg_positions_all_months": statistics.mean(int(r["positions"]) for r in monthly) if monthly else 0,
        "excess_mean_bootstrap_ci_low": mean_low,
        "excess_mean_bootstrap_ci_high": mean_high,
        "excess_mean_bootstrap_p_two_sided": bootstrap_p_two_sided(mean_dist),
        "sharpe_bootstrap_ci_low": sharpe_low,
        "sharpe_bootstrap_ci_high": sharpe_high,
    }


def pct(value: Any) -> str:
    return "NA" if value is None else f"{float(value):.2%}"


def num(value: Any) -> str:
    return "NA" if value is None else f"{float(value):.2f}"


def write_dashboard(
    variants: dict[str, list[dict[str, Any]]],
    daily_rows: list[dict[str, Any]],
    event_summary: list[dict[str, Any]],
    gates: list[dict[str, Any]],
    path: Path,
) -> bool:
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception as exc:
        print(f"Dashboard skipped: {exc}", flush=True)
        return False

    path.parent.mkdir(parents=True, exist_ok=True)
    fig, axes = plt.subplots(2, 2, figsize=(15, 10))
    ax = axes[0][0]
    labels = {
        "combined_strict_oos": "Strict OOS",
        "combined_remove_top5": "Remove top 5",
        "combined_no_semiconductor": "No semiconductor",
        "combined_non_electronics": "Non-electronics",
    }
    for name, rows in variants.items():
        ax.plot([r["revenue_month"] for r in rows], [r["nav"] for r in rows], label=labels.get(name, name), linewidth=2)
    ax.axhline(1.0, color="#777777", linewidth=1)
    ax.set_title("Monthly cohort NAV — strict OOS stresses")
    ax.tick_params(axis="x", rotation=70)
    ax.legend(fontsize=8)
    ax.grid(alpha=0.25)

    ax = axes[0][1]
    if daily_rows:
        ax.plot([r["trade_date"] for r in daily_rows], [r["nav"] for r in daily_rows], color="#005CAB", linewidth=1.8)
        step = max(1, len(daily_rows) // 8)
        ticks = list(range(0, len(daily_rows), step))
        ax.set_xticks(ticks, [daily_rows[i]["trade_date"] for i in ticks], rotation=45, ha="right")
    ax.axhline(1.0, color="#777777", linewidth=1)
    ax.set_title("Calendar-time daily NAV")
    ax.grid(alpha=0.25)

    ax = axes[1][0]
    names = [r["window"] for r in event_summary]
    means = [float(r["mean_abnormal_return_month_clustered"] or 0) * 100 for r in event_summary]
    lows = [float(r["bootstrap_ci_low"] or 0) * 100 for r in event_summary]
    highs = [float(r["bootstrap_ci_high"] or 0) * 100 for r in event_summary]
    yerr = [[m - lo for m, lo in zip(means, lows)], [hi - m for m, hi in zip(means, highs)]]
    ax.bar(names, means, color=["#78909C", "#208DCB", "#009E78", "#005CAB"], alpha=0.9)
    ax.errorbar(range(len(names)), means, yerr=yerr, fmt="none", ecolor="#222222", capsize=5)
    ax.axhline(0, color="#555555", linewidth=1)
    ax.set_ylabel("Abnormal return (%)")
    ax.set_title("Revenue-month clustered event windows")
    ax.tick_params(axis="x", rotation=25)
    ax.grid(axis="y", alpha=0.25)

    ax = axes[1][1]
    gate_names = [g["gate"].replace("_required", "").replace("combined_oos_", "") for g in gates]
    values = [1 if g["passed"] else 0 for g in gates]
    colors = ["#009E78" if v else "#C62828" for v in values]
    ax.barh(gate_names, [1] * len(gates), color=colors, alpha=0.9)
    for i, passed in enumerate(values):
        ax.text(0.5, i, "PASS" if passed else "FAIL", ha="center", va="center", color="white", fontweight="bold")
    ax.set_xlim(0, 1)
    ax.set_xticks([])
    ax.set_title("Promotion gates")

    fig.suptitle("Taiwan Monthly Revenue V8 — Research Hardening Dashboard", fontsize=16, fontweight="bold")
    fig.tight_layout(rect=(0, 0, 1, 0.96))
    fig.savefig(path, dpi=180, bbox_inches="tight")
    plt.close(fig)
    return True


def promotion_gates(
    split_metrics: list[dict[str, Any]],
    combined_metrics: dict[str, dict[str, Any]],
    data_audit: dict[str, Any],
) -> list[dict[str, Any]]:
    base = combined_metrics["combined_strict_oos"]
    remove5 = combined_metrics["combined_remove_top5"]
    no_semi = combined_metrics["combined_no_semiconductor"]
    return [
        {
            "gate": "both_oos_splits_positive_total_return",
            "passed": all((r.get("total_return") or -1) > 0 for r in split_metrics),
            "evidence": ", ".join(f"{r['variant']}={pct(r.get('total_return'))}" for r in split_metrics),
        },
        {
            "gate": "combined_oos_remove_top5_sharpe_positive",
            "passed": (remove5.get("sharpe") or -999) > 0,
            "evidence": f"Sharpe={num(remove5.get('sharpe'))}",
        },
        {
            "gate": "combined_oos_no_semiconductor_sharpe_positive",
            "passed": (no_semi.get("sharpe") or -999) > 0 and (no_semi.get("total_return") or -999) > 0,
            "evidence": f"return={pct(no_semi.get('total_return'))}, Sharpe={num(no_semi.get('sharpe'))}",
        },
        {
            "gate": "combined_oos_excess_mean_ci_low_positive",
            "passed": (base.get("excess_mean_bootstrap_ci_low") or -999) > 0,
            "evidence": f"95% CI=[{pct(base.get('excess_mean_bootstrap_ci_low'))}, {pct(base.get('excess_mean_bootstrap_ci_high'))}] per month",
        },
        {
            "gate": "complete_daily_market_coverage_required",
            "passed": all(int(v["unique_dates"]) >= 500 for v in data_audit["daily_market_coverage"].values()),
            "evidence": ", ".join(
                f"{market}={row['unique_dates']} dates"
                for market, row in data_audit["daily_market_coverage"].items()
            ),
        },
        {
            "gate": "exact_company_announcement_timestamp_required",
            "passed": data_audit["exact_company_timestamp_rows"] > 0,
            "evidence": f"exact rows={data_audit['exact_company_timestamp_rows']}",
        },
        {
            "gate": "point_in_time_universe_required",
            "passed": False,
            "evidence": "historical listing/delisting/security-status master is not present",
        },
        {
            "gate": "adjusted_price_and_corporate_actions_required",
            "passed": False,
            "evidence": "daily source contains unadjusted close and turnover only",
        },
    ]


def build_report(
    spec: dict[str, Any],
    manifest: dict[str, Any],
    data_audit: dict[str, Any],
    thresholds: list[dict[str, Any]],
    split_metrics: list[dict[str, Any]],
    combined_metrics: dict[str, dict[str, Any]],
    daily_metrics: dict[str, Any],
    event_summary: list[dict[str, Any]],
    gates: list[dict[str, Any]],
    output_paths: list[Path],
) -> str:
    base = combined_metrics["combined_strict_oos"]
    lines = [
        "# Phase 5 — V8 research hardening report\n\n",
        "> Research / paper-trading only. No live trading and no investment recommendation.\n\n",
        "## Executive conclusion\n\n",
        "V8 intentionally freezes one simple S1 specification and removes the search-selected trailing-stop headline. Signal thresholds are estimated from each training slice only; test years use next-trading-day close entry, fixed 20-day exit, and 1.0% round-trip cost.\n\n",
        f"Combined strict OOS cohort result: return **{pct(base.get('total_return'))}**, Sharpe proxy **{num(base.get('sharpe'))}**, MDD **{pct(base.get('mdd'))}**. The monthly excess-mean block-bootstrap 95% CI is **[{pct(base.get('excess_mean_bootstrap_ci_low'))}, {pct(base.get('excess_mean_bootstrap_ci_high'))}]**.\n\n",
        "This is a harder and more defensible estimate than the earlier IS 2.40 headline, but it is still not a production claim because exact announcement timestamps, point-in-time universe membership, and corporate-action-adjusted prices remain unavailable.\n\n",
        "The year split is unstable: 2024 is negative while 2025 is strongly positive. In addition, all selected OOS trades come from OTC because the local TWSE daily history has only 48 dates. V8 therefore cannot support a broad listed-and-OTC claim.\n\n",
        "## Frozen specification\n\n",
        "```json\n",
        json.dumps(spec, ensure_ascii=False, indent=2),
        "\n```\n\n",
        "## Data lineage and timing audit\n\n",
        f"- Source root: `{manifest['source_root']}`\n",
        f"- Revenue rows: `{data_audit['revenue_rows']}`; announcement quality: `{data_audit['announcement_quality']}`\n",
        f"- Exact company timestamp rows: `{data_audit['exact_company_timestamp_rows']}`\n",
        f"- Daily price rows: `{data_audit['daily_price_rows']}`; range `{data_audit['daily_price_min_date']}` to `{data_audit['daily_price_max_date']}`\n",
        f"- Daily market coverage: `{data_audit['daily_market_coverage']}`\n",
        f"- Selected OOS market counts: `{data_audit['selected_oos_market_counts']}`\n",
        "- Main execution uses the close one trading day after the conservative proxy signal. This avoids same-close signal/execution, but it is not exact announcement timing.\n\n",
        "## Strict walk-forward thresholds\n\n",
        "| Split | Train years | Test year | Train candidates | SUR3 min | Momentum max | Selected trades | Test months |\n",
        "|---|---:|---:|---:|---:|---:|---:|---:|\n",
    ]
    for row in thresholds:
        lines.append(
            f"| {row['split']} | {row['train_years']} | {row['test_year']} | {row['train_rows']} | {float(row['sur_3m_min']):.4f} | {float(row['momentum_120_20_max']):.2%} | {row['trades']} | {row['test_months']} |\n"
        )
    lines += [
        "\nThreshold differences across splits are expected: each split is fitted using training candidates only. No test-year value is used to define the SUR or momentum cut.\n\n",
        "## OOS performance\n\n",
        "| Variant | Return | Ann. return | Sharpe | MDD | Active months | Avg positions | Excess Sharpe | Sharpe bootstrap 95% CI |\n",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|\n",
    ]
    for row in [*split_metrics, *combined_metrics.values()]:
        lines.append(
            f"| {row['variant']} | {pct(row.get('total_return'))} | {pct(row.get('annualized_return'))} | {num(row.get('sharpe'))} | {pct(row.get('mdd'))} | {row.get('active_months', 'NA')}/{row.get('periods', 'NA')} | {float(row.get('avg_positions_all_months') or 0):.2f} | {num(row.get('excess_sharpe'))} | [{num(row.get('sharpe_bootstrap_ci_low'))}, {num(row.get('sharpe_bootstrap_ci_high'))}] |\n"
        )
    lines += [
        "\n### Calendar-time daily portfolio diagnostic\n\n",
        f"Equal-weight active-position daily NAV: return **{pct(daily_metrics.get('total_return'))}**, annualized return **{pct(daily_metrics.get('annualized_return'))}**, daily Sharpe **{num(daily_metrics.get('sharpe'))}**, daily MDD **{pct(daily_metrics.get('mdd'))}** over `{daily_metrics.get('periods')}` calendar trading days (including zero-return cash days).\n\n",
        "The daily portfolio is a diagnostic: it equal-weights all active positions each day and splits the 1.0% cost between entry and exit. It is more realistic than monthly cohort MDD, but still lacks order-book fills and corporate actions.\n\n",
        "## Revenue-month clustered event study\n\n",
        "| Window | Events | Cluster months | Mean abnormal return | 95% block-bootstrap CI | Two-sided bootstrap p |\n",
        "|---|---:|---:|---:|---:|---:|\n",
    ]
    for row in event_summary:
        lines.append(
            f"| {row['window']} | {row['events']} | {row['cluster_months']} | {pct(row.get('mean_abnormal_return_month_clustered'))} | [{pct(row.get('bootstrap_ci_low'))}, {pct(row.get('bootstrap_ci_high'))}] | {num(row.get('bootstrap_p_two_sided'))} |\n"
        )
    lines += [
        "\nT=0 remains the conservative proxy signal date, not a company announcement timestamp. P-values therefore describe proxy-date clustering only and must not be presented as proof of causal post-announcement alpha.\n\n",
        "## Promotion gates\n\n",
        "| Gate | Pass | Evidence |\n",
        "|---|---:|---|\n",
    ]
    for gate in gates:
        lines.append(f"| {gate['gate']} | {'PASS' if gate['passed'] else 'FAIL'} | {gate['evidence']} |\n")
    passed = sum(1 for g in gates if g["passed"])
    lines += [
        f"\nOverall: **{passed}/{len(gates)} gates passed**. Status remains **research candidate / forward-paper-trading only**.\n\n",
        "## What V8 fixes\n\n",
        "- Removes full-sample SUR/momentum cutoffs from OOS tests.\n",
        "- Removes the same-close trailing-stop headline from the locked evaluation.\n",
        "- Counts inactive months as cash.\n",
        "- Adds calendar-time daily drawdown and return diagnostics.\n",
        "- Replaces event-level IID t-stat language with revenue-month clustered block bootstrap.\n",
        "- Uses an explicit same-market equal-weight common-stock benchmark because the local 0050/TWSE series is incomplete.\n",
        "- Hashes core inputs and records external data lineage.\n\n",
        "## Remaining limitations and next action\n\n",
        "1. Obtain actual company announcement date/time and rebuild `earliest_tradable_session`.\n",
        "2. Build a point-in-time security master including delisted, suspended, full-delivery, and non-common instruments.\n",
        "3. Add corporate-action-adjusted research prices while retaining raw prices for fill simulation.\n",
        "4. Freeze this specification and collect 2026+ forward signals without parameter changes.\n",
        "5. Do not add new K-line or exit grids until the three data gates above are resolved.\n\n",
        "## Interpretation\n\n",
        "- Do say: `After train-only thresholds, one-day delayed close execution, fixed 20D holding, and 1% cost, the OTC-only strict OOS cohort Sharpe is about 0.84; the calendar-time daily diagnostic is about 0.68.`\n",
        "- Do say: `The excess-return bootstrap interval crosses zero, 2024 is negative, and removing semiconductor exposure turns total return negative.`\n",
        "- Do say: `V8 passed only one of eight promotion gates, so the result remains a forward-paper-trading hypothesis.`\n",
        "- Do not use the earlier IS 2.40 as the latest expected Sharpe.\n",
        "- Do not describe the current OOS test as a full TWSE+TPEx study; all selected trades are OTC because TWSE price coverage is incomplete.\n",
        "- Do not interpret proxy-date event p-values as causal proof of post-announcement drift.\n\n",
        "## Outputs\n\n",
    ]
    for path in output_paths:
        lines.append(f"- `{path}`\n")
    return "".join(lines)


def main() -> int:
    args = parse_args()
    spec = json.loads(args.spec.read_text(encoding="utf-8"))
    if args.bootstrap_iterations is not None:
        spec["inference"]["bootstrap_iterations"] = args.bootstrap_iterations
    source_root = args.source_root.resolve()
    source_processed = source_root / "data" / "processed"
    revenue_path = source_processed / "historical_monthly_revenue_mops_static.csv"
    daily_path = source_processed / "daily_market_history_2023_present.csv"
    for path in (revenue_path, daily_path):
        if not path.exists():
            raise FileNotFoundError(path)

    print("Loading source module and input data ...", flush=True)
    sur = load_source_module(source_root)
    revenue_raw = sur.read_csv(revenue_path)
    daily_raw = sur.read_csv(daily_path)
    revenue_panel = sur.build_revenue_panel(revenue_raw)
    prices, trading_dates, date_map = sur.build_price_maps(daily_raw)
    sur.MIN_AVG_TURNOVER_20D = int(spec["signal"]["min_avg_turnover_20d_twd"])
    candidates = sur.eligible_candidates(revenue_panel, prices, trading_dates)
    scored = sur.add_scores(candidates)
    print(f"Scored candidates: {len(scored):,}", flush=True)

    quality = Counter(str(r.get("announcement_date_quality", "unknown")) for r in revenue_raw)
    exact_rows = sum(1 for r in revenue_raw if "no_company_timestamp" not in str(r.get("announcement_date_quality", "")))
    market_dates: dict[str, set[str]] = defaultdict(set)
    market_rows: Counter[str] = Counter()
    for row in daily_raw:
        market = str(row.get("market", "unknown"))
        market_rows[market] += 1
        market_dates[market].add(str(row["trade_date"]))
    data_audit = {
        "revenue_rows": len(revenue_raw),
        "announcement_quality": dict(sorted(quality.items())),
        "exact_company_timestamp_rows": exact_rows,
        "daily_price_rows": len(daily_raw),
        "daily_price_min_date": min(str(r["trade_date"]) for r in daily_raw),
        "daily_price_max_date": max(str(r["trade_date"]) for r in daily_raw),
        "candidate_rows": len(scored),
        "daily_market_coverage": {
            market: {
                "rows": market_rows[market],
                "unique_dates": len(dates),
                "min_date": min(dates),
                "max_date": max(dates),
            }
            for market, dates in sorted(market_dates.items())
        },
        "selected_oos_market_counts": {},
    }
    manifest = {
        "source_root": str(source_root),
        "spec_path": str(args.spec.resolve()),
        "inputs": [
            {"path": str(revenue_path), "size_bytes": revenue_path.stat().st_size, "sha256": sha256_file(revenue_path)},
            {"path": str(daily_path), "size_bytes": daily_path.stat().st_size, "sha256": sha256_file(daily_path)},
        ],
        "data_audit": data_audit,
    }

    all_trades: list[dict[str, Any]] = []
    all_monthly: list[dict[str, Any]] = []
    threshold_rows: list[dict[str, Any]] = []
    split_metric_rows: list[dict[str, Any]] = []
    combined_months: list[str] = []
    for split in spec["walk_forward"]:
        train_years = {int(y) for y in split["train_years"]}
        test_year = int(split["test_year"])
        th = build_train_thresholds(scored, train_years, spec)
        signals = select_signals(scored, test_year, th, spec)
        trades = build_trades(signals, prices, date_map, spec, split["name"])
        months = available_test_months(scored, prices, test_year, int(spec["execution"]["holding_days"]))
        mon = monthly_rows(trades, months, split["name"])
        metric = metric_row(split["name"], mon, spec["inference"])
        threshold_rows.append(
            {
                "split": split["name"],
                "train_years": "+".join(str(y) for y in sorted(train_years)),
                "test_year": test_year,
                **th,
                "signals": len(signals),
                "trades": len(trades),
                "test_months": len(months),
            }
        )
        split_metric_rows.append(metric)
        all_trades.extend(trades)
        all_monthly.extend(mon)
        combined_months.extend(months)

    combined_months = sorted(set(combined_months))
    data_audit["selected_oos_market_counts"] = dict(sorted(Counter(str(r["market"]) for r in all_trades).items()))
    manifest["data_audit"] = data_audit
    top5 = sorted(all_trades, key=lambda r: float(r["net_return"]), reverse=True)[:5]
    remove5_keys = {(str(r["revenue_month"]), str(r["stock_id"]), str(r["entry_date"])) for r in top5}
    variants = {
        "combined_strict_oos": monthly_rows(all_trades, combined_months, "combined_strict_oos"),
        "combined_remove_top5": monthly_rows(all_trades, combined_months, "combined_remove_top5", remove_keys=remove5_keys),
        "combined_no_semiconductor": monthly_rows(
            all_trades,
            combined_months,
            "combined_no_semiconductor",
            keep=lambda r: str(r.get("industry", "")) != "半導體業",
        ),
        "combined_non_electronics": monthly_rows(
            all_trades,
            combined_months,
            "combined_non_electronics",
            keep=lambda r: not is_electronics(str(r.get("industry", ""))),
        ),
    }
    combined_metrics = {name: metric_row(name, mon, spec["inference"]) for name, mon in variants.items()}

    daily_rows = daily_calendar_portfolio(all_trades, prices, trading_dates, spec)
    daily_metrics = metrics([float(r["return"]) for r in daily_rows], 252)
    event_rows, event_summary = event_study(all_trades, prices, date_map, spec["inference"])
    gates = promotion_gates(split_metric_rows, combined_metrics, data_audit)

    out_thresholds = OUT_DIR / "v8_strict_walkforward_thresholds.csv"
    out_trades = OUT_DIR / "v8_strict_oos_trades.csv"
    out_monthly = OUT_DIR / "v8_strict_oos_monthly.csv"
    out_metrics = OUT_DIR / "v8_strict_oos_metrics.csv"
    out_daily = OUT_DIR / "v8_calendar_daily_portfolio.csv"
    out_events = OUT_DIR / "v8_clustered_event_rows.csv"
    out_event_summary = OUT_DIR / "v8_clustered_event_summary.csv"
    out_gates = OUT_DIR / "v8_promotion_gates.csv"
    out_manifest = OUT_DIR / "v8_data_manifest.json"
    out_report = REPORT_DIR / "phase5_v8_research_hardening_report.md"
    out_dashboard = REPORT_DIR / "charts" / "phase5_v8_hardening_dashboard.png"
    output_paths = [
        out_thresholds,
        out_trades,
        out_monthly,
        out_metrics,
        out_daily,
        out_events,
        out_event_summary,
        out_gates,
        out_manifest,
        out_dashboard,
        out_report,
    ]
    write_csv(out_thresholds, threshold_rows)
    write_csv(out_trades, all_trades)
    write_csv(out_monthly, [*all_monthly, *(row for mon in variants.values() for row in mon)])
    write_csv(out_metrics, [*split_metric_rows, *combined_metrics.values(), {"variant": "combined_calendar_daily", **daily_metrics}])
    write_csv(out_daily, daily_rows)
    write_csv(out_events, event_rows)
    write_csv(out_event_summary, event_summary)
    write_csv(out_gates, gates)
    out_manifest.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    if not write_dashboard(variants, daily_rows, event_summary, gates, out_dashboard):
        output_paths.remove(out_dashboard)
    out_report.write_text(
        build_report(
            spec,
            manifest,
            data_audit,
            threshold_rows,
            split_metric_rows,
            combined_metrics,
            daily_metrics,
            event_summary,
            gates,
            output_paths,
        ),
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "strict_oos_trades": len(all_trades),
                "strict_oos_months": len(combined_months),
                "combined": combined_metrics["combined_strict_oos"],
                "daily": daily_metrics,
                "gates_passed": sum(1 for g in gates if g["passed"]),
                "gates_total": len(gates),
                "report": str(out_report),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
