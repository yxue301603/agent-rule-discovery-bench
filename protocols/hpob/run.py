"""HPO-B discrete v3-test, released evaluator and initializations, no model client."""
import argparse
import collections
import hashlib
import importlib.util
import json
import math
import numbers
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZipFile

REV = 'f16c0c52c27ba4e928dd3ad648231726cb06a9ab'
SOURCE = 'https://raw.githubusercontent.com/machinelearningnuremberg/HPO-B/' + REV + '/'
DATA_REV = '6b7a3fe1798b8058878f915e292a617be40f849b'
DATA = 'https://huggingface.co/datasets/Sebastianpinar/hpob/resolve/' + DATA_REV + '/'
FILES = {
    'hpob_handler.py': '385149029eaa6daf487179274b46e3d53e9172bdb68b22ed2753792bbda598e0',
    'methods/random_search.py': '65a7bdadef0ba37f14b89a5476e2262413acba3c26f87064dc36bf27d28359c4',
    'bo-initializations.json': '71c5878ec1fcd66fbf375407a66281a370287d3d1eeb2e1e1fe07a8ec54c29db',
    'meta-test-dataset.json': '92f88c12a779c6a86a22040d511dce68f0a164d572acb42141ebae1e8958eea6',
}
TRIALS = 100
SPLITS = {
    'meta-train-dataset.json': '4a51701c81b6ac4e9cff5ace9d174a29ec6b9096c8dcb1ca7ec6b57c600891d7',
    'meta-validation-dataset.json': 'e06287807cc782f1b758938d11dcbb754c7363bea6a5f028538bb2b1096a3e75',
}
SEEDS = tuple('test' + str(i) for i in range(5))


def require(condition, msg):
    if not condition:
        raise ValueError(msg)


def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


def prepare(cache, fetch, source_zip=None, data_zip=None, all_splits=False):
    files = FILES | SPLITS if all_splits else FILES
    for key, expected in files.items():
        dest = cache/key
        if fetch and not dest.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            isdata = key.endswith('.json')
            archive = data_zip if isdata else source_zip
            if archive:
                with ZipFile(archive) as z:
                    names = [n for n in z.namelist() if n == key or n.endswith('/'+key)]
                    require(len(names)==1, 'Missing or ambiguous archive member '+key)
                    content = z.read(names[0])
            else:
                with urlopen((DATA if isdata else SOURCE)+key,timeout=300) as response:
                    content = response.read()
            require(hashlib.sha256(content).hexdigest()==expected,'Hash mismatch '+key)
            with dest.open('xb') as f:
                f.write(content)
            del content
        require(sha(dest)==expected, 'Wrong file '+key)


def module(path, name):
    spec = importlib.util.spec_from_file_location(name,path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def inventory(handler):
    spaces = handler.get_search_spaces()
    keys = [(sp,ds,k) for sp in spaces for ds in handler.get_datasets(sp) for k in handler.get_seeds()]
    require(len(set(keys))==len(keys)==430 and len(set(sp for sp,_,_ in keys))==16,
            'Wrong test inventory')
    require(tuple(handler.get_seeds())==SEEDS, 'Wrong upstream initialization names')
    for sp, ds, k in keys:
        start = handler.bo_initializations[sp][ds][k]
        data = handler.meta_test_data[sp][ds]
        n = len(data['y'])
        require(n==len(data['X']) and n>=TRIALS+5, 'Short candidate list')
        require(len(start)==len(set(start))==5 and all(type(i) is int and 0<=i<n for i in start),
                'Bad initialization')
    return keys


def split_counts(handler):
    groups = {}
    for name in ('train','validation','test'):
        data = getattr(handler, 'meta_' + name + '_data')
        groups[name] = {(s,d) for s,tasks in data.items() for d in tasks}
    pairs = set().union(*groups.values())
    require(sum(map(len,groups.values()))==len(pairs), 'Repeated space-dataset across splits')
    return {name: len(group) for name,group in groups.items()}


class Record:
    def __init__(self, method):
        self.method = method
        self.offsets = []

    def observe_and_suggest(self, X_obs, y_obs, X_pen):
        choice = self.method.observe_and_suggest(X_obs=X_obs, y_obs=y_obs, X_pen=X_pen)
        require(isinstance(choice,numbers.Integral) and not isinstance(choice,bool) and 0<=choice<len(X_pen),
                'Expected an index in the current pending pool')
        self.offsets.append(int(choice))
        return int(choice)


def verify_row(handler, key, result):
    sp, ds, init = key
    require(tuple(result['key'])==key, 'Mismatched task or seed')
    values = [float(y[0]) for y in handler.meta_test_data[sp][ds]['y']]
    lo, hi = min(values), max(values)
    require(hi>lo and all(map(math.isfinite,values)), 'Invalid objective range')
    start = handler.bo_initializations[sp][ds][init]
    pool = [i for i in range(len(values)) if i not in start]
    vals = [(y-lo)/(hi-lo) for y in values]
    history = [max(vals[i] for i in start)]
    offsets = result['offsets']
    require(1<=len(offsets)<=TRIALS, 'Invalid number of new trials')
    for i, offset in enumerate(offsets):
        require(not i or history[-1]<1, 'Unexpected action after stopping')
        require(type(offset) is int and 0<=offset<len(pool), 'Invalid pending index')
        history.append(max(history[-1],vals[pool.pop(offset)]))
    # The released handler stops at the first hit (after at least one call)
    # and fills the remaining incumbent checkpoints with the maximum.
    require(len(offsets)==TRIALS or history[-1]==1,'Early termination without an optimum')
    history.extend([1.]*(TRIALS-len(offsets)))
    require(all(type(v) in (float,int) and math.isfinite(v) for v in result['incumbent'])
            and history==result['incumbent'], 'Mismatch against independent index replay')


def regret_curves(rows):
    # Paper §6: average trajectories within a space, then weight each space equally.
    spaces = collections.defaultdict(list)
    for row in rows:
        spaces[row['key'][0]].append([1.0-y for y in row['incumbent'][1:]])
    def mean(curves):
        return [math.fsum(vals)/len(vals) for vals in zip(*curves,strict=True)]
    per_space = {s:mean(curves) for s,curves in spaces.items()}
    return per_space, mean(per_space.values())


def verify(handler, keys, result):
    require(result['version']==REV and len(result['rows'])==len(keys), 'Bad revision or run count')
    require(result['method'] in ('RandomSearch','external'), 'Unrecognized method')
    if result['method']=='RandomSearch':
        require(result['solver_sha256']==FILES['methods/random_search.py'], 'Unexpected solver')
    else:
        digest = result['solver_sha256']
        require(len(digest)==64 and all(s in '0123456789abcdef' for s in digest), 'Missing solver hash')
    for key, item in zip(keys,result['rows'],strict=True):
        verify_row(handler,key,item)
    rows = result['rows']
    per_space, overall = regret_curves(rows)
    return dict(trajectories=len(rows), calls=sum(len(r['offsets']) for r in rows),
                early_stops=sum(len(r['offsets'])<TRIALS for r in rows),
                initially_optimal=sum(r['incumbent'][0]==1 for r in rows),
                mean_final_regret=overall[-1], regret=overall, regret_by_space=per_space)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode',choices=('prepare','check','run','verify'))
    p.add_argument('--cache',type=Path,required=True)
    p.add_argument('--source-zip',type=Path)
    p.add_argument('--data-zip',type=Path)
    p.add_argument('--all-splits',action='store_true',help='Also stage or audit unaugmented train and validation')
    p.add_argument('--file',type=Path,help='Trusted Python file exporting Method() with observe_and_suggest')
    p.add_argument('--output',type=Path)
    args = p.parse_args()
    if args.file and args.mode not in ('run','verify'):
        p.error('--file is only valid for run or verify')
    if (args.source_zip or args.data_zip) and args.mode!='prepare':
        p.error('Zip inputs are for prepare only')
    if not __debug__:
        p.error('Keep Python assertions enabled for HPOBHandler')
    if args.mode in ('run','verify') and not args.output:
        p.error('--output is required')
    cache = args.cache.resolve()
    if args.all_splits and args.mode not in ('prepare','check'):
        p.error('--all-splits is only supported by prepare and check')
    prepare(cache, args.mode=='prepare', args.source_zip, args.data_zip, args.all_splits)
    if args.mode=='prepare':
        print('Verified',len(FILES)+len(SPLITS)*args.all_splits,'release files')
        return
    cls = module(cache/'hpob_handler.py','hpob_handler').HPOBHandler
    handler = cls(root_dir=str(cache),mode='v3' if args.all_splits else 'v3-test')
    keys = inventory(handler)
    if args.mode=='check':
        if args.all_splits:
            print('Unaugmented v3 space-dataset counts:',split_counts(handler))
        print('Verified',len(keys),'trajectories')
        return
    if args.mode=='verify':
        report = json.loads(args.output.read_bytes())
        if args.file:
            require(report['method']=='external' and report['solver_sha256']==sha(args.file),
                    'Policy differs from the recorded source')
        stats = verify(handler,keys,report)
        require(report['summary']==stats,'Stale or inconsistent summary')
    else:
        require(not args.output.exists(), 'Use a fresh results file')
        path = args.file or cache/'methods/random_search.py'
        strategy = module(path,'hpob_strategy')
        factory = strategy.Method if args.file else strategy.RandomSearch
        report = dict(version=REV,solver_sha256=sha(path),method='external' if args.file else 'RandomSearch',rows=[])
        for index, key in enumerate(keys,1):
            wrapper = Record(factory())
            history = handler.evaluate(wrapper,*key,n_trials=TRIALS)
            row = dict(key=key,offsets=wrapper.offsets,incumbent=list(map(float,history)))
            verify_row(handler,key,row)
            report['rows'].append(row)
            if index%5==0:
                print('Replayed',index,'of',len(keys),flush=True)
        stats = report['summary'] = verify(handler,keys,report)
        text = json.dumps(report,allow_nan=False)+'\n'
        args.output.parent.mkdir(exist_ok=True,parents=True)
        with args.output.open('x',encoding='utf8') as fp:
            fp.write(text)
    print(json.dumps({k:v for k,v in stats.items() if not k.startswith('regret')},indent=2))


if __name__=='__main__':
    main()
