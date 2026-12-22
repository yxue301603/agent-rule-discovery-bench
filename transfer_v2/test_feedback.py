"""Ensure protected fields, hidden labels and partial denominators stay out."""

import math
import unittest
from types import SimpleNamespace

from protocols.boptest.run import KPI, has_supply
from protocols.hpob.run import SEEDS
from transfer_v2.feedback import (
    DIMS,
    PRECISIONS,
    PROFILES,
    aggregate,
    dev_ids,
    fields,
    terminal_hits,
    validate,
)
from transfer_v2.hpob import bounds
from transfer_v2.nab import evaluated, stream
from transfer_v2.plan import KEYS
from transfer_v2.prediction import score_window
from transfer_v2.rehearse import example_summary


def grid():
    targets = [
        {
            "part": "dev",
            "dimension": d,
            "function": f,
            "instances": 4,
            "delta": 10 ** (2 - i / 5) * (1 + 1e-15),
            "hits": 2 if d == 2 else 0,
        }
        for d in DIMS
        for f in range(1, 25)
        for i in range(51)
    ]
    curves = [
        {
            "dimension": d,
            "target": t,
            "runs": 96,
            "cumulative_hits": {"9": 5, "10": 48} if d == 2 else {},
        }
        for d in DIMS
        for t in PRECISIONS
    ]
    return targets, curves


def kpi_rows():
    return {
        key: {k: 1.0 if has_supply(key.split("/")[0], k) else None for k in KPI}
        for key in dev_ids("boptest")
    }


class FeedbackTests(unittest.TestCase):
    def test_schema_counts(self):
        self.assertEqual(
            {name: len(fields(name)) for name in KEYS},
            {
                "macro": 1,
                "bbob": 24,
                "alchemy": 1,
                "pbo": 2,
                "hpob": 3,
                "boptest": 32,
                "nab": 3,
                "aslib": 1,
                "movielens": 1,
                "m4": 1,
            },
        )

    def test_no_traces_or_nonfinite(self):
        for name in KEYS:
            base = example_summary(name)
            validate(name, base)
            key = next(iter(base))
            for extra in ({"steps": 2}, {key: True}, {key: None}, {key: float("nan")}, {key: math.inf}):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    validate(name, {**base, **extra})

    def test_nab_thresholds_private(self):
        values = dict.fromkeys(PROFILES, -0.5)
        self.assertEqual(validate("nab", values), values)
        with self.assertRaises(ValueError):
            validate("nab", {**values, "threshold": 0.5})

    def test_bbob_rounding_numeric_steps_empty_hits(self):
        targets, curves = grid()
        actual = terminal_hits(targets, curves)
        self.assertEqual(len(actual), 24)
        self.assertEqual(list(actual.values()), [0.5] * 4 + [0] * 20)

    def test_bbob_partial_or_extra(self):
        rows, curves = grid()
        for data in (rows[1:], rows + [rows[0]], rows[:-1] + [rows[0]]):
            with self.assertRaises(ValueError):
                terminal_hits(data, curves)

    def test_bbob_wrong_stage(self):
        rows, _ = grid()
        rows[10]["part"] = "fit"
        with self.assertRaises(ValueError):
            terminal_hits(rows)

    def test_bbob_curve_vs_rows(self):
        rows, curves = grid()
        curves[0]["cumulative_hits"]["100"] = 49
        with self.assertRaises(ValueError):
            terminal_hits(rows, curves)

    def test_bbob_nesting_and_nonintegral_rates(self):
        for val in (0.25, 0.12345):
            fields = example_summary("bbob")
            # Use a tight target explicitly. Easier targets all have zero hits.
            fields["d40_hit_1em08"] = val
            with self.assertRaises(ValueError):
                validate("bbob", fields)

    def test_macro_includes_all_seeds(self):
        scores = {key: int(key.endswith("/2")) for key in dev_ids("macro")}
        self.assertEqual(aggregate("macro", scores), {"composite": 0.5})
        scores.pop(next(iter(scores)))
        with self.assertRaises(ValueError):
            aggregate("macro", scores)

    def test_pbo_target_lengths_only(self):
        data = {key: 0 for key in dev_ids("pbo")}
        for key in data:
            if "/n625/" not in key:
                data[key] = 100000
        self.assertEqual(aggregate("pbo", data), {"n64_hit": 1.0, "n625_hit": 0.0})
        data.pop(next(k for k in data if "/n16/" in k))
        with self.assertRaises(ValueError):
            aggregate("pbo", data)

    def test_boptest_coverage(self):
        fields = aggregate("boptest", kpi_rows())
        self.assertEqual(
            sorted(v for k, v in fields.items() if k.endswith("_count")), [6] * 8 + [15] * 8
        )
        self.assertNotIn("building1_pdih_tot_mean", fields)
        self.assertNotIn("building2_pgas_tot_mean", fields)
        self.assertNotIn("cost_tot", fields)

    def test_no_boptest_imputation(self):
        rows = kpi_rows()
        for row in rows.values():
            for metric, value in row.items():
                if value is None:
                    row[metric] = 0
        with self.assertRaises(ValueError):
            aggregate("boptest", rows)

    def test_hpob_early_and_ties(self):
        starts = {k: list(range(5)) for k in SEEDS}
        table = {"X": [[float(x)] for x in range(105)], "y": [[0.0]] * 6 + [[1.0]] * 99}
        self.assertEqual(list(bounds(table, starts)), [(k, False, 2) for k in SEEDS])
        table["y"][0] = [1.0]
        self.assertEqual(list(bounds(table, starts)), [(k, True, 1) for k in SEEDS])
        table["y"] = [[1.0]] * 105
        self.assertEqual(list(bounds(table, starts)), [(k, None, None) for k in SEEDS])

    def test_hpob_undefined_not_zero(self):
        with self.assertRaises(ValueError):
            validate("hpob", {"valid_starts": 455, "spaces": 16, "terminal_regret": 0})

    def test_m4_no_foreign_reference(self):
        self.assertAlmostEqual(score_window([1.0, 3.0], [2.0, 3.0]), 100 / 3)
        for x in ([], [0.0, 1.0], [math.nan]):
            with self.assertRaises(ValueError):
                score_window([1.0], x)
        with self.assertRaises(ValueError):
            score_window([0.0], [0.0])
        with self.assertRaises(ValueError):
            validate("m4", {"smape": 1.0, "owa": 0.0})

    def test_nab_short_stream_no_labels(self):
        from transfer_v2.plan import limits

        key = next(iter(limits("nab", "fit")))
        paths = []

        def raw(path):
            paths.append(path)
            return b"timestamp,value\n2026-01-01,9.2\n"

        with self.assertRaises(ValueError):
            stream(raw, key, "fit", lambda x: 0)
        self.assertEqual(paths, ["data/" + key])

    def test_nab_all_alarm_lower_edge(self):
        class Sweep:
            def scoreDataSet(self, *args):
                return [], None if args[-1] != 1 else SimpleNamespace(score=7)

            def calcSweepScore(self, *args):
                return []

            def calcScoreByThreshold(self, *args):
                return [SimpleNamespace(score=7, threshold=0.5)]

        self.assertEqual(evaluated(Sweep(), ([0, 1], [0.5, 0.7], [], "fixture"), 0.3), (7, True))
        with self.assertRaises(ValueError):
            evaluated(Sweep(), ([0, 1], [0.2, 0.7], [], "fixture"), 0.1)

    def test_lower_edge_uses_native_score_despite_last_bit(self):
        class Sweep:
            binary = -0.05565406052005084

            def scoreDataSet(self, *args):
                return [], None if args[-1] != 1 else SimpleNamespace(score=self.binary)

            def calcSweepScore(self, *args):
                return []

            def calcScoreByThreshold(self, *args):
                return [SimpleNamespace(score=-0.05565406052005062, threshold=1 / 17)]

        sw = Sweep()
        sample = (list(range(16)), [(i + 1) / 17 for i in range(16)], [(5, 8)], "fixture")
        self.assertEqual(evaluated(sw, sample, 0.0), (-0.05565406052005062, True))
        sw.binary = 1.0
        with self.assertRaises(ValueError):
            evaluated(sw, sample, 0.0)

    def test_aslib_includes_timeouts(self):
        scores = dict.fromkeys(dev_ids("aslib"), 0.0)
        scores[next(iter(scores))] = 12000.0
        self.assertEqual(aggregate("aslib", scores), {"mean_par10": 12000 / 351})

    def test_movie_root_of_mean(self):
        scores = dict.fromkeys(dev_ids("movielens"), 0.0)
        scores[next(iter(scores))] = 4.0
        self.assertEqual(aggregate("movielens", scores)["rmse"], math.sqrt(4 / 20000))
