"""Only local reply objects are constructed. No sockets or secrets."""

import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from bbob_runner.campaign import live
from bbob_runner.config import ROUTES
from bbob_runner.containers import Deadline
from bbob_runner.gateway import Budget, Gateway, Ledger, summary
from bbob_runner.store import Failed, Stop, load, pack, write

from .support import setup
from .transport import LABELS, fixture


class Accounting(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.run = setup(self.root, "same")
        self.slot = self.run.slots[0]
        self.ledger = Ledger(self.run)
        self.addCleanup(self.ledger.close)
        self.context = {"turn_id": "train/1", "stage": "prior", "session": "train"}
        self.configured = self.run.model(self.slot)
        self.event = {
            "body": {"model": self.configured, "stream": True},
            "path": ROUTES[self.slot.client],
        }
        self.gateway = Gateway(self.run, self.ledger, "local-fixture-only", Deadline(12))
        client = patch("bbob_runner.gateway.http.client.HTTPSConnection")
        self.mock = client.start()
        self.addCleanup(client.stop)
        self.conn = self.mock.return_value
        self.reply = self.conn.getresponse.return_value
        self.reply.status = 200
        self.reply.getheader.return_value = "application/json"
        self.set_cost("¥0.0321")

    def set_cost(self, amount):
        self.reply.read.return_value = pack(
            {
                "model": self.configured,
                "usage": {
                    "prompt_tokens": 120,
                    "completion_tokens": 30,
                    "prompt_cache_hit_tokens": 75,
                    "cost": amount,
                },
            }
        )

    def exchange(self):
        return self.gateway.exchange(self.slot, self.context, self.event)

    def test_paid_and_replay(self):
        self.exchange()
        self.assertEqual(self.ledger.totals(), (Decimal("0.0321"), 0))
        rec = next(self.ledger.rows())
        self.assertEqual(
            (rec["input_uncached"], rec["cache_read"], rec["output_tokens"]), (45, 75, 30)
        )
        self.assertNotIn("local-fixture-only", str(rec))
        self.assertTrue(self.ledger.started(self.slot, "train/1"))
        with self.assertRaises(Failed):
            self.exchange()
        self.assertEqual(self.conn.request.call_count, 1)

    def test_gateway_failure_no_release(self):
        self.reply.status = 503
        self.reply.read.return_value = b"{}"
        with self.assertRaises(Failed):
            self.exchange()
        self.assertEqual(self.ledger.totals(), (0, Decimal(2)))
        key = next(self.ledger.rows())["request"]
        self.ledger.reconcile(key, "0.1", "mock-receipt")
        self.assertEqual(self.ledger.totals(), (Decimal("0.1"), 0))
        with self.assertRaises(Stop):
            self.ledger.reconcile(key, "0", "cannot double settle")

    def test_model_change_charged_not_used(self):
        self.reply.read.return_value = pack({"model": "unexpected", "usage": {"cost": "￥0.23"}})
        with self.assertRaises(Failed):
            self.exchange()
        self.assertEqual(self.ledger.totals(), (Decimal("0.23"), 0))

    def test_unconfirmed_timeout_keeps_hold(self):
        self.conn.getresponse.side_effect = TimeoutError
        with self.assertRaises(Failed):
            self.exchange()
        self.assertEqual(self.ledger.totals(), (0, 2))
        self.assertEqual(next(self.ledger.rows())["status"], "TimeoutError")

    def test_shared_budget_prevents_dispatched_excess(self):
        other = setup(self.root, "cross")
        l2 = Ledger(other)
        self.addCleanup(l2.close)
        l2.reserve("first", "9.50", {"slot": "other", "turn_id": "train/1"})
        with self.assertRaises(Budget):
            self.exchange()
        self.assertFalse(self.conn.request.called)
        self.assertEqual(self.ledger.totals(), (0, Decimal("9.50")))
        l2.reconcile("first", "1.5", "mock")
        Gateway(self.run, self.ledger, "local-fixture-only", Deadline(12)).exchange(
            self.slot, self.context, self.event
        )
        self.assertEqual(l2.totals(), (Decimal("1.5321"), 0))

    def test_no_unpriced_numeric_fee_or_unannounced_route(self):
        self.event["path"] = "/invalid"
        with self.assertRaises(Failed):
            self.exchange()
        self.assertFalse(self.conn.request.called)
        self.event["path"] = ROUTES[self.slot.client]
        self.set_cost(0.01)
        self.exchange()
        self.assertEqual(self.ledger.totals(), (0, 2))

    def test_above_reserve_stops(self):
        self.set_cost("¥3.2")
        with self.assertRaises(Stop):
            self.exchange()
        self.assertEqual(self.ledger.totals(), (Decimal("3.2"), 0))

    def test_all_three_sse_formats(self):
        for c, name in LABELS.items():
            _mime, raw = fixture(c, name, "test")
            record = summary(c, raw)
            self.assertEqual(record["models"], [name])
            self.assertEqual((record["input_uncached"], record["output_tokens"]), (11, 7))

    def test_live_gate_never_reads_key_if_unapproved(self):
        with patch("bbob_runner.campaign.read_key") as secret:
            with self.assertRaises(Stop):
                live("same", self.run.root, self.run.cache, "wrong", self.root / "absent", False)
            self.assertFalse(secret.called)
            p = self.run.root / "run.json"
            bad = load(p)
            bad["config"]["api_limit_cny"] = "100000"
            write(p, bad, replace=True)
            with self.assertRaises(Stop):
                live(
                    "same",
                    self.run.root,
                    self.run.cache,
                    self.run.identity,
                    self.root / "absent",
                    False,
                )
            self.assertFalse(secret.called)

    def test_key_cannot_be_mounted_or_archived(self):
        with patch("bbob_runner.campaign.read_key") as read:
            for path in (
                self.run.root,
                self.run.cache / "clients-linux/node_modules",
                self.run.cache / "policy-linux/deps",
            ):
                with self.assertRaisesRegex(Stop, "container mounts"):
                    live(
                        "same",
                        self.run.root,
                        self.run.cache,
                        self.run.identity,
                        path / "absent",
                        False,
                    )
            self.assertFalse(read.called)
