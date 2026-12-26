"""Host-only gateway, with a persistent reservation for every outbound POST."""

from __future__ import annotations

import http.client
import json
import re
import sqlite3
import ssl
import time
from decimal import Decimal

from .config import ROUTES, money, seconds
from .store import Failed, Stop, must, now, pack, sha


class Budget(Stop):
    pass


def summary(client, raw):
    models, usage, ids = [], {}, []
    for line in raw.splitlines():
        line = line.strip().removeprefix(b"data:").strip()
        if not line.startswith(b"{"):
            continue
        try:
            e = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        if not isinstance(e, dict):
            continue
        for node in (e, e.get("response"), e.get("message")):
            if not isinstance(node, dict):
                continue
            for key, values in (("model", models), ("id", ids)):
                item = node.get(key)
                if (
                    isinstance(item, str)
                    and re.fullmatch(r"[\w./:-]+", item)
                    and item not in values
                ):
                    values.append(item)
            if isinstance(node.get("usage"), dict):
                usage.update(node["usage"])
    match = re.fullmatch(r"\s*[¥￥]\s*([0-9]+(?:\.[0-9]+)?)\s*", str(usage.get("cost", "")))
    # Numeric or dollar-denominated fields are not confirmed yuan amounts.
    paid = match[1] if match else None

    def count(k, default=0):
        v = usage.get(k, default)
        return v if type(v) is int and v >= 0 else None

    if client == "claude":
        x, y = count("input_tokens", None), count("output_tokens", None)
        hit, created = count("cache_read_input_tokens"), count("cache_creation_input_tokens")
    else:
        prefix = "input" if client == "codex" else "prompt"
        x = count(prefix + "_tokens", None)
        y = count("output_tokens" if client == "codex" else "completion_tokens", None)
        details = usage.get(prefix + "_tokens_details") or {}
        if type(details) is not dict:
            details = {}
        hit = count(
            "prompt_cache_hit_tokens", details.get("cached_tokens", count("cached_input_tokens"))
        )
        created = count("cache_write_input_tokens", details.get("cache_write_tokens", 0))
        if all(type(z) is int and z >= 0 for z in (x, hit, created)) and x >= hit + created:
            x -= hit + created
        else:
            x = hit = created = None
    return {
        "models": models,
        "provider_id": ids[0] if ids else None,
        "input_uncached": x,
        "output_tokens": y,
        "cache_read": hit,
        "cache_write": created,
        "paid_cny": paid,
    }


class Ledger:
    """One atomic cap for both tracks using the same parent directory and budget_id."""

    def __init__(self, run):
        self.run = run
        self.limit = money(run.config["api_limit_cny"])
        path = run.root.parent / "budgets"
        path.mkdir(parents=True, exist_ok=True)
        self.path = path / (run.config["budget_id"] + ".sqlite3")
        self.db = sqlite3.connect(self.path)
        with self.db:
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS allowance (id INTEGER PRIMARY KEY, cap TEXT)"
            )
            self.db.execute("INSERT OR IGNORE INTO allowance VALUES (1,?)", (str(self.limit),))
            must(
                money(self.db.execute("SELECT cap FROM allowance WHERE id=1").fetchone()[0])
                == self.limit,
                "Budget id already bound to another total",
            )
            self.db.execute("""CREATE TABLE IF NOT EXISTS charges (
                  id TEXT PRIMARY KEY, run TEXT NOT NULL, hold TEXT NOT NULL, paid TEXT,
                  record TEXT NOT NULL, finished INTEGER NOT NULL)""")
            self.db.execute("""CREATE INDEX IF NOT EXISTS charges_by_turn ON charges
               (run,json_extract(record,'$.slot'),json_extract(record,'$.turn_id'))""")
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS balance (id INTEGER PRIMARY KEY, paid TEXT, held TEXT)"
            )
            actual = self.recount()
            self.db.execute("INSERT OR IGNORE INTO balance VALUES (1,?,?)", tuple(map(str, actual)))
            must(self.totals() == actual, "Billing ledger does not match its receipts")

    def close(self):
        self.db.close()

    def recount(self):
        paid = held = Decimal(0)
        for hold, amount in self.db.execute("SELECT hold,paid FROM charges"):
            if amount is None:
                held += Decimal(hold)
            else:
                paid += Decimal(amount)
        return paid, held

    def totals(self):
        paid, held = self.db.execute("SELECT paid,held FROM balance WHERE id=1").fetchone()
        return Decimal(paid), Decimal(held)

    def _update(self, delta_paid, delta_held):
        # Called under the same SQLite write transaction as the request journal.
        paid, held = self.totals()
        must(held + delta_held >= 0, "Negative billing reserve")
        self.db.execute(
            "UPDATE balance SET paid=?,held=? WHERE id=1",
            (str(paid + delta_paid), str(held + delta_held)),
        )

    def reserve(self, key, amount, record):
        amount = money(amount)
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if self.db.execute("SELECT id FROM charges WHERE id=?", (key,)).fetchone():
                raise Stop("Cannot resend a reserved request")
            paid, held = self.totals()
            if paid + held + amount > self.limit:
                raise Budget(
                    "Request blocked before sending: paid + outstanding + reserve exceeds cap"
                )
            self.db.execute(
                "INSERT INTO charges VALUES (?,?,?,?,?,0)",
                (key, self.run.id, str(amount), None, pack(record).decode()),
            )
            self._update(0, amount)

    def settle(self, key, row):
        paid = row.get("paid_cny")
        if paid is not None:
            money(paid, positive=False)
        with self.db:
            cur = self.db.execute(
                "UPDATE charges SET paid=?,record=?,finished=1 WHERE id=? AND run=? AND finished=0",
                (paid, pack(row).decode(), key, self.run.id),
            )
            must(cur.rowcount == 1, "Duplicate or missing billing settlement")
            if paid is not None:
                hold = self.db.execute("SELECT hold FROM charges WHERE id=?", (key,)).fetchone()[0]
                self._update(Decimal(paid), -Decimal(hold))

    def reconcile(self, key, amount, reference):
        """Explicit reconciliation only, never implicitly remove a failed request's hold."""
        amount = str(money(amount, positive=False))
        must(isinstance(reference, str) and reference.strip(), "Need a provider receipt reference")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            result = self.db.execute(
                "SELECT record,hold FROM charges WHERE id=? AND run=? AND paid IS NULL",
                (key, self.run.id),
            ).fetchone()
            must(result, "Not a pending request in this run")
            data = {
                **json.loads(result[0]),
                "reconciled_at": now(),
                "receipt_ref": reference,
                "paid_cny": amount,
            }
            self.db.execute(
                "UPDATE charges SET record=?,paid=?,finished=1 WHERE id=?",
                (pack(data).decode(), amount, key),
            )
            self._update(Decimal(amount), -Decimal(result[1]))

    def rows(self):
        for k, hold, paid, rec, done in self.db.execute(
            "SELECT id,hold,paid,record,finished FROM charges WHERE run=? ORDER BY rowid",
            (self.run.id,),
        ):
            yield {
                **json.loads(rec),
                "request": k,
                "paid_cny": paid,
                "unsettled_cny": hold if paid is None else "0",
                "closed": bool(done),
            }

    def started(self, slot, turn_id):
        return (
            self.db.execute(
                """SELECT 1 FROM charges WHERE run=? AND
            json_extract(record,'$.slot')=? AND json_extract(record,'$.turn_id')=? LIMIT 1""",
                (self.run.id, slot.key, turn_id),
            ).fetchone()
            is not None
        )


class Gateway:
    """Constrain destination, never expose keys to either the CLI or generated programs."""

    def __init__(self, run, ledger, secret, deadline):
        self.run, self.ledger, self.secret, self.deadline = run, ledger, secret, deadline
        self.seen = set()

    def exchange(self, slot, context, event):
        c = slot.client
        route = self.run.config["clients"][c]
        b = event["body"]
        if event["path"] != ROUTES[c] or b.get("model") != route["requested"]:
            raise Failed("Unapproved client route or model")
        if c == "codex":
            b["store"] = False
        if c == "dsh" and b.get("stream"):
            b["stream_options"] = {"include_usage": True}
        raw = pack(b)
        must(self.secret.encode() not in raw, "Credential detected in outgoing data")
        key = sha([self.run.id, slot.key, context["turn_id"], sha(raw)])
        if key in self.seen:
            raise Failed("Client attempted automatic replay")
        self.seen.add(key)
        self.deadline.check()
        headers = {"Content-Type": "application/json", "Accept-Encoding": "identity"}
        if c == "claude":
            headers.update({"x-api-key": self.secret, "anthropic-version": "2023-06-01"})
            if event.get("beta") and re.fullmatch(r"[\w., -]+", event["beta"]):
                headers["anthropic-beta"] = event["beta"]
        else:
            headers["Authorization"] = "Bearer " + self.secret
        conn = http.client.HTTPSConnection(
            "www.dmxapi.cn",
            443,
            context=ssl.create_default_context(),
            timeout=self.deadline.remaining(seconds(self.run.config["api_timeout_seconds"])),
        )
        row = {
            **context,
            "slot": slot.key,
            "client": c,
            "model": route["requested"],
            "timestamp": now(),
            "payload_sha256": sha(raw),
            "bytes": len(raw),
            "status": "pending",
        }
        self.ledger.reserve(key, route["reserve_cny"], row)
        start = time.monotonic()
        try:
            conn.request("POST", ROUTES[c], raw, headers)
            reply = conn.getresponse()
            row["ttfb_seconds"] = time.monotonic() - start
            for h in ("x-request-id", "request-id", "x-oneapi-request-id", "x-trace-id"):
                value = reply.getheader(h)
                if (
                    isinstance(value, str)
                    and re.fullmatch(r"[\w./:-]+", value)
                    and self.secret not in value
                ):
                    row["gateway_request_id"] = value
                    break
            body = reply.read()
            row["http_status"] = reply.status
            row["response_sha256"] = sha(body)
            if self.secret.encode() in body:
                raise Stop("Credential detected in response")
            row.update(summary(c, body))
            if reply.status != 200:
                raise Failed("Gateway HTTP " + str(reply.status))
            if row["models"] != [route["returned"]]:
                raise Failed("Actual model differs from approved model or was not returned")
            row["status"] = "received"
            mime = reply.getheader("Content-Type") or "text/event-stream"
            result = (mime, body)
        except (OSError, http.client.HTTPException) as exc:
            row["status"] = type(exc).__name__
            raise Failed("Transport interrupted; the reservation remains") from exc
        finally:
            conn.close()
            if row["status"] == "pending":
                row["status"] = "unconfirmed"
            row["seconds"] = time.monotonic() - start
            self.ledger.settle(key, row)
            if row.get("paid_cny") is not None and money(row["paid_cny"], positive=False) > money(
                route["reserve_cny"]
            ):
                raise Stop(
                    "The provider charged more than the configured reserve. Dispatch stopped."
                )
        return result
