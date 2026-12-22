"""Replay the validation split through 450 independently reset offline workers.

Transfer the pool once. Check that every argument reconstructed in the worker
matches the original callback before accepting its pending-row index.
"""

import argparse
import shutil
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from protocols.hpob.run import SPLITS
from transfer_review.checks.common import digest, publish, require
from transfer_review.review import sha

from .hpob import replay
from .worker_io import worker

FIRST = b"""def observe_and_suggest(*, X_obs, y_obs, X_pen):
    assert len(X_obs) == len(y_obs) >= 5
    assert len(X_pen) > 0
    return 0
"""

CALLBACK = b"""
import hashlib as _hashlib
import numpy as _np
import numbers as _numbers

_index = None
def respond(message):
    global _index, _obs, _y, _pool
    if _index is None:
        _obs, _y, _pool = [_np.asarray(message[k],dtype=_np.float64) for k in ("X_obs","y_obs","X_pen")]
    else:
        _obs = _np.vstack((_obs,_pool[_index]))
        _y = _np.vstack((_y, _np.asarray(message["response"]).reshape(1,1)))
        _pool = _np.delete(_pool, _index, axis=0)
    check = _hashlib.sha256()
    for data in (_obs,_y,_pool):
        check.update(data.tobytes())
    idx = observe_and_suggest(X_obs=_obs.copy(),y_obs=_y.copy(),X_pen=_pool.copy())
    if isinstance(idx,bool) or not isinstance(idx,_numbers.Integral) or not 0 <= idx < len(_pool):
        raise ValueError("Index outside the pending pool")
    _index = int(idx)
    return [_index,check.hexdigest()]
"""


class PendingCallback:
    def __init__(self, send):
        self.send = send
        self.first = True

    def observe_and_suggest(self, *, X_obs, y_obs, X_pen):
        if self.first:
            message = {"X_obs": X_obs.tolist(), "y_obs": y_obs.tolist(), "X_pen": X_pen.tolist()}
            self.first = False
        else:
            message = {"response": y_obs[-1].tolist()}
        index, checksum = self.send(message)
        expected = sha256()
        for x in (X_obs, y_obs, X_pen):
            expected.update(x.tobytes())
        require(checksum == expected.hexdigest(), "Reconstructed callback differs")
        return index


def evaluate(cache, source):
    data = cache / "hpob"
    with TemporaryDirectory(prefix="meta-fit-") as directory:
        fit = Path(directory)
        name = "meta-train-dataset.json"
        require(digest(data / name) == SPLITS[name], "Fit data changed")
        shutil.copyfile(data / name, fit / name)
        fit.chmod(0o755)
        (fit / name).chmod(0o444)
        completed = 0

        @contextmanager
        def session():
            nonlocal completed
            with worker(source + b"\n" + CALLBACK, numeric=cache, fit=fit) as send:
                yield PendingCallback(send)
            completed += 1
            if completed % 50 == 0:
                print("Dev starts", completed, flush=True)

        report = replay(data, session=session)
        require(completed == 450, "Worker counter")
        report.update(program=sha(source), adapter=sha(CALLBACK), worker_resets=completed)
        return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    publish(evaluate(args.cache.resolve(), FIRST), args.out)
