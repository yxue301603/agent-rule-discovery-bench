"""Run the pinned main-panel Random Search baseline on Fit and Dev only."""
import argparse
from collections import Counter
from dataclasses import replace
from pathlib import Path
import sys
from types import ModuleType

from protocols.agentic_bbo.run import REV, TREE, family_contract
from .common import ARCHIVE, index, lock_input, publish, require, rows


def backend(root):
    """Avoid importing optional agent backends that require Unix sockets on Windows."""
    sys.path.insert(0, str(root))
    import bbo
    require(Path(bbo.__file__).resolve().parent == root/'bbo', 'Unexpected bbo installation')
    for name in ['bbo.algorithms', 'bbo.algorithms.traditional']:
        require(name not in sys.modules, 'Run in a clean Python process')
        module = ModuleType(name)
        module.__package__ = name
        module.__path__ = [str(root.joinpath(*name.split('.')))]
        sys.modules[name] = module
    from bbo.algorithms.traditional.random_search import RandomSearchAlgorithm
    return bbo, RandomSearchAlgorithm


def audit(root):
    root = root.resolve()
    cases = family_contract(root, 'BBOPlace')  # checks upstream code AND all assets before import
    archive = ARCHIVE/'agentic_bbo.csv'
    lock_input(archive)
    records = [r for r in rows(archive) if r['family']=='BBOPlace' and r['method']=='random']
    previous = {r['task']+'/'+r['seed']:r for r in records}
    manifest = {r['case_id']:r for r in index('macro')}
    require(len(records)==len(previous)==len(manifest)==24 and previous.keys()==manifest.keys(),
            'Incomplete or duplicated archive')
    bbo, RandomSearchAlgorithm = backend(root)
    from bbo.core import TrialObservation
    from bbo.experiments.scoring import score_losses
    from bbo.experiments.tasks import PaperTask
    from bbo.tasks.bboplace.local_service import BBOPlaceLocalBridge
    bridge = BBOPlaceLocalBridge()
    log = []

    def post_json(url, payload, timeout):
        log.append(1)
        return bridge.evaluate_payload(payload)

    results = []
    for row, ref, prefix in cases:
        name, seed = row['task'], row['seed']
        key = name+'/'+str(seed)
        part = manifest[key]['part']
        if part=='test':
            continue
        require(part in ('fit','dev') and int(manifest[key]['native_or_project_limit'])==row['budget'],
                'Unexpected split/budget')
        paper = PaperTask(name, suite='main', seed=seed)
        history = paper.prefix
        require(all(t.suggestion.config==p['config'] and t.objectives==p['objectives']
                    for t,p in zip(history,prefix,strict=True)), 'Incorrect shared prefix')
        # Same initialization as bbo/experiments/numerical.py. Placement has no logit warp.
        init = dict(strategy='fixed_configurations', seed=seed, count=len(history),
                    configurations=[t.suggestion.config for t in history], source='verified_shared_prefix')
        spec = replace(paper.spec, metadata={'benchmark_protocol':
                       dict(name='wf130_shared_prefix', initialization=init)})
        algo = RandomSearchAlgorithm()
        algo.setup(spec, seed=seed)
        algo.replay(history)
        task = bbo.create_task(name, seed=seed, max_evaluations=row['total'], post_json=post_json)
        losses = [t.objectives['hpwl'] for t in history]
        before = len(log)
        try:
            for trial_id in range(row['initial'], row['total']):
                proposal = replace(algo.ask(), trial_id=trial_id)
                result = task.evaluate(proposal)
                observed = TrialObservation.from_evaluation(proposal, result)
                require(observed.success, 'Repair or evaluation failed for '+key)
                algo.tell(observed)
                losses.append(observed.objectives['hpwl'])
        finally:
            task.cleanup()
        require(len(log)-before==row['budget'], 'Unexpected physical evaluation count')
        scores, _, _ = score_losses(losses, initial=row['initial'], budget=row['budget'],
                                    upper_loss=-float(ref['u']) if ref['u'] else None,
                                    gp_loss=-float(ref['r']), family='BBOPlace')
        for field in ('observed_new','filled_checkpoints','initial_loss','final_loss',
                      'anytime_score','final_score','composite_score'):
            require(scores[field]==float(previous[key][field]), 'Archive mismatch: '+key+' '+field)
        results.append(dict(case_id=key, part=part, initial=len(prefix), new=row['budget'],
                            initial_loss=scores['initial_loss'], final_loss=scores['final_loss'],
                            composite_score=scores['composite_score']))
    require(Counter(r['part'] for r in results)=={'fit':10,'dev':6} and len(log)==3200,
            'Incorrect replay coverage')
    return dict(task='macro', upstream=REV, source_tree=TREE, method='RandomSearchAlgorithm',
                checked_fields='initial/final HPWL, new and filled counts, anytime/final/composite scores',
                fresh_evaluations=len(log), fresh_test_evaluations=0, runs=results)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--upstream', type=Path, required=True)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    publish(audit(args.upstream), args.out)
