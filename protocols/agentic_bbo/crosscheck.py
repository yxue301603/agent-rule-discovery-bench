"""Compare every scored case against the upstream bbo-score command, without evaluating a candidate."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

if __package__:
    from .run import CONTRACT, family_contract, read, require
else:
    from run import CONTRACT, family_contract, read, require


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--upstream', required=True,type=Path)
    parser.add_argument('--output', required=True,type=Path)
    args = parser.parse_args()
    root, out = args.upstream.resolve(), args.output.resolve()
    data = read(out/'scores.json')
    family = data['family']
    cases = family_contract(root,family)
    n, init, budget, metric = CONTRACT[family]
    require(len(cases)==len(data['cases'])==n*2, 'Missing cases')
    env = dict(os.environ, PYTHONUTF8='1', PYTHONNOUSERSITE='1')
    env.pop('PYTHONPATH',None)
    for (row,ref,_), score in zip(cases,data['cases'],strict=True):
        require((row['task'], row['seed'])==(score['task'], score['seed']), 'Case mismatch')
        trials=out/row['case_id']/'trials.jsonl'
        argv = [sys.executable,'-m','bbo.experiments.report',str(trials),
                '--family',family,'--metric',metric,'--direction','minimize',
                '--initial',str(init),'--budget',str(budget),'--gp-loss='+str(-float(ref['r']))]
        if ref['u']:
            argv += ['--upper-loss='+str(-float(ref['u']))]
        report = json.loads(subprocess.check_output(argv,cwd=root,env=env))
        require(all(score[k]==v for k,v in report['result'].items()), 'Score differs from bbo-score')
        require(len(report['normalized_checkpoints'])==budget, 'Missing checkpoint')
    print(f'{family}: {len(cases)} cases match upstream bbo-score')


if __name__ == '__main__':
    main()
