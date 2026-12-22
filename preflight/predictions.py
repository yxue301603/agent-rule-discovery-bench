"""Rehearse the learner/scorer boundary on fixed reference methods only."""

import argparse
from contextlib import contextmanager
from datetime import datetime
from hashlib import sha256
import inspect
import io
import json
import csv
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess
from zipfile import ZipFile

from transfer_review.checks.common import REPO, require, publish, index, digest, lock_input
from transfer_review.checks.m4 import PERIODS, numeric, naive2
from transfer_review.checks.nab import scorer, calibration, reader
from transfer_review.review import encode, sha
from transfer_review.plan import read
from transfer.movielens import predict
from .movie_order import load, rmse
from .nab_verify import normalize

CLIENT = Path(__file__).with_name("prediction_probe.py")
IMAGE = "python:3.13.7-slim-bookworm"


@contextmanager
def probe(cache, task, method):
    with TemporaryDirectory(prefix="review-fixture-") as tmp:
        (Path(tmp) / "method.py").write_bytes(method)
        Path(tmp).chmod(0o755)
        (Path(tmp) / "method.py").chmod(0o644)
        cmd = [
            "docker",
            "run",
            "--rm",
            "--pull=never",
            "--platform=linux/arm64",
            "--network",
            "none",
            "-i",
            "--cap-drop",
            "ALL",
            "--read-only",
            "--user",
            "65534:65534",
            "--tmpfs",
            "/tmp:mode=1777",
            "-v",
            tmp + ":/public:ro",
            "-v",
            str(CLIENT.resolve()) + ":/probe.py:ro",
            "-w",
            "/tmp",
        ]
        if task in ("m4", "hpob"):
            cmd += ["-v", str(cache / "policy-linux/deps") + ":/deps:ro"]
        cmd += [IMAGE, "python", "-I", "-B", "-u", "/probe.py", task]
        with subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, env={**os.environ, "PROBE_HOST_ONLY": "1"}
        ) as proc:
            require(proc.stdout.readline() == b'{"empty":true}\n', "Nonempty worker")

            def request(inp):
                proc.stdin.write(encode(inp) + b"\n")
                proc.stdin.flush()
                reply = proc.stdout.readline()
                require(bool(reply), "Missing response")
                return json.loads(reply)

            try:
                yield request
            finally:
                proc.stdin.close()
            require(not proc.stdout.read() and proc.wait() == 0, "Extra worker output or error")


def movie(home):
    cache = home / "bench-cache"
    archive = cache / "movielens/ml-100k-selection.zip"
    data = read(home / "bench-results/movie-order.json")["checked_folds"]
    fold_checks = []
    method = inspect.getsource(predict).encode()
    for expected in data:
        fold = expected["outer"]
        fit, dev, _, _ = load(archive, fold)
        pairs = [r[:2] for r in dev]
        with probe(cache, "movielens", method) as request:
            predictions = request(dict(history=fit, queries=pairs))
        score = rmse(predictions, [r[2] for r in dev])
        require(
            predictions == predict(fit, pairs) and score == expected["dev_reference_RMSE"],
            "MovieLens bridge",
        )
        fold_checks.append(
            dict(outer=fold, fit=len(fit), dev=len(pairs), predictions=sha(encode(predictions)), rmse=score)
        )
        print("MovieLens", fold, flush=True)
    require(len(fold_checks) == 5, "All original folds")
    return dict(
        folds=fold_checks,
        selected_outer=None,
        method=sha(method),
        dev_rows=sum(x["dev"] for x in fold_checks),
    )


def m4(home):
    import numpy as np

    cache = home / "bench-cache"
    method = ("import math\n" + inspect.getsource(require) + "\n" + inspect.getsource(naive2)).encode()
    summary = []
    scores = []
    spec = {r["series_id"]: r for r in index("m4")}
    seen = set()
    for name, period in PERIODS.items():
        source = cache / "m4" / (name + "Train.csv")
        lock_input(source)
        combined = sha256()
        count, points, changed = 0, 0, 0
        largest = 0
        # The frequency name remains explicit even if the numerical period is one.
        with probe(cache, "m4", method) as request:
            for key, series in numeric(source):
                h = int(spec[key]["horizon"])
                require(key not in seen and len(series) == int(spec[key]["dev_last"]), "Series roster")
                seen.add(key)
                fit = series[:-h]
                sent_name, prediction = request(dict(history=fit, frequency=name, period=period, horizon=h))
                require(sent_name == name, "Wrong original frequency")
                require(
                    len(prediction) == h and all(math.isfinite(x) for x in prediction),
                    "Invalid prediction vector",
                )
                same = naive2(np.asarray(fit, dtype=np.float64), h, period)
                pred = np.array(prediction, dtype=np.float64)
                changed += int(np.count_nonzero(same != pred))
                largest = max(largest, float(np.max(abs(same - pred))))
                dev = np.asarray(series[-h:], dtype=np.float64)
                require((dev > 0).all(), "Unexpected M4 validation denominator")
                scores.append(float((200 * abs(dev - pred) / (abs(dev) + abs(pred))).mean()))
                combined.update(encode(prediction))
                count += 1
                points += h
        summary.append(
            dict(
                frequency=name,
                series=count,
                points=points,
                predictions=combined.hexdigest(),
                nonidentical_doubles=changed,
                peak_absolute_gap=largest,
            )
        )
        print(name, count, points, changed, flush=True)
    require(
        len(seen) == len(spec) == 100000 and sum(v["points"] for v in summary) == 1277717, "Incomplete M4"
    )
    return dict(
        method=sha(method),
        dev_smape=math.fsum(scores) / len(scores),
        R_dev_smape=read(home / "bench-results/m4-compare.json")["dev_smape_R"],
        dev_mase=None,
        dev_owa=None,
        groups=summary,
        official_test_targets_opened=False,
        explicit_frequency_verified=len(seen),
        reference_state="stateless per series",
    )


def nab(home):
    cache = home / "bench-cache"
    data = cache / "nab"
    lock = read(home / "bench-results/host/nab.json")
    require(digest(data / "nabsrc.zip") == lock["archive_sha256"], "Unexpected NAB source")
    with ZipFile(data / "nabsrc.zip") as z, TemporaryDirectory() as tmp:
        raw = reader(z)
        official = [n for n in z.namelist() if n.endswith("/nab/detectors/null/null_detector.py")]
        require(
            len(official) == 1 and b"anomalyScore = 0.5" in z.read(official[0]), "Original NullDetector"
        )
        method = b"def score(inputData):\n    return 0.5\n"
        predictions = {}
        replay = []
        windows = json.loads(raw("labels/combined_windows.json"))
        profiles = json.loads(raw("config/profiles.json"))
        mod = scorer(raw, tmp)
        for row in index("nab"):
            if row["part"] != "dev":
                continue
            key = row["case_id"]
            values = []
            times = []
            stream = csv.DictReader(io.StringIO(raw("data/" + key).decode("utf-8-sig")))
            with probe(cache, "nab", method) as request:
                for point in stream:
                    require(set(point) == {"timestamp", "value"}, "Unexpected NAB input")
                    value = request(point)
                    require(value == 0.5, "Unexpected null score")
                    times.append(datetime.fromisoformat(point["timestamp"]))
                    values.append(value)
            require(len(values) == int(row["native_or_project_limit"]), "Truncated stream")
            predictions[key] = values
            bounds = [tuple(datetime.fromisoformat(v) for v in pair) for pair in windows[key]]
            replay.append((times, values, bounds, key))
            print("Stream", len(replay), len(times), flush=True)
        thresholds = calibration(data, predictions)
        by_profile = {}
        for key, config in profiles.items():
            costs = config["CostMatrix"]
            sweep = mod.Sweeper(probationPercent=0.15, costMatrix=costs)
            native = [sweep.scoreDataSet(*r, thresholds[key])[1] for r in replay]
            require(all(x is not None for x in native), "Unmatched native stream")
            n = [len(r[2]) for r in replay]
            stats = normalize(
                [v.score for v in native],
                [-m * costs["fnWeight"] for m in n],
                [m * costs["tpWeight"] for m in n],
            )
            by_profile[key] = dict(**stats, threshold=thresholds[key])
        return dict(
            method="Original NullDetector constant 0.5",
            archived_source=sha(z.read(official[0])),
            streams=len(predictions),
            rows=sum(map(len, predictions.values())),
            profiles=by_profile,
            threshold_source="Only Dev",
            no_prefetch=True,
        )


def hpob(home):
    import random
    import numpy as np
    from protocols.hpob.run import FILES, SPLITS, TRIALS, module, Record, verify_row

    cache = home / "bench-cache"
    data = cache / "hpob"
    path = data / "methods/random_search.py"
    for f, h in (FILES | SPLITS).items():
        if f not in ("meta-test-dataset.json", "meta-validation-dataset.json"):
            require(digest(data / f) == h, "HPO-B release")
    expected = read(home / "bench-results/hpob-callback.json")
    source = json.loads((data / "meta-train-dataset.json").read_bytes())
    inits = read(data / "bo-initializations.json")
    cls = module(data / "hpob_handler.py", "hpob_handler").HPOBHandler
    rng = expected["random_state"]
    random.setstate((rng[0], tuple(rng[1]), rng[2]))
    checks = []
    for test in expected["fixtures"]:
        require(test["stage"] == "fit", "Training tables only")
        sp, ds = test["table"].split("/")
        key = sp, ds, test["initialization"]
        hp = cls.__new__(cls)
        hp.meta_test_data = {sp: {ds: source[sp][ds]}}
        hp.bo_initializations = {sp: {ds: inits[sp][ds]}}
        with probe(cache, "hpob", path.read_bytes()) as request:

            class Client:
                def __init__(self, callback):
                    self.callback = callback
                    self.digest = sha256()
                    self.n = 0

                def observe_and_suggest(self, *, X_obs, y_obs, X_pen):
                    for a in (X_obs, y_obs, X_pen):
                        require(a.dtype == np.dtype("float64"), "Unexpected dtype")
                        self.digest.update(a.tobytes())
                    payload = (
                        dict(
                            X_obs=X_obs.tolist(),
                            y_obs=y_obs.tolist(),
                            X_pen=X_pen.tolist(),
                            replay_rng=random.getstate(),
                        )
                        if self.n == 0
                        else dict(observation=y_obs[-1].tolist())
                    )
                    k, h = self.callback(payload)
                    require(h == self.digest.hexdigest(), "Different original callback arrays")
                    require(k == random.randint(0, len(X_pen) - 1), "Unexpected published reference action")
                    self.n += 1
                    return k

            client = Client(request)
            record = Record(client)
            history = hp.evaluate(record, *key, n_trials=TRIALS)
            result = dict(key=key, offsets=record.offsets, incumbent=list(map(float, history)))
            verify_row(hp, key, result)
            require(
                sha(encode(result)) == test["result_sha256"]
                and client.digest.hexdigest() == test["public_inputs"],
                "HPO-B bridge",
            )
            checks.append(
                dict(
                    stage="fit",
                    calls=client.n,
                    initial_best=test["initial_at_best"],
                    callback_arrays_exact=True,
                )
            )
    return dict(fit_fixtures=checks, method=digest(path), test_and_validation_tables_read=False)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("task", choices=("movielens", "nab", "m4", "hpob"))
    p.add_argument("--home", type=Path, default=REPO.parent)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    check = {"movielens": movie, "m4": m4, "nab": nab, "hpob": hpob}[a.task]
    result = check(a.home.resolve())
    publish(
        dict(
            task=a.task,
            worker=digest(CLIENT),
            verification=result,
            model_calls=0,
            new_test_predictions=0,
            scope="Network-free local reference, no model or selected condition.",
        ),
        a.out,
    )
