"""Budget, chronology, handoff and independent-slot regression tests."""

import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from transfer_review.review import Scope, sha

from .handoff import Claim
from .plan import limits
from .rehearse import DEPENDENCIES, REQUEST, SOURCE, example
from .training import Review, Training, View


class TrainingTests(unittest.TestCase):
    def setUp(self):
        self.tr = Training(Scope("macro", None, "dsh", "fixture", 2, "example"), b"prior", b"same")
        self.key = next(iter(limits("macro", "fit")))
        self.files = {"entry_1": b"setup", "entry_2": b"on input expect response unless flat"}
        self.claim = Claim("s", "entry_2", "on input", "expect response", "unless flat")
        self.reviews = {
            "entry_1": Review(
                "procedure",
                (self.tr.prior,),
                "inspected1",
                "procedure",
                "none",
                version="unreviewed",
            ),
            "entry_2": Review(
                "law", (self.tr.prior,), "inspected2", "note", "none", version="unreviewed"
            ),
        }

    def version(self, passed=True):
        v = self.tr.register(
            SOURCE,
            dependencies=DEPENDENCIES,
            changes="description",
            entries=self.files,
            claims=(self.claim,),
            self_check=passed,
        )
        self.reviews = {k: replace(r, version=v) for k, r in self.reviews.items()}
        return v

    def receipt(self, token, version, value, *, program=SOURCE, deps=DEPENDENCIES):
        return self.tr.receipt(
            token,
            {"composite": value},
            version=version,
            program_sha256=sha(program),
            dependencies_sha256=sha(deps),
        )

    def test_one_ledger_across_dev(self):
        self.tr.fit(self.key, 56, b"before")
        v = self.version()
        token = self.tr.request(v, **REQUEST)
        self.receipt(token, v, 0.0)
        self.tr.fit(self.key, 144, b"after")
        with self.assertRaises(ValueError):
            self.tr.fit(self.key, 1, b"excess")
        self.assertEqual(self.tr.used[self.key], 200)

    def test_fit_rejects_other_splits(self):
        for k in (next(iter(limits("macro", "dev"))), "never", ""):
            with self.subTest(k=k), self.assertRaises(ValueError):
                self.tr.fit(k, 1, b"record")

    def test_no_budget_transfer_or_invalid_count(self):
        for n in (0, -1, True, 1.0, 201):
            with self.subTest(n=n), self.assertRaises(ValueError):
                self.tr.fit(self.key, n, b"record")
        self.assertFalse(self.tr.used)

    def test_finished_start_cannot_be_reopened(self):
        self.tr.fit(self.key, 10, b"stopped", finished=True)
        with self.assertRaises(ValueError):
            self.tr.fit(self.key, 2, b"again")

    def test_table_and_interaction_cannot_be_swapped(self):
        with self.assertRaises(ValueError):
            self.tr.table(b"history")
        tab = Training(Scope("aslib", 1, "dsh", "fixture", 1, "u"), b"prior", b"same")
        tab.table(b"same")
        tab.table(b"same")
        with self.assertRaises(ValueError):
            tab.fit("entry", 1, b"overflow")

    def test_pre_registration(self):
        v = self.version()
        for key in REQUEST:
            with self.subTest(k=key), self.assertRaises(ValueError):
                self.tr.request(v, **{**REQUEST, key: " "})
        self.assertFalse(self.tr.submitted)

    def test_wrong_program_or_dependencies_do_not_clear_pending(self):
        v = self.version()
        token = self.tr.request(v, **REQUEST)
        for opts in ({"program": b"other"}, {"deps": b"other"}):
            with self.assertRaises(ValueError):
                self.receipt(token, v, 1, **opts)
        with self.assertRaises(ValueError):
            self.receipt("other", v, 1)
        self.receipt(token, v, 1)
        with self.assertRaises(ValueError):
            self.receipt(token, v, 1)

    def test_stale_version(self):
        first = self.version()
        other = self.version()
        req = self.tr.request(first, **REQUEST)
        with self.assertRaises(ValueError):
            self.receipt(req, other, 0.5)
        self.assertEqual(self.tr.pending, (req, first))

    def test_cannot_interleave_pending(self):
        v = self.version()
        self.tr.request(v, **REQUEST)
        for action in (
            lambda: self.tr.fit(self.key, 2, b"same"),
            self.version,
            lambda: self.tr.request(v, **REQUEST),
            lambda: self.tr.abort("pending"),
            lambda: self.tr.select(v, "pending", reviews=self.reviews),
        ):
            with self.assertRaises(ValueError):
                action()

    def test_two_failures_use_both_slots(self):
        v = self.version()
        for _ in range(2):
            tok = self.tr.request(v, **REQUEST)
            self.assertEqual(self.tr.failed(tok, b"sensitive traceback"), {"status": "failed"})
        with self.assertRaises(ValueError):
            self.tr.request(v, **REQUEST)
        self.tr.select(v, "prior self-check", reviews=self.reviews)
        audit = self.tr.audit()
        self.assertFalse(audit["selected_dev_completed"])
        self.assertEqual(audit["dev_charged"], 2)

    def test_zero_dev(self):
        v = self.version()
        with self.assertRaises(ValueError):
            self.tr.select(v, "selected", reviews=self.reviews)
        self.tr.select(v, "unchanged", reviews=self.reviews, skipped_dev="no claim to validate")
        self.assertEqual(self.tr.audit()["dev_skipped_reason"], "no claim to validate")
        with self.assertRaises(ValueError):
            self.tr.fit(self.key, 1, b"late")

    def test_no_automatic_best_of(self):
        a = self.version()
        first = self.reviews
        self.receipt(self.tr.request(a, **REQUEST), a, 0.1)
        b = self.version()
        self.receipt(self.tr.request(b, **REQUEST), b, 0.9)
        self.tr.select(a, "explicit first", reviews=first)
        self.assertEqual(self.tr.audit()["selected"], a)
        with self.assertRaises(ValueError):
            self.tr.select(b, "change mind", reviews=self.reviews)

    def test_no_later_evidence(self):
        v = self.version()
        event, _ = self.receipt(self.tr.request(v, **REQUEST), v, 0.1)
        self.reviews["entry_2"] = replace(self.reviews["entry_2"], basis=(event,))
        with self.assertRaises(ValueError):
            self.tr.select(v, "excluded", reviews=self.reviews)

    def test_interface_check(self):
        v = self.version(False)
        with self.assertRaises(ValueError):
            self.tr.select(v, "bad code", reviews=self.reviews, skipped_dev="skip")

    def test_immutable_inventory_and_private_review(self):
        self.files["entry_3"] = b"\x00\xff\xe0"
        self.claim = replace(self.claim, attachments=("entry_3",))
        self.reviews["entry_3"] = replace(self.reviews["entry_2"], kind="structure")
        v = self.version()
        self.files.clear()
        self.tr.select(v, "chosen", reviews=self.reviews, skipped_dev="skip")
        views = self.tr.project()
        self.assertEqual(views["A"].entries, ())
        self.assertEqual(dict(views["R"].entries)["entry_3"], b"\x00\xff\xe0")
        self.assertEqual(views["H"].entries, views["P"].entries + views["R"].entries)
        self.assertEqual({w.prompt for w in views.values()}, {b"same"})
        report = self.tr.audit()
        report["host_records"].clear()
        self.assertTrue(self.tr.audit()["host_records"])
        self.assertEqual(report["material_reviews"][1]["reviewer_record"], "inspected2")
        self.assertNotIn("content", report["material_reviews"][1])

    def test_review_cannot_hide_a_file(self):
        v = self.version()
        del self.reviews["entry_2"]
        with self.assertRaises(ValueError):
            self.tr.select(v, "lost file", reviews=self.reviews, skipped_dev="skip")

    def test_malformed_dependency(self):
        v = self.version()
        self.reviews["entry_2"] = replace(self.reviews["entry_2"], needs=("entry_9",))
        with self.assertRaises(ValueError):
            self.tr.select(v, "orphan", reviews=self.reviews, skipped_dev="skip")

    def test_blocked_view_only(self):
        tr = example("macro", "codex", 1, b"same", mode="dependency")
        self.assertEqual(set(tr.project()), {"A", "P", "H"})
        self.assertEqual(tr.audit()["unavailable"], {"R": "unsatisfied_dependency"})

    def test_empty_law_preserves_both_views(self):
        tr = example("bbob", "dsh", 1, b"same", mode="empty")
        self.assertTrue(tr.audit()["same_hp"])
        self.assertEqual(tr.project()["R"], tr.project()["A"])

    def test_abort(self):
        self.tr.abort("interrupted")
        self.assertEqual(set(self.tr.project()), {"A"})
        with self.assertRaises(ValueError):
            self.version()

    def test_no_workspace_reuse_or_hidden_files(self):
        view = View(b"same", (("entry_1", b"data"),))
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "work"
            view.write(folder)
            with self.assertRaises(FileExistsError):
                view.write(folder)
            (folder / "materials/.backup").write_bytes(b"copy")
            with self.assertRaises(ValueError):
                view.verify(folder)
            with self.assertRaises(ValueError):
                View(b"same", (("../bad", b"data"),)).write(Path(tmp) / "bad")
