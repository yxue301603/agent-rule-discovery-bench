"""Check approval, true CLI parser boundaries and the public schedule without making requests."""

import csv
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from bbob_runner.cli import dispatch, parser
from bbob_runner.config import STUDIES, validate
from bbob_runner.materials import workspace
from bbob_runner.session import initial
from bbob_runner.store import Blobs, Invalid, Stop, load
from bbob_runner.tasks import card, question

from .support import Scripted, ToyEngine, ToySolver, config, setup


class Binding(unittest.TestCase):
    def test_unused_routes_cannot_store_credentials(self):
        cfg = config("same")
        cfg["clients"]["claude"]["token"] = "forbidden-field"
        with self.assertRaises(Stop):
            validate("same", cfg)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_rosters_and_prompts(self):
        for track, expected in (("same", 1296), ("cross", 270)):
            out = self.root / track
            app = parser(track)
            dispatch(track, app.parse_args(["plan", "--out", str(out)]))
            with (out / "train.csv").open(encoding="utf-8-sig") as source:
                names = [r["slot"] for r in csv.DictReader(source)]
            self.assertEqual(names, list(STUDIES[track].BY_SLOT))
            cfg = config(track, clients=("claude", "codex", "dsh"))
            self.assertEqual(len(validate(track, {**cfg, "slots": "all"})), expected)
            self.assertEqual(len(names), expected)
            with (out / "test.csv").open(encoding="utf-8-sig") as source:
                self.assertEqual(sum(1 for r in csv.DictReader(source)), 19440)
            for stage, title in (("prior", "before"), ("fit", "explore"), ("test", "solve")):
                self.assertEqual((out / "tools" / (title + ".txt")).read_text(), card(track, stage))
                for d in STUDIES[track].DIMS:
                    displayed = (out / "prompts" / f"d{d:02d}" / (title + ".txt")).read_text()
                    self.assertEqual(displayed, question(track, stage, d))
                    self.assertFalse(
                        any(
                            p in displayed for p in ("f01", "i106", "G1", "M1", "H/R/P", "符号回归")
                        )
                    )

    def test_alias_order_reproducible(self):
        cfg = config("cross", clients=("claude", "codex", "dsh"))
        a = setup(self.root / "a", "cross", cfg)
        b = setup(self.root / "b", "cross", cfg)
        orders = [initial(r, s, "train", {})["aliases"] for r in [a, b] for s in r.slots]
        self.assertTrue(all(order == orders[0] for order in orders))
        self.assertNotEqual(a.identity, b.identity)

    def test_no_file_escape_or_history_replacement(self):
        b = Blobs(self.root)
        for name in (
            "../path",
            "/tmp/item",
            "dir/../item",
            "dialog/1.json",
            "Observations/t1.jsonl",
            "",
        ):
            with self.assertRaises(Invalid):
                workspace(b, {}, {name: "test"})
        with self.assertRaises(Invalid):
            workspace(b, {}, {"a": "x", "A/b": "collision"})
        with self.assertRaises(Invalid):
            workspace(b, {}, {"bad": {"base64": "!"}})

    def test_mocked_dispatch_allows_exactly_one_start(self):
        for track in STUDIES:
            expected = setup(self.root, track)
            app = parser(track)
            args = [
                "--root",
                str(expected.root),
                "--cache",
                str(expected.cache),
                "--approve",
                expected.identity,
                "--key-file",
                str(self.root / "not-a-real-key"),
            ]
            # Replace every external dependency. The key file does not exist.
            with ExitStack() as stack:
                for target, value in (
                    ("inspect", lambda _: {"synthetic": True}),
                    ("read_key", lambda _: "mock"),
                    ("Native", ToyEngine),
                    ("Solver", lambda *args: ToySolver()),
                    ("Client", lambda run, *args: Scripted(run)),
                ):
                    stack.enter_context(patch("bbob_runner.campaign." + target, value))
                stack.enter_context(patch.object(ToyEngine, "close", lambda _: None, create=True))
                stack.enter_context(
                    patch(
                        "bbob_runner.gateway.http.client.HTTPSConnection",
                        side_effect=AssertionError("No transport"),
                    )
                )
                with self.assertRaises(Stop):
                    dispatch(track, app.parse_args(["resume", *args]))
                result = dispatch(track, app.parse_args(["run", *args]))
                self.assertTrue(result["complete"])
                self.assertEqual(result["requests_this_run"], 0)
                for cmd in ("run", "resume"):
                    with self.assertRaises(Stop):
                        dispatch(track, app.parse_args([cmd, *args]))
                self.assertFalse((self.root / "not-a-real-key").exists())

    def test_prepared_config_has_no_credentials_or_active_defaults(self):
        for track in STUDIES:
            p = self.root / f"{track}.json"
            dispatch(track, parser(track).parse_args(["template", "--out", str(p)]))
            data = load(p)
            self.assertEqual(set(data["clients"]), {"claude", "codex", "dsh"})
            self.assertTrue(
                all(v is None for name, v in data.items() if name not in {"protocol", "clients"})
            )
            self.assertTrue(all(v is None for c in data["clients"].values() for v in c.values()))
            self.assertNotIn("key", p.read_text().lower())
