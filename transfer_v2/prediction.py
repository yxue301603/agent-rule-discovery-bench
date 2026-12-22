"""One-shot, isolated Dev prediction. No official held-out target is needed."""

import argparse
import math
from inspect import getsource
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from preflight.movie_order import rmse
from preflight.projections import project_m4
from transfer.movielens import predict
from transfer_review.checks.common import index, lock_input, publish, require
from transfer_review.checks.m4 import PERIODS, naive2, numeric
from transfer_review.review import sha

from .feedback import aggregate, number
from .worker_io import worker


def movie_inputs(archive):
    lock_input(archive)
    with ZipFile(archive) as z:

        def ratings(name):
            return [
                (u, m, r)
                for line in z.read("ml-100k/" + name).splitlines()
                for u, m, r, _ in [tuple(map(int, line.split()))]
            ]

        base = ratings("u1.base")
        dev = ratings("u2.test")
    keys = {(u, m) for u, m, _ in dev}
    fit = [row for row in base if row[:2] not in keys]
    require(
        len(base) == 80000
        and len(fit) == 60000
        and len(dev) == len(keys) == 20000
        and set(dev) <= set(base),
        "Incorrect u1 split",
    )
    return fit, dev


def movie(cache, program):
    fit, dev = movie_inputs(cache / "movielens/ml-100k-selection.zip")
    queries = [(u, m) for u, m, _ in dev]
    with worker(program) as send:
        output = send({"history": fit, "queries": queries})
    require(type(output) is list and len(output) == len(queries), "Batch shape")
    errors = {
        f"u2.test/{i:05d}": (number(v) - row[2]) ** 2
        for i, (row, v) in enumerate(zip(dev, output, strict=True), 1)
    }
    metric = aggregate("movielens", errors)
    require(metric["rmse"] == rmse(output, [r[2] for r in dev]), "Prediction order")
    return {
        "task": "movielens",
        "program": sha(program),
        "feedback": metric,
        "fit_rows": len(fit),
        "dev_rows": len(errors),
        "model_calls": 0,
        "test_evaluations": 0,
    }


def score_window(truth, pred):
    require(type(pred) is list and len(pred) == len(truth) > 0, "Missing M4 forecast")
    terms = []
    for y, x in zip(truth, pred, strict=True):
        denom = abs(number(y)) + abs(number(x))
        require(denom > 0, "Undefined sMAPE")
        terms.append(number(200 * abs(y - x) / denom))
    return math.fsum(terms) / len(terms)


def m4(cache, program):
    specs = {r["series_id"]: r for r in index("m4")}
    horizons = {r["frequency"]: int(r["horizon"]) for r in specs.values()}
    inventory = [{"name": f, "period": p, "horizon": horizons[f]} for f, p in PERIODS.items()]
    with TemporaryDirectory(prefix="visible-history-") as directory:
        folder = Path(directory)
        metadata = project_m4(cache, folder)
        require({p.name for p in folder.iterdir()} == {f + ".csv" for f in PERIODS}, "M4 inputs")
        folder.chmod(0o755)
        for path in folder.iterdir():
            path.chmod(0o444)
        with worker(program, numeric=cache, fit=folder) as send:
            output = send({"frequencies": inventory})
    require(type(output) is list and len(output) == len(specs) == 100000, "M4 batch")
    scores = {}
    zeros = 0
    points = 0
    for name, period in PERIODS.items():
        history = cache / "m4" / (name + "Train.csv")
        lock_input(history)
        for series, values in numeric(history):
            h = horizons[name]
            require(
                series not in scores
                and specs[series]["frequency"] == name
                and int(specs[series]["horizon"]) == h,
                "History order",
            )
            visible = values[:-h]
            zeros += int(all(visible[i] == visible[i - period] for i in range(period, len(visible))))
            scores[series] = score_window(values[-h:], output[len(scores)])
            points += h
    require(points == metadata["withheld_dev_points"] and zeros == 4, "Dev horizon or MASE edge")
    return {
        "task": "m4",
        "program": sha(program),
        "feedback": aggregate("m4", scores),
        "fit_points": metadata["visible_fit_points"],
        "dev_points": points,
        "series": len(scores),
        "undefined_mase": zeros,
        "dev_owa": None,
        "model_calls": 0,
        "test_evaluations": 0,
    }


def fixture(task):
    if task == "movielens":
        return (
            getsource(predict) + "\ndef respond(x): return predict(x['history'],x['queries'])\n"
        ).encode()
    source = "import math, csv\nimport numpy as np\n" + getsource(require) + "\n" + getsource(naive2)
    return (
        source
        + """
def respond(record):
    forecasts=[]
    for spec in record['frequencies']:
        with open('/fit/'+spec['name']+'.csv',encoding='utf-8') as stream:
            for _,*row in csv.reader(stream):
                x=np.asarray(row,dtype=np.float64)
                forecasts.append(naive2(x,spec['horizon'],spec['period']).tolist())
    return forecasts
"""
    ).encode()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", choices=["movielens", "m4"])
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    run = movie if args.task == "movielens" else m4
    publish(run(args.cache.resolve(), fixture(args.task)), args.out)
