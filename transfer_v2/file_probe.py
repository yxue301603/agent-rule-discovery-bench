"""Scripted read-only tool calls on synthetic attachments, never a live model.

Each CLI and projected condition gets its own network-disabled container.
Every session attempts exactly the same three paths, including absent files.
"""

import argparse
import json
import subprocess
from pathlib import Path

from preflight.delivery import NODE
from transfer_review.checks.common import REPO, publish, require
from transfer_review.plan import read
from transfer_review.review import CLIENTS, sha

from .plan import VIEWS
from .rehearse import example
from .transport import MOCK_ROUTES

HARNESS = Path(__file__).with_suffix(".mjs")
COMMON = b"offline-common-file-72814\n"
EXPECTED = {"A": (), "P": ("entry_1",), "R": ("entry_2",), "H": ("entry_1", "entry_2")}
FILES = ("prompt.txt", "materials/entry_1", "materials/entry_2")
TOOLS = {
    "claude": ["Read"],
    "codex": [],  # The initial request mentions the deferred MCP namespace.
    "dsh": ["apply_patch", "edit", "read", "read_image", "write"],
}
INTERFACE = {
    "claude": "listed_read_tool",
    "codex": "deferred_namespace",
    "dsh": "listed_read_tool",
}
FINAL = {"claude": "result", "codex": "turn.completed", "dsh": "final"}
REPLY = 'def policy(): return "offline-response-81524"'


def views(client):
    # Use the real projection logic and its two synthetic attachments. The
    # fixture's accounting task only identifies a local example, no data mounts.
    projected = example("bbob", client, 1, COMMON).project()
    require(set(projected) == set(VIEWS), "Incomplete fixture")
    for arm, view in projected.items():
        require(
            view.prompt == COMMON and tuple(dict(view.entries)) == EXPECTED[arm],
            "Wrong synthetic material projection",
        )
    return projected


def commands(cache, folder, client):
    require(client in CLIENTS, "Unknown fixture client")
    return [
        "docker",
        "run",
        "--rm",
        "--pull=never",
        "--platform=linux/arm64",
        "--network=none",
        "--cap-drop=ALL",
        "--read-only",
        "--user",
        "node",
        "--tmpfs",
        "/tmp:exec,mode=1777",
        "--tmpfs",
        "/home/node:exec,mode=0700,uid=1000,gid=1000",
        "-v",
        f"{cache / 'clients-linux'}:/clients:ro",
        "-v",
        f"{REPO / 'preflight/clients.mjs'}:/check.mjs:ro",
        "-v",
        f"{HARNESS.resolve()}:/file_probe.mjs:ro",
        "-v",
        f"{folder}:/input:ro",
        "-w",
        "/input",
        NODE,
        "node",
        "/check.mjs",
        "--read-handoff",
        client,
    ]


def verify_turn(data, client, view):
    require(
        data["offline"] is True
        and data["billed_requests"] == 0
        and data["synthetic_usage_only"] is True
        and set(data["clients"]) == {client},
        "Wrong origin or client",
    )
    result = data["clients"][client]
    require(result["ok"] is True and len(result["rounds"]) == 1, "CLI did not complete")
    turn = result["rounds"][0]
    requests = turn["requests"]
    require(
        turn["ok"] is True
        and turn["code"] == 0
        and turn["signal"] is None
        and turn["match"] is True
        and turn["events"] >= len(turn["types"]) > 0
        and turn["types"][-1] == FINAL[client]
        and turn["output"] == REPLY
        and turn["outputSha256"] == sha(REPLY.encode())
        and turn["stage"] == "read-handoff"
        and turn["promptSha256"] == sha(b"offline-transport-fixture-50398")
        and len(requests) == len(FILES) + 1
        and "read" not in requests[0]
        and requests[0]["read_interface"] == INTERFACE[client]
        and all(
            (r["path"], r["model"]) == MOCK_ROUTES[client]
            and r["prompt"] is True
            and r["delivered"] is True
            and r["stream"] is True
            and r["tools"] == TOOLS[client]
            for r in requests
        ),
        "File probe transport mismatch",
    )
    material = {
        "prompt.txt": view.prompt,
        **{"materials/" + k: v for k, v in view.entries},
    }
    for name, req in zip(FILES, requests[1:], strict=True):
        expected = {"path": "/input/" + name, "status": "missing"}
        if name in material:
            expected.update(status="read", text_sha256=sha(material[name].rstrip()))
        require(req.get("read") == expected, f"Unexpected CLI tool result for {name}")
    return len(material)


def probe(out, cache=None):
    if cache is not None:
        out.mkdir(parents=True, exist_ok=False)
    counts = {}
    for client in CLIENTS:
        counts[client] = {}
        for arm, view in views(client).items():
            slot = out / client / arm
            folder = slot / "input"
            receipt = slot / "receipt.json"
            if cache is not None:
                view.write(folder)
                doc = json.loads(subprocess.check_output(commands(cache, folder, client)))
                verify_turn(doc, client, view)
                publish(doc, receipt)
            view.verify(folder)
            counts[client][arm] = verify_turn(read(receipt), client, view)
    runs = len(CLIENTS) * len(VIEWS)
    successful = sum(sum(record.values()) for record in counts.values())
    summary = {
        "phase": "scripted_file_tools",
        "first_request_tools": TOOLS,
        "first_request_read_interface": INTERFACE,
        "read_files_including_common": counts,
        "containers": runs,
        "local_requests": (len(FILES) + 1) * runs,
        "read_attempts": len(FILES) * runs,
        "found": successful,
        "expected_absences": len(FILES) * runs - successful,
        "autonomous_file_use_verified": False,
        "model_calls": 0,
        "test_evaluations": 0,
    }
    if cache is not None:
        publish(summary, out / "summary.json")
    require(read(out / "summary.json") == summary, "File probe summary changed")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--cache", type=Path, help="Run the pinned Linux clients in Docker")
    choice.add_argument("--verify", action="store_true", help="Read receipts only")
    options = parser.parse_args()
    publish(
        probe(options.out.resolve(), options.cache.resolve() if options.cache else None),
        None,
    )
