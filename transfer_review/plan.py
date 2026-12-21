"""Pure planning and evidence verification. Review records never start jobs."""
from collections import Counter
from hashlib import sha256
from itertools import product
import json
from pathlib import Path

from .checks.common import ARCHIVE, BASE, INDEX, digest, index, lock_input, require, rows
from .review import TASKS, CLIENTS, FOLDS, REPEATS, Scope, TrainingLog, compare, encode


def unique(items):
    parsed = {}
    for k,v in items:
        require(k not in parsed,'Duplicate JSON field')
        parsed[k] = v
    return parsed


def reject_number(_):
    raise ValueError('Non-finite JSON number')


def read(path):
    return json.loads(Path(path).read_bytes(), object_pairs_hook=unique, parse_constant=reject_number)


def review_status(path):
    questions = read(BASE/'questions.json')
    values = read(path)
    ids = [q['id'] for q in questions]
    require(type(values) is dict and len(set(ids))==len(ids)==27 and set(values)==set(ids),
            'Missing, duplicate or unknown review fields')
    # Accept text annotations, not provider credentials, job commands or an approval flag.
    for key,v in values.items():
        if v is None:
            continue
        if key in ('aslib_outer','movielens_outer'):
            require((type(v) is int and 1<=v<=FOLDS[key.split('_')[0]]) or
                    (type(v) is dict and set(v) in ({'method'},{'excluded_reason'}) and
                     all(type(note) is str and note.strip() for note in v.values())),
                    'Provide a valid native fold, a recorded method, or an exclusion reason')
        else:
            require(type(v) is str and v.strip(), 'Expected a written review note or null')
    return dict(mode='review_only', launch_enabled=False, unanswered=[k for k in ids if values[k] is None],
                note='Field presence only. No approval, provider check, or launch.')


def slots(tasks):
    require(type(tasks) in (list,tuple) and tasks and len(tasks)==len(set(tasks))
            and all(t in TASKS for t in tasks),'Select distinct candidate tasks')
    return [dict(task=t,client=c,repeat=r,outer='unselected' if t in FOLDS else 'native',
                 model_id=None, conditions=None) for t,c,r in product(tasks,CLIENTS,REPEATS)]


def _sizes():
    result = list(index('sizes'))
    require(len(result)==len({(v['benchmark'],v['outer']) for v in result})==23,
            'Unexpected number of archived assignments')
    return [{k:int(v) if v and v.isdecimal() else v or None for k,v in r.items()} for r in result]


UNITS = {
    'macro':'new HPWL evaluations, 50 shared initial observations per case excluded',
    'bbob':'upper bound on objective calls including repeat and final checks',
    'alchemy':'environment steps, 10 trials per episode',
    'hpob':'nominal new Test queries, 5 initial rows per start excluded',
    'pbo':'upper bound on objective calls for multi-instance panel',
    'boptest':'advancing days, one extra terminal probe per scenario excluded',
    'nab':'ordered stream rows, not an interactive query allowance',
    'aslib':'cases only, 1200 solver seconds per instance, not agent wall time',
    'movielens':'rating pairs only, no active query budget',
    'm4':'Fit history points or forecast points, not oracle calls',
}


def budgets():
    for_display = []
    for r in _sizes():
        task = r['benchmark']
        if task not in FOLDS:
            r['outer']='native'
        else:
            r['outer_status']='candidate_only'
        r['unit']=UNITS[task]
        if task=='hpob':
            r['test_new_max_with_native_stop']=evidence('hpob')['splits']['test']['max_new_under_native_stop']
        for_display.append(r)
    return for_display


def evidence(name):
    require(name in set(TASKS)-set(FOLDS) or name=='folds','Unknown evidence file')
    return read(BASE/'evidence'/(name+'.json'))


def lock_targets():
    files = [BASE.parent/'transfer'/'lock.json', BASE/'questions.json', BASE/'review.blank.json',
             BASE/'prompts.md', BASE/'requirements-tools.txt']
    for directory,pattern in (('reference','*.json'),('evidence','*.json'),('checks','*.py'),('','*.py')):
        files.extend((BASE/directory).glob(pattern))
    source_files = {
        '__init__.py', 'agentic_bbo/run.py', 'hpob/run.py','hpob/requirements.txt',
        'alchemy/native.py','alchemy/assets.py','alchemy/requirements.txt',
        'bbob/run.py','bbob/index_cache.py','bbob/solver_bridge.py','bbob/requirements.txt',
        'boptest/run.py','boptest/upstream.json','boptest/linux-64.txt',
        'evidence/agentic_bbo.csv','evidence/boptest.csv','evidence/alchemy.csv','evidence/coco_bbob.csv',
    }
    return ({p.relative_to(BASE).as_posix() if p.is_relative_to(BASE) else '../transfer/lock.json'
             for p in files} | {'../protocols/'+p for p in source_files})


def review_digest(rel):
    path = (BASE/rel).resolve()
    require(path.is_relative_to(BASE.parent),'Input outside the repository')
    # The pre-existing Windows copy predates the upstream LF attribute.
    # Normalize line endings only for this text manifest, never for raw benchmark data.
    if rel=='../protocols/boptest/upstream.json':
        return sha256(path.read_bytes().replace(b'\r\n',b'\n')).hexdigest()
    return digest(path)


def verify():
    # Audit the frozen input version and published evidence, without importing numerical libraries.
    locked = read(BASE/'audit.lock.json')
    require(set(locked)==lock_targets(),'Incomplete review lock or unexpected files')
    for rel,h in locked.items():
        require(review_digest(rel)==h,'Changed review input: '+rel)
    original = read(INDEX.parent/'lock.json')
    for rel,h in original.items():
        path = (INDEX.parent/rel).resolve()
        require(path.is_relative_to(INDEX.parent) and digest(path)==h, 'Changed archive: '+rel)
    for name in ('agentic_bbo','boptest','coco_bbob'):
        lock_input(ARCHIVE/(name+'.csv'))
    blank = review_status(BASE/'review.blank.json')
    require(len(blank['unanswered'])==27,'Published choices must stay open')
    sizes = {(r['benchmark'],r['outer']):r for r in _sizes()}
    require(set(sizes)=={(k,i) for k in TASKS for i in range(1,FOLDS.get(k,1)+1)},'Fold inventory')
    parts = ('fit','dev','test')
    for t in TASKS:
        if t in FOLDS:
            data = evidence('folds')
            require(data['selected'] is None and len(data[t]['folds'])==FOLDS[t],'No automatic outer fold')
            for row in data[t]['folds']:
                require(all(sizes[t,row['outer']][p]==row[p] for p in parts),'Fold counts changed')
        else:
            require(evidence(t)['task']==t,'Evidence identity')
    a = evidence('alchemy')
    require(a['native_game_state_matches']==48000 and a['fresh_test_actions']==0,'Alchemy audit')
    require(all(a['symbolic_baseline_replay'][p]['steps']==sizes['alchemy',1][p+'_operations']
                for p in parts[:2]),'Incomplete reference replay')
    b = evidence('bbob')
    require(b['fresh_test_calls']==0,'No new Test run allowed')
    for p in parts[:2]:
        run = b['executed'][p]
        arc = b['archive_only'][p]
        require(run['cap_total']==sizes['bbob',1][p+'_operations'] and
                run['native_evaluations']<=run['cap_total'] and
                run['instances']==arc['matched_first_hit_or_miss']==sizes['bbob',1][p]
                and run['reached_target']==arc['first_hit_within_cap']
                and run['original_hits']==run['reached_target']+arc['first_hit_too_late'],
                'BBOB cap/first-hit audit')
    m = evidence('macro')
    require(Counter(v['part'] for v in m['runs'])=={'fit':10,'dev':6} and
            m['fresh_test_evaluations']==0 and m['fresh_evaluations']==3200,'Unexpected placement scope')
    old = {r['task']+'/'+r['seed']:r for r in rows(ARCHIVE/'agentic_bbo.csv')
           if r['family']=='BBOPlace' and r['method']=='random'}
    roster = {r['case_id']:r['part'] for r in index('macro') if r['part']!='test'}
    require({v['case_id']:v['part'] for v in m['runs']}==roster,'Placement case IDs')
    for v in m['runs']:
        require(v['initial']==50 and v['new']==200 and all(
            v[k]==float(old[v['case_id']][k]) for k in ('initial_loss','final_loss','composite_score')),
            'Placement comparison mismatch')
    h = evidence('hpob')['splits']
    require(h['dev']['nonfinite_values']==26989 and
            h['test']['max_new_under_native_stop']<=h['test']['nominal_new_limit']==43000,'HPO-B audit')
    mm = evidence('m4')
    require(mm['dev_OWA'] is None and mm['dev_MASE'] is None and
            sum(z['dev_scale_zero'] for z in mm['by_frequency'].values())==4,'M4 undefined metric')
    n = evidence('nab')
    require(n['missing_score_reproduced_on_unit_fixture'] and not n['missing_score_on_archived_test']
            and len(n['profiles'])==3,'NAB receipt check')
    for p in parts:
        for t,field in (('boptest','advances'),('pbo','budget_sum')):
            require(evidence(t)['by_part'][p][field]==sizes[t,1][p+'_operations'],'Native count mismatch')
    return dict(mode='offline_checks', tasks=len(TASKS), archived_assignments=len(sizes),
                conditional_slots_if_all_ten=len(slots(TASKS)), formal_runs=0, api_calls=0,
                unresolved_fields=len(blank['unanswered']), launch_enabled=False)


def rehearse():
    """Demonstrate control flow using the archived placement runs, without a model or Test."""
    verify()
    macro = evidence('macro')['runs']
    def data(part):
        return encode([v for v in macro if v['part']==part])
    scope = Scope('macro',None,'codex','offline-fixture',1,'software-self-test')
    log = TrainingLog(scope,b'No claim of rule discovery',reviewed_fields=frozenset())
    log.fit(stage='fit',evidence=data('fit'))
    candidate = log.register(candidate=b'Historical random baseline',entries={})
    req = log.request_dev(version=candidate,prediction=b'No prediction: wiring check')
    # Host validates the six archived cases. The demonstration discloses no metric.
    require(len(json.loads(data('dev')))==6,'Missing archived Dev runs')
    _, fields = log.receive(request_id=req,stage='dev',native={})
    log.revision(b'No transferable result from a wiring check')
    selected = log.register(candidate=b'No eligible materials',entries={})
    frozen = log.freeze(version=selected,selection_record=b'Empty-content regression fixture',materials=())
    result = compare(scope=scope,common=b'Same task and same logging instructions',
                     left='H',right='P',snapshot=frozen,host=log)
    require(result['identical_access'] and fields=={},'Unexpected material or feedback')
    return dict(mode='offline_fixture',events=[r.phase for r in log.records]+['freeze'],
                result=result,launch_enabled=False,api_calls=0,test_runs=0,
                note='No rule supplied. H and P carry identical inputs. This is not a treatment result.')
