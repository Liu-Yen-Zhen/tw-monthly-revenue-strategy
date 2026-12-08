from __future__ import annotations

import importlib.util
import math
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "research_hardening_v8.py"
SPEC = importlib.util.spec_from_file_location("research_hardening_v8", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
v8 = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(v8)


class QuantileTests(unittest.TestCase):
    def test_linear_quantile(self) -> None:
        self.assertAlmostEqual(v8.quantile([1.0, 2.0, 3.0, 4.0], 2 / 3), 3.0)

    def test_quantile_rejects_empty(self) -> None:
        with self.assertRaises(ValueError):
            v8.quantile([], 0.5)


class MetricTests(unittest.TestCase):
    def test_compound_and_drawdown(self) -> None:
        returns = [0.10, -0.05, 0.02]
        self.assertAlmostEqual(v8.compound(returns), 1.10 * 0.95 * 1.02 - 1)
        self.assertAlmostEqual(v8.max_drawdown(returns), -0.05)

    def test_monthly_sharpe_uses_sqrt_12(self) -> None:
        returns = [0.01, 0.02, 0.03]
        expected = sum(returns) / len(returns) / 0.01 * math.sqrt(12)
        self.assertAlmostEqual(v8.metrics(returns, 12)["sharpe"], expected)

    def test_inactive_cash_month_affects_metrics(self) -> None:
        active_only = v8.metrics([0.10, -0.02], 12)["sharpe"]
        cash_counted = v8.metrics([0.10, 0.0, -0.02], 12)["sharpe"]
        self.assertNotEqual(active_only, cash_counted)

    def test_bootstrap_p_never_reports_zero(self) -> None:
        self.assertGreater(v8.bootstrap_p_two_sided([1.0] * 100), 0.0)


class BenchmarkTests(unittest.TestCase):
    def test_same_market_equal_weight_excludes_etf_and_other_market(self) -> None:
        date_map = {
            "2024-01-01": {("otc", "1234"): 10.0, ("otc", "0060"): 20.0, ("listed", "2330"): 100.0},
            "2024-01-02": {("otc", "1234"): 11.0, ("otc", "0060"): 40.0, ("listed", "2330"): 200.0},
        }
        result = v8.same_market_equal_weight_return(date_map, "otc", "2024-01-01", "2024-01-02")
        self.assertAlmostEqual(result, 0.10)


class SelectionTests(unittest.TestCase):
    def test_thresholds_use_training_year_only(self) -> None:
        scored = [
            {"entry_date": "2023-01-01", "sur_3m": 1.0, "momentum_120_20": 0.1},
            {"entry_date": "2023-02-01", "sur_3m": 2.0, "momentum_120_20": 0.2},
            {"entry_date": "2023-03-01", "sur_3m": 3.0, "momentum_120_20": 0.3},
            {"entry_date": "2024-01-01", "sur_3m": 999.0, "momentum_120_20": 999.0},
        ]
        spec = {
            "signal": {
                "sur_3m_quantile_min": 2 / 3,
                "momentum_120_20_quantile_max": 2 / 3,
            }
        }
        result = v8.build_train_thresholds(scored, {2023}, spec)
        self.assertEqual(result["train_rows"], 3)
        self.assertAlmostEqual(result["sur_3m_min"], 7 / 3)
        self.assertAlmostEqual(result["momentum_120_20_max"], 7 / 30)

    def test_industry_cap_and_top_n(self) -> None:
        scored = []
        for i, industry in enumerate(["半導體業", "半導體業", "半導體業", "光電業"]):
            scored.append(
                {
                    "entry_date": "2024-01-11",
                    "revenue_month": "2023-12",
                    "sur_3m": 2.0,
                    "momentum_120_20": 0.1,
                    "score_sur_core": 10 - i,
                    "industry": industry,
                }
            )
        spec = {"signal": {"ranking_score": "score_sur_core", "top_n": 3, "industry_cap": 2}}
        selected = v8.select_signals(
            scored,
            2024,
            {"sur_3m_min": 1.0, "momentum_120_20_max": 0.2},
            spec,
        )
        self.assertEqual(len(selected), 3)
        self.assertEqual(sum(1 for r in selected if r["industry"] == "半導體業"), 2)


if __name__ == "__main__":
    unittest.main()
