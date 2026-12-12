"""Standard-library checks. Tiny objects below test validators only and never produce benchmark scores."""
import copy
import json
import math
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from protocols import __main__ as registry
from protocols.agentic_bbo import run as ab
from protocols.boptest import run as bop
from protocols.hpob import run as hp


class Inventory(unittest.TestCase):
    def test_registry(self):
        self.assertEqual(registry.check(),8)
        for name, result in {
            'alchemy':(27000,5400000), 'bbob':(58320,None),
            'macro':(648,129600), 'hpob':(11610,1161000),
            'database':(6480,97200), 'boptest':(1620,22680),
            'ab-hpo':(1350,33750), 'ab-bbob':(1296,129600)
        }.items():
            data = registry.plan(name)
            self.assertEqual((data['projected_units'],data['projected_steps']),result)
            self.assertIsNone(data['projected_cost'])
            self.assertIsNone(data['api_calls'])

    def test_model_totals(self):
        self.assertEqual(registry.plan('ab-hpo')['projected_terminal_operations'],1350)
        self.assertEqual(registry.plan('boptest')['native_terminal_operations'],60)
        amounts = {'macro':{c:dict(plain='1.2',general=2,directed=3) for c in registry.MODELS}}
        costs = registry.plan('macro',amounts)['projected_cost']
        self.assertEqual(costs['total'],'55.8')
        self.assertEqual(costs['by_cli']['codex'],'18.6')
        for bad in ['-2','NaN','Inf']:
            amounts['macro']['codex']['directed'] = bad
            with self.assertRaises(ValueError):
                registry.plan('macro',amounts)
        del amounts['macro']['codex']
        with self.assertRaises(ValueError):
            registry.plan('macro',amounts)

    def test_drift(self):
        with patch.dict(registry.TRACKS['macro']['factors'],seeds=4):
            with self.assertRaisesRegex(ValueError, 'Workload'):
                registry.check()

    def test_dispatch(self):
        with patch.object(registry.subprocess,'call',return_value=1) as run:
            registry.execute('database','python',['replay'])
            self.assertEqual(run.call_args.args[0][1:5],['-I','-B','-X','utf8'])
            self.assertEqual(registry.execute('macro','python with spaces',['check']),1)
            self.assertEqual(run.call_args.args[0][-3:],['check','--family','BBOPlace'])
            with self.assertRaises(ValueError):
                registry.execute('macro','python',['check','--family=BBOB'])


class SpaceReplay(unittest.TestCase):
    key = ('s','d','test0')

    def setUp(self):
        self.h = SimpleNamespace(meta_test_data={'s':{'d':{'y':[[0.],[1.],[2.],[4.]]}}},
                                 bo_initializations={'s':{'d':{'test0':[1]}}})
        self.row = dict(key=self.key,offsets=[0,1],incumbent=[.25,.25]+[1.]*99)

    def test_offset_after_removal(self):
        hp.verify_row(self.h,self.key,self.row)
        for bad in ([1,1],[0,2],[0,1,0],[True,1],[],[0]):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                hp.verify_row(self.h,self.key,dict(self.row,offsets=bad))

    def test_seed_optimum(self):
        self.h.bo_initializations['s']['d']['test0']=[3]
        hp.verify_row(self.h,self.key,dict(key=self.key,offsets=[0],incumbent=[1.]*101))

    def test_invalid_history(self):
        for bad in ([1.]*100,[.25,.25]+[True]*99,[.25,.25,math.nan]+[1.]*98):
            with self.assertRaises(ValueError):
                hp.verify_row(self.h,self.key,dict(self.row,incumbent=bad))

    def test_space_balance_excludes_seed(self):
        two = dict(key=('a','1','test0'),incumbent=[0.,1.,1.])
        other = dict(key=('b','2','test0'),incumbent=[0.,0.,.5])
        curves,avg = hp.regret_curves([two,dict(two,key=('a','3','test0')),other])
        self.assertEqual(curves,{'a':[0.,0.],'b':[1.,.5]})
        self.assertEqual(avg,[.5,.25])

    def test_split_leak(self):
        with self.assertRaises(ValueError):
            hp.split_counts(SimpleNamespace(meta_train_data={'s':{'d':1}},meta_validation_data={'s':{}},
                                            meta_test_data={'s':{'d':1}}))

    def test_bad_action(self):
        for bad in (-1, True, 1, .5):
            strategy = SimpleNamespace(observe_and_suggest=lambda **kw:bad)
            with self.assertRaises(ValueError):
                hp.Record(strategy).observe_and_suggest([],[],[0])


class Journal(unittest.TestCase):
    def test_hpo_metric(self):
        self.assertEqual(ab.raw_objective('loss','hpo_bayesmark_diabetes_mlp_sgd'),'mse')
        self.assertEqual(ab.raw_objective('loss','hpo_bayesmark_breast_svm'),'accuracy')

    def setUp(self):
        self.rows = [dict(trial_id=i,status='success',objectives=dict(hpwl=10.-i),
                          config={'x':i}) for i in range(3)]

    def test_prefix_id_result_and_budget(self):
        prefix = self.rows[:1]
        ab.validate_trials(self.rows,prefix,3,'hpwl')
        for key,bad in [('objectives',dict(hpwl=math.inf)),('trial_id',1),
                        ('status','failed'),('config',{'x':1})]:
            rows=copy.deepcopy(self.rows)
            rows[0][key]=bad
            with self.assertRaises(ValueError):
                ab.validate_trials(rows,prefix,3,'hpwl')
        with self.assertRaises(ValueError):
            ab.validate_trials(self.rows[:2],prefix,3,'hpwl')

    def test_pending_evaluation(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)
            folder=path/'host_evaluations'/'evaluations'
            folder.mkdir(parents=True)
            (folder/'request_2.json').write_text(json.dumps(dict(trial_id=2,config={'x':2})))
            with self.assertRaises(ValueError):
                ab.check_journal(path,self.rows,2,'hpwl')
            response=folder/'response_2.json'
            for val in [7.,8.]:
                response.write_text(json.dumps(dict(status='success',objectives={'hpwl':val})))
                if val == 7:
                    with self.assertRaises(ValueError):
                        ab.check_journal(path,self.rows,2,'hpwl')
                else:
                    ab.check_journal(path,self.rows,2,'hpwl')

    def test_family_is_complete(self):
        rows=[dict(task=t,seed=s,observed_new=200,initial=50,metric='hpwl',composite_score=.5)
              for t in range(12) for s in (2,3)]
        self.assertEqual(ab.aggregate(rows,'BBOPlace','random')['family_score'],.5)
        for bad in (rows[:-1],rows+[rows[0]],rows[:-1]+[rows[-2]]):
            with self.assertRaises(ValueError):
                ab.aggregate(bad,'BBOPlace','random')

    def test_unverified_source(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)
            for file in ('pyproject.toml','uv.lock'):
                (path/file).write_bytes(b'changed')
            with self.assertRaises(ValueError):
                ab.family_contract(path,'HPO')


class Building(unittest.TestCase):
    def setUp(self):
        self.case=('bestest_air','constant','peak_heat_day',341)
        self.row=dict(case=self.case,advances=14,terminal_probes=1,timing_samples=14,step=bop.DAY,
                      start=334*bop.DAY,finish=348*bop.DAY,
                      kpis={k:1. if k!='pdih_tot' else None for k in bop.KPI})

    def test_end_probe(self):
        bop.validate(self.row,self.case)
        for key,value in [('step',3600),('terminal_probes',0),('timing_samples',13),
                          ('advances',15),('start',0),('finish',1)]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                bop.validate(dict(self.row,**{key:value}),self.case)

    def test_kpi(self):
        for k,v in [('pgas_tot',None),('pele_tot',None),('pdih_tot',0.),('ener_tot',math.nan),
                    ('time_rat',-1.),('unknown',1.)]:
            with self.subTest(k=k), self.assertRaises(ValueError):
                bop.validate(dict(self.row,kpis=dict(self.row['kpis'],**{k:v})),self.case)

    def test_upstream_failure(self):
        with self.assertRaises(RuntimeError):
            bop.call((500,'error',{}))

    def test_existing_result(self):
        with tempfile.TemporaryDirectory() as d:
            file=Path(d)/'record.json'
            bop.write(file,self.row)
            with self.assertRaises(FileExistsError):
                bop.write(file,{})


if __name__=='__main__':
    unittest.main()
