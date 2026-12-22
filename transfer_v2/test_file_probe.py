"""No Docker or model access. Exercise recorded reads and negative controls."""

import json
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from transfer_review.review import CLIENTS, sha

from . import file_probe as probe
from .transport import MOCK_ROUTES


def synthetic(client, view):
    """A deliberately small, synthetic CLI turn, with all four HTTP requests."""
    path, model = MOCK_ROUTES[client]
    req = {
        "path": path,
        "model": model,
        "stream": True,
        "prompt": True,
        "delivered": True,
        "tools": list(probe.TOOLS[client]),
    }
    requests = [dict(req, read_interface=probe.INTERFACE[client])]
    entries = dict(view.entries)
    for key in ("prompt.txt", "entry_1", "entry_2"):
        common = key == "prompt.txt"
        text = view.prompt if common else entries.get(key)
        path = ("/input/" if common else "/input/materials/") + key
        status = {"path": path, "status": "missing"}
        if text:
            status.update(status="read", text_sha256=sha(text.rstrip()))
        requests.append(dict(req, read=status))
    turn = {
        "ok": True,
        "code": 0,
        "signal": None,
        "match": True,
        "stage": "read-handoff",
        "types": [probe.FINAL[client]],
        "events": 1,
        "requests": requests,
        "output": probe.REPLY,
        "outputSha256": sha(probe.REPLY.encode()),
        "promptSha256": sha(b"offline-transport-fixture-50398"),
    }
    return {
        "offline": True,
        "billed_requests": 0,
        "synthetic_usage_only": True,
        "clients": {client: {"ok": True, "rounds": [turn]}},
    }


class FileProbeTests(unittest.TestCase):
    def test_no_host_runtime_or_account_mounts(self):
        args = probe.commands(Path("/cache"), Path("/fixture"), "codex")
        self.assertTrue(
            {"--network=none", "--pull=never", "--read-only", "--cap-drop=ALL"} <= set(args)
        )
        mounts = [args[i + 1] for i, a in enumerate(args) if a == "-v"]
        self.assertCountEqual(
            [m.split(":")[-2:] for m in mounts],
            [[p, "ro"] for p in ("/clients", "/check.mjs", "/file_probe.mjs", "/input")],
        )
        self.assertEqual(args[args.index("--user") + 1], "node")
        self.assertNotIn("--privileged", args)

    def test_materials_are_bound_to_their_own_view(self):
        for client in CLIENTS:
            cases = probe.views(client)
            for arm, count in zip("APRH", (1, 2, 2, 3), strict=True):
                with self.subTest(client=client, arm=arm):
                    doc = synthetic(client, cases[arm])
                    self.assertEqual(probe.verify_turn(doc, client, cases[arm]), count)
                    for other in cases.keys() - {arm}:
                        with self.assertRaises(ValueError):
                            probe.verify_turn(doc, client, cases[other])

    def test_successful_exit_with_wrong_tool_result_fails(self):
        for client in CLIENTS:
            view = probe.views(client)["P"]
            for index, change in (
                (1, {"status": "missing"}),
                (2, {"text_sha256": "0" * 64}),
                (2, {"path": "/input/materials/entry_2"}),
                (3, {"status": "permission denied"}),
            ):
                doc = synthetic(client, view)
                doc["clients"][client]["rounds"][0]["requests"][index]["read"].update(change)
                with self.assertRaises(ValueError):
                    probe.verify_turn(doc, client, view)

    def test_receipt_must_include_valid_context_and_completion(self):
        for client in CLIENTS:
            view = probe.views(client)["H"]
            for index, change in (
                (0, {"read_interface": "unverified"}),
                (1, {"tools": ["different_tool"]}),
                (2, {"prompt": False}),
                (3, {"delivered": False}),
                (None, {"events": 0, "types": []}),
                (None, {"output": "other answer"}),
            ):
                doc = synthetic(client, view)
                turn = doc["clients"][client]["rounds"][0]
                (turn if index is None else turn["requests"][index]).update(change)
                with self.assertRaises(ValueError):
                    probe.verify_turn(doc, client, view)

    def test_verify_is_read_only_and_includes_absences(self):
        with (
            TemporaryDirectory() as td,
            patch("transfer_v2.file_probe.subprocess.check_output") as run,
        ):
            out = Path(td)
            for client in CLIENTS:
                for arm, view in probe.views(client).items():
                    slot = out / client / arm
                    view.write(slot / "input")
                    (slot / "receipt.json").write_text(json.dumps(synthetic(client, view)))
            summary = Path(__file__).with_name("file_probe.json")
            data = json.loads(summary.read_bytes())
            (out / "summary.json").write_bytes(summary.read_bytes())
            self.assertEqual(probe.probe(out), data)
            self.assertEqual((data["found"], data["expected_absences"]), (24, 12))
            changed = deepcopy(data)
            changed["autonomous_file_use_verified"] = True
            (out / "summary.json").write_text(json.dumps(changed))
            with self.assertRaises(ValueError):
                probe.probe(out)
            run.assert_not_called()
