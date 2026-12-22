"""Dry-panel and native metric denominator tests."""

import unittest
from itertools import product
from unittest.mock import patch

from transfer_review.review import CLIENTS, REPEATS, encode, sha

from .panel import Panel
from .plan import VIEWS
from .rehearse import example
from .scores import difference, ert, leave_one_out, pair, terminal_ecdf


def row(i, cli="codex", values=(1, 2, 3, 4)):
    return {
        "task": "macro",
        "client": cli,
        "model": "fixture",
        "repeat": i,
        "metric": "composite",
        "unit": "circuit mean",
        "direction": "higher",
        "inputs": {v: v for v in VIEWS},
        "panels": dict.fromkeys(VIEWS, "same"),
        "scores": dict(zip(VIEWS, values, strict=True)),
        "missing": {view: "not submitted" for view, v in zip(VIEWS, values, strict=True) if v is None},
    }


class ReportTests(unittest.TestCase):
    def test_cost_of_failure_is_native(self):
        data = [(5, 10, 100), (None, 12, 100)]
        self.assertEqual(ert("pbo", data)["value"], 105)
        self.assertEqual(ert("bbob", data)["value"], 17)
        self.assertEqual(ert("bbob", [(None, 3, 4)])["value"], "inf")
        with self.assertRaises(ValueError):
            ert("bbob", [])
        with self.assertRaises(ValueError):
            ert("pbo", [(8, 3, 10)])

    def test_no_arithmetic_on_infinite_ert(self):
        for a, b, status in [
            ("inf", "inf", "neither_hit"),
            ("inf", 4, "only_right_hit"),
            (2, "inf", "only_left_hit"),
            (2, None, "missing"),
        ]:
            self.assertEqual(
                difference(a, b, direction="lower", metric="ert"), {"delta": None, "status": status}
            )
        with self.assertRaises(ValueError):
            difference("inf", 0, direction="higher", metric="hpwl")

    def test_native_ecdf(self):
        self.assertEqual(terminal_ecdf([[1] * 51] * 24), 0.2)
        with self.assertRaises(ValueError):
            terminal_ecdf([[2] * 4] * 24)

    def test_no_pooling(self):
        groups = pair([row(i, c) for c, i in product(CLIENTS, REPEATS)])
        self.assertEqual(len(groups), 3)
        for group in groups:
            self.assertEqual([r["repeat"] for r in group["repeats"]], [1, 2, 3])
            self.assertEqual(group["summary"]["H-P"]["finite"]["mean"], 2)
            self.assertEqual(group["summary"]["H-A"]["finite"]["mean"], 3)
            self.assertEqual(group["summary"]["R-A"]["finite"]["mean"], 2)
            self.assertEqual(group["summary"]["P-A"]["finite"]["mean"], 1)

    def test_temperature_and_model_id_not_inferred(self):
        for updates in ({"model": ""}, {"client": "other"}, {"repeat": False}, {"direction": "auto"}):
            with self.assertRaises(ValueError):
                pair([{**row(1), **updates}, row(2), row(3)])

    def test_missing_and_true_zero(self):
        data = [row(1, values=(0, 0, 0, 0)), row(2, values=(1, None, 0, 5)), row(3)]
        report = pair(data)[0]
        stats = report["summary"]["H-P"]
        self.assertEqual(stats["finite"]["count"], 2)
        self.assertEqual(stats["finite"]["zero"], 1)
        self.assertEqual(stats["status"]["missing"], 1)
        self.assertEqual(report["summary"]["R-A"]["finite"]["negative"], 1)

    def test_missing_repeat_not_dropped(self):
        with self.assertRaises(ValueError):
            pair([row(1), row(3)])
        with self.assertRaises(ValueError):
            pair([row(1), row(2), row(2)])

    def test_same_package_in_main_table(self):
        data = [row(k) for k in REPEATS]
        data[0]["inputs"]["H"] = "P"
        data[1]["panels"]["H"] = "different"
        stats = pair(data)[0]["summary"]["H-P"]
        self.assertEqual(stats["finite"]["count"], 2)
        self.assertEqual(stats["different_materials_only"]["count"], 1)
        self.assertEqual(stats["status"]["different_panel"], 1)

    def test_lower_is_better(self):
        score = difference(1, 3, direction="lower", metric="rmse")
        self.assertEqual(score, {"delta": 2, "status": "finite"})

    def test_reject_inverted_direction(self):
        for key in ["RMSE", " mean_PAR10 ", "ERT", "sMAPE", "time_rat", "owa", "terminal_regret"]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                difference(2, 1, direction="higher", metric=key)
        for key in ["composite", "ECDF", "reward_low_FN_rate", "mean_return"]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                difference(2, 1, direction="lower", metric=key)
        with self.assertRaises(ValueError):
            pair([{**row(k), "task": "movielens", "metric": "rmse"} for k in REPEATS])

    def test_leave_out_whole_objects(self):
        reduced = leave_one_out(
            {"one": [1, 3], "two": [5, 7]}, lambda d: sum(sum(v) for v in d.values())
        )
        self.assertEqual(reduced, {"one": 12, "two": 4})


def attach(panel, cli, repeat, **kw):
    tr = example(panel.task, cli, repeat, b"common")
    opts = {"access": b"offline", "panel": b"same", "order": bytes([repeat]), "view_order": VIEWS}
    panel.attach(tr, **{**opts, **kw})
    return tr.project()


class PanelTests(unittest.TestCase):
    def setUp(self):
        self.panel = Panel("macro", public_text=b"common", protocol=b"draft")

    def test_all_slots_closed_before_seal(self):
        for slot in product(CLIENTS, REPEATS):
            views = attach(self.panel, *slot)
            for view in VIEWS:
                if slot == ("dsh", 3) and view == "H":
                    continue
                self.panel.freeze(
                    slot, view, program=b"solver", dependencies=b"deps", visible=views[view]
                )
        with self.assertRaises(ValueError):
            self.panel.seal()
        self.panel.absent(("dsh", 3), "H", "interrupted")
        sealed = self.panel.seal()
        self.assertEqual(sum(len(x["programs"]) for x in sealed["record"]["units"]), 36)
        self.assertFalse(sealed["launch_enabled"])

    def test_no_replacements_or_wrong_files(self):
        slot = ("claude", 1)
        views = attach(self.panel, *slot)
        with self.assertRaises(ValueError):
            self.panel.freeze(slot, "A", program=b"solver", dependencies=b"deps", visible=views["R"])
        self.panel.freeze(slot, "A", program=b"solver", dependencies=b"deps", visible=views["A"])
        with self.assertRaises(ValueError):
            self.panel.absent(slot, "A", "replace")

    def test_same_protocol_across_repeats(self):
        attach(self.panel, "claude", 1)
        with self.assertRaises(ValueError):
            attach(self.panel, "claude", 2, access=b"other")
        with self.assertRaises(ValueError):
            attach(self.panel, "codex", 1, order=b"other")
        with self.assertRaises(ValueError):
            attach(self.panel, "dsh", 1, view_order="AAAA")

    def test_training_failure_still_allows_a(self):
        tr = example("macro", "dsh", 2, b"common", mode="abort")
        self.panel.attach(tr, access=b"isolated", panel=b"fixed", order=b"order", view_order=VIEWS)
        slot = ("dsh", 2)
        self.panel.freeze(
            slot, "A", program=b"answer", dependencies=b"stdlib", visible=tr.project()["A"]
        )
        self.assertEqual(self.panel.units[slot]["programs"]["R"]["status"], "unavailable")

    def test_nab_needs_independent_calibration(self):
        panel = Panel("nab", public_text=b"common", protocol=b"draft")
        for slot in product(CLIENTS, REPEATS):
            views = attach(panel, *slot)
            for view in VIEWS:
                panel.freeze(slot, view, program=b"fixed", dependencies=b"deps", visible=views[view])
        with self.assertRaises(ValueError):
            panel.seal()
        with self.assertRaises(ValueError):
            panel.calibrate(("codex", 2), "A", data=None, dev_predictions={}, frozen_id="wrong")

    def test_calibration_bound_to_independent_frozen_submission(self):
        panel = Panel("nab", public_text=b"common", protocol=b"draft")
        slot = ("claude", 1)
        views = attach(panel, *slot)
        ids = {
            v: panel.freeze(slot, v, program=b"fixed", dependencies=b"deps", visible=views[v])
            for v in VIEWS
        }
        self.assertEqual(len(set(ids.values())), 4)
        vectors = {"dev": [0.5, 0.5]}
        with patch(
            "transfer_v2.nab.calibrate", return_value=({"vectors_sha256": sha(encode(vectors))}, {})
        ) as run:
            with self.assertRaises(ValueError):
                panel.calibrate(slot, "H", data=None, dev_predictions=vectors, frozen_id=ids["A"])
            run.assert_not_called()
            for v in ("A", "H"):
                panel.calibrate(slot, v, data=None, dev_predictions=vectors, frozen_id=ids[v])
                with self.assertRaises(ValueError):
                    panel.calibrate(slot, v, data=None, dev_predictions=vectors, frozen_id=ids[v])
        panel.units[slot]["programs"]["H"].clear()
        self.assertEqual(panel.units[slot]["programs"]["H"]["calibration"]["frozen_id"], ids["H"])
