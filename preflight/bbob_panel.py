"""Mac native and Linux client, Mac objective. Repeat all non-Test trajectories."""

import argparse
from collections import Counter
from pathlib import Path
from time import perf_counter
from transfer_review.checks.common import REPO, require, digest, publish, index, rows
from transfer_review.plan import read
from transfer_review.review import encode
from .bridge import bbob, PROBE


def compare(home, folder):
    local = read(folder / "mac/summary.json")
    vm = read(folder / "container/summary.json")
    manifest = {r["case_id"]: r for r in index("bbob") if r["part"] != "test"}
    original = {r["case_id"]: r for r in rows(home / "bench-results/coco-grid/cases.csv")}
    require(len(manifest) == len(original) == 1440 and set(manifest) == set(original), "Mac scope")
    for record, kind in ((local, "mac"), (vm, "container")):
        require(
            record["kind"] == kind
            and record["actual_model_calls"] == record["new_test_calls"] == 0
            and record["probe"] == digest(PROBE)
            and record["rng"] == digest(folder / kind / "rng.json")
            and record["progress"] == digest(folder / kind / "events.jsonl"),
            "Unexpected panel version",
        )
        require(
            b"".join(encode(r) + b"\n" for r in record["records"])
            == (folder / kind / "events.jsonl").read_bytes(),
            "Record/event mismatch",
        )
    require(local["rng"] == vm["rng"], "Different starting stream")
    known = read(home / "bench-results/chain-bbob-v3/bridge/summary.json")["records"]
    require(vm["records"][: len(known)] == known, "Previous transport differs")
    count = Counter()
    seen = set()
    deltas = []
    for a, b in zip(local["records"], vm["records"], strict=True):
        key = a["case_id"]
        spec = manifest[key]
        old = original[key]
        require(
            key not in seen
            and key == b["case_id"]
            and a["part"] == b["part"] == spec["part"] == old["part"],
            "Record mapping",
        )
        seen.add(key)
        require(
            int(old["calls"]) == a["calls"]
            and a["first_hit"] == (int(old["first_hit"]) if old["first_hit"] else None),
            "Different Mac native observer",
        )
        limit = int(spec["native_or_project_limit"])
        require(0 < a["calls"] <= limit and 0 < b["calls"] <= limit, "Budget")
        count["instances"] += 1
        count["mac_calls"] += a["calls"]
        count["linux_calls"] += b["calls"]
        count["matching_trajectories"] += int(a["trajectory"] == b["trajectory"])
        count["matching_first_hits"] += int(a["first_hit"] == b["first_hit"])
        count["matching_stop_counts"] += int(a["calls"] == b["calls"])
        if a != b:
            deltas.append(dict(case=key, mac=a, linux=b))
    require(seen == set(manifest), "Missing cases")
    return dict(
        scope="Fit and Dev only. All objectives on Mac. Reference Nelder-Mead, no online models.",
        matched=sample_counts(count),
        different_cases=deltas,
        elapsed={r["kind"]: r["wall_seconds"] for r in (local, vm)},
        probe=digest(PROBE),
        actual_model_calls=0,
        new_test_calls=0,
    )


def sample_counts(count):
    return {
        key: count[key]
        for key in (
            "instances",
            "mac_calls",
            "linux_calls",
            "matching_trajectories",
            "matching_first_hits",
            "matching_stop_counts",
        )
    }


def run(home, folder, kind):
    if kind == "compare":
        publish(compare(home, folder), folder / "comparison.json")
        return
    area = folder / kind
    area.mkdir(parents=True, exist_ok=False)
    before = perf_counter()
    events = area / "events.jsonl"
    with events.open("xb") as log:
        n = 0

        def note(record):
            nonlocal n
            n += 1
            log.write(encode(record) + b"\n")
            log.flush()
            if n % 40 == 0:
                print(kind, n, record["case_id"], round(perf_counter() - before, 1), flush=True)

        actual = bbob(home / "bench-cache", area, entire=True, direct=kind == "mac", progress=note)
    publish(
        dict(
            kind=kind,
            wall_seconds=perf_counter() - before,
            records=actual,
            progress=digest(events),
            rng=digest(area / "rng.json"),
            probe=digest(PROBE),
            actual_model_calls=0,
            new_test_calls=0,
        ),
        area / "summary.json",
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("kind", choices=["mac", "container", "compare"])
    p.add_argument("--home", type=Path, default=REPO.parent)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    run(a.home.resolve(), a.out.resolve(), a.kind)
