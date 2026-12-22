"""Invoke the pinned COCO report on one already-captured Fit/Dev subset.
No objective call. Never interpret the subset report as full COCO leaderboard evidence.
"""

import argparse
from contextlib import chdir
import json
import os
import random
import hashlib
import xml.etree.ElementTree as ET
from pathlib import Path
from protocols.bbob.index_cache import load_catalogs, local_cocopp
from protocols.bbob.run import check_plots, files_hash, versions
from transfer_review.checks.common import publish, require, rows, digest, index


def paths():
    curves = {}
    for path in Path("ppdata").rglob("*.svg"):
        if not path.name.startswith(("pprldistr_", "pprldmany_")):
            continue
        data = [
            line.attrib.get("d", "")
            for line in ET.parse(path).iter("{http://www.w3.org/2000/svg}path")
            if "id" not in line.attrib
        ]
        require(data and path.name not in curves, "Missing or ambiguous path")
        curves[path.name] = hashlib.sha256(json.dumps(data).encode()).hexdigest()
    require(all(any(k.startswith(n) for k in curves) for n in ("pprldistr_", "pprldmany_")), "Missing ECDF")
    return curves


def generate(cache, run, part, out, replay=None):
    import numpy as np

    summary = json.loads((run / "summary.json").read_bytes())
    require(summary["fresh_test_calls"] == 0 and summary["versions"] == versions(), "Different version")
    require(
        files_hash(run / "exdata") == summary["observer"]
        and digest(run / "cases.csv") == summary["files"]["cases.csv"],
        "Observer changed",
    )
    samples = {r["case_id"] for r in index("bbob") if r["part"] == part}
    cases = {r["case_id"] for r in rows(run / "cases.csv") if r["part"] == part}
    require(cases == samples, "Project split")
    source = run / "exdata" / part
    out.mkdir(parents=True, exist_ok=False)
    with chdir(out):
        os.environ["MPLCONFIGDIR"] = str(out / "mpl")
        os.environ["MPLBACKEND"] = "Agg"
        with local_cocopp(load_catalogs(cache)) as cp:
            if replay:
                state = json.loads((replay / "postprocess_rng.json").read_bytes())
                require(
                    state["part"] == part and state["source"] == summary["observer"], "Wrong report source"
                )
                npstate = state["numpy"]
                np.random.set_state((npstate[0], np.array(npstate[1], dtype=np.uint32), *npstate[2:]))
                r = state["python"]
                random.setstate((r[0], tuple(r[1]), r[2]))
            nps = np.random.get_state()
            publish(
                dict(
                    part=part,
                    source=summary["observer"],
                    numpy=[nps[0], nps[1].tolist(), *nps[2:]],
                    python=random.getstate(),
                ),
                Path("postprocess_rng.json"),
            )
            cp.main(["--no-interactive", str(source)])
        check_plots()
        figures = sorted(p.name for p in Path("ppdata").rglob("*.svg"))
        curves = paths()
        publish(curves, Path("ecdf_geometry.json"))
        previous = json.loads((replay / "ecdf_geometry.json").read_bytes()) if replay else {}
        publish(
            dict(
                part=part,
                subset=len(cases),
                observer=summary["observer"],
                rld_curves=len(curves),
                rerun_same_paths=curves == previous if replay else None,
                not_full_leaderboard=True,
                report=files_hash(Path("ppdata")),
                figures=len(figures),
                source="cocopp 2.9.5 main, standard single algorithm processing",
            ),
            Path("summary.json"),
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cache", type=Path, required=True)
    p.add_argument("--run", type=Path, required=True)
    p.add_argument("--part", choices=("fit", "dev"), required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--replay", type=Path)
    a = p.parse_args()
    generate(
        a.cache.resolve(),
        a.run.resolve(),
        a.part,
        a.out.resolve(),
        a.replay.resolve() if a.replay else None,
    )
