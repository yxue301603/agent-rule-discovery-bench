"""Build and compare both dated PBO variants on the original F1 Fit probes.
Only unmodified official sources are compiled. No installation or online evaluation.
"""

from pathlib import Path
import argparse
import csv
import json
from hashlib import sha1
from importlib.metadata import version
import subprocess
from transfer_review.checks.common import require, index, publish, digest

RELEASES = {
    "IOH-20191220": ("ioh-source-20191220.json", "45baf39da1ebd620d1a0607c4ef01d24e5e34673"),
    "IOH-algo-20191112": ("ioh-algo-20191112.json", "2acc7af41e757680e33660f283b4d24ebdfe7965"),
}
PROBE = Path(__file__).with_name("ioh_legacy_probe.cpp")


def verify_source(refs, release):
    filename, rev = RELEASES[release]
    obj = json.loads((refs / filename).read_bytes())
    require(obj["sha"] == rev and not obj.get("truncated"), "Wrong Git tree")
    root = refs / release
    paths = {row["path"]: row["sha"] for row in obj["tree"] if row["type"] == "blob"}
    require(
        set(paths) == {v.relative_to(root).as_posix() for v in root.rglob("*") if v.is_file()},
        "Incomplete source tree",
    )
    for name, h in paths.items():
        raw = (root / name).read_bytes()
        require(sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest() == h, "Changed upstream file")
    return len(paths)


def audit(refs, out):
    import ioh

    require(version("ioh") == "0.4.2", "Wrong IOH")
    out.mkdir(parents=True, exist_ok=False)
    inventory = {r["case_id"]: r["part"] for r in index("pbo")}
    results = {}
    for release, (_catalog, rev) in RELEASES.items():
        files = verify_source(refs, release)
        source = refs / release / "src"
        inc = [
            "Template",
            "Problems",
            "Suites",
            "Problems/common_used_functions",
            "Problems/BBOB/bbob_common_used_functions",
        ]
        flags = (
            ["-std=c++11"] if release == "IOH-20191220" else ["-std=gnu++11", "-fdelayed-template-parsing"]
        )
        dest = out / release
        run = subprocess.run(
            [
                "clang++",
                *flags,
                "-O2",
                *["-I" + str(source / p) for p in inc],
                str(PROBE),
                str(source / "Template/IOHprofiler_common.cpp"),
                str(source / "Problems/BBOB/bbob_common_used_functions/coco_transformation.cpp"),
                "-o",
                str(dest),
            ],
            capture_output=True,
            text=True,
        )
        (out / (release + ".log")).write_text(run.stderr)
        run.check_returncode()
        raw = subprocess.check_output([str(dest)])
        (out / (release + ".csv")).write_bytes(raw)
        values = {}
        for ns, i, k, y in csv.reader(raw.decode().splitlines()):
            n, i, k = int(ns), int(i), int(k)
            require(inventory[f"f01/n{n}/i{i}"] == "fit" and (n, i, k) not in values, "Probe scope")
            x = [k if k != 2 else j % 2 for j in range(n)]
            observed = ioh.get_problem(1, i, n, ioh.ProblemClass.PBO)(x)
            values[n, i, k] = abs(observed - float(y))
        require(len(values) == 132, "Missing probe")
        script = (source / "Problems/f_leading_ones_dummy2.hpp").read_text()
        rate = (
            0.9
            if "variables(),0.9,10000)" in script
            else 0.5
            if "variables(),0.5,10000)" in script
            else None
        )
        require(rate is not None, "Missing historical F12 setting")
        results[release] = dict(
            git_commit=rev,
            blobs=files,
            compiler_flags=flags,
            output_sha256=digest(out / (release + ".csv")),
            warnings=run.stderr.count("warning:"),
            fit_calls=len(values),
            unequal_vs_ioh_042=sum(d != 0 for d in values.values()),
            max_abs_delta=max(values.values()),
            F12_source_rate=rate,
        )
    publish(
        dict(
            releases=results,
            identical_F1_probes=len({v["output_sha256"] for v in results.values()}) == 1,
            scope="F1 Fit only. No Test evaluation or claim of full historical equivalence.",
            fresh_test_calls=0,
            model_calls=0,
        ),
        out / "summary.json",
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--refs", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    audit(a.refs.resolve(), a.out.resolve())
