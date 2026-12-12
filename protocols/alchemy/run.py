"""Run or audit all 1,000 upstream Symbolic Alchemy evaluation episodes."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys
import tempfile

if __package__:
    from . import assets
else:
    import assets


def wire(obj) -> bytes:
    return (json.dumps(obj, sort_keys=True, allow_nan=False, separators=(",", ":")) + "\n").encode()


@contextmanager
def policy_process(source):
    """Fresh process per episode for trusted, local, single-file Python policies."""
    with tempfile.TemporaryDirectory() as scratch:
        script = Path(scratch).resolve() / "policy.py"
        script.write_bytes(source)
        # No parent API credentials, environment seed, episode id or upstream path.
        allowed = {"SYSTEMROOT", "WINDIR", "TMP", "TEMP", "LANG", "LC_ALL"}
        env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
        with subprocess.Popen(
            [sys.executable, "-I", "-B", "-u", str(script)], cwd=scratch, env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        ) as worker:
            try:
                yield worker
                worker.stdin.close()
                if worker.stdout.read(1):
                    raise ValueError("Output after the last action")
                if worker.wait() != 0:
                    raise ValueError("Policy process failed")
            finally:
                if worker.poll() is None:
                    worker.kill()
                    worker.wait()


def play(native, env, source):
    with policy_process(source) as worker:
        def deliver(step):
            worker.stdin.write(native.encode_timestep(step))
            worker.stdin.flush()

        def choose(step):
            deliver(step)
            line = worker.stdout.readline()
            if not line:
                raise ValueError("Policy closed its output before the episode ended")
            if not line.endswith(b"\n"):
                raise ValueError("Policy action was not terminated by a newline")
            return json.loads(line)

        return native.interact(env, choose, deliver)


def summary(native, method, scores, fingerprint):
    native.require(len(scores) == native.EPISODES, "Missing episodes")
    return {
        "task": "dm_alchemy.EvaluationEpisodes", "source_commit": assets.REV,
        "evaluation_data_sha256": assets.DATA_SHA256, "method": method,
        "episodes": native.EPISODES, "trials_per_episode": native.TRIALS,
        "steps_per_trial": native.STEPS,
        "environment_steps": native.EPISODES * native.TRIALS * native.STEPS,
        "mean_episode_return": statistics.fmean(scores),
        "standard_error_ddof1": statistics.stdev(scores) / math.sqrt(len(scores)),
        "episodes_sha256": fingerprint,
    }


def record(index, totals):
    return {"episode": index, "trial_returns": totals, "episode_return": sum(totals)}


def progress(i):
    if (i + 1) % 100 == 0:
        print(f"episodes checked: {i + 1}", file=sys.stderr, flush=True)


def reference_method(native, name):
    method = {"kind": "official_event_replay", "name": name}
    if name in native.SUPPLEMENTAL:
        method["events_archive_sha256"] = assets.EVENTS_SHA256
    return method


def evaluate(native, args):
    episodes = native.fixed_episodes()
    archive = None
    if args.command == "reference":
        archive = native.reference_events(args.name, args.events_archive)
        method = reference_method(native, args.name)
    else:
        source = args.file.read_bytes()
        method = {"kind": "local_policy", "policy_sha256": hashlib.sha256(source).hexdigest()}
    out = args.output
    out.mkdir(parents=True, exist_ok=False)
    rows = out / "episodes.jsonl"
    scores = []
    with rows.open("xb") as stream:
        for i, episode in enumerate(episodes):
            env = native.environment(episode)
            if archive is not None:
                row = record(i, native.replay(env, archive[i]))
            else:
                totals, actions = play(native, env, source)
                row = {**record(i, totals), "actions": actions}
            stream.write(wire(row))
            scores.append(row["episode_return"])
            progress(i)
    receipt = summary(native, method, scores, assets.sha(rows))
    temp = out / "summary.tmp"
    temp.write_bytes(wire(receipt))
    temp.rename(out / "summary.json")
    return receipt


def verify(native, directory, policy_file=None, events_archive=None):
    payload = (directory / "summary.json").read_bytes()
    receipt = json.loads(payload)
    native.require(wire(receipt) == payload, "Summary format mismatch")
    rows = directory / "episodes.jsonl"
    fingerprint = assets.sha(rows)
    native.require(receipt["episodes_sha256"] == fingerprint, "Episode log checksum mismatch")
    method = receipt["method"]
    if method["kind"] == "official_event_replay":
        native.require(policy_file is None and method == reference_method(native, method["name"]),
                       "Wrong archive metadata or unexpected policy file")
        archive = native.reference_events(method["name"], events_archive)
    else:
        native.require(events_archive is None and method["kind"] == "local_policy" and
                       set(method) == {"kind", "policy_sha256"} and
                       re.fullmatch("[0-9a-f]{64}", method["policy_sha256"]), "Bad method")
        if policy_file is not None:
            native.require(assets.sha(policy_file) == method["policy_sha256"], "Policy file changed")
        archive = None
    scores = []
    with rows.open("rb") as stream:
        for i, episode in enumerate(native.fixed_episodes()):
            line = stream.readline()
            # Official archives are replayed through the integer API, independently
            # of ReplayBot. A policy audit re-scores actions without running its code.
            env = native.environment(episode)
            if archive is not None:
                actions = native.reference_actions(archive[i])
                expected = record(i, native.replay_integers(env, actions))
            else:
                actions = json.loads(line)["actions"]
                native.require(type(actions) is list, "Actions must be a JSON array")
                totals = native.replay_integers(env, actions)
                expected = {**record(i, totals), "actions": actions}
            native.require(wire(expected) == line, f"Episode {i} did not reproduce")
            scores.append(expected["episode_return"])
            progress(i)
        native.require(not stream.read(1), "Extra rows")
    recomputed = summary(native, method, scores, fingerprint)
    native.require(wire(recomputed) == wire(receipt), "Summary mismatch")
    return recomputed


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--cache", required=True, type=Path)
    modes = parser.add_subparsers(dest="command", required=True)
    prepare = modes.add_parser("prepare", help="check the cache or stage the official source once")
    prepare.add_argument("--archive", type=Path, help="read the pinned upstream zip offline")
    ref = modes.add_parser("reference", help="replay one official archive over the full evaluation set")
    ref.add_argument("--name", required=True)
    ref.add_argument("--events-archive", type=Path, help="official tar.gz for symbolic_* replays")
    ref.add_argument("--output", required=True, type=Path)
    policy = modes.add_parser("policy", help="evaluate a trusted offline policy over all 1,000 episodes")
    policy.add_argument("--file", type=Path, required=True, help="local, trusted, single-file Python policy")
    policy.add_argument("--output", type=Path, required=True)
    audit = modes.add_parser("verify", help="re-score all 200,000 actions via env.step")
    audit.add_argument("--input", type=Path, required=True)
    audit.add_argument("--file", type=Path, help="also compare the recorded policy file hash")
    audit.add_argument("--events-archive", type=Path, help="official tar.gz for symbolic_* replays")
    args = parser.parse_args()
    assets.check_dependencies()
    if args.command == "prepare":
        assets.prepare(args.cache, args.archive)
        print(json.dumps({"prepared": assets.REV, "tree_sha256": assets.TREE_SHA256}))
        return
    assets.activate(args.cache)
    if __package__:
        from . import native
    else:
        import native
    if args.command == "verify":
        result = verify(native, args.input, args.file, args.events_archive)
    else:
        native.require(not args.output.resolve().is_relative_to((args.cache / assets.RELEASE).resolve()),
                       "Output must be outside the upstream source")
        result = evaluate(native, args)
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
