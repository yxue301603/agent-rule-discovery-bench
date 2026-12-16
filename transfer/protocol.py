"""Offline A/C manifest auditor and paired job planner. No API, no code execution."""
from pathlib import Path
from collections import Counter,defaultdict
import argparse,csv,hashlib,json,math,itertools,re,sys
from .build import BASE,PARTS,must,digest,reader,write,rotating
ROOT=BASE/'index'
TRIPLES={'macro':(10,6,8),'bbob':(864,576,720),'alchemy':(400,300,300),
         'hpob':(758,91,430),'pbo':(352,352,308),'boptest':(18,21,21),'nab':(23,18,17)}
OUTERS={**dict.fromkeys(TRIPLES,1),'aslib':10,'movielens':5,'m4':1}
MODELS={'claude':'claude-opus-5-5','codex':'gpt-6.1-sol','dsh':'deepseek-v4.1-flash-1017'}
def scope(name,outer):
    must(name in OUTERS and 1<=outer<=OUTERS[name],'Invalid outer fold')

def memberships(name,outer=1,root=ROOT):
    """Eligibility only. Never pass this index or identifiers to a policy."""
    scope(name,outer)
    for r in reader(root/(name+'.csv')):
        if name=='m4':
            for part in PARTS:
                yield r['series_id']+'/'+r[part+'_first']+'-'+r[part+'_last'],part
        elif OUTERS[name]>1:
            yield r['case_id'],r['outer'+str(outer)]
        else:
            yield r['case_id'],r['part']

def budget(name,number,used,status):
    # number includes a proposed final point whenever it is actually evaluated.
    must(name in ('macro','bbob','alchemy','hpob','pbo','boptest','nab'),'No query guard for this type')
    must(type(number) is int and type(used) is int and number>0 and 0<=used<=number,'Illegal usage')
    must(status in ('complete','failed'),'Unknown status')
    if status=='complete':
        must(used>0 and (used==number or name in ('bbob','hpob','pbo')),'Invalid completion')
    return used

def check_index(root=ROOT):
    sizes={(r['benchmark'],int(r['outer'])):r for r in reader(root/'sizes.csv')}
    must(len(sizes)==23,'Expected 23 benchmark/fold cells')
    for name,target in TRIPLES.items():
        rows=list(reader(root/(name+'.csv')))
        must(len(set(v['case_id'] for v in rows))==len(rows),'Duplicate key '+name)
        c=Counter(v['part'] for v in rows)
        must(tuple(c[t] for t in PARTS)==target and sum(target)==len(rows),'Bad split '+name)
        groups=defaultdict(set)
        totals=Counter()
        for v in rows:
            key,part=v['case_id'],v['part']
            groups[v['group']].add(part)
            if name=='hpob' and part!='test':
                must(not v['native_or_project_limit'] and key.endswith('/meta'),'HPO metadata')
                continue
            cap=int(v['native_or_project_limit'])
            must(cap>0,'Empty allowance')
            if name=='bbob':
                f,n,i=map(int,re.fullmatch(r'f(\d+)/d(\d+)/i(\d+)',key).groups())
                must(cap==100*n and v['group']=='i'+str(i),'COCO cap/group')
            if name=='pbo':
                n=int(key.split('/')[1][1:])
                must(cap==n*n*(5 if n==625 else 100),'IOH budget')
            if name in ('macro','alchemy','hpob','boptest'):
                must(cap==dict(macro=200,alchemy=200,hpob=100,boptest=14)[name],'Step limit')
            totals[part]+=cap
        must(all(len(g)==1 for g in groups.values()),'Group leakage '+name)
        for stage,count in zip(PARTS,target):
            sz=sizes[name,1]
            must(int(sz[stage])==count and int(sz[stage+'_operations'] or 0)==totals[stage],'Totals '+name)
        if name=='bbob':
            by=defaultdict(Counter)
            for v in rows:
                by[v['case_id'].rsplit('/',1)[0]][v['part']]+=1
            must(len(by)==144 and all(z==Counter(fit=6,dev=4,test=5) for z in by.values()),'Unbalanced COCO')
        if name=='hpob':
            must(Counter(v['group'] for v in rows if v['part']=='test').most_common()[-1][1]==5 and
                 len(groups)==935,'HPO test repeats')
        if name=='alchemy':
            must(len(groups)==920,'Chemistry count')
        if name=='macro':
            must(len(groups)==12 and all(sum(v['group']==g for v in rows)==2 for g in groups),'Seeds')
        if name=='boptest':
            combos=defaultdict(set)
            for row in rows:
                key,price=row['case_id'].rsplit('/',1)
                combos[key].add(price)
            must(len(combos)==20 and all(t=={'constant','dynamic','highly_dynamic'} for t in combos.values()),'Price grouping')
    for name,total in [('aslib',1167),('movielens',100000)]:
        n=OUTERS[name]
        counts=defaultdict(Counter)
        seen=set()
        for r in reader(root/(name+'.csv')):
            must(r['case_id'] not in seen,'Duplicate CV key')
            seen.add(r['case_id'])
            orig=int(r['original_fold'])
            must(1<=orig<=n,'Invalid fold')
            if name=='movielens':
                filename, line=r['case_id'].split('/')
                must(filename==f'u{orig}.test' and line==f'{int(line):05d}' and
                     1<=int(line)<=20000,'Invalid MovieLens row')
            for i in range(1,n+1):
                tag=r['outer'+str(i)]
                must(tag==rotating(i,orig,n,3 if n==10 else 1),'Outer fold leakage')
                counts[i][tag]+=1
        must(len(seen)==total and sum(x['test'] for x in counts.values())==total,'CV coverage')
        for i,cc in counts.items():
            must(all(cc[t]==int(sizes[name,i][t]) for t in PARTS),'CV totals')
    series=set()
    nobs=Counter()
    for r in reader(root/'m4.csv'):
        key=r['series_id']
        must(key not in series,'Duplicate series')
        series.add(key)
        horizon=int(r['horizon'])
        must(horizon==dict(Y=6,Q=8,M=18,W=13,D=14,H=48)[key[0]],'Horizon')
        last=0
        for t in PARTS:
            lo,hi=int(r[t+'_first']),int(r[t+'_last'])
            must(lo==last+1 and hi>=lo and (t=='fit' or hi-lo+1==horizon),'Time leakage')
            last=hi
            nobs[t]+=hi-lo+1
    must(len(series)==100000 and all(nobs[t]==int(sizes['m4',1][t+'_operations']) for t in PARTS),'M4 coverage')
    return sizes

def plan():
    for name,n in OUTERS.items():
        for outer,cli,draw in itertools.product(range(1,n+1),MODELS,range(1,4)):
            pair=f'{name}/outer{outer}/{cli}/r{draw}'
            for arm in 'AC':
                yield [pair+'/'+arm,name,outer,cli,MODELS[cli],draw,arm,
                       '' if arm=='A' else pair+'/training', pair+'/note' if arm=='C' else '',
                       pair+'/'+arm+'/fresh',pair+'/'+arm+'/frozen']
HEADER=['job','benchmark','outer','cli','model_reference','repeat','arm','training','read_note','session','policy']

def validate_plan(rows):
    must(len(rows)==414 and rows==list(plan()),'Plan not canonical')
    must(len({r[-1] for r in rows})==414 and len({r[-2] for r in rows})==414,'State reuse')
    must(len({r[7] for r in rows if r[7]})==207,'Training job count')
    must(all(not r[8] or (r[6]=='C' and r[8]==r[0][:-1]+'note') for r in rows),'Cross-arm leak')

def verify():
    record=json.loads((BASE/'lock.json').read_text('utf8'))
    for name,expected in record.items():
        must(digest(BASE/name)==expected,'Changed locked file: '+name)
    must(set(record)=={str(f.relative_to(BASE).as_posix()) for f in locked_paths()},'Lock inventory')
    check_index()
    validate_plan(list(plan()))
    saved=list(reader(BASE/'jobs.csv'))
    must(saved==[dict(zip(HEADER,map(str,row))) for row in plan()],'Saved jobs differ')
    print('10 benchmarks | 23 outer cells | 207 matched pairs | 414 policy slots | audit OK')

def locked_paths():
    return sorted([*ROOT.glob('*.csv'), BASE/'jobs.csv', BASE/'rules.json', BASE/'prompts.md',
                   BASE/'tasks.md', BASE/'quotes.csv', *BASE.glob('*.py')], key=lambda f: f.as_posix())

def freeze():
    must(not (BASE/'lock.json').exists(),'Manifest already exists')
    check_index()
    jobs=list(plan())
    validate_plan(jobs)
    write(BASE/'jobs.csv',HEADER,jobs)
    write(BASE/'quotes.csv',['benchmark','outer','cli','C_fit_dev_note','A','C'],
          ([n,i,c,'','',''] for n,m in OUTERS.items() for i in range(1,m+1) for c in MODELS))
    (BASE/'lock.json').write_text(json.dumps({f.relative_to(BASE).as_posix():digest(f) for f in locked_paths()},
                       ensure_ascii=False,indent=2)+'\n',encoding='utf8',newline='\n')

def cost(filename):
    # Input prices per fit+note and per frozen strategy for EACH benchmark/fold/CLI.
    # These are engineering quotes, never per-environment costs.
    from decimal import Decimal
    rates={}
    for row in reader(Path(filename)):
        key=row['benchmark'],int(row['outer']),row['cli']
        must(key not in rates,'Double charge')
        must(set(row)=={'benchmark','outer','cli','C_fit_dev_note','A','C'} and all(row.values()),'Incomplete quote')
        vals=[Decimal(row[k]) for k in ['C_fit_dev_note','A','C']]
        must(all(x.is_finite() and x>=0 for x in vals),'Invalid cost')
        rates[key]=sum(vals)*3
    must(set(rates)=={(n,i,c) for n,m in OUTERS.items() for i in range(1,m+1) for c in MODELS},'Incomplete quotes')
    output=csv.writer(sys.stdout,lineterminator='\n')
    output.writerow(['benchmark',*MODELS,'total'])
    for name in OUTERS:
        amounts=[sum(v for (n,i,c),v in rates.items() if n==name and c==cli) for cli in MODELS]
        output.writerow([name,*amounts,sum(amounts)])
    output.writerow(['all',*[sum(v for (n,i,c),v in rates.items() if c==cli) for cli in MODELS],sum(rates.values())])

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('mode',choices=['freeze','check','list','cost','quotes'])
    ap.add_argument('name',nargs='?')
    ap.add_argument('--outer',type=int,default=1)
    ap.add_argument('--part',choices=['train',*PARTS],default='test')
    args=ap.parse_args()
    if args.mode=='freeze':
        freeze()
    elif args.mode=='check':
        verify()
    else:
        for path,value in json.loads((BASE/'lock.json').read_text('utf8')).items():
            must(digest(BASE/path)==value,'Changed '+path)
        if args.mode=='list':
            out=csv.writer(sys.stdout,lineterminator='\n')
            out.writerow(['case_or_interval','part'])
            for key,stage in memberships(args.name,args.outer):
                if stage==args.part or (args.part=='train' and stage!='test'):
                    out.writerow([key,stage])
        elif args.mode=='cost':
            cost(args.name)
        else:
            output=csv.writer(sys.stdout,lineterminator='\n')
            output.writerow(['benchmark','outer','cli','C_fit_dev_note','A','C'])
            for n,m in OUTERS.items():
                for i in range(1,m+1):
                    for c in MODELS:
                        output.writerow([n,i,c,'','',''])
