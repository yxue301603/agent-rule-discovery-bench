"""Run the original AgenticBBO numerical baseline for a complete paper family."""
import argparse
import collections
import contextlib
import csv
import hashlib
import http.server
import importlib.metadata
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import threading

REV = 'a93ba3fc1b53246a81646552f1af54881c349493'
TREE = 'ad967c8f23c56160544f6208e5570db14467a7061402a2bb072ab07328cbe80e'
# Family -> number of tasks, shared observations, new evaluations, primary metric.
CONTRACT = {'BBOPlace': (12, 50, 200, 'hpwl'), 'BBOB': (24, 20, 100, 'value'),
            'HPO': (25, 5, 25, 'loss')}


def read(path):
    return json.loads(path.read_bytes())


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def source_digest(root):
    files = [p for p in (root/'bbo').rglob('*') if p.is_file() and '__pycache__' not in p.parts]
    files.extend([root/'pyproject.toml', root/'uv.lock'])
    h = hashlib.sha256()
    for key in sorted(p.relative_to(root).as_posix() for p in files):
        h.update(key.encode() + b'\0' + hashlib.sha256((root/key).read_bytes()).digest())
    return h.hexdigest()


def family_contract(root, family):
    require(source_digest(root) == TREE, 'Upstream source/asset digest mismatch. Use the pinned archive with LF endings.')
    assets = root/'bbo/experiments/assets'
    rows = [r for r in read(assets/'main.json') if r['family'] == family]
    with (assets/'anchor_inventory.csv').open(encoding='utf8', newline='') as fp:
        anchors = [r for r in csv.DictReader(fp)
                   if r['panel']=='main' and r['method']=='GP' and r['family']==family]
    count, initial, budget, metric = CONTRACT[family]
    tasks = {r['task'] for r in rows}
    keys = {(task, seed) for task in tasks for seed in (2,3)}
    require(len(tasks) == count and len(rows) == 4*count and
            {(r['task'],r['seed']) for r in rows} == {(t,i) for t in tasks for i in range(2,6)},
            'Invalid task manifest')
    refs = {(r['task'],int(r['seed'])):r for r in anchors}
    require(set(refs) == keys and len(anchors) == len(keys), 'Missing/duplicate main GP reference')
    cases = []
    for row in rows:
        key = row['task'], row['seed']
        if key not in refs:
            continue  # Contracts 4 and 5 are not the paper main panel.
        ref = refs[key]
        card = read(assets/'main'/f'{key[0]}__s{key[1]}.json')
        require(card['row'] == row and card['objective'] == {'direction':'minimize','name':metric},
                'Task identity or objective changed')
        require((row['initial'], row['budget'], row['total']) == (initial, budget, initial+budget),
                'Wrong main budget')
        prefix = card['initial_history']
        require(len(prefix) == initial and ref['status']=='valid' and
                min(t['objectives'][metric] for t in prefix) == -float(ref['b']),
                'Wrong initial observations or GP anchor')
        cases.append((row, ref, prefix))
    return cases


@contextlib.contextmanager
def service(family):
    if family != 'BBOPlace':
        yield None
        return
    # Use only the upstream repair and evaluation implementation. Bind to loopback.
    from bbo.tasks.bboplace.local_service import _Handler, BBOPlaceLocalBridge
    handler = type('LocalPlacement', (_Handler,), {'bridge': BBOPlaceLocalBridge()})
    with http.server.ThreadingHTTPServer(('127.0.0.1',0), handler) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}'
        finally:
            server.shutdown()
            worker.join()


def validate_trials(rows, prefix, expected, metric):
    require(len(rows) == expected, 'Incomplete trajectory, carry-forward is disabled')
    for i, row in enumerate(rows):
        require(row['trial_id']==i and row['status']=='success', 'Missing, failed or out-of-order evaluation')
        score = row['objectives'][metric]
        require(type(score) in (float,int) and math.isfinite(score), 'Invalid objective')
        if i < len(prefix):
            require(row['objectives']==prefix[i]['objectives'] and row['config']==prefix[i]['config'],
                    f'Frozen prefix mismatch at {i}')


def raw_objective(metric, task):
    if metric=='loss':
        return 'mse' if task.startswith('hpo_bayesmark_diabetes_') else 'accuracy'
    return {'value':'loss','hpwl':'hpwl'}[metric]


def check_journal(path, rows, initial, metric, task=''):
    journal = path/'host_evaluations'/'evaluations'
    expected = {f'{tag}_{i}.json' for tag in ('request','response') for i in range(initial,len(rows))}
    require({f.name for f in journal.glob('*.json')}==expected, 'Unmatched evaluator records')
    for i, row in enumerate(rows[initial:], initial):
        req = read(journal/f'request_{i}.json')
        resp = read(journal/f'response_{i}.json')
        require(req == {'trial_id': i, 'config': row['config']} and resp['status']=='success',
                'Evaluator request or status mismatch')
        raw = resp['objectives']
        required = raw_objective(metric,task)
        require(set(raw)=={required} and type(raw[required]) in (float,int), 'Incorrect raw objective')
        actual = 1-raw['accuracy'] if required=='accuracy' else raw[required]
        require(actual == row['objectives'][metric], f'Evaluator mismatch at {i}')


def check_holdout(path, summary, task):
    holdout = path/'host_evaluations'/'holdout'
    request = read(holdout/'request_incumbent.json')
    response = read(holdout/'response_incumbent.json')
    final = summary['final_evaluation']
    key = 'holdout_'+raw_objective('loss',task)
    require(request=={'config': summary['incumbents'][-1]['config']} and
            request['config']==final['suggestion']['config'] and
            final['status']==response['status']=='success' and
            response['objectives']==final['objectives']=={} and
            final['metrics']==response['metrics'] and math.isfinite(response['metrics'][key]) and
            response['metadata']['evaluation_split']=='test' and
            response['metadata']['optimizer_feedback'] is False and
            final['suggestion']['metadata']['optimizer_feedback'] is False,
            'Invalid HPO terminal evaluation or test value used as feedback')


def score_case(path, case, algorithm):
    from bbo.experiments.scoring import VERSION, score_losses
    row, ref, prefix = case
    family = row['family']
    metric = CONTRACT[family][3]
    settings = read(path/'settings.json')
    require(settings['row']==row and settings['suite']=='main' and settings['algorithm']==algorithm
            and settings['profile'] is None and settings['information']=='full' and settings['tools']=='T0'
            and settings['scoring']==VERSION, 'Unexpected source, tool menu, model or protocol')
    trials = path/'trials.jsonl'
    rows = [json.loads(line) for line in trials.read_bytes().splitlines()]
    validate_trials(rows, prefix, row['total'], metric)
    check_journal(path, rows, row['initial'], metric, row['task'])
    result, quality, _ = score_losses([r['objectives'][metric] for r in rows],
          row['initial'], row['budget'], upper_loss=-float(ref['u']) if ref['u'] else None,
          gp_loss=-float(ref['r']), family=family)
    require(result['filled_checkpoints']==0 and len(quality)==row['budget'] and
            result['normalization_mode']==ref['mode'] and
            str(result['gp_anchor_used'])==ref['gp_anchor_used'] and
            (result['scale_source'] or '')==ref['scale_source'] and
            result['exponential_scale']==(float(ref['scale']) if ref['scale'] else None),
            'Scoring mismatch')
    summary = read(path/'summary.json')
    if family=='HPO':
        check_holdout(path,summary,row['task'])
    require(summary['task_name']==row['visible_task_id'] and summary['seed']==row['seed']
            and summary['algorithm_name']==algorithm and summary['n_completed']==row['total']
            and summary['best_primary_objective']==result['final_loss'], 'Upstream summary mismatch')
    return dict(task=row['task'], seed=row['seed'], metric=metric, initial=row['initial'],
                **result, trials_sha256=hashlib.sha256(trials.read_bytes()).hexdigest())


def aggregate(rows, family, algorithm):
    n, initial, budget, metric = CONTRACT[family]
    by_task = collections.defaultdict(dict)
    for row in rows:
        require(row['observed_new']==budget and row['initial']==initial and row['metric']==metric
                and math.isfinite(row['composite_score']), 'Observation or score mismatch')
        by_task[row['task']][row['seed']] = row['composite_score']
    require(len(rows)==n*2 and len(by_task)==n and all(set(v)=={2,3} for v in by_task.values()),
            'Cannot aggregate an incomplete or duplicated family')
    scores = {k: math.fsum(v.values())/2 for k,v in by_task.items()}
    return dict(upstream=REV, panel='main', family=family, method=algorithm, task_scores=scores,
                family_score=math.fsum(scores.values())/n, cases=rows)


def audit_agent(root, out, cases):
    """Run the upstream MockAgentEngine context audit, never a model."""
    expected = {'passed':True, 'execution_backend':'isolated_docker', 'cpu':32.0,
                'context_access':'on_demand', 'persistent':True, 'timeout':None, 'native_tool_limit':0,
                'benchmark_tools':sorted(('get_incumbent','get_search_space','get_task_context',
                                          'get_trial_history','submit_candidate','write_candidate'))}
    out.mkdir(parents=True, exist_ok=False)
    env = dict(os.environ, PYTHONUTF8='1', PYTHONNOUSERSITE='1')
    env.pop('PYTHONPATH',None)
    for row, _, prefix in cases:
        dest = out/row['case_id']
        argv = [sys.executable,'-m','bbo.run','--suite','main','--task',row['task'],
                '--seed',str(row['seed']),'--algorithm','agentic','--tools','T0',
                '--dry-run','--output',str(dest)]
        completed = subprocess.run(argv, cwd=root, env=env, stdout=subprocess.PIPE, check=True)
        info = json.loads(completed.stdout)
        require(info['status']=='prepared' and info['model_calls']==info['objective_calls']==0 and
                info['initial']==row['initial'] and info['budget']==row['budget'], 'Not a dry run')
        require(read(dest/'runtime_audit.json')==expected, 'Agent context or tool settings changed')
        require((dest/'first_prompt.txt').stat().st_size>0, 'Missing initial prompt')
        actual = read(dest/'shared_initial.json')
        require(len(actual)==len(prefix) and all(a['trial_id']==i and a['config']==b['config']
                and a['objectives']==b['objectives'] for i,(a,b) in enumerate(zip(actual,prefix))),
                'Agent did not receive the released prefix')
        print('Prepared', row['case_id'], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('check','run','verify','audit-agent'))
    parser.add_argument('--upstream', type=Path, required=True)
    parser.add_argument('--family', choices=tuple(CONTRACT), default='BBOPlace')
    parser.add_argument('--algorithm', choices=('random','sobol'), default='random')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--resume', action='store_true', help='Validate completed cases and run missing cases')
    args = parser.parse_args()
    if args.resume and args.command!='run':
        parser.error('--resume is only valid for run')
    if args.command=='check' and args.output:
        parser.error('--output is only valid for run or verify')
    root = args.upstream.resolve()
    cases = family_contract(root,args.family)
    print(f'{args.family}: {len(cases)} matched main runs at {cases[0][0]["initial"]}+{cases[0][0]["budget"]}',flush=True)
    if args.command == 'check':
        return
    if not args.output:
        parser.error('--output is required')
    out = args.output.resolve()
    require(not out.is_relative_to(root), 'Keep outputs outside the source tree')
    sys.path.insert(0, str(root))
    if args.command=='audit-agent':
        require(args.algorithm=='random', 'audit-agent uses the upstream T0 agent, omit --algorithm')
        audit_agent(root, out, cases)
        return
    if args.command == 'run':
        require(os.name=='posix', 'Official CLI needs Linux (fcntl); use a Linux environment')
        if args.algorithm=='sobol':
            try:
                torch = importlib.metadata.version('torch').split('+')[0]
            except importlib.metadata.PackageNotFoundError as exc:
                raise RuntimeError('Sobol needs torch 2.11.0, see the installation note') from exc
            require(torch=='2.11.0', 'Use the pinned Sobol dependency')
        out.mkdir(parents=True, exist_ok=args.resume)
    allowed = {r['case_id'] for r,_,_ in cases} | {'scores.json'}
    require(all(p.name in allowed and not p.is_symlink() for p in out.iterdir()),
            'Output directory has unrelated content')
    records = []
    context = service(args.family) if args.command=='run' else contextlib.nullcontext()
    with context as url:
        for case in cases:
            row = case[0]
            dest = out/row['case_id']
            if args.command=='run' and not dest.exists():
                argv = [sys.executable,'-m','bbo.run','--suite','main','--task',row['task'],
                        '--seed',str(row['seed']),'--algorithm',args.algorithm,'--output',str(dest)]
                if url:
                    argv.extend(['--placement-url',url])
                env = dict(os.environ, PYTHONUTF8='1', PYTHONNOUSERSITE='1', NO_PROXY='127.0.0.1,localhost',
                           no_proxy='127.0.0.1,localhost')
                env.pop('PYTHONPATH',None)
                subprocess.run(argv, cwd=root, env=env, check=True)
            # Never silently resume an incomplete evaluator journal.
            result = score_case(dest,case,args.algorithm)
            records.append(result)
            print(row['case_id'],result['composite_score'],flush=True)
    aggregate_result = aggregate(records,args.family,args.algorithm)
    destination = out/'scores.json'
    if args.command=='run' and not destination.exists():
        data = json.dumps(aggregate_result,indent=2,allow_nan=False)+'\n'
        with destination.open('x',encoding='utf8') as f:
            f.write(data)
    require(aggregate_result==read(destination), 'Summary does not match original journals')
    print('Verified family score',aggregate_result['family_score'])


if __name__=='__main__':
    main()
