"""Audit the public offline score exports without acquiring any benchmark data."""
from collections import Counter, defaultdict
from datetime import datetime
import csv
import itertools
import json
import math
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parent


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def table(name):
    with (ROOT/'evidence'/(name+'.csv')).open(encoding='utf8',newline='') as fp:
        return list(csv.DictReader(fp))


def config(path):
    return json.loads((ROOT/path).read_bytes())


def finite(x):
    value = float(x)
    check(math.isfinite(value), 'Nonfinite value')
    return value


def alchemy():
    rows = table('alchemy')
    ref = config('alchemy/reference_checks.json')
    check([int(r['episode']) for r in rows]==list(range(1000)), 'Wrong Alchemy episodes')
    records = ref['independently_rescored_runs']
    check(len(records)==12 and {r['name'] for r in records}==set(rows[0])-{'episode'}, 'Incomplete Alchemy archive')
    for name in records:
        score = mean(int(r[name['name']]) for r in rows)
        check(score==name['mean_episode_return'], name['name'])
    print('Alchemy: 12 x 1,000 returns match independently rescored summaries')


def coco():
    rows = table('coco_bbob')
    spec = config('bbob/evidence.json')
    required = set(itertools.product(range(1,25),[2,3,5,10,20,40],[*range(1,6),*range(101,111)]))
    check(len(rows)==2*len(required) and len(spec['runs'])==2, 'Wrong COCO inventory')
    for ref in spec['runs']:
        sub = [r for r in rows if r['solver']==ref['solver']]
        check(len(sub)==len(required) and
              {(int(r['function']),int(r['dimension']),int(r['instance'])) for r in sub}==required, 'Wrong COCO keys')
        check(all(r['final_target_hit'] in ('0','1') and int(r['evaluations'])>0 and
                  finite(r['seconds'])>=0 for r in sub), 'Invalid trial')
        check(sum(int(r['final_target_hit']) for r in sub)==ref['final_target_hits'], 'Wrong target hits')
        check(sum(int(r['evaluations']) for r in sub)==ref['evaluations'], 'Wrong FE sum')
        check(round(math.fsum(finite(r['seconds']) for r in sub),3)==ref['measured_sum_of_trial_seconds'],
              'Wrong wall-time sum')
    print('COCO BBOB: 2 x 2,160 trial summaries consistent')


def hpob():
    rows = table('hpob')
    all_curves = table('hpob_curves')
    check(len(rows)==860 and len(all_curves)==34, 'HPO-B run count')
    expected_keys = None
    for index in ('1','2'):
        sub = [r for r in rows if r['run']==index]
        keys = {(r['space'],r['dataset'],r['initialization']) for r in sub}
        check(len(sub)==len(keys)==430 and (expected_keys is None or keys==expected_keys),'Mismatched HPO-B keys')
        expected_keys = keys
        tasks = Counter((s,d) for s,d,_ in keys)
        check(len(tasks)==86 and set(tasks.values())=={5} and {k for _,_,k in keys}=={'test'+str(i) for i in range(5)},
              'Wrong HPO-B initializations')
        per_space = defaultdict(list)
        for row in sub:
            n = int(row['new_evaluations'])
            regret = finite(row['final_normalized_regret'])
            check(1<=n<=100 and 0<=regret<=1 and (n==100 or regret==0), 'Invalid HPO-B stop')
            check(row['initially_optimal']=='0' or (row['initially_optimal']=='1' and n==1 and regret==0),
                  'Invalid stop with optimal initial point')
            per_space[row['space']].append(regret)
        curves = {r['space']:[finite(r[str(i)]) for i in range(1,101)] for r in all_curves if r['run']==index}
        check(len(per_space)==16 and set(curves)==set(per_space)|{'all'}, 'HPO-B curve inventory')
        for space,values in per_space.items():
            curve = curves[space]
            check(1>=curve[0]>=curve[-1]>=0 and all(a>=b for a,b in zip(curve,curve[1:])), 'Invalid regret curve')
            check(math.isclose(curve[-1],mean(values),abs_tol=1e-14,rel_tol=0), 'HPO-B terminal mean')
        for i,reported in enumerate(curves['all']):
            check(math.isclose(reported,mean(curves[s][i] for s in per_space),abs_tol=1e-14,rel_tol=0),
                  'HPO-B space weighting')
        print('HPO-B',index,'calls',sum(int(r['new_evaluations']) for r in sub),'regret',curves['all'][-1])


def panels():
    from protocols.agentic_bbo.run import CONTRACT
    paper = {'BBOPlace': {'random': .106, 'sobol': .105},
             'BBOB': {'random': .216, 'sobol': .209},
             'HPO': {'random': .273, 'sobol': .302}}
    rows = table('agentic_bbo')
    check(len(rows)==244,'Panel size mismatch')
    for family,(count,initial,budget,_) in CONTRACT.items():
        task_set = None
        for method in ('random','sobol'):
            sub = [r for r in rows if r['family']==family and r['method']==method]
            scores = defaultdict(dict)
            for r in sub:
                check(int(r['initial'])==initial and int(r['observed_new'])==budget and
                      int(r['filled_checkpoints'])==0, 'Panel budget drift')
                anytime,final,composite = [finite(r[k]) for k in ('anytime_score','final_score','composite_score')]
                check(0<=anytime<=final+1e-14 and 0<=final<=1 and .7*anytime+.3*final==composite,
                      'Invalid normalized scores')
                check(finite(r['initial_loss'])>=finite(r['final_loss']), 'Incumbent worsened')
                scores[r['task']][int(r['seed'])] = composite
            check(len(sub)==2*count and len(scores)==count and all(set(v)=={2,3} for v in scores.values()),
                  'Panel task/seed count')
            check(task_set is None or set(scores)==task_set,'Different tasks per method')
            task_set=set(scores)
            average = mean(mean(v.values()) for v in scores.values())
            check(round(average, 3) == paper[family][method], 'Recheck comparison with Table 2a')
            print(family, method, average)


def buildings():
    from protocols.boptest.run import validate, KPI
    rows = table('boptest')
    seen = defaultdict(set)
    groups = defaultdict(list)
    for r in rows:
        case = r['building'],r['price'],r['period'],int(r['day'])
        kpis = {k:finite(r[k]) if r[k] else None for k in KPI}
        clocks = {k:finite(r[k]) for k in ('advances','terminal_probes','timing_samples','step','start','finish')}
        validate(dict(case=case,kpis=kpis,**clocks),case)
        seen[case[0],case[2],case[3]].add(case[1])
        groups[case[0],case[2],case[3]].append(kpis)
        check(r['reference_available']==('0' if case[0]=='singlezone_commercial_hydronic' else '1'),
              'Bad BOPTEST reference mapping')
    check(len(rows)==60 and len(seen)==20 and len({b for b,_,_ in seen})==7 and
          all(s=={'constant','dynamic','highly_dynamic'} for s in seen.values()), 'Scenario coverage')
    check(sum(int(r['reference_available']) for r in rows)==54,'Reference count')
    for records in groups.values():
        for key in set(KPI)-{'cost_tot','time_rat'}:
            check(len({r[key] for r in records})==1, 'Recheck published price invariance')
        check(len({r['cost_tot'] for r in records})>1,'Recheck published price sensitivity')
    print('BOPTEST: 60 scenarios, 840 daily steps and 60 terminal probes')


def monitoring():
    rows = table('monitor')
    check(len(rows) == 49, 'Monitoring record count')
    start = datetime.fromisoformat(rows[0]['utc'])
    for i, row in enumerate(rows):
        delta = (datetime.fromisoformat(row['utc']) - start).total_seconds()
        elapsed = finite(row['elapsed_seconds'])
        check(int(row['sample']) == i and abs(delta - elapsed) < 2 and
              abs(elapsed - 300*i) < 2, 'Monitoring schedule mismatch')
        check(row['source_integrity'] == row['prior_checks'] == 'ok' and
              int(row['error_count']) == 0, 'Unresolved monitoring failure')
    check(finite(rows[-1]['elapsed_seconds']) >= 14400, 'Monitoring duration')
    print('Monitoring log: 49 checkpoints over four hours')


def main():
    alchemy()
    coco()
    hpob()
    panels()
    buildings()
    monitoring()
    print('Score tables verified. Database replay is reported separately, including observation mismatches.')


if __name__=='__main__':
    main()
