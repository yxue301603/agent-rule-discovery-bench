"""Local validation of the selected interfaces. Uses no CLI and changes no index."""
import csv, hashlib,io,itertools,json,sys,zipfile,importlib.util
from datetime import datetime
from .build import BASE,SURVEY,TMP,digest,reader,must
def check_nab():
    src=SURVEY/'sweeper.py'
    must(digest(src)=='281b616a795d17ae517d048a48da2b75db247f7b691b6761f724bd12d8f85255','Sweeper digest')
    spec=importlib.util.spec_from_file_location('nab_sweeper',src)
    upstream=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(upstream)
    with zipfile.ZipFile(SURVEY/'nabsrc.zip') as z:
        def load(path):
            return z.read('NAB-master/'+path)
        must(load('nab/sweeper.py')==src.read_bytes(),'Sweeper source mismatch')
        labels=json.loads(load('labels/combined_windows.json'))
        profiles=json.loads(load('config/profiles.json'))
        def records(part):
            for r in reader(BASE/'index/nab.csv'):
                if r['part']!=part:
                    continue
                key=r['case_id']
                folder,name=key.split('/')
                windows=tuple(tuple(datetime.fromisoformat(x) for x in y) for y in labels[key])
                raw=csv.DictReader(io.StringIO(load(f'results/ARTime/{folder}/ARTime_{name}').decode()))
                pairs=[(datetime.fromisoformat(t['timestamp']),float(t['anomaly_score'])) for t in raw]
                must(len(pairs)==int(r['native_or_project_limit']),'NAB point count')
                times,values=zip(*pairs)
                yield times,values,windows,key
        # Mirrors NAB optimizer.py, with only dev streams eligible for tuning.
        dev=list(records('dev'))
        thresholds={}
        for profile,config in profiles.items():
            sw=upstream.Sweeper(probationPercent=.15,costMatrix=config['CostMatrix'])
            points=list(itertools.chain.from_iterable(sw.calcSweepScore(*d) for d in dev))
            best=max(sw.calcScoreByThreshold(points),key=lambda row:row.score)
            thresholds[profile]=best.threshold
        # Thresholds are locked for all profiles before any test scoring.
        test=list(records('test'))
        must((len(dev),len(test))==(18,17),'Stream inventory')
        for profile,t in thresholds.items():
            sw=upstream.Sweeper(probationPercent=.15,costMatrix=profiles[profile]['CostMatrix'])
            scores=[sw.scoreDataSet(*d,t)[1] for d in test]
            must(all(x is not None for x in scores),'Missing stream score')
            print('Archived ARTime scoring only',profile,'dev threshold',t,'test rows',len(scores))
def check_pbo():
    sys.path.insert(0,str(TMP/'ext-ioh'))
    import ioh
    count=0
    for r in reader(BASE/'index/pbo.csv'):
        f,n,i=[int(x[1:]) for x in r['case_id'].split('/')]
        obj=ioh.get_problem(f,i,n,ioh.ProblemClass.PBO)
        meta=obj.meta_data
        must((meta.problem_id,meta.n_variables,meta.instance)==(f,n,i),'PBO identity')
        count+=1
    print('PBO instantiated',count)
def check_coco():
    import cocoex
    suite=cocoex.Suite('bbob','year: 2023','')
    observed={f'f{f:02}/d{n}/i{i}' for f,n,i in (p.id_triple for p in suite)}
    expected={r['case_id'] for r in reader(BASE/'index/bbob.csv')}
    must(observed==expected,'COCO identity')
    print('COCO inventory',len(expected))
if __name__=='__main__':
    {'nab':check_nab,'pbo':check_pbo,'bbob':check_coco}[sys.argv[1]]()
