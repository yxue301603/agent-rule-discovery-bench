"""Portable checks that require no datasets, network, Docker or CLI."""

import csv
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from transfer_review.review import sha

from .evidence import Evidence, decision
from .pbo_source import REV, install
from .plan import KEYS, VIEWS, plan, prepare, roster
from .priority import package
from .prompts import prompts
from .rehearse import example, rehearse
from .training import View
from .transport import EXPECTED, cases


class TestReview(unittest.TestCase):
    def test_final_design_does_not_start_or_authorize_a_run(self):
        audit = plan()
        design = audit["confirmed_design"]
        self.assertEqual(design["finalized_on"], "2026-12-22")
        self.assertEqual(audit["status"], "review_only")
        self.assertEqual((audit["model_calls"], audit["test_evaluations"]), (0, 0))
        self.assertEqual(design["clients"], ("claude", "codex", "dsh"))
        self.assertEqual(design["repeats_per_client"], 3)
        self.assertEqual(design["test_folds"], {"aslib": 1, "movielens": "u1"})
        self.assertEqual(set(design["tasks"]), set(audit["workloads"]))
        self.assertEqual((design["views"], design["primary"]), (("A", "P", "R", "H"), ["H", "P"]))
        self.assertEqual(design["fit"]["trainers_per_unit"], 1)
        self.assertEqual(design["fit"]["budgets_per_interactive_start"], 1)
        self.assertFalse(design["fit"]["transfer_unused_queries"])
        self.assertTrue(design["fit"]["serial"] and design["fit"]["allow_reread"])
        dev = design["dev"]
        self.assertEqual((dev["minimum"], dev["maximum_per_training"]), (0, 2))
        self.assertTrue(dev["charge_on_acceptance"] and dev["complete_split"])
        test = design["test"]
        self.assertTrue(test["freeze_before_test"] and test["pair_starts_before_ordering"])
        self.assertFalse(test["online_model_calls"])
        self.assertEqual(test["programs_per_view"], 1)
        self.assertEqual(test["nab_dev_calibrations_per_program"], 1)
        self.assertEqual(test["pbo_unresolved_version_or_scale"], "defer_entire_task")
        self.assertEqual(test["boptest"], "same_version_per_building_per_kpi")
        units = sum(row["task"] != "pbo" for row in roster())
        self.assertEqual(
            (units, units * dev["maximum_per_training"], units * len(VIEWS)), (81, 162, 324)
        )

    def test_roster(self):
        rows = list(roster())
        self.assertEqual(len({(r["task"], r["client"], r["repeat"]) for r in rows}), 90)
        self.assertEqual(sum(r["outer"] == 1 for r in rows), 18)
        self.assertTrue(all(r["model"] is None and r["status"] == "review_only" for r in rows))

    def test_budget(self):
        proposal = plan()
        self.assertEqual(proposal["max_dev_submissions"], 180)
        self.assertEqual(proposal["max_test_programs"], 360)
        self.assertEqual(proposal["primary"], ["H", "P"])
        counts = proposal["workloads"]
        self.assertEqual(counts["macro"]["fit_all"], 18000)
        self.assertEqual(counts["bbob"]["test_all"], 34560000)
        self.assertEqual(counts["pbo"]["dev_once"], 298172600)
        self.assertEqual(counts["nab"]["calibration_all"], 2160576)
        self.assertEqual(counts["hpob"]["test_all"], 1409004)
        self.assertEqual(counts["m4"]["fit_once"], 22724330)

    def test_default_does_not_fake_native_sources(self):
        texts = prompts()
        self.assertEqual(len(texts), 48)
        self.assertNotIn("macro/prior", texts)
        self.assertNotIn("macro/solve", texts)
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "export"
            with self.assertRaises(ValueError):
                prepare(None, out)
            self.assertFalse(out.exists())

    def test_forms(self):
        from .forms import write_tables

        with TemporaryDirectory() as base:
            root = Path(base) / "export"
            write_tables(root, plan())
            self.assertEqual(len(list(root.glob("*.csv"))), 9)
            for path in root.glob("*.csv"):
                with path.open(encoding="utf-8-sig", newline="") as handle:
                    lines = list(csv.reader(handle))
                self.assertEqual(len(lines), {"配对登记": 91, "工作量": 11}.get(path.stem, 1))
                self.assertEqual(len({len(row) for row in lines}), 1)
                if path.stem == "配对登记":
                    self.assertEqual(lines[0][2], "首轮范围")
                    self.assertTrue(
                        all(r[5] == "协议已定，未启动" and not any(r[6:]) for r in lines[1:])
                    )

    def test_locked_prompts(self):
        with (
            patch("transfer_v2.prompts.audit_common", return_value="foreign"),
            self.assertRaises(ValueError),
        ):
            prompts(Path("cache"))

    def test_mock_views_topology(self):
        texts = prompts()
        for task in set(KEYS) - {"macro"}:
            exchanges = {phase: ws for phase, ws, _ in cases(task, texts)}
            self.assertEqual(set(exchanges), set(EXPECTED))
            self.assertEqual({exchanges[v].prompt for v in VIEWS}, {texts[task + "/solve"]})
            for view in VIEWS:
                self.assertEqual(len(exchanges[view].entries), len(EXPECTED[view]))

    def test_real_roster_rehearsal(self):
        data = rehearse()
        self.assertEqual(data["views_checked"], 360)
        self.assertEqual(data["model_calls"], 0)
        self.assertEqual(data["test_evaluations"], 0)
        self.assertEqual(len(data["edge_fixtures"]), 10)

    def test_no_host_markers_in_program(self):
        tr = example("bbob", "claude", 1, b"same")
        for v in tr.project().values():
            bundle = package(b"def answer():return 0", v)
            compile(bundle, "offline.py", "exec")
            for hidden in (b"offline-fixture", b"fixture inspection", b"fixture-bbob"):
                self.assertNotIn(hidden, bundle)
        with self.assertRaises(ValueError):
            package(b"stub", View(b"same", (("../escape", b"x"),)))

    def test_invalid_source_archive(self):
        with TemporaryDirectory() as temp:
            for name in (
                "wrong-branch/problem.hpp",
                "IOHexperimenter-" + REV + "/../escape",
                "IOHexperimenter-" + REV + "/other",
            ):
                raw = BytesIO()
                with ZipFile(raw, "w") as z:
                    z.writestr(name, b"bad")
                with self.assertRaises(ValueError):
                    install(Path(temp) / "refs", raw)
                self.assertFalse((Path(temp) / "escape").exists())

    def test_no_live_backend(self):
        from . import plan as planner
        from . import training

        self.assertFalse(hasattr(training.Training, "start_test"))
        self.assertEqual(planner.plan()["status"], "review_only")


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.e = Evidence(
            claim_id="fixture",
            version="before",
            origin="prior",
            target="observed",
            condition="fixture applies",
            falsifier="specified counterexample",
            error="absolute",
            baseline="initial",
        )
        self.ctx = {"history": "a", "candidates": "b", "rng": "c", "action": [1]}

    def test_cannot_infer_use_from_availability(self):
        self.assertEqual(decision(called=False, actual=self.ctx), "not_called")
        self.assertEqual(decision(called=True, actual=self.ctx), "called_only")
        self.assertEqual(decision(called=True, actual=self.ctx, replay=self.ctx), "unchanged")
        alt = {**self.ctx, "action": [2]}
        self.assertEqual(decision(called=True, actual=self.ctx, replay=alt), "changed")
        with self.assertRaises(ValueError):
            decision(called=True, actual=self.ctx, replay={**alt, "rng": "other"})

    def test_records_before_and_after(self):
        token = self.e.before(
            case="fit", step=1, visible=b"prefix", applicable=True, prediction=5, comparison=6
        )
        with self.assertRaises(ValueError):
            self.e.report()
        with self.assertRaises(ValueError):
            self.e.after(
                "other",
                observation=4,
                action_status="called_only",
                code_location="choose",
                counterexample=False,
            )
        self.e.after(
            token,
            observation=4,
            action_status="called_only",
            code_location="choose",
            counterexample=True,
            actual={**self.ctx, "history": sha(b"prefix")},
        )
        token = self.e.before(case="fit", step=2, visible=b"prefix+", applicable=True)
        self.e.after(
            token, observation=9, action_status="not_called", code_location="choose", counterexample=None
        )
        report = self.e.report()
        self.assertEqual((report["applicable"], report["predictions"], report["changed"]), (2, 1, 0))
        self.assertEqual(report["error"], {"n": 1, "mean": 1.0})
        self.assertEqual(report["baseline_error"], {"n": 1, "mean": 2.0})
        self.assertEqual(report["counterexamples"], 1)

    def test_baseline_not_invented(self):
        with self.assertRaises(ValueError):
            self.e.before(case="fit", step=0, visible=b"prefix", applicable=True, prediction=1)
        with self.assertRaises(ValueError):
            self.e.before(
                case="fit", step=0, visible=b"prefix", applicable=False, prediction=1, comparison=3
            )

    def test_claimed_change_requires_replayed_choice(self):
        t = self.e.before(
            case="fit", step=3, visible=b"prefix", applicable=True, prediction=2, comparison=4
        )
        obs = {
            "observation": 2,
            "action_status": "changed",
            "code_location": "select",
            "counterexample": False,
        }
        with self.assertRaises(ValueError):
            self.e.after(t, **obs)
        ctx = {**self.ctx, "history": sha(b"prefix")}
        with self.assertRaises(ValueError):
            self.e.after(t, actual=ctx, replay=ctx, **obs)
        self.e.after(t, actual=ctx, replay={**ctx, "action": [2]}, **obs)
        self.assertEqual(self.e.report()["changed"], 1)

    def test_mathematically_equal_actions(self):
        ctx = {**self.ctx, "action": {"nested": [1, 0]}}
        for alternative, status in [
            ([1.0, -0.0], "unchanged"),
            ([True, 0], "changed"),
            ([1, 1e-15], "changed"),
        ]:
            self.assertEqual(
                decision(called=True, actual=ctx, replay={**ctx, "action": {"nested": alternative}}),
                status,
            )

    def test_inapplicable_claim_cannot_count_as_called_or_counterexample(self):
        opts = {"case": "fit", "step": 5, "visible": b"prefix", "applicable": False}
        t = self.e.before(**opts)
        obs = {"observation": 2, "code_location": "select"}
        with self.assertRaises(ValueError):
            self.e.after(
                t,
                **obs,
                action_status="called_only",
                counterexample=None,
                actual={**self.ctx, "history": sha(b"prefix")},
            )
        with self.assertRaises(ValueError):
            self.e.after(t, **obs, action_status="not_called", counterexample=True)
        self.e.after(t, **obs, action_status="not_called", counterexample=None)
        with self.assertRaises(ValueError):
            self.e.before(**opts)
        t = self.e.before(**{**opts, "step": 6, "applicable": True})
        with self.assertRaises(ValueError):
            self.e.after(t, **obs, action_status="not_called", counterexample=True)

    def test_unresolved_record_not_overwritten(self):
        self.e.before(case="fit", step=1, visible=b"prefix", applicable=False)
        with self.assertRaises(ValueError):
            self.e.before(case="fit", step=2, visible=b"later", applicable=True)
