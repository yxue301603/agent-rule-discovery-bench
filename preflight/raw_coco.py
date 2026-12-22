"""Independent check of COCO's native Fit and Dev records without importing cocopp.

Evaluation-side only. Read .info for trial identity and actual budget, .dat for
the first recorded crossing of a target. The hidden gap never goes into Fit.
"""

import argparse
from collections import Counter, defaultdict
from itertools import accumulate
from math import inf
from pathlib import Path

from transfer_review.checks.common import REPO, digest, index, publish, require, rows
from transfer_review.plan import read


def blocks(path):
    segments = []
    for line in path.read_text().splitlines():
        if line.startswith("%"):
            require(
                line.startswith("% f evaluations | g evaluations | best noise-free fitness - Fopt"),
                "Expected a noiseless COCO .dat file",
            )
            segments.append([])
        elif line.strip():
            q, _, gap, *_ = line.split()
            segments[-1].append((int(q), float(gap)))
    return segments


def scan(run, part):
    roster = {r["case_id"] for r in index("bbob") if r["part"] == part}
    counts = {r["case_id"]: r for r in rows(run / "cases.csv") if r["part"] == part}
    require(set(counts) == roster and part in ("fit", "dev"), "Check the native split first")
    root = run / "exdata" / part
    result = {}
    for f in range(1, 25):
        for line in (root / f"bbobexp_f{f}.info").read_text().splitlines():
            if not line.startswith("data_"):
                continue
            name, *labels = line.split(", ")
            dim = int(name.split("_DIM")[-1].split(".")[0])
            require(name == f"data_f{f}/bbobexp_f{f}_DIM{dim}.dat", "Wrong native file")
            for desc, events in zip(labels, blocks(root / name), strict=True):
                i, budget = map(int, desc.split("|")[0].split(":"))
                case = f"f{f:02d}/d{dim}/i{i}"
                r = counts[case]
                require(
                    case not in result
                    and budget == int(r["calls"]) <= 100 * dim
                    and events
                    and events[0][0] == 1
                    and all(0 < q <= budget for q, _ in events),
                    "Incorrect count or repeated trial",
                )
                hit = next((q for q, gap in events if gap <= 1e-8), None)
                require(hit == (int(r["first_hit"]) if r["first_hit"] else None), "Final target")
                result[case] = (f, dim, budget, events)
    require(set(result) == roster, "Incomplete native data")
    return result


def scores(run, part):
    cases = scan(run, part)
    grouped = defaultdict(list)
    for f, dim, total, events in cases.values():
        grouped[f, dim].append((total, events))
    targets = set()
    zero = 0
    for row in rows(run / "targets.csv"):
        if row["part"] != part:
            continue
        key = int(row["function"]), int(row["dimension"])
        t = float(row["delta"])
        require((key, t) not in targets, "Repeated target")
        targets.add((key, t))
        hits = cost = 0
        for total, events in grouped[key]:
            first = next((q for q, gap in events if gap <= t), None)
            hits += first is not None
            cost += total if first is None else first
        zero += hits == 0
        require(
            len(grouped[key]) == int(row["instances"])
            and hits == int(row["hits"])
            and (cost / hits if hits else inf) == float(row["ert"]),
            f"Target {key} {t}",
        )
    require(
        len(targets) == 144 * 51 and all(sum(k == key for k, _ in targets) == 51 for key in grouped),
        "Incomplete target table",
    )
    curves = {}
    if part == "dev":
        for d in sorted({dim for f, dim in grouped}):
            for t in (10.0, 0.1, 0.0001, 1e-8):
                trials = [events for _, dim, _, events in cases.values() if dim == d]
                hits = Counter(next((q for q, gap in events if gap <= t), None) for events in trials)
                x = sorted(q for q in hits if q is not None)
                steps = dict(zip(map(str, x), accumulate(hits[q] for q in x), strict=True))
                curves[d, t] = dict(runs=len(trials), cumulative_hits=steps)
        proposal = (
            read(run / "dev-offer.json")["content"]["curves"]
            if (run / "dev-offer.json").is_file()
            else read(run.parent / "bbob-dev-curves.json")["native_CDFs"]
        )
        require(
            len(curves) == len(proposal) == 24
            and {
                (r["dimension"], r["target"]): dict(runs=r["runs"], cumulative_hits=r["cumulative_hits"])
                for r in proposal
            }
            == curves,
            "Different cumulative curve",
        )
    return dict(
        groups=len(grouped),
        instances=len(cases),
        calls=sum(entry[2] for entry in cases.values()),
        verified_targets=len(targets),
        no_hits=zero,
        verified_curves=len(curves),
    )


def compare(results, *, split):
    validated = {}
    for part in ("fit", "dev"):
        combined = scores(results / "coco-grid", part)
        if split:
            independent = results / ("separate-bbob-" + part)
            require(scores(independent, part) == combined, "Different split values")
        validated[part] = combined
    return dict(
        scope="Official log files only. No optimization or model calls.",
        tables=validated,
        checked_separate=split,
        target_table=digest(results / "coco-grid/targets.csv"),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--home", type=Path, default=REPO.parent)
    p.add_argument("--split", action="store_true", help="Check the two separately generated panels too")
    p.add_argument("--out", type=Path)
    a = p.parse_args()
    publish(compare(a.home / "bench-results", split=a.split), a.out)
