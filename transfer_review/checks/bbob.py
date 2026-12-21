"""COCO example compatibility check. No changes to objective, starts, fmin or scoring.
Only the already approved per-instance cap is imposed. No new optimization on Test.
"""
import argparse
import json
from collections import Counter, defaultdict
import math
from hashlib import sha256
import os
from pathlib import Path
import tempfile
from .common import ARCHIVE, BASE, digest, index, lock_input, publish, require, rows
from protocols.bbob.run import YEAR, INSTANCES, files_hash, versions, EXAMPLE_FOLDERS
from protocols.bbob.index_cache import local_cocopp, load_catalogs


class LimitReached(Exception):
    pass


class Capped:
    """The counter is host owned. Native repeated/verification calls all count."""

    def __init__(self, problem, limit):
        self.problem, self.limit = problem, limit
        self.calls = 0
        self.first_hit = None

    def __call__(self, point):
        if self.calls >= self.limit:
            raise LimitReached
        value = self.problem(point)
        self.calls += 1
        if self.first_hit is None and self.problem.final_target_hit:
            self.first_hit = self.calls
        return value


def run():
    import cocoex
    import numpy as np
    from scipy.optimize import fmin
    parts = {x['case_id']: x for x in index('bbob')}
    lock_input(ARCHIVE/'coco_bbob.csv')
    trials = [t for t in rows(ARCHIVE/'coco_bbob.csv') if t['solver'] == 'nelder-mead']
    published = {f"f{int(t['function']):02d}/d{t['dimension']}/i{t['instance']}": t for t in trials}
    require(len(trials) == len(published) == 2160 and published.keys() == parts.keys(),
            'Missing or duplicate BBOB record')
    suite = cocoex.Suite('bbob', YEAR, '')
    repeat = cocoex.ExperimentRepeater(1)
    rng = BASE / 'reference' / 'nelder_mead_rng.json'
    # Public file has LF line endings. The archived Windows copy uses CRLF.
    require(digest(rng)=='22bad680a55727fea9dfa09990242d98ded6a7665f25add47057b99352025266'
            and sha256(rng.read_bytes().replace(b'\n',b'\r\n')).hexdigest()==
            '4cfa208bfc6b983d039601958233d038d52446682b944cfc7e06c0cb8a983d43',
            'Use the recorded example RNG state, never an ad hoc seed')
    original = np.random.get_state()
    kind, keys, pos, cached, value = json.loads(rng.read_bytes())
    np.random.set_state((kind, np.asarray(keys, dtype=np.uint32), pos, cached, value))
    counts = defaultdict(Counter)
    hits = {}
    try:
        for problem in suite:
            f, n, i = problem.id_triple
            key = f'f{f:02d}/d{n}/i{i}'
            rec = parts[key]
            phase = rec['part']
            if phase == 'test':
                require(i in INSTANCES[-5:], 'Do not skip a proposal preceding a training instance')
                # The original example consumes a proposal for every instance.
                # Preserve that RNG stream without making any Test evaluations.
                problem.initial_solution_proposal(list(INSTANCES).index(i))
                require(problem.evaluations == 0, 'Unexpected Test evaluation')
                continue
            require(phase in ('fit','dev') and key not in hits, 'Wrong training manifest')
            # Upstream selects the proposal according to number of earlier
            # instances of the same (f,d). Held-out IDs occur only at the end.
            require(sum(repeat.trials(problem)) == list(INSTANCES).index(i), 'Start order differs')
            limit = int(rec['native_or_project_limit'])
            require(limit == 100*n and problem.evaluations == 0, 'Wrong cap or starting count')
            fun = Capped(problem, limit)
            c = counts[phase]
            c['instances'] += 1
            c['cap_total'] += limit
            start = repeat.initial_solution_proposal(problem)
            try:
                best = fmin(fun, start, disp=False)
                fun(best)
                c['completed_with_final_evaluation'] += 1
            except LimitReached:
                c['blocked_extra_call'] += 1
            repeat.track(problem)
            c['native_evaluations'] += problem.evaluations
            c['reached_target'] += int(problem.final_target_hit)
            hits[key] = fun.first_hit
            old = published[key]
            actual = int(old['evaluations'])
            c['original_evaluations'] += actual
            c['original_hits'] += int(old['final_target_hit'])
            require(fun.calls == problem.evaluations == min(actual, limit),
                    f'Count mismatch at {key}: {problem.evaluations} versus {min(actual, limit)}')
            if actual <= limit:
                require(int(problem.final_target_hit) == int(old['final_target_hit']),
                        'Different native final hit flag at '+key)
    finally:
        np.random.set_state(original)
        suite.free()
    require(set(hits) == {k for k,v in parts.items() if v['part'] != 'test'}, 'Missing train cases')
    return dict(counts), hits


def hit_digest(values):
    body = json.dumps(values,sort_keys=True,separators=(',',':')).encode('ascii')
    return sha256(body).hexdigest()


def read_observer(old, cache):
    data = json.loads((old/'summary.json').read_bytes())
    raw = old/'exdata'
    require(files_hash(raw) == data['raw_sha256'], 'Changed observer output')
    require(data['solver'] == 'nelder-mead', 'Expected a Nelder-Mead observer')
    require(data['raw_sha256'] == '9205df4210702a0990c5b114eef8ae0438220a40727e2d0b673ef5dfaa6ea667',
            'This check requires the original observation archive, not a different run')
    assignments = {t['case_id']: t['part'] for t in index('bbob')}
    counts = defaultdict(Counter)
    seen = set()
    expected_hits = {}
    with tempfile.TemporaryDirectory() as scratch:
        os.environ['MPLCONFIGDIR'] = scratch
        with local_cocopp(load_catalogs(cache)) as cp:
            ds = cp.pproc.DataSetList(str(raw / EXAMPLE_FOLDERS['nelder-mead']))
            require(len(ds) == 144, 'Missing function/dimension combinations')
            for case in ds:
                require(case.precision == 1e-8 and list(case.instancenumbers) == list(INSTANCES),
                        'Unexpected target or order')
                for i, calls, t in zip(case.instancenumbers,case.readmaxevals,
                                       case.detEvals([case.precision])[0],strict=True):
                    k = f'f{case.funcId:02d}/d{case.dim}/i{i}'
                    require(k not in seen, 'Repeated record')
                    seen.add(k)
                    limit = 100 * case.dim
                    c = counts[assignments[k]]
                    c['instances'] += 1
                    c['over_cap'] += int(calls > limit)
                    c['first_hit_too_late'] += int(math.isfinite(t) and t > limit)
                    c['first_hit_within_cap'] += int(math.isfinite(t) and t <= limit)
                    if assignments[k] != 'test':
                        expected_hits[k] = int(t) if math.isfinite(t) and t <= limit else None
    require(seen == assignments.keys(), 'Incomplete observer')
    return dict(raw_sha256=data['raw_sha256'], capped_fit_dev_sha256=hit_digest(expected_hits),
                counts=dict(counts))


def validate_hits(hits, observed):
    expected = {t['case_id'] for t in index('bbob') if t['part']!='test'}
    require(hits.keys()==expected and hit_digest(hits)==observed['capped_fit_dev_sha256'],
            'Fit/Dev case IDs or first hits differ from archived observer')
    entries = {k:dict(v) for k,v in observed['counts'].items()}
    for part in ('fit','dev'):
        entries[part]['matched_first_hit_or_miss'] = entries[part]['instances']
    return entries


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--observer', type=Path)
    parser.add_argument('--catalogs', type=Path)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    require(bool(args.observer)==bool(args.catalogs), 'Supply both observer and catalogs or neither')
    lock = versions()
    runs, hits = run()
    result = dict(task='bbob', source_sha256=digest(ARCHIVE/'coco_bbob.csv'), solver='scipy.optimize.fmin',
                  updates='approved 100D cap, one original Nelder-Mead trial per Fit/Dev case',
                  executed=runs, target_delta=1e-8, fresh_test_calls=0,
                  versions={k:lock[k] for k in ('coco-experiment','cocopp','scipy','numpy')})
    reference = json.loads((BASE/'reference'/'bbob_observer.json').read_bytes())
    if args.observer:
        require(read_observer(args.observer,args.catalogs)==reference,'Changed observer reference')
    result['archive_only'] = validate_hits(hits,reference)
    publish(result,args.out)


if __name__ == '__main__':
    main()
