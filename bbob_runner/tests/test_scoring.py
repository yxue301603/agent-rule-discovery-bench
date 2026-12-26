"""Hand-counted synthetic trajectories, including unequal fold sizes and incomplete panels."""

import unittest

from bbob_crossgroup.design import function_of
from bbob_crossgroup.metrics import Result, ert, reduce_case
from bbob_crossgroup.report import _contrasts, _curve, _panels, _scores
from bbob_runner.config import STUDIES


class Scoring(unittest.TestCase):
    def test_unequal_groups_are_weighted_by_case(self):
        for track, spec in STUDIES.items():
            slots = [
                s
                for s in spec.SLOTS
                if s.repeat == 1 and s.client == "codex" and s.unit.dimension == 2
            ]
            models = {s.key: "fixture" for s in slots}
            full = list(_panels(slots, models, spec.SLOTS))[-1]
            base, cases = full
            self.assertEqual((base["scope"], len(cases)), ("all_24", 120))
            left, right = ("H", "P") if track == "same" else ("M1", "M0")
            values = {}
            methods = {}
            for slot, c in cases:
                # Only the four functions in G2 hit all targets, with q=3 on the left.
                for arm in (left, right):
                    success = arm == left and function_of(c) in (6, 7, 8, 9)
                    values[slot, arm, c] = Result(c, 5, ((3 if success else None),) * 51)
                    methods[slot, arm] = ("solver", arm)
            scores = list(_scores([full], values, (left, right)))
            self.assertEqual(scores[0]["targets"], 6120)
            self.assertEqual(scores[0]["hits"], 1020)
            self.assertAlmostEqual(scores[0]["score"], 1 / 6)
            pair = next(_contrasts([full], values, methods, [(left, right)]))
            self.assertAlmostEqual(pair["delta_pp"], 100 / 6)
            self.assertEqual((pair["wins"], pair["ties"], pair["losses"]), (20, 100, 0))
            curve = list(_curve(base, left, [values[s, left, c] for s, c in cases]))
            self.assertEqual([x["evaluations"] for x in curve], [0, 3, 200])
            self.assertEqual(curve[-1]["rate"], curve[-2]["rate"])
            del values[cases[0][0], right, cases[0][1]]
            incomplete = next(_contrasts([full], values, methods, [(left, right)]))
            self.assertEqual(incomplete["paired"], 119)
            self.assertIsNone(incomplete["delta_pp"])
            self.assertIsNone(next(_scores([full], values, [right]))["score"])

    def test_first_crossing_ert_and_valid_zero(self):
        unit = STUDIES["same"].UNITS[0]
        cases = unit.cases("test")

        def result(c, hits):
            observations = [[1, 1001.0]] + ([[2, 1e-10]] if hits else [])
            return reduce_case(
                unit,
                "test",
                {
                    "case": c,
                    "part": "test",
                    "metrics": {
                        "crossings": observations,
                        "calls": 5,
                        "limit": unit.cap,
                        "first_hit": 2 if hits else None,
                    },
                },
            )

        panel = [result(c, i < 2) for i, c in enumerate(cases)]
        self.assertEqual(panel[2].hits, 0)
        self.assertEqual(panel[0].first, (2,) * 51)
        self.assertEqual(ert(panel, 50), (2, 19, 9.5))
        self.assertEqual(ert([result(c, False) for c in cases], 0), (0, 25, "inf"))
        with self.assertRaises(ValueError):
            ert(panel[:-1], 0)
