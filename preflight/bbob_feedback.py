"""Dev-only COCO run-length curves, losslessly represented for a scalar receipt.
A transport rehearsal. It does not authorize a disclosure policy or a Dev limit.
"""

from collections import Counter
import argparse
import json
import os
from pathlib import Path
from unittest.mock import patch
from protocols.bbob.index_cache import load_catalogs, local_cocopp
from protocols.bbob.run import files_hash
from transfer_review.review import Scope, TrainingLog, encode, sha
from transfer_review.checks.common import require, digest, index, publish, rows

DIMS = (2, 3, 5, 10, 20, 40)
TARGETS = (10.0, 0.1, 0.0001, 1e-8)


def fields():
    for d in DIMS:
        for k in range(len(TARGETS)):
            label = f"d{d}_t{k}"
            yield label + "_runs"
            for q in range(1, 100 * d + 1):
                yield label + "_q" + str(q)


def unpack(brief):
    result = {}
    for info in brief:
        d = info["dimension"]
        label = f"d{d}_t{TARGETS.index(info['target'])}"
        require(d in DIMS and label + "_runs" not in result, "Duplicate or unknown curve")
        require(type(info["runs"]) is int and info["runs"] > 0, "Invalid denominator")
        jumps = info["cumulative_hits"]
        require(all(k == str(int(k)) and 1 <= int(k) <= 100 * d for k in jumps), "Invalid evaluation count")
        result[label + "_runs"] = info["runs"]
        count = 0
        for q in range(1, 100 * d + 1):
            if str(q) in jumps:
                current = jumps[str(q)]
                require(
                    type(current) is int and count < current <= info["runs"], "Invalid cumulative count"
                )
                count = current
            result[label + "_q" + str(q)] = count
    return result


def audit(cache, run):
    meta = json.loads((run / "summary.json").read_bytes())
    require(
        meta["observer"] == files_hash(run / "exdata")
        and digest(run / "cases.csv") == meta["files"]["cases.csv"],
        "Observer",
    )
    held = {int(r["case_id"].split("/")[1][1:]) for r in index("bbob") if r["part"] == "dev"}
    require(held == set(DIMS), "Release shape")
    samples = [r for r in rows(run / "cases.csv") if r["part"] == "dev"]
    os.environ.setdefault("MPLCONFIGDIR", str(cache / "mpl"))
    os.environ.setdefault("MPLBACKEND", "Agg")
    brief = []
    values = {}
    with local_cocopp(load_catalogs(cache / "bbob-index")) as cp:
        from cocopp import pprldistr
        from matplotlib import pyplot

        targets = cp.testbedsettings.GECCOBBOBTestbed.settings["pprldistr_target_values"]
        require(tuple(targets) == TARGETS, "Changed original ECDF grid")
        all_ds = cp.pproc.DataSetList(str(run / "exdata/dev"))
        for d in DIMS:
            datasets = [ds for ds in all_ds if ds.dim == d]
            baseline = [r for r in samples if f"/d{d}/" in r["case_id"]]
            require(len(datasets) == 24 and len(baseline) == 96, "Dev partition")
            for k, t in enumerate(targets):
                # erld_data is unused upstream and its scalar "not" fails for
                # multi-instance runs. Inspect the real plot's ECDF inputs.
                with patch.object(pprldistr, "plotECDF", wraps=pprldistr.plotECDF) as plot:
                    pyplot.figure()
                    try:
                        pprldistr.plotRLDistr(datasets, lambda _, v=t: v)
                    finally:
                        pyplot.close()
                require(plot.call_count == 1, "Expected one ECDF")
                raw, n = plot.call_args.args
                times = sorted(raw)
                require(n == len(baseline), "All failures must remain in denominator")
                counts = [round(float(v) * d) for v in times]
                require(
                    all(1 <= q <= 100 * d and q / d == v for q, v in zip(counts, times, strict=True)),
                    "Different x coordinate",
                )
                if t == 1e-8:
                    require(
                        counts == sorted(int(r["first_hit"]) for r in baseline if r["first_hit"]),
                        "Final hits",
                    )
                label = f"d{d}_t{k}"
                values[label + "_runs"] = n
                histogram = Counter(counts)
                jumps = {}
                total = 0
                for q in range(1, 100 * d + 1):
                    total += histogram[q]
                    values[label + "_q" + str(q)] = total
                    if histogram[q]:
                        jumps[str(q)] = total
                brief.append(dict(dimension=d, target=t, runs=n, cumulative_hits=jumps))
    scope = Scope("bbob", None, "codex", "reference-fixture", 1, "isolated-curve-rehearsal")
    log = TrainingLog(scope, b"fixed reference only", reviewed_fields=frozenset(fields()))
    log.fit(stage="fit", evidence=b"Existing reference")
    version = log.register(candidate=b"Published fmin fixture", entries={})
    request = log.request_dev(version=version, prediction=b"Reconstruct native curves without instance IDs")
    _, visible = log.receive(request_id=request, stage="dev", native=values)
    restored = unpack(json.loads(encode(brief)))
    require(restored == visible, "Curve no longer matches native counts")
    return dict(
        scope="Retrospective transport only. x=queries/dimension, y=cumulative_hits/runs. No Test.",
        native_CDFs=brief,
        scalar_fields=len(visible),
        field_digest=sha(encode(visible)),
        lossless=True,
        contributions=len(samples),
        enabled_for_evaluation=False,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cache", type=Path, required=True)
    p.add_argument("--run", type=Path, required=True)
    p.add_argument("--out", type=Path)
    a = p.parse_args()
    publish(audit(a.cache.resolve(), a.run.resolve()), a.out)
