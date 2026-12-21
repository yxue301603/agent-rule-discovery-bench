"""Verify all official folds against frozen assignments. Do not select an outer fold."""
import argparse
from collections import Counter, defaultdict
import csv
from pathlib import Path
from zipfile import ZipFile

from .common import digest, index, lock_input, publish, require

INPUTS = {
 'SAT12-INDU_algorithm_runs.arff': '50407374c921be8e1108906716a8f27f910ea88f2e2a0a2ba6b87d92f358d19f',
 'SAT12-INDU_cv.arff': 'ae7e70ebd1b4d9eca3213557f4ad962ded79c1330f9001c1041063f6df091ff7',
 'SAT12-INDU_description.txt': 'acd630268ca455085e8af638a9fefb963b2363fbe1a1ac57224e401313592662',
 'SAT12-INDU_feature_costs.arff': 'dc1eaea462cf199ce298f28e2fa4eed1f3a942b3a76e3dfaf36793f514687824',
 'SAT12-INDU_feature_runstatus.arff': '155372e99481b782ddf5c8a2c9410d52f986edc7c2610517dd1d46747618c0e2',
 'SAT12-INDU_feature_values.arff': '7f1a82e75de8acd065a54be1c7f6b09f32240fa28d580028edc1c9833f4e9c50'
}


def arff(data,kind):
    content=(data/f'SAT12-INDU_{kind}.arff').read_text('utf-8-sig').splitlines()
    head=[s.split()[1] for s in content if s.lower().startswith('@attribute')]
    begin=next(i for i,v in enumerate(content) if v.strip().lower()=='@data')
    for values in csv.reader(content[begin+1:]):
        if not values or values[0].startswith('%'):
            continue
        require(len(values)==len(head),kind)
        row=dict(zip(head,values))
        require(str(row['repetition'])=='1','Unexpected ASlib repeat')
        yield row


def folds(task, total, ndev, expected):
    manifest = list(index(task))
    require(len(manifest)==len(expected) and {r['case_id']:int(r['original_fold']) for r in manifest}==expected,
            'Fold mapping or key mismatch')
    counts = Counter(expected.values())
    require(set(counts)==set(range(1,total+1)), 'Unexpected native fold IDs')
    summaries = []
    for outer in range(1,total+1):
        dev = sorted({(outer+i)%total+1 for i in range(ndev)})
        fit = sorted(set(counts)-set(dev)-{outer})
        def part(k):
            return 'test' if k==outer else ('dev' if k in dev else 'fit')
        require(all(r['outer'+str(outer)]==part(int(r['original_fold'])) for r in manifest),
                'Frozen inner split disagrees with cyclic rule')
        summaries.append(dict(outer=outer, fit_folds=fit, dev_folds=dev, test=counts[outer],
                              fit=sum(counts[k] for k in fit), dev=sum(counts[k] for k in dev)))
    return summaries


def sat(data):
    import yaml
    for name, fingerprint in INPUTS.items():
        require(digest(data/name)==fingerprint, 'Changed input '+name)
    lock_input(data/'SAT12-INDU_cv.arff')
    cv = list(arff(data,'cv'))
    ids = {x['instance_id']:int(x['fold']) for x in cv}
    require(len(ids)==len(cv)==1167,'Unexpected ASlib roster')
    for kind in ['feature_values','feature_costs','feature_runstatus']:
        require(Counter(r['instance_id'] for r in arff(data,kind))==Counter(ids.keys()), 'Feature coverage')
    calls = list(arff(data,'algorithm_runs'))
    require(len(calls)==len({(r['instance_id'],r['algorithm']) for r in calls})==31*len(ids)
            and {r['instance_id'] for r in calls}==ids.keys()
            and len({r['algorithm'] for r in calls})==31,'Algorithm matrix is not complete')
    scenario=yaml.safe_load((data/'SAT12-INDU_description.txt').read_text('utf8'))
    require(scenario['scenario_id']=='SAT12-INDU', 'Unexpected SAT12-INDU inputs')
    steps=scenario['feature_steps']
    cols=['instance_id','repetition']
    states={x['instance_id']:x for x in arff(data,'feature_runstatus')}
    costs={x['instance_id']:x for x in arff(data,'feature_costs')}
    values={x['instance_id']:x for x in arff(data,'feature_values')}
    require(len(states)==1167 and states.keys()==costs.keys()==values.keys(), 'Unexpected SAT12-INDU inputs')
    require(set(next(iter(states.values())))==set(next(iter(costs.values())))==set(steps)|set(cols), 'Unexpected SAT12-INDU inputs')
    outcomes=Counter()
    solvable=defaultdict(set)
    for x in arff(data,'algorithm_runs'):
        outcomes[x['runstatus']]+=1
        if x['runstatus']=='ok':
            solvable[x['instance_id']].add(x['algorithm'])
    report={}
    for step,spec in steps.items():
        status=Counter()
        missing=Counter()
        no_values=Counter()
        for name,v in states.items():
            state=v[step]
            status[state]+=1
            if costs[name][step]=='?':
                missing[state]+=1
            else:
                require(float(costs[name][step])>=0, 'Unexpected SAT12-INDU inputs')
            if all(values[name][feature]=='?' for feature in spec['provides']):
                no_values[state]+=1
        report[step]=dict(requires=spec.get('requires',[]),columns=len(spec['provides']),
                          status=status,missing_cost_by_status=missing,all_features_missing_by_status=no_values)
    result=dict(source='SAT12-INDU original description and ARFF. No imputation, filtering, or scoring.',
                recommended_default_steps_in_description=scenario['default_steps'],
                cutoff=scenario['algorithm_cutoff_time'],solver_run_status=outcomes,
                cases_without_ok_solver=len(set(states)-set(solvable)),
                cases_presolved_in_pre_and_no_ok_solver=sum(v['Pre']=='presolved' and k not in solvable for k,v in states.items()),
                per_step=report)

    all_missing = {k for k,v in values.items() if all(val=='?' for col,val in v.items() if col not in cols)}
    unknown = {k for k in all_missing if states[k]['Pre']=='unknown'}
    names=defaultdict(list)
    for k,fold in ids.items():
        names[Path(k).name].append(fold)
    same=[v for v in names.values() if len(set(v))>1]
    result.update(scenario_sha256=INPUTS,folds=folds('aslib',10,3,ids),
                  all_missing_by_pre=Counter(states[k]['Pre'] for k in all_missing),
                  unknown_pre_cost_missing=sum(costs[k]['Pre']=='?' for k in unknown),
                  unknown_pre_other_steps={s:Counter(states[k][s] for k in unknown) for s in steps},
                  unknown_pre_lobjois_costs=sorted(float(costs[k]['lobjois']) for k in unknown),
                  same_basename_across_folds=len(same), records_with_such_names=sum(map(len,same)))
    return result


def movies(source):
    sha=lock_input(source,as_name='ml-100k-selection.zip')
    with ZipFile(source) as data:
        def keys(filename):
            return [tuple(v.split()[:2]) for v in data.read('ml-100k/'+filename).splitlines()]
        parts = {}
        labels = {}
        pairs = keys('u.data')
        population = set(pairs)
        require(len(population)==len(pairs)==100000,'Unexpected rating keys')
        for i in range(1,6):
            test=keys(f'u{i}.test')
            train=keys(f'u{i}.base')
            require(len(test)==20000 and len(train)==80000, 'Wrong outer lengths')
            require(set(test).isdisjoint(train) and set(test)|set(train)==population, 'Outer coverage')
            parts[i]=test
            labels.update({f'u{i}.test/{n:05d}':i for n in range(1,len(test)+1)})
        require(set().union(*parts.values())==population, 'Test folds do not partition ratings')
    out=folds('movielens',5,1,labels)
    for rec in out:
        dev = parts[rec['dev_folds'][0]]
        test = parts[rec['outer']]
        fit = [p for k in rec['fit_folds'] for p in parts[k]]
        for stage, training, targets in [('dev_vs_fit',fit,dev),('test_vs_train',fit+dev,test),('test_vs_fit',fit,test)]:
            stats={}
            for j,label in enumerate(['users','movies']):
                seen={x[j] for x in training}
                stats['unseen_'+label]=len({x[j] for x in targets}-seen)
                stats['ratings_for_unseen_'+label]=sum(x[j] not in seen for x in targets)
            rec[stage]=stats
    return dict(task='movielens', source_sha256=sha, folds=out, membership='User and item IDs only')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data',type=Path,help='SAT12-INDU folder')
    parser.add_argument('--movies',type=Path,help='MovieLens 100K archive')
    parser.add_argument('--out',type=Path)
    args=parser.parse_args()
    if not args.data and not args.movies:
        parser.error('Specify one or both data sources')
    result = dict(selected=None)
    if args.data:
        result['aslib']=sat(args.data)
    if args.movies:
        result['movielens']=movies(args.movies)
    publish(result,args.out)
