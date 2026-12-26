"""Explicit Docker checks with local-only, scripted SSE. No key, live gateway or study inputs."""

import json
import os
import unittest
from pathlib import Path
from types import SimpleNamespace

from bbob_runner.config import ROUTES
from bbob_runner.containers import Client, Deadline, Solver, inspect
from bbob_runner.gateway import summary
from bbob_runner.store import pack

CACHE = Path(os.environ.get("BBOB_CACHE", "../bench-cache")).resolve()
# These are mock response labels, never selected by the live runner.
LABELS = {"claude": "claude-opus-5-6", "codex": "gpt-6.2-sol", "dsh": "deepseek-v4.1-flash-1214"}
TOKEN = "only-in-the-nested-file-4831"
ANSWER = '{"op":"write","files":{"sample.py":"pass"}}'


def fixture(client, model, text, read=None):
    args = json.dumps({"file_path": read})
    call = "call_file_1"
    usage = {"input_tokens": 11, "output_tokens": 7}
    if client == "claude":
        block = (
            {"type": "tool_use", "name": "Read", "input": {}, "id": call}
            if read
            else {"type": "text", "text": ""}
        )
        delta = (
            {"type": "input_json_delta", "partial_json": args}
            if read
            else {"type": "text_delta", "text": text}
        )
        msg = {
            "type": "message",
            "role": "assistant",
            "id": "msg_fixture",
            "model": model,
            "content": [],
            "stop_reason": None,
            "stop_sequence": None,
            "usage": {**usage, "output_tokens": 0},
        }
        events = [
            {"type": "message_start", "message": msg},
            {"type": "content_block_start", "index": 0, "content_block": block},
            {"type": "content_block_delta", "index": 0, "delta": delta},
            {"type": "content_block_stop", "index": 0},
            {
                "type": "message_delta",
                "delta": {"stop_reason": "tool_use" if read else "end_turn", "stop_sequence": None},
                "usage": {"output_tokens": 7},
            },
            {"type": "message_stop"},
        ]
    elif client == "codex":
        resp = {
            "id": "resp_fixture",
            "object": "response",
            "model": model,
            "created_at": 1,
            "status": "in_progress",
            "output": [],
        }
        usage.update(
            total_tokens=18,
            input_tokens_details={"cached_tokens": 0},
            output_tokens_details={"reasoning_tokens": 0},
        )
        if read:
            item = {
                "type": "function_call",
                "namespace": "mcp__handoff",
                "name": "read_material",
                "id": "fc_" + call,
                "call_id": call,
                "status": "in_progress",
                "arguments": "",
            }
            final = {**item, "status": "completed", "arguments": args}
            more = [
                {
                    "type": "response.function_call_arguments.delta",
                    "item_id": item["id"],
                    "output_index": 0,
                    "delta": args,
                },
                {
                    "type": "response.function_call_arguments.done",
                    "item_id": item["id"],
                    "output_index": 0,
                    "arguments": args,
                },
            ]
        else:
            item = {
                "type": "message",
                "role": "assistant",
                "id": "msg_fixture",
                "status": "in_progress",
                "content": [],
            }
            part = {"type": "output_text", "text": text, "annotations": []}
            final = {**item, "status": "completed", "content": [part]}
            base = {"item_id": item["id"], "output_index": 0, "content_index": 0}
            more = [
                dict(type="response.content_part.added", part={**part, "text": ""}, **base),
                dict(type="response.output_text.delta", delta=text, **base),
                dict(type="response.output_text.done", text=text, **base),
                dict(type="response.content_part.done", part=part, **base),
            ]
        events = [
            {"type": "response.created", "response": resp},
            {"type": "response.output_item.added", "output_index": 0, "item": item},
            *more,
            {"type": "response.output_item.done", "output_index": 0, "item": final},
            {
                "type": "response.completed",
                "response": {**resp, "status": "completed", "usage": usage, "output": [final]},
            },
        ]
        for i, e in enumerate(events):
            e["sequence_number"] = i
    else:
        resp = {
            "id": "chatcmpl-fixture",
            "object": "chat.completion.chunk",
            "created": 1,
            "model": model,
        }
        tool = {
            "index": 0,
            "id": call,
            "type": "function",
            "function": {"name": "read", "arguments": args},
        }
        delta = (
            {"role": "assistant", "tool_calls": [tool]}
            if read
            else {"role": "assistant", "content": text}
        )
        events = [
            dict(**resp, choices=[{"index": 0, "delta": delta, "finish_reason": None}]),
            dict(
                **resp,
                choices=[
                    {"index": 0, "delta": {}, "finish_reason": "tool_calls" if read else "stop"}
                ],
            ),
            dict(
                **resp,
                choices=[],
                usage={"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
            ),
        ]
    raw = b"".join(
        (("event: " + e["type"] + "\n").encode() if client != "dsh" else b"")
        + b"data: "
        + pack(e)
        + b"\n\n"
        for e in events
    )
    return "text/event-stream", raw + (b"data: [DONE]\n\n" if client == "dsh" else b"")


class Transport(unittest.TestCase):
    def setUp(self):
        self.run_config = SimpleNamespace(
            cache=CACHE,
            config={
                "worker_timeout_seconds": 60,
                "clients": {k: {"requested": v} for k, v in LABELS.items()},
            },
        )

    def exchange(self, slot, context, event):
        c = slot.client
        body = event["body"]
        self.assertEqual((event["path"], body["model"]), (ROUTES[c], LABELS[c]))
        self.assertTrue(body["stream"])
        self.assertIn(self.path.encode(), pack(body))
        self.assertLess(self.calls, 2)
        self.assertEqual(TOKEN.encode() in pack(body), bool(self.calls))
        self.calls += 1
        mime, raw = fixture(c, body["model"], ANSWER, self.path if self.calls == 1 else None)
        parsed = summary(c, raw)
        self.assertEqual(parsed["models"], [LABELS[c]])
        self.assertEqual(parsed["output_tokens"], 7)
        return mime, raw

    def test_environment(self):
        self.assertEqual(set(inspect(CACHE)["cli"]), set(ROUTES))

    def test_read_and_submit(self):
        self.path = "/input/materials/skill/tool.py"
        for c in ROUTES:
            with self.subTest(cli=c):
                self.calls = 0
                result = Client(self.run_config, self, Deadline(90)).ask(
                    SimpleNamespace(client=c),
                    {},
                    "Read " + self.path + " and report.",
                    {"skill/tool.py": TOKEN.encode()},
                )
                self.assertEqual(result, ANSWER)
                self.assertEqual(self.calls, 2)

    def test_python(self):
        solver = Solver(self.run_config, Deadline(90))
        trace = []
        work = b"""from pathlib import Path
import os, scipy
assert os.getuid()!=0 and len(Path('/proc/net/route').read_text().strip().splitlines())==1
assert not Path('/input/.git').exists()
export_file('artifact',Path('materials/x').read_bytes())
print('ok')
"""
        value = solver.execute(work, {"x": b"\x00\x01"}, {}, 41, None, trace.append, analysis=True)
        self.assertEqual(value["exports"], {"artifact": {"base64": "AAE="}})
        self.assertEqual(value["notes"], ["ok"])
        self.assertIn({"before": 1, "material_open": "x"}, trace)
        calls = []

        def callback(point):
            calls.append(point)
            return {"y": 0.0, "final_target_hit": False, "evaluations": len(calls)}

        code = b"def fmin(fun,x0):\n print('prior')\n fun(x0)\n return x0"
        start = {
            "public": {
                "dimension": 2,
                "lower_bounds": [-5] * 2,
                "upper_bounds": [5] * 2,
                "number_of_constraints": 0,
                "number_of_objectives": 1,
                "initial_solution": [0, 0],
            },
            "x0": [2, -3],
            "budget": 2,
        }
        value = solver.execute(code, {}, start, 41, callback, trace.append)
        self.assertEqual(value["calls"], 2)
        self.assertEqual(calls, [[2, -3], [2, -3]])
        self.assertIn({"before": 1, "note": "prior"}, trace)
