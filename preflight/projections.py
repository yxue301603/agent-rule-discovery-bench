"""Prepare *host-side* disjoint views, never a root to give to a solver.

Different outer folds share examples. No consumer may mount their parent
directory. This module never selects an outer fold, launches a solver, or
creates a Dev or Test label file. All disclosure choices remain provisional.
"""

import argparse
from collections import Counter
import csv
from math import isfinite
from pathlib import Path
import shutil
from zipfile import ZipFile

from protocols.hpob.run import SPLITS
from transfer_review.checks.common import REPO, require, index, digest, lock_input, publish
from transfer_review.checks.folds import INPUTS
from transfer_review.checks.m4 import PERIODS
from transfer_review.checks.nab import reader
from transfer_review.plan import read
from transfer_review.review import TASKS, encode, sha
from .flow import draft
from .movie_order import load

PANEL = ("scoring", "domain_knowledge", "submission")


def audit_common(cache):
    """Only facts explicitly provided by the source, shared across all 24 starts."""
    folder = cache / "macro/upstream/bbo/experiments/assets/main"
    shared = set()
    seen = set()
    for row in index("macro"):
        name, seed = row["case_id"].split("/")
        doc = read(folder / (name + "__s" + seed + ".json"))
        require(
            doc["visible_task_id"] == name and set(doc["task_facts"]) == {"overview", *PANEL},
            "Source fields",
        )
        body = "\n\n".join(doc["task_facts"][part] for part in PANEL)
        require(name not in body and "instructions.md" not in body, "Unexpected native per-case content")
        shared.add(body)
        seen.add((name, seed))
    require(len(shared) == 1 and len(seen) == 24, "Macro source no longer common")
    return next(iter(shared))


def texts(task, common):
    source = draft(task)
    if task == "macro":
        extra = ("\n\n下文是原题在所有起点均公开的计分、领域知识和提交说明。\n" + common).encode()
        source = {k: (v + extra if k in ("prior", "fit", "solve") else v) for k, v in source.items()}
    return source


def project_m4(cache, folder):
    mapping = {r["series_id"]: r for r in index("m4")}
    observed = set()
    fit_points, dev_points = 0, 0
    minimum = {}
    for freq in PERIODS:
        name = freq + "Train.csv"
        raw = cache / "m4" / name
        lock_input(raw)
        min_value = float("inf")
        with (
            raw.open(encoding="utf-8-sig", newline="") as src,
            (folder / (freq + ".csv")).open("x", encoding="utf8", newline="") as dest,
        ):
            next(src)
            writer = csv.writer(dest, lineterminator="\n")
            for line in src:
                row = next(csv.reader([line.rstrip("\r\n,")]))
                while row[-1] in ("", "NA"):
                    row.pop()
                key, values = row[0], row[1:]
                spec = mapping[key]
                end = int(spec["fit_last"])
                h = int(spec["horizon"])
                require(
                    key not in observed
                    and spec["frequency"] == freq
                    and int(spec["fit_first"]) == 1
                    and int(spec["dev_first"]) == end + 1
                    and len(values) == int(spec["dev_last"]) == end + h
                    and int(spec["test_first"]) == end + h + 1
                    and int(spec["test_last"]) == end + 2 * h,
                    "Forecast boundary mismatch",
                )
                observed.add(key)
                require(all(isfinite(float(v)) for v in values), "Source value")
                writer.writerow([key, *values[:end]])
                min_value = min(min_value, *map(float, values[end:]))
                fit_points += end
                dev_points += h
        minimum[freq] = min_value
    require(set(mapping) == observed and fit_points == 22724330 and dev_points == 1277717, "M4 totals")
    return dict(
        series=len(observed),
        visible_fit_points=fit_points,
        withheld_dev_points=dev_points,
        host_check_dev_minimum=minimum,
        official_future_targets_read=False,
    )


def project_nab(cache, folder):
    files = {}
    with ZipFile(cache / "nab/nabsrc.zip") as z:
        raw = reader(z)
        for r in index("nab"):
            if r["part"] != "fit":
                continue
            content = raw("data/" + r["case_id"])
            records = csv.reader(content.decode("utf-8-sig").splitlines())
            require(next(records) == ["timestamp", "value"], "Unexpected labeled stream")
            n = sum(1 for _ in records)
            require(n == int(r["native_or_project_limit"]), "Stream length")
            name = f"input-{len(files) + 1:02d}.csv"
            (folder / name).write_bytes(content)
            files[name] = dict(rows=n, source_sha=sha(content))
    require(len(files) == 23 and sum(v["rows"] for v in files.values()) == 77350, "NAB Fit")
    return files


def project_movie(cache, folder):
    folds = {}
    for outer in range(1, 6):
        fit, dev, _, held = load(cache / "movielens/ml-100k-selection.zip", outer)
        keys = {x[:2] for x in fit}
        require(not keys.intersection(held) and not keys.intersection(r[:2] for r in dev), "Rating leak")
        sub = folder / f"u{outer}"
        sub.mkdir()
        with (sub / "history.csv").open("x", encoding="utf8", newline="") as f:
            writer = csv.writer(f, lineterminator="\n")
            writer.writerow(["user", "movie", "rating"])
            writer.writerows(fit)
        folds[str(outer)] = dict(rows=len(fit), ordered_rows=sha(encode(fit)))
    return folds


def project_aslib(cache, folder):
    ids = list(index("aslib"))
    parts = {i: {r["case_id"] for r in ids if r["outer" + str(i)] == "fit"} for i in range(1, 11)}
    for i, selected in parts.items():
        require(700 <= len(selected) <= 701, "Fit scope")
        (folder / str(i)).mkdir()
    for kind in ("feature_values", "feature_costs", "feature_runstatus", "algorithm_runs"):
        file = f"SAT12-INDU_{kind}.arff"
        raw = cache / "aslib" / file
        require(digest(raw) == INPUTS[file], "ASlib source")
        lines = raw.read_text("utf-8-sig").splitlines(keepends=True)
        start = next(j + 1 for j, x in enumerate(lines) if x.strip().lower() == "@data")
        records = [
            (next(csv.reader([line]))[0], line)
            for line in lines[start:]
            if line.strip() and not line.startswith("%")
        ]
        for i, selected in parts.items():
            counts = Counter()
            with (folder / str(i) / (kind + ".arff")).open("x", encoding="utf8", newline="") as dest:
                dest.writelines(lines[:start])
                for key, line in records:
                    if key in selected:
                        dest.write(line)
                        counts[key] += 1
            require(
                set(counts) == selected and set(counts.values()) == {31 if kind == "algorithm_runs" else 1},
                "Incomplete archive of Fit cases",
            )
    return {str(i): len(v) for i, v in parts.items()}


def manifest(area):
    out = {}
    for child in sorted(area.rglob("*")):
        require(not child.is_symlink(), "Unverified link in staged data")
        if child.is_dir() or child == area / "manifest.json":
            continue
        out[child.relative_to(area).as_posix()] = dict(bytes=child.stat().st_size, sha256=digest(child))
    return out


def check(home, area):
    meta = read(area / "manifest.json")
    require(meta["selected_outer"] is None and not meta["approved_for_delivery"], "No assignments")
    require(meta["files"] == manifest(area), "New, missing or changed material")
    facts = audit_common(home / "bench-cache")
    require(meta["common_source"] == sha(facts.encode()), "Different native prior")
    for task in TASKS:
        for phase, content in texts(task, facts).items():
            require((area / "prompts" / task / (phase + ".txt")).read_bytes() == content, "Draft changed")
    return dict(
        files=len(meta["files"]),
        bytes=sum(f["bytes"] for f in meta["files"].values()),
        M4=meta["projected"]["m4"]["visible_fit_points"],
        outer_folds_selected=0,
        native_facts_in_prior_and_solve=True,
        manifest=digest(area / "manifest.json"),
    )


def prepare(home, area):
    cache = home / "bench-cache"
    area.mkdir(parents=True, exist_ok=False)
    facts = audit_common(cache)
    for task in TASKS:
        folder = area / "prompts" / task
        folder.mkdir(parents=True)
        for phase, content in texts(task, facts).items():
            (folder / (phase + ".txt")).write_bytes(content)
    projected = {}
    for task, run in (
        ("aslib", project_aslib),
        ("movielens", project_movie),
        ("nab", project_nab),
        ("m4", project_m4),
    ):
        folder = area / "fit" / task
        folder.mkdir(parents=True)
        projected[task] = run(cache, folder)
        print(task, "projected", flush=True)
    file = "meta-train-dataset.json"
    src = cache / "hpob" / file
    dest = area / "fit" / "hpob" / file
    dest.parent.mkdir()
    require(digest(src) == SPLITS[file], "Wrong HPO-B split")
    shutil.copyfile(src, dest)
    require(digest(dest) == SPLITS[file], "Incomplete HPO-B table")
    projected["hpob"] = dict(source=file, pairs=sum(r["part"] == "fit" for r in index("hpob")))
    payload = dict(
        projected=projected,
        approved_for_delivery=False,
        selected_outer=None,
        common_source=sha(facts.encode()),
        warning="Host staging only. Separate folds overlap. Never mount a parent directory.",
        interactive_host_only=["macro", "bbob", "alchemy", "pbo", "boptest"],
        files=manifest(area),
    )
    publish(payload, area / "manifest.json")
    return check(home, area)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--home", type=Path, default=REPO.parent)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--verify", action="store_true", help="Verify a prepared view without rewriting.")
    a = p.parse_args()
    print((check if a.verify else prepare)(a.home.resolve(), a.out.resolve()))
