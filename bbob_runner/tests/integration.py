"""Full Docker/CLI turn paths on synthetic inputs only. Run explicitly, separately from unit tests."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from bbob_runner.config import ROUTES
from bbob_runner.containers import Client, Deadline, Solver
from bbob_runner.evidence import exports
from bbob_runner.gateway import Gateway
from bbob_runner.store import load, pack

from .support import Scripted, config, driver, script, setup
from .transport import CACHE, LABELS, fixture


class LocalReplies:
    def __init__(self, run):
        self.answers = Scripted(run, script(run.track, dev=1))
        self.events = []

    def exchange(self, slot, context, event):
        cli = slot.client
        assert event["path"] == ROUTES[cli]
        assert event["body"]["model"] == LABELS[cli]
        assert event["body"]["stream"]
        assert slot.key.encode() not in pack(event["body"])
        idx = slot.key, context["turn_id"]
        assert idx not in self.events
        self.events.append(idx)
        mime, body = fixture(cli, LABELS[cli], pack(self.answers.answer(context)).decode())
        # Local fixtures only. The HTTPS constructor is replaced before entering the real handler.
        conn = MagicMock()
        reply = conn.getresponse.return_value
        reply.status = 200
        reply.read.return_value = body.replace(b'"usage":{', '"usage":{"cost":"¥0",'.encode())
        reply.getheader.side_effect = lambda k: mime if k == "Content-Type" else None
        with patch("bbob_runner.gateway.http.client.HTTPSConnection", return_value=conn):
            return self.parser.exchange(slot, context, event)


class OfflineIntegration(unittest.TestCase):
    def exercise(self, track):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            run = setup(base, track, config(track, clients=tuple(ROUTES)), CACHE)
            gateway = LocalReplies(run)
            clock = Deadline(900)
            with driver(run, Client(run, gateway, clock), Solver(run, clock)) as ctl:
                gateway.parser = Gateway(run, ctl.ledger, "local-provider-only", clock)
                ctl.execute()
                self.assertEqual(len(gateway.events), 3 * (6 + 3))
                self.assertEqual(len(list(ctl.ledger.rows())), len(gateway.events))
                self.assertEqual(ctl.ledger.totals(), (0, 0))
                for slot in run.slots:
                    folder = run.folder(slot)
                    state = load(folder / "train" / "state.json")["state"]
                    self.assertEqual(
                        (state["selected"], state["dev"], sum(state["used"].values())), ("v1", 1, 3)
                    )
                    self.assertTrue(
                        all(
                            "submission" in p
                            for p in load(folder / "registration.json")["plans"].values()
                        )
                    )
                expected = sum(len(s.unit.cases("test")) * 3 for s in run.slots)
                with patch("bbob_runner.audit.crossings", return_value=[[1, 20.0]]):
                    self.assertEqual(exports(run, base / "evidence")["rows_scored"], expected)

    def test_same(self):
        self.exercise("same")

    def test_cross(self):
        self.exercise("cross")
