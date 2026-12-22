"""Confirmed disclosure rules, frozen program binding and empty-hand comparisons."""

import unittest
from dataclasses import replace
from itertools import product

from transfer_review.review import CLIENTS, REPEATS, Scope, sha

from .evidence import Evidence
from .handoff import (
    BOUNDARIES,
    Claim,
    Review,
    check_claims,
    instructions,
    review_inventory,
)
from .handoff_probe import CALLBACK, COMMON, DEPS, probe
from .panel import Panel
from .plan import KEYS, VIEWS
from .prompts import messages
from .rehearse import example
from .scores import pair
from .training import Training


class Rules(unittest.TestCase):
    def setUp(self):
        self.note = Claim("n", "entry_1", "conditions", "prediction", "falsifier", ("entry_2",))
        self.files = {
            "entry_1": b"n conditions; prediction; falsifier",
            "entry_2": b"attachment",
            "entry_3": b"general procedure",
        }
        self.reviews = {
            "entry_1": Review("law", ("ref",), "reviewed", "note", "none", version="fixture"),
            "entry_2": Review("law", ("ref",), "reviewed", "structure", "none", version="fixture"),
            "entry_3": Review(
                "procedure", ("ref",), "reviewed", "procedure", "none", version="fixture"
            ),
        }

    def check(self, task, **change):
        reviews = {**self.reviews, "entry_2": replace(self.reviews["entry_2"], **change)}
        return review_inventory(task, self.files, (self.note,), reviews)

    def test_exact_groups(self):
        self.assertEqual(
            {t: b.kind for t, b in BOUNDARIES.items()},
            {
                "macro": "structure",
                "bbob": "structure",
                "pbo": "structure",
                "alchemy": "dynamics",
                "boptest": "dynamics",
                "nab": "dynamics",
                "hpob": "performance",
                "aslib": "performance",
                "movielens": "refit",
                "m4": "refit",
            },
        )

    def test_boundaries_only_in_training(self):
        for task, (_, phases) in messages().items():
            for stage, content in phases.items():
                self.assertEqual(instructions(task) in content, stage in ("fit", "freeze"))
                self.assertNotIn("符号回归", content)

    def test_each_law_kind_and_fitted_state(self):
        for task, b in BOUNDARIES.items():
            with self.subTest(task=task):
                self.check(task, kind=b.kind)
                if task in ("hpob", "aslib", "alchemy", "boptest", "nab"):
                    self.check(task, kind=b.kind, state="shared")
                else:
                    with self.assertRaises(ValueError):
                        self.check(task, kind=b.kind, state="shared")
                for state in ("instance", "answer", "unknown"):
                    with self.assertRaises(ValueError):
                        self.check(task, kind=b.kind, state=state)
                for kind in {"structure", "dynamics", "performance", "refit", "decision"} - {b.kind}:
                    with self.assertRaises(ValueError):
                        self.check(task, kind=kind)

    def test_no_law_state_or_claim_note_in_procedure(self):
        for key in ("entry_1", "entry_2"):
            copied = {**self.reviews, key: self.reviews["entry_3"]}
            with self.assertRaises(ValueError):
                review_inventory("macro", self.files, (self.note,), copied)
        for task in KEYS:
            for edits in ({"state": "shared"}, {"kind": BOUNDARIES[task].kind}):
                p = replace(self.reviews["entry_3"], **edits)
                with self.assertRaises(ValueError):
                    review_inventory(task, {"entry_3": b"p"}, (), {"entry_3": p})

    def test_text_only_is_valid_everywhere(self):
        for task in KEYS:
            review_inventory(
                task,
                {"entry_1": self.files["entry_1"]},
                (replace(self.note, attachments=()),),
                {"entry_1": self.reviews["entry_1"]},
            )

    def test_unlinked_attachment_and_duplicate_note(self):
        with self.assertRaises(ValueError):
            review_inventory("macro", self.files, (), self.reviews)
        with self.assertRaises(ValueError):
            review_inventory("macro", self.files, (replace(self.note, attachments=()),), self.reviews)
        with self.assertRaises(ValueError):
            check_claims(self.files, (self.note, self.note))
        for changes in (
            {"note": "entry_9"},
            {"falsifier": " "},
            {"condition": "outside note"},
            {"prediction": "only in review"},
            {"condition": "n", "prediction": "n", "falsifier": "n"},
            {"attachments": ("entry_1",)},
            {"attachments": ("entry_7",)},
            {"attachments": ["entry_2"]},
        ):
            with self.assertRaises(ValueError):
                check_claims(self.files, (replace(self.note, **changes),))

    def test_binary_requires_a_readable_note(self):
        self.files["entry_2"] = b"\x00\xff"
        self.check("aslib", kind="performance", state="shared")
        self.files["entry_1"] = b"\x00\xfe"
        with self.assertRaises(ValueError):
            self.check("aslib", kind="performance", state="shared")

    def test_claim_must_be_registered_with_selected_version(self):
        tr = Training(Scope("macro", None, "dsh", "fixture", 1, "dry"), b"prior", COMMON)
        opts = {
            "dependencies": DEPS,
            "changes": "fixture",
            "entries": self.files,
            "self_check": True,
        }
        old = tr.register(CALLBACK, **opts)
        new = tr.register(CALLBACK, **opts, claims=(self.note,))
        reviews = {k: replace(r, basis=(tr.prior,), version=new) for k, r in self.reviews.items()}
        with self.assertRaises(ValueError):
            tr.select(old, "no note registered", reviews=reviews, skipped_dev="skip")
        tr.select(new, "with note", reviews=reviews, skipped_dev="skip")
        where = tr.audit()["disclosure"]["claims"][0]
        self.assertEqual(where["note"], "entry_1")
        self.assertEqual(set(dict(tr.project()["R"].entries)), {"entry_1", "entry_2"})
        self.assertEqual(set(dict(tr.project()["P"].entries)), {"entry_3"})

    def test_link_inherited_claim_to_version_and_visible_file(self):
        tr = example("hpob", "claude", 1, COMMON)
        opts = {"origin": "fixture", "target": "synthetic", "error": "absolute"}
        for view in ("P", "A"):
            with self.assertRaises(ValueError):
                Evidence.inherited(tr, view, "toy", **opts)
        with self.assertRaises(ValueError):
            Evidence.inherited(tr, "H", "elsewhere", **opts)
        for view in ("R", "H"):
            result = Evidence.inherited(tr, view, "toy", **opts).report()
            header = result["header"]
            self.assertEqual(header["version"], tr.audit()["selected"])
            self.assertEqual(set(header["handoff"]["files"]), {"entry_2"})
            self.assertEqual(set(header["handoff"]["basis"]["entry_2"].values()), {"fit"})
            self.assertTrue(header["handoff"]["origin_is_reviewer_judgment"])
            self.assertEqual(result["changed_with_checked_prediction"], 0)

    def test_review_for_an_older_version_cannot_release_a_revision(self):
        tr = Training(Scope("m4", None, "dsh", "fixture", 1, "dry"), b"prior", COMMON)
        opts = {"dependencies": DEPS, "changes": "version", "self_check": True, "claims": (self.note,)}
        first = tr.register(CALLBACK, entries=self.files, **opts)
        reviews = {k: replace(r, basis=(tr.prior,), version=first) for k, r in self.reviews.items()}
        reviews["entry_2"] = replace(reviews["entry_2"], kind="refit")
        for change in ({"entry_1": self.files["entry_1"] + b" edited"}, {"entry_2": b"weights"}):
            revised = tr.register(CALLBACK, entries={**self.files, **change}, **opts)
            with self.assertRaisesRegex(ValueError, "another registered version"):
                tr.select(revised, "stale review", reviews=reviews, skipped_dev="skip")
        tr.select(first, "original", reviews=reviews, skipped_dev="skip")
        self.assertEqual(dict(tr.project()["R"].entries)["entry_2"], b"attachment")
        ledger = Evidence.inherited(tr, "R", "n", origin="judgment", target="t", error="absolute")
        basis = ledger.report()["header"]["handoff"]["basis"]
        self.assertEqual(basis["entry_2"], {tr.prior: "prior"})

    def test_empty_or_inseparable_not_inherited(self):
        for mode in ("empty", "dependency", "abort"):
            tr = example("m4", "dsh", 1, COMMON, mode=mode)
            with self.assertRaises(ValueError):
                Evidence.inherited(tr, "R", "toy", origin="example", target="t", error="absolute")


class Packaging(unittest.TestCase):
    def test_same_inputs_from_different_versions_keep_distinct_frozen_ids(self):
        ids = []
        handoffs = []
        for count in (1, 2):
            tr = Training(Scope("bbob", None, "dsh", "synthetic", 1, "unit"), b"prior", COMMON)
            for _ in range(count):
                version = tr.register(
                    CALLBACK, dependencies=DEPS, changes="fixture", entries={}, self_check=True
                )
            tr.select(version, "version", reviews={}, skipped_dev="none")
            panel = Panel("bbob", public_text=COMMON, protocol=b"fixture")
            panel.attach(tr, access=b"same", panel=b"fixed", order=b"fixed", view_order=VIEWS)
            slot = ("dsh", 1)
            ids.append(
                panel.freeze(slot, "H", program=CALLBACK, dependencies=DEPS, visible=tr.project()["H"])
            )
            handoffs.append(panel.units[slot]["programs"]["H"]["handoff"])
        self.assertEqual(handoffs[0], handoffs[1])
        self.assertNotEqual(ids[0], ids[1])

    def test_compile_without_running(self):
        result = probe()
        self.assertEqual(result["workers"], 0)
        self.assertEqual(set(result["tasks"]), set(KEYS))
        for entry in result["tasks"].values():
            views = entry["views"]
            self.assertEqual(views["A"]["files"], {})
            self.assertEqual(views["H"]["files"], views["P"]["files"] | views["R"]["files"])
            self.assertFalse(views["P"]["files"].keys() & views["R"]["files"].keys())

    def test_frozen_runtime_and_empty_handoff_denominator(self):
        panel = Panel("m4", public_text=COMMON, protocol=b"fixture")
        receipts = {}
        key = {"unit": "synthetic", "metric": "owa", "direction": "lower"}
        for slot in product(CLIENTS, REPEATS):
            tr = example("m4", *slot, COMMON, mode="empty")
            panel.attach(tr, access=b"same", panel=b"fixtures", order=b"fixed", view_order=VIEWS)
            receipts[slot] = {}
            for arm, view in tr.project().items():
                args = {"program": CALLBACK, "dependencies": DEPS, "visible": view}
                frozen = panel.freeze(slot, arm, **args)
                self.assertEqual(
                    sha(panel.bundle(slot, arm, **args)),
                    panel.units[slot]["programs"][arm]["package"],
                )
                receipts[slot][arm] = {
                    **key,
                    "frozen_id": frozen,
                    "panel": sha(b"fixtures"),
                    "score": 1,
                }
            for kwargs in (
                {"program": b"new"},
                {"dependencies": b"other"},
                {"visible": tr.project()["A"]},
            ):
                with self.assertRaises(ValueError):
                    panel.bundle(slot, "H", **{**args, **kwargs})
        panel.seal()
        rows = [panel.score_row(s, results=r, **key) for s, r in receipts.items()]
        for report in pair(rows):
            comparison = report["summary"]["H-P"]
            self.assertEqual(comparison["finite"]["count"], 3)
            self.assertEqual(comparison["different_materials_only"]["count"], 0)
        with self.assertRaises(ValueError):
            pair([{**r, "inputs": r["frozen_ids"]} for r in rows])
        wrong = {**receipts[slot], "P": receipts[slot]["H"]}
        with self.assertRaises(ValueError):
            panel.score_row(slot, results=wrong, **key)
        for edits in ({"metric": "smape"}, {"unit": "other"}, {"direction": "higher"}):
            with self.assertRaises(ValueError):
                panel.score_row(slot, results=receipts[slot], **{**key, **edits})
