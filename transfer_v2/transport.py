"""Exercise the real Linux CLIs inside a network-disabled local mock.

The three clients have tools disabled. A trusted reader checks and serializes
the synthetic workspace. This does not measure autonomous file use, session
continuity, provider availability or the quality of any solution.
"""

import argparse
import json
import subprocess
from pathlib import Path

from preflight.delivery import NODE
from transfer_review.checks.common import REPO, publish, require
from transfer_review.review import CLIENTS, sha

from .plan import KEYS, VIEWS
from .prompts import prompts
from .rehearse import (
    FLOW,
    MARKERS,
    OBS,
    PREDICTION,
    PRIOR,
    RECEIPT,
    RULE,
    SELECTION,
    SOURCE,
    example,
)
from .training import View

# Request labels sent to the local fixture in preflight/clients.mjs.
# These do not identify or select live backends.
MOCK_ROUTES = {
    "claude": ("/v1/messages", "claude-opus-5-5"),
    "codex": ("/v1/responses", "gpt-6.1-sol"),
    "dsh": ("/v1/chat/completions", "deepseek-v4.1-flash-1017"),
}
SCENES = ("prior", "fit", "dev", "freeze", *VIEWS)
EXPECTED = {
    "prior": (),
    "fit": (PRIOR,),
    "dev": (PRIOR, OBS),
    "freeze": (PRIOR, OBS, PREDICTION, RECEIPT),
    "A": (),
    "P": (FLOW,),
    "R": (RULE,),
    "H": (FLOW, RULE),
}
INSPECT = Path(__file__).with_name("inspect.mjs")


def cases(task, texts):
    card = {
        k: texts[task + "/" + k].decode().rstrip() for k in ("prior", "fit", "dev", "freeze", "solve")
    }
    sessions = example(task, "codex", 1, texts[task + "/solve"]).project()
    transcript = []
    for phase, answer in zip(SCENES[:4], (PRIOR, OBS, PREDICTION, SELECTION), strict=True):
        if phase == "freeze":
            transcript.append(RECEIPT)
        transcript.append(card[phase])
        yield phase, View(("\n\n".join(transcript) + "\n").encode(), ()), answer
        transcript.append(answer)
    for key in VIEWS:
        yield key, sessions[key], SOURCE.decode().strip()


def inspect(doc, phase, message, answer):
    expected = [v in EXPECTED[phase] for v in MARKERS]
    require([v in message for v in MARKERS] == expected, "Wrong bytes for condition")
    require(
        doc["offline"]
        and doc["billed_requests"] == 0
        and doc["synthetic_usage_only"]
        and set(doc["clients"]) == set(CLIENTS),
        "Unrecognized provenance",
    )
    for cli, record in doc["clients"].items():
        require(record["ok"] and len(record["rounds"]) == 1, "CLI request count")
        turn = record["rounds"][0]
        require(
            turn["ok"]
            and turn["code"] == 0
            and len(turn["requests"]) == 1
            and turn["promptSha256"] == sha(("offline-transport-fixture-50398\n" + message).encode()),
            f"Changed CLI exchange: {cli}",
        )
        req = turn["requests"][0]
        require(
            (req["path"], req["model"]) == MOCK_ROUTES[cli]
            and req["stream"] is True
            and req["prompt"] is True
            and req["delivered"]
            and req["evidence"] == expected
            and not req["tools"]
            and not req["stageInWorkspace"],
            "Unexpected payload",
        )
        require(turn["output"] == answer and turn["outputSha256"] == sha(answer.encode()), "Reply drift")


def check(cache, out, tasks):
    texts = prompts(cache)
    require(len(set(tasks)) == len(tasks) and tasks and set(tasks) <= set(KEYS), "Task selection")
    out.mkdir(exist_ok=False, parents=True)
    io_count = 0
    for task in tasks:
        for phase, workspace, answer in cases(task, texts):
            slot = out / task / phase
            folder = slot / "input"
            workspace.write(folder)
            chunks = [workspace.prompt.decode().rstrip()]
            chunks += [name + "\n" + body.decode().rstrip() for name, body in workspace.entries]
            message = "\n\n".join(chunks)
            fixture = slot / "fixture.json"
            fixture.write_text(
                json.dumps({"prompt": message, "answer": answer, "markers": MARKERS}), encoding="utf-8"
            )
            cmd = [
                "docker",
                "run",
                "--rm",
                "--platform=linux/arm64",
                "--pull=never",
                "--network=none",
                "--cap-drop=ALL",
                "--read-only",
                "--user",
                "node",
                "--tmpfs",
                "/tmp:exec,mode=1777",
                "-v",
                f"{cache / 'clients-linux'}:/clients:ro",
                "-v",
                f"{REPO / 'preflight/clients.mjs'}:/check.mjs:ro",
                "-v",
                f"{INSPECT.resolve()}:/inspect.mjs:ro",
                "-v",
                f"{fixture}:/fixture.json:ro",
                "-v",
                f"{folder}:/input:ro",
                "-w",
                "/tmp",
                NODE,
                "node",
                "/inspect.mjs",
                "--exchange",
            ]
            doc = json.loads(subprocess.check_output(cmd))
            inspect(doc, phase, message, answer)
            (slot / "receipt.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
            io_count += len(CLIENTS)
        print(task, len(SCENES) * len(CLIENTS), flush=True)
    result = {
        "tasks": tasks,
        "clients": CLIENTS,
        "phases": SCENES,
        "local_requests": io_count,
        "model_calls": 0,
        "test_evaluations": 0,
        "autonomous_file_use_verified": False,
    }
    publish(result, out / "summary.json")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--tasks", nargs="+", choices=KEYS, default=KEYS)
    args = parser.parse_args()
    check(args.cache.resolve(), args.out.resolve(), args.tasks)
