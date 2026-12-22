"""Reconstruct all placement trajectories and native scores from host logs.
Only scalar diagnostics leave this script. Do not give raw replies to policies.
"""

import argparse
from collections import Counter, defaultdict
from math import exp, fsum
from pathlib import Path
from statistics import fmean
from protocols.agentic_bbo.run import family_contract
from transfer_review.checks.common import index, publish, require
from transfer_review.plan import read
from transfer_review.review import sha, encode


def score(losses, reference):
    require(len(losses) == 250, "Reference must contain 50 plus 200")
    b = -min(losses[:50])
    r = float(reference["r"])
    require(b == float(reference["b"]) and r > b, "Use only this panel's GP anchors")
    running = b
    terms = []
    for observation in losses[50:]:
        running = max(running, -observation)
        q = 0.6 * (running - b) / (r - b) if running <= r else 1 - 0.4 * exp(-1.5 * (running - r) / (r - b))
        terms.append(q)
    return 0.7 * (fsum(terms) / 200) + 0.3 * terms[-1]


def audit(cache, linked):
    root = cache / "macro/upstream"
    parts = {r["case_id"]: r["part"] for r in index("macro")}
    records = {item["case_id"]: item for item in read(linked / "summary.json")["records"]}
    seen = set()
    moves = Counter()
    fallback = 0
    cases = defaultdict(lambda: defaultdict(dict))
    differences = []
    for row, ref, prefix in family_contract(root, "BBOPlace"):
        k = row["task"] + "/" + str(row["seed"])
        part = parts[k]
        if part == "test":
            continue
        require(k not in seen, "Duplicate sample")
        seen.add(k)
        base = linked / row["case_id"] / "evaluations"
        losses = [x["objectives"]["hpwl"] for x in prefix]
        require(
            len(losses) == 50
            and len(list(base.glob("request_*.json"))) == 200
            and len(list(base.glob("response_*.json"))) == 200,
            "Physical request count",
        )
        for i in range(50, 250):
            query = read(base / f"request_{i}.json")
            res = read(base / f"response_{i}.json")
            require(query["trial_id"] == i and len(query["config"]) == 64, "Point order")
            hidden = res["metadata"]["repair"]
            require(
                hidden["hpwl"] == res["objectives"]["hpwl"] and len(hidden["layout"]) == 32,
                "HPWL or layout",
            )
            losses.append(hidden["hpwl"])
            moves[hidden["moved_macros"]] += 1
            fallback += int(hidden["repair_fallback"])
        actual = score(losses, ref)
        require(records[k]["trajectory"] == sha(encode(losses)), "Changed history")
        differences.append(abs(actual - records[k]["composite"]))
        cases[part][row["task"]][row["seed"]] = actual
    require(
        seen == set(records)
        and len(records) == 16
        and not any(len(j) != 2 for v in cases.values() for j in v.values()),
        "Missing circuit or seed",
    )
    summary = {p: fmean(fmean(d.values()) for d in tasks.values()) for p, tasks in cases.items()}
    return dict(
        scope="Host-only reread of validation fixtures. Only numeric score and repair summaries are emitted.",
        starts=len(seen),
        observations=moves.total(),
        native_max_abs_delta=max(differences),
        min_repaired=min(moves),
        max_repaired=max(moves),
        mean_repaired=fsum(k * v for k, v in moves.items()) / moves.total(),
        unchanged=moves[0],
        fallback=fallback,
        score_by_part=summary,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cache", type=Path, required=True)
    p.add_argument("--linked", type=Path, required=True)
    p.add_argument("--out", type=Path)
    a = p.parse_args()
    publish(audit(a.cache.resolve(), a.linked), a.out)
