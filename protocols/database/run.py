"""Recheck the pinned CL-Bench Database Exploration release, without a model.

Only fetch-data accesses the network. No question, action, answer, SQL, or trace
is emitted. replay uses the archived actions as test vectors, never as a policy.
"""
from __future__ import annotations

import argparse
from collections import Counter
import contextlib
import gzip
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import shutil
import sqlite3
import statistics
import sys
import tempfile
import urllib.request


REVISION = "5f8c50eb1e84b2eda2ef4faff757dfc812a0ea26"
SOURCE_HASH = "a842cbef348182d8515d87fdefa57d9dc79c07ce661ed5fca98a8fd7966c6637"
ARCHIVE_HASH = "8fd9f65e6eaee6f1550493757155d3180568a2f43127bae82839b7db39026b21"
DATA_REVISION = "a0cc57eeb9a54f01c0490a1b46cb705b4e05aa19"
DATA_DIR = Path("data/database_exploration")
DATABASES = {
    "products.db": (397910016, "edf8ee80ff125de0bfd6c37a1d185efa9e3037ce28eb1bd1d32ae0829bd264a6"),
    "products_drifted.db": (432148480, "a53d523f70604be0e4328f3722417895250ac35e1127cc504b609576aee70fad"),
}
REFERENCE = "icl-gpt-5.4"
TASK = "database_exploration"


class CheckError(Exception):
    """Public-safe diagnostic, excluding corpus and trace content."""


def require(ok: bool, reason: str) -> None:
    if not ok:
        raise CheckError(reason)


def sha256(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def digest(root: Path, paths: list[Path]) -> str:
    result = hashlib.sha256()
    for path in sorted(paths, key=lambda p: p.as_posix()):
        require(path.is_file() and not path.is_symlink(), "Missing or linked input")
        result.update(path.relative_to(root).as_posix().encode() + b"\0")
        result.update(bytes.fromhex(sha256(path)))
    return result.hexdigest()


def verify_inputs(root: Path) -> list[Path]:
    files = [root / name for name in (".python-version", "pyproject.toml", "uv.lock")]
    files.extend(root / DATA_DIR / name for name in ("questions.json", "questions_post_drift.json"))
    files.extend(p for p in (root / "src").rglob("*")
                 if p.is_file() and "__pycache__" not in p.relative_to(root).parts)
    require(len(files) == 190 and digest(root, files) == SOURCE_HASH,
            "Unexpected source or questions. Use the pinned clean checkout with LF line endings.")
    traces = sorted((root / "final_results/runs").glob("*/tasks/database_exploration.json.gz"))
    require(len(traces) == 12 and digest(root, traces) == ARCHIVE_HASH,
            "Official database archive missing or changed")
    return traces


def verify_database(path: Path, name: str) -> None:
    size, expected = DATABASES[name]
    require(path.is_file() and not path.is_symlink(), f"{name} missing or linked")
    require(path.stat().st_size == size and sha256(path) == expected, f"{name} size/hash mismatch")


def download(uri: str, target: Path, size: int) -> None:
    """Resume interrupted transfers from the same immutable object."""
    for _ in range(4):
        start = target.stat().st_size if target.exists() else 0
        headers = {"Range": f"bytes={start}-"} if start else {}
        try:
            with urllib.request.urlopen(urllib.request.Request(uri, headers=headers), timeout=120) as stream:
                partial = stream.status == 206
                if partial:
                    require(stream.headers.get("Content-Range", "").startswith(f"bytes {start}-"),
                            "Invalid HTTP range")
                else:
                    require(stream.status == 200, "Unexpected HTTP status")
                with target.open("ab" if partial else "wb") as out:
                    shutil.copyfileobj(stream, out, length=1024 * 1024)
        except (OSError, http.client.HTTPException):
            continue
        if target.stat().st_size == size:
            return
    raise CheckError("Incomplete download. Retry fetch-data.")


def fetch_data(root: Path) -> None:
    """Fetch official immutable blobs only. Never replace an existing file."""
    folder = root / DATA_DIR
    for name in DATABASES:
        target = folder / name
        if target.exists():
            verify_database(target, name)
            continue
        uri = ("https://huggingface.co/datasets/continual-learning-bench/"
               f"database-exploration/resolve/{DATA_REVISION}/{name}")
        with tempfile.TemporaryDirectory(dir=folder) as stage:
            item = Path(stage) / name
            download(uri, item, DATABASES[name][0])
            verify_database(item, name)
            with item.open("rb") as inp, target.open("xb") as out:
                shutil.copyfileobj(inp, out, length=1024 * 1024)


def outcomes(trace: dict) -> dict[str, float]:
    items = trace["instance_outcomes"]
    rewards = {}
    for row in items:
        uid = row["instance_id"]
        require(uid not in rewards, "Duplicate instance")
        regret = row["metadata"]["num_queries"] if row["success"] else 15
        require(row["raw_metric_value"] == regret and 0 <= regret <= 15, "Archive regret mismatch")
        require(row["reward"] == round(1 - regret / 15, 4), "Archive reward mismatch")
        rewards[uid] = row["reward"]
    require(len(rewards) == 40, "Incomplete archive")
    require(math.isclose(statistics.mean(rewards.values()), trace["result"]["score"], abs_tol=1e-12),
            "Archive normalized score mismatch")
    return rewards


def check_archive(data: dict, name: str) -> dict:
    summary = data["summary"]
    mode = None if name == "codex-gpt-5.4" else "permute"
    require(summary["schedule"] == "default" and summary["run_mode"] == mode
            and summary["baseline_mode"] == "reset_each_instance", "Non-default schedule")
    stateful = [row["trace"] for row in data["run_traces"]]
    require(len(stateful) == (1 if name == "codex-gpt-5.4" else 5), "Rollout count mismatch")
    baseline = data["baseline_trace"]
    base = outcomes(baseline)
    require(len(baseline["instance_traces"]) == 40, "Unexpected baseline isolation")
    queries = [i["query"] for i in baseline["interactions"]]
    require(all(q["instance_index"] == 0 and q["metadata"]["question_num"] == 1
                and not q["prompt"].startswith("NOTICE:") for q in queries),
            "Recheck baseline migration behavior")
    require(len({q["metadata"]["db_path"] for q in queries}) == 40,
            "Recheck baseline file isolation")
    gains = []
    totals = []
    for trace in stateful:
        scores = outcomes(trace)
        require(scores.keys() == base.keys(), "Unmatched question IDs")
        require(set(list(scores)[:20]) == set(list(base)[:20]), "Stage membership changed")
        notices = [q["query"]["instance_index"] for q in trace["interactions"]
                   if q["query"]["prompt"].startswith("NOTICE:")]
        require(notices == [20], "Recheck stateful migration notice")
        gains.append(sum(scores[k] - base[k] for k in scores))
        totals.append(sum(scores.values()))
    aggregate = summary["aggregate"]
    total, gain = statistics.mean(totals), statistics.mean(gains)
    require(math.isclose(total / 40, aggregate["score"]["mean"], abs_tol=1e-12),
            "Aggregate reward mismatch")
    # The upstream aggregate rounds intermediate by-position means to 6 places.
    require(abs(gain / 40 - aggregate["final_cumulative_mean_gain"]) <= 1.01e-6,
            "Aggregate mean gain mismatch")
    return {"system": name, "stateful_runs": len(stateful), "baseline_runs": 1,
            "mean_cumulative_reward": round(total, 6),
            "mean_cumulative_gain": round(gain, 6)}


def audit(paths: list[Path]) -> dict:
    records = []
    for path in paths:
        with gzip.open(path, "rb") as stream:
            records.append(check_archive(json.load(stream), path.parent.parent.name))
    return {"scope": "archive_arithmetic_only", "systems": len(records),
            "stateful_schedules": sum(x["stateful_runs"] for x in records),
            "baseline_schedules": len(records),
            "baseline_migration_notices": 0, "records": records}

def replay(root: Path) -> dict:
    """Exercise the exact upstream task/runner with pinned recorded actions."""
    require(sys.version_info >= (3, 13), "Use the upstream Python >= 3.13 environment")
    require(sys.flags.isolated, "Run replay in the official environment with Python -I")
    trace_path = root / "final_results/runs" / REFERENCE / f"tasks/{TASK}.json.gz"
    with gzip.open(trace_path) as f:
        data = json.load(f)
    record = check_archive(data, REFERENCE)
    counts = Counter()
    stage_hashes = Counter()

    # No model client is constructed. Upstream imports LiteLLM for cost metadata;
    # keep that import local-only. This guard is not an untrusted-code sandbox.
    os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
    os.environ["LITELLM_TELEMETRY"] = "False"
    os.environ["HF_HUB_OFFLINE"] = "1"
    def offline(event, _args):
        if event in ("socket.connect", "socket.getaddrinfo", "socket.sendto"):
            counts["network_attempts"] += 1
            raise CheckError("Unexpected network access")
    sys.addaudithook(offline)
    from src.interface import ContinualLearningSystem, Response, run_task
    from src.tasks.database_exploration.task import DatabaseAction, DatabaseExploration
    from src.trace_metrics import build_benchmark_aggregate

    class Tape(ContinualLearningSystem):
        name = "official_action_replay"

        def __init__(self, trace, phase):
            self.steps = trace["interactions"]
            self.phase = phase
            self.reset()

        def reset(self):
            self.position = 0
            self.live = None

        def respond(self, query):
            require(self.position < len(self.steps), "Unexpected extra request")
            item = self.steps[self.position]
            expected = item["query"]
            require(query.instance_id == expected["instance_id"] and
                    query.instance_index == expected["instance_index"], "Question order mismatch")
            require(query.prompt == expected["prompt"], "Official prompt mismatch")
            fields = ("query_budget", "queries_used", "question_num", "question_id", "difficulty")
            require(all(query.metadata[k] == expected["metadata"][k] for k in fields),
                    "Query metadata mismatch")
            # The official task uses a private temp copy. Verify pre/post bytes,
            # not the ephemeral path. No data is given to a model.
            live = query.metadata["db_path"]
            if self.live != live:
                self.live = live
                state = "post" if query.instance_index >= 20 else "pre"
                file = ("products_drifted.db" if state == "post" else "products.db")
                verify_database(Path(live), file)
                stage_hashes[self.phase + "_" + state] += 1
            require(not (item["response"]["metadata"] or {}).get("latency_timeout"),
                    "Unexpected timeout in this fixture")
            action = DatabaseAction.model_validate(item["response"]["action"])
            require(action.action in ("QUERY", "ANSWER"), "Unexpected action in fixture")
            counts[action.action] += 1
            return Response(action=action)

        def observe(self, observation, next_query=None):
            recorded = self.steps[self.position]
            reference = recorded["observation"]
            require(observation.instance_complete == reference["instance_complete"],
                    "Completion mismatch")
            require((next_query is None) == recorded["done"], "Termination mismatch")
            if observation.content != reference["content"]:
                counts["different_feedback" if observation.instance_complete
                       else "different_sql_output"] += 1
            self.position += 1

    def drive(trace, *, baseline_index=None, run_index=None):
        phase = "baseline" if baseline_index is not None else "stateful"
        task = DatabaseExploration(schedule="default", run_index=run_index)
        tape = Tape(trace, phase)
        try:
            initial = None
            if baseline_index is not None:
                initial = task.reset_baseline_instance(baseline_index)
            else:
                task.prepare_run(run_index)
            answer = run_task(task, tape, show_progress=False, initial_query=initial,
                              phase="baseline" if baseline_index is not None else "run")
            require(tape.position == len(tape.steps), "Missing actions")
            expect = trace["instance_outcomes"]
            require(len(answer.instance_outcomes) == len(expect), "Incomplete outcomes")
            for got, wanted in zip(answer.instance_outcomes, expect, strict=True):
                for key in ("instance_id", "reward", "success", "raw_metric_value"):
                    require(getattr(got, key) == wanted[key], f"Outcome mismatch: {key}")
                counts[phase + "_outcomes"] += 1
            require(math.isclose(answer.score, trace["result"]["score"], abs_tol=1e-12),
                    "Final score mismatch")
        finally:
            # On an interrupted replay, close and discard only the upstream
            # task's own temporary copy; do not leave it in the user's temp dir.
            if task._conn is not None or task._temp_db_path is not None:
                task.evaluate()

    baseline = data["baseline_trace"]
    for i, trace in enumerate(baseline["instance_traces"]):
        drive(trace, baseline_index=i)
    for i, row in enumerate(data["run_traces"]):
        require(row["run_index"] == i, "Run index mismatch")
        drive(row["trace"], run_index=i)

    aggregate = build_benchmark_aggregate(
        baseline["instance_outcomes"],
        [t["trace"]["instance_outcomes"] for t in data["run_traces"]])
    for field in ("mean_reward_by_index", "mean_gain_by_index", "final_cumulative_mean_gain"):
        require(aggregate[field] == data["summary"]["aggregate"][field],
                f"Aggregate mismatch: {field}")
    require(counts["network_attempts"] == 0, "Unexpected network access")
    require(stage_hashes == {"baseline_pre": 40, "stateful_pre": 5, "stateful_post": 5},
            "Baseline or migration behavior changed, review comparability")
    return {"scope": "official_action_replay", **record, "counts": dict(counts),
            "matching_actions_and_scores": True,
            "exact_observations": not (counts["different_sql_output"] or counts["different_feedback"]),
            "temp_db_verified_by_sha256": dict(stage_hashes),
            "same_database_by_stage": False, "sqlite": sqlite3.sqlite_version,
            "python": sys.version.split()[0]}


def main() -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("audit", "fetch-data", "check", "replay"))
    cli.add_argument("--upstream", required=True, type=Path, help="Clean CL-Bench checkout")
    args = cli.parse_args()
    root = args.upstream.resolve(strict=True)
    paths = verify_inputs(root)
    result = {"upstream": REVISION, "source_sha256": SOURCE_HASH, "archives_sha256": ARCHIVE_HASH}
    if args.mode == "audit":
        result.update(audit(paths))
    else:
        if args.mode == "fetch-data":
            fetch_data(root)
        for name in DATABASES:
            verify_database(root / DATA_DIR / name, name)
        result.update(data_revision=DATA_REVISION, database_bytes=sum(v[0] for v in DATABASES.values()))
        if args.mode == "replay":
            # The native variant refers to files relative to the upstream root.
            # Discard any unstructured messages that might contain raw corpus data.
            with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(root), open(
                    os.devnull, "w") as sink, contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
                sys.path.insert(0, str(root))
                sys.pycache_prefix = str(Path(tmp) / "pycache")
                sys.dont_write_bytecode = True
                tempfile.tempdir = tmp
                result.update(replay(root))
        else:
            result.update(scope="asset_integrity_only")
    print(json.dumps(result, ensure_ascii=True, indent=2, sort_keys=True, allow_nan=False))
    return 0 if result.get("exact_observations", True) else 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except CheckError as error:
        sys.exit(f"Check failed: {error}")
    except Exception as error:
        # Do not include exception messages or tracebacks from external programs.
        sys.exit(f"Database check failed: {type(error).__name__}. Verify prerequisites and input hashes.")
