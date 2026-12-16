"""Build the locked assignment index from local originals. Never issue model calls."""
from pathlib import Path
from collections import defaultdict, Counter
import json, csv, re, hashlib, zipfile, io, argparse, tempfile
import os
BASE = Path(__file__).resolve().parent
ROOT = Path(os.environ.get('BENCH_CACHE_ROOT', BASE.parents[1])).resolve()
SURVEY = ROOT/'discovery_bench/survey_20261206/cache'
PR = BASE.parent/'protocols'
TMP = ROOT/'tmp'
HPO = TMP/'protocol_review/hpob'
PARTS = ('fit','dev','test')
def must(ok,reason):
    if not ok:
        raise ValueError(reason)

def digest(f):
    with f.open('rb') as src:
        return hashlib.file_digest(src,'sha256').hexdigest()

def reader(f):
    with f.open(encoding='utf-8-sig',newline='') as src:
        yield from csv.DictReader(src)

def write(f,header,rows):
    with f.open('w',encoding='utf8',newline='') as out:
        w=csv.writer(out,lineterminator='\n')
        w.writerow(header)
        w.writerows(rows)

def varint(stream):
    value=0
    for i in range(10):
        x=stream.read(1)
        must(x,'Truncated varint')
        value |= (x[0]&127) << (7*i)
        if x[0]<128:
            return value
    raise ValueError('Malformed varint')

def fields(data):
    # The two outer levels of the pinned protobuf contain only embedded messages.
    src=io.BytesIO(data)
    while src.tell()<len(data):
        tag=varint(src)
        must(tag % 8 == 2,'Unexpected wire type')
        n=varint(src)
        block=src.read(n)
        must(len(block)==n,'Truncated protobuf')
        yield tag>>3, block

def split_chem(f):
    must(digest(f)=='7a9e4fbfb2328810e557a7f00bac757664b0e8ae0d9cb7e0a44d2c42547500c9','Alchemy source')
    groups=defaultdict(list)
    for i,(kind,msg) in enumerate(fields(f.read_bytes())):
        content=list(fields(msg))
        must(kind==1 and [t for t,_ in content]==[1,2],'ChemistryAndItems')
        groups[hashlib.sha256(content[0][1]).hexdigest()].append(i)
    must(len(groups)==920 and sum(map(len,groups.values()))==1000,'Chemistry groups')
    targets={'fit':400,'dev':300,'test':300}
    room=targets.copy()
    for key,episodes in sorted(groups.items(),key=lambda kv:(-len(kv[1]),kv[0])):
        part=max(room,key=lambda k:room[k]/targets[k])
        room[part]-=len(episodes)
        for i in episodes:
            yield f'episode-{i:04}',key,part,200
    must(not any(room.values()),'Chemistry packing')

def phase(x,fit,dev,test):
    matches=[stage for stage,data in zip(PARTS,(fit,dev,test)) if x in data]
    must(len(matches)==1,f'Unassigned or repeated: {x}')
    return matches[0]

def hpob(src):
    # Extract only the first two levels from the pinned unaugmented v3 JSON.
    # Values are numerical matrices. Verify against the full source file digests.
    import ast
    conf={n.targets[0].id:ast.literal_eval(n.value) for n in ast.parse((PR/'hpob/run.py').read_bytes()).body
          if isinstance(n,ast.Assign) and getattr(n.targets[0],'id','') in ('FILES','SPLITS')}
    hashes={**conf['FILES'],**conf['SPLITS']}
    def read(name):
        path=src(HPO/name)
        must(digest(path)==hashes[name],'HPO source: '+name)
        return path.read_bytes()
    seeds=json.loads(read('bo-initializations.json'))
    for part,label,count in zip(PARTS,('train','validation','test'),(758,91,86)):
        data=read('meta-'+label+'-dataset.json')
        pairs=[]
        for match in re.finditer(rb'"(\d+)"\s*:\s*\{\s*"(\d+|X)"',data):
            if match[2]!=b'X':
                space,ds=match[1].decode(),match[2].decode()
            else:
                ds=match[1].decode()
            pairs.append((space,ds))
        del data
        must(len(set(pairs))==len(pairs)==count and len({x for x,y in pairs})==16,'HPO coverage')
        for space,ds in sorted(pairs):
            if part!='test':
                yield f'{space}/{ds}/meta',f'{space}/{ds}',part,''
                continue
            for j in range(5):
                seed=f'test{j}'
                must(len(set(seeds[space][ds][seed]))==5,'HPO seeds')
                yield f'{space}/{ds}/{seed}',f'{space}/{ds}',part,100

def rotating(fold,k,size,ndev):
    if k==fold:
        return 'test'
    return 'dev' if (k-fold)%size<=ndev else 'fit'

def cv(src,code):
    labels={}
    if code=='aslib':
        f=src(SURVEY/'SAT12-INDU_cv.arff')
        for name,rep,k in csv.reader(f.read_text('utf8').split('@data')[1].strip().splitlines()):
            must(name not in labels and rep=='1' and 1<=int(k)<=10,'ASlib instance')
            labels[name]=int(k)
        must(len(labels)==1167,'ASlib count')
        size,ndev=10,3
    else:
        with zipfile.ZipFile(src(TMP/'ml-100k-selection.zip')) as z:
            def pairs(name):
                lines=z.read('ml-100k/'+name).decode('ascii').splitlines()
                keys={t.split('\t')[0]+'/'+t.split('\t')[1] for t in lines}
                must(len(keys)==len(lines),'Duplicate user/item pair')
                return keys
            allkeys=pairs('u.data')
            for k in range(1,6):
                tested=pairs(f'u{k}.test')
                train=pairs(f'u{k}.base')
                must(not (train&tested) and train|tested==allkeys and len(tested)==20000,'ML fold')
                for key in tested:
                    must(key not in labels,'Overlapping test folds')
                    labels[key]=k
            must(len(allkeys)==len(labels)==100000,'ML inventory')
            # Publish fold/row references only. No user, movie or rating fields.
            labels={f'u{k}.test/{i:05d}':k for k in range(1,6) for i in range(1,20001)}
        size,ndev=5,1
    for name,k in sorted(labels.items()):
        yield [name,k]+[rotating(outer,k,size,ndev) for outer in range(1,size+1)]

def temporal(src):
    for freq,horizon,count in [('Yearly',6,23000),('Quarterly',8,24000),('Monthly',18,48000),
                               ('Weekly',13,359),('Daily',14,4227),('Hourly',48,414)]:
        def lengths(side):
            res={}
            with src(SURVEY/(freq+side+'.csv')).open(encoding='utf-8-sig',newline='') as f:
                next(f)
                for line in f:
                    row=next(csv.reader([line.rstrip('\r\n,')]))
                    key=row[0]
                    must(key.startswith(freq[0]) and key not in res and all(row[1:]),'M4 missing or duplicate: '+key)
                    res[key]=len(row)-1
            return res
        train,test=lengths('Train'),lengths('Test')
        must(len(train)==count and train.keys()==test.keys(),'M4 coverage')
        for key,n in sorted(train.items()):
            must(test[key]==horizon and n>horizon,'M4 horizon')
            yield key,freq,1,n-horizon,n-horizon+1,n,n+1,n+horizon,horizon

def build(out):
    out.mkdir(parents=True,exist_ok=True)
    sources=set()
    def src(f):
        sources.add(f)
        return f
    stats=[]
    def fixed(code,rows,total):
        rows=sorted(rows)
        groups={}
        must(len({r[0] for r in rows})==len(rows)==total,'Duplicate or missing '+code)
        for key,group,part,budget in rows:
            must(groups.setdefault(group,part)==part and part in PARTS,'Group leakage '+code)
        write(out/(code+'.csv'),['case_id','group','part','native_or_project_limit'],rows)
        counts=[sum(1 for r in rows if r[2]==t) for t in PARTS]
        budgets=[sum(r[3] for r in rows if r[2]==t) if all(r[3]!='' for r in rows if r[2]==t)
                 else '' for t in PARTS]
        stats.append([code,1,*counts,*budgets])
    circuits={'adaptec1','adaptec4','bigblue4','superblue1','superblue4'}
    dev={'adaptec3','bigblue1','superblue16'}
    test={'bigblue2','superblue5','superblue7','superblue18'}
    names={(v['task'],int(v['seed'])) for v in reader(src(PR/'evidence/agentic_bbo.csv')) if v['family']=='BBOPlace'}
    must(names=={('bboplace_'+k+'_n32',j) for k in circuits|dev|test for j in (2,3)},'Macro identifiers')
    fixed('macro',((k+'/'+str(j),k,phase(k.split('_')[1],circuits,dev,test),200) for k,j in names),24)
    cases={(int(r['function']),int(r['dimension']),int(r['instance'])) for r in reader(src(PR/'evidence/coco_bbob.csv'))}
    must(cases=={(f,n,i) for f in range(1,25) for n in (2,3,5,10,20,40)
                 for i in [1,2,3,4,5,*range(101,111)]},'COCO inventory')
    fixed('bbob',((f'f{f:02}/d{n}/i{i}',f'i{i}',phase(i,[1,2,3,101,102,103],[4,5,104,105],range(106,111)),100*n)
                   for f,n,i in cases),2160)
    chem=TMP/'protocol_alchemy/cache311/dm_alchemy-68a26254b5c0f15e84fa0c15d66bf0c626ede8e0/dm_alchemy/chemistries/perceptual_mapping_randomized_with_random_bottleneck/chemistries'
    fixed('alchemy',split_chem(src(chem)),1000)
    fixed('hpob',hpob(src),1279)
    fixed('pbo',((f'f{f:02}/n{n}/i{i}',f'f{f:02}',phase(f,[1,*range(4,11)],[2,*range(11,18)],[3,*range(18,24)]),
                  (5 if n==625 else 100)*n*n) for f in range(1,24) for n in [16,64,100,625] for i in [1,2,3,4,5,6,51,52,53,54,55]),1012)
    houses=['bestest_hydronic','bestest_hydronic_heat_pump','multizone_residential_hydronic']
    check=['bestest_air','singlezone_commercial_hydronic']
    final=['multizone_office_simple_air','twozone_apartment_hydronic']
    environments=list(reader(src(PR/'evidence/boptest.csv')))
    fixed('boptest',(('/'.join(v[k] for k in ('building','period','day','price')),v['building'],
           phase(v['building'],houses,check,final),14) for v in environments),60)
    with zipfile.ZipFile(src(SURVEY/'nabsrc.zip')) as z:
        wins=json.loads(z.read('NAB-master/labels/combined_windows.json'))
        def streams():
            for key in sorted(wins):
                group=key.split('/')[0]
                n=len(z.read('NAB-master/data/'+key).splitlines())-1
                yield key,group,phase(group,['realAWSCloudwatch','realAdExchange'],
                      ['artificialNoAnomaly','artificialWithAnomaly','realTraffic'],['realKnownCause','realTweets']),n
        fixed('nab',streams(),58)
    for code,size in [('aslib',10),('movielens',5)]:
        rows=list(cv(src,code))
        write(out/(code+'.csv'),['case_id','original_fold']+[f'outer{i}' for i in range(1,size+1)],rows)
        for i in range(1,size+1):
            values=Counter(r[i+1] for r in rows)
            stats.append([code,i,*[values[t] for t in PARTS],'','',''])
    rows=list(temporal(src))
    write(out/'m4.csv',['series_id','frequency','fit_first','fit_last','dev_first','dev_last','test_first','test_last','horizon'],rows)
    stats.append(['m4',1,len(rows),len(rows),len(rows),sum(t[3] for t in rows),sum(t[-1] for t in rows),sum(t[-1] for t in rows)])
    write(out/'sizes.csv',['benchmark','outer','fit','dev','test','fit_operations','dev_operations','test_operations'],stats)
    def source_name(f):
        if f.is_relative_to(PR):
            return 'agent-rule-discovery-bench/protocols/'+f.relative_to(PR).as_posix()
        return f.relative_to(ROOT).as_posix()
    ordered = sorted(sources, key=lambda f: source_name(f).casefold())
    write(out/'sources.csv',['input','sha256'],((source_name(f),digest(f)) for f in ordered))

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--build',action='store_true',help='create a new index, refuse to overwrite')
    args=ap.parse_args()
    target=BASE/'index'
    if args.build:
        must(not target.exists(),'Index already exists')
        build(target)
    else:
        with tempfile.TemporaryDirectory(dir=BASE) as temp:
            regenerated=Path(temp)
            build(regenerated)
            left={f.name:digest(f) for f in regenerated.glob('*.csv')}
            right={f.name:digest(f) for f in target.glob('*.csv')}
            must(left==right,'Source or assignment changes')
            print('Originals reproduced all 12 CSV files byte for byte.')
