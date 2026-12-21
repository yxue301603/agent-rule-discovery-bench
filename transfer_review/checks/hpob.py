"""Audit official discrete HPO-B source, initialization sets and normalization.
No new BO algorithm, no swapping Dev into the evaluation slot, no imputation.
"""
import argparse
import ast
from collections import Counter
import importlib.util
import inspect
import json
from pathlib import Path
from .common import require, publish, digest, index
from protocols.hpob.run import FILES, SPLITS, SEEDS, TRIALS, REV


def audit(root):
    import numpy as np
    for name, wanted in (FILES | SPLITS).items():
        require(digest(root / name) == wanted, 'Changed HPO-B file: '+name)
    src = root / 'hpob_handler.py'
    spec = importlib.util.spec_from_file_location('verified_hpob', src)
    upstream = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(upstream)
    # Read only the unmodified, stateless normalization method. The regular
    # constructor loads Test even if a caller only intended to read Dev.
    handler = object.__new__(upstream.HPOBHandler)
    default = inspect.signature(handler.evaluate).parameters['n_trials'].default
    tree = ast.parse(src.read_text('utf8'))
    method = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name=='evaluate')
    attrs = {node.attr for node in ast.walk(method) if isinstance(node,ast.Attribute)}
    require('meta_test_data' in attrs and 'meta_validation_data' not in attrs, 'Check evaluation binding')
    init = json.loads((root/'bo-initializations.json').read_bytes())
    manifest = list(index('hpob'))
    splits = {}
    sets = {}
    constant_config_counts = {}
    for phase, label in [('fit','train'), ('dev','validation'), ('test','test')]:
        data = json.loads((root / f'meta-{label}-dataset.json').read_bytes())
        groups = {r['group'] for r in manifest if r['part']==phase}
        require({f'{s}/{d}' for s in data for d in data[s]} == groups, 'Incorrect meta-split')
        counts = Counter(combinations=len(groups), constant=0, nonfinite_groups=0, nonfinite_values=0,
                         fewer_than_105=0, strict_errors=0, flat_inits=0, no_remaining=0)
        sets[phase] = {k.split('/')[1] for k in groups}
        flat_sizes = []
        for pair in sorted(groups):
            space, ds = pair.split('/')
            obj = data[space][ds]
            y = np.asarray(obj['y'],dtype=np.float64)
            n = len(obj['X'])
            x = np.asarray(obj['X'], dtype=np.float64)
            require(x.ndim==2 and np.isfinite(x).all(), 'Invalid configuration matrix')
            counts['duplicate_config_rows'] += n - np.unique(x, axis=0).shape[0]
            require(y.size == n and np.isfinite(y).all(), 'Missing or invalid response')
            counts['configurations'] += n
            counts['fewer_than_105'] += int(n < TRIALS + 5)
            flat = bool(np.all(y==y.flat[0]))
            if flat:
                flat_sizes.append(n)
            counts['constant'] += int(flat)
            try:
                with np.errstate(divide='raise', invalid='raise'):
                    normal = handler.normalize(y)
            except FloatingPointError:
                counts['strict_errors'] += 1
                require(flat,'Unexpected normalization exception')
                with np.errstate(divide='ignore', invalid='ignore'):
                    normal = handler.normalize(y)
            bad = int(np.count_nonzero(~np.isfinite(normal)))
            require(bad==(n if flat else 0), 'Unaccounted nonfinite outputs')
            counts['nonfinite_values'] += bad
            counts['nonfinite_groups'] += int(bool(bad))
            if not flat:
                require(float(normal.min())==0.0 and float(normal.max())==1.0,'Wrong normalization range')
                at_max = normal.reshape(-1)==normal.max()
                num_best = int(at_max.sum())
            for seed in SEEDS:
                ids = init[space][ds][seed]
                require(len(set(ids)) == len(ids) == 5 and all(type(i) is int and 0<=i<n for i in ids),
                        'Invalid initialization')
                counts['starting_sets'] += 1
                counts['flat_inits'] += int(flat)
                counts['no_remaining'] += int(len(ids)==n)
                if not flat and n > len(ids):
                    # evaluate() checks the incumbent only AFTER the next query.
                    # Without a hit, exhaust all non-maximal rows, then one maximum.
                    already = bool(at_max[ids].any())
                    bound = 1 if already else min(TRIALS, n - len(ids) - num_best + 1)
                    counts['nonflat_starts_at_best'] += int(already)
                    if phase=='test':
                        counts['max_new_under_native_stop'] += bound
                        counts['nominal_new_limit'] += TRIALS
                        counts['initial_rows'] += len(ids)
        splits[phase] = dict(counts)
        constant_config_counts[phase] = sorted(flat_sizes)
        del data, obj, normal, y, x
    return dict(task='hpob', version=REV, method='HPOBHandler.normalize', evaluator_reads='meta_test_data',
                interface_default=default, repository_example=TRIALS, splits=splits,
                constant_group_sizes=constant_config_counts, test_datasets=len(sets['test']),
                test_datasets_in_train=len(sets['test'] & (sets['dev']|sets['fit'])),
                treatment='No new Dev trajectory or normalized aggregate. No relabeling, filling or exclusion.')


if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data',type=Path,required=True)
    p.add_argument('--out',type=Path)
    args=p.parse_args()
    publish(audit(args.data),args.out)
