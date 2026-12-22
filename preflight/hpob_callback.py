"""Exercise HPO-B's *published callback* without opening the Test table.
Use train rows as API fixtures only. This does not define a Dev assessment.
"""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import random
import numpy as np
from protocols.hpob.run import FILES, SPLITS, SEEDS, TRIALS, Record, module, verify_row
from transfer_review.checks.common import require, index, digest, publish
from transfer_review.review import encode


class Pending:
    """Recipient retains X_pen and removes its chosen row on each observation.
    This is a transport optimization, tested against every argument from upstream.
    Never pass y for an unqueried row to the recipient.
    """

    def __init__(self, method):
        self.method = method
        self.inputs = sha256()
        self.sent = 0
        self.naive = 0
        self.required = None

    def observe_and_suggest(self, *, X_obs, y_obs, X_pen):
        self.naive += X_obs.nbytes + y_obs.nbytes + X_pen.nbytes
        if self.required is None:
            require(len(X_obs) == len(y_obs) == 5, "Expected exactly five observations")
            self.x = X_obs.copy()
            self.y = y_obs.copy()
            self.pen = X_pen.copy()
            self.sent = self.naive
        else:
            # Downloader already knows which X it chose. Only one new response is sent.
            self.x = np.vstack((self.x, self.pen[self.required]))
            self.y = np.vstack((self.y, y_obs[-1:]))
            self.pen = np.delete(self.pen, self.required, axis=0)
            self.sent += y_obs[-1:].nbytes
        for a, b in ((X_obs, self.x), (y_obs, self.y), (X_pen, self.pen)):
            require(
                a.dtype == b.dtype and a.shape == b.shape and a.tobytes() == b.tobytes(),
                "Callback field or order differs",
            )
            self.inputs.update(a.tobytes())
        self.required = self.method.observe_and_suggest(
            X_obs=self.x.copy(), y_obs=self.y.copy(), X_pen=self.pen.copy()
        )
        return self.required


def run(data, rng=None):
    for name, expected in (FILES | SPLITS).items():
        if name in ("meta-test-dataset.json", "meta-validation-dataset.json"):
            continue
        require(digest(data / name) == expected, "Unexpected release")
    Hp = module(data / "hpob_handler.py", "hpob_handler").HPOBHandler
    Method = module(data / "methods/random_search.py", "published_random").RandomSearch
    hp = Hp.__new__(Hp)  # The release constructor unconditionally loads the Test file.
    train = json.loads((data / "meta-train-dataset.json").read_bytes())
    inits = json.loads((data / "bo-initializations.json").read_bytes())
    fit = {r["group"] for r in index("hpob") if r["part"] == "fit"}
    sample = {}
    for sp, dsrows in train.items():
        for ds, pair in dsrows.items():
            require(f"{sp}/{ds}" in fit, "Must be Fit only")
            scores = np.array(pair["y"])
            if len(scores) < TRIALS + 5 or np.max(scores) == np.min(scores):
                continue
            for seed in SEEDS:
                best = np.max(scores[inits[sp][ds][seed]]) == np.max(scores)
                sample.setdefault(bool(best), (sp, ds, seed))
        if len(sample) == 2:
            break
    require(len(sample) == 2, "Expect both early-stop and regular fixtures")
    if rng is not None:
        old = json.loads(rng.read_bytes())["random_state"]
        random.setstate((old[0], tuple(old[1]), old[2]))
    old = random.getstate()
    records = []
    for initial_hit, (sp, ds, seed) in sample.items():
        hp.meta_test_data = {sp: {ds: train[sp][ds]}}
        hp.bo_initializations = {sp: {ds: {seed: inits[sp][ds][seed]}}}
        method = Pending(Method())
        record = Record(method)
        before = random.getstate()
        y = hp.evaluate(record, sp, ds, seed, n_trials=TRIALS)
        result = dict(key=(sp, ds, seed), offsets=record.offsets, incumbent=list(map(float, y)))
        verify_row(hp, result["key"], result)
        random.setstate(before)
        direct = Record(Method())
        raw = hp.evaluate(direct, sp, ds, seed, n_trials=TRIALS)
        require(
            raw == y and record.offsets == direct.offsets and len(y) == TRIALS + 1,
            "Reference actions changed",
        )
        if initial_hit:
            require(len(record.offsets) == 1, "Post-suggestion stop")
        records.append(
            dict(
                initial_at_best=initial_hit,
                calls=len(record.offsets),
                history_size=len(y),
                stage="fit",
                table=f"{sp}/{ds}",
                initialization=seed,
                public_inputs=method.inputs.hexdigest(),
                identical_callbacks=True,
                identical_scores=True,
                all_arrays_bytes=method.naive,
                incremental_bytes=method.sent,
                result_sha256=sha256(encode(result)).hexdigest(),
            )
        )
    return dict(
        task="hpob",
        random_state=old,
        fresh_test_calls=0,
        model_calls=0,
        dev_policy_chosen=False,
        fixtures=records,
        scope="Original method and handler, train-only fixtures, not HPO-B validation scores.",
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data", type=Path, required=True)
    p.add_argument("--out", type=Path)
    p.add_argument("--replay", type=Path)
    args = p.parse_args()
    publish(run(args.data.resolve(), args.replay), args.out)
