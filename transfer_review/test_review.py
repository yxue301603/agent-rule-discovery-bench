"""Synthetic software tests only. None of the fixtures define experimental settings."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from unittest.mock import patch

from .checks.bbob import Capped, LimitReached
from .checks.common import BASE, publish
from .plan import budgets, read, rehearse, review_status, slots, verify
from .prepare import obtain
from .review import (TASKS, Material, Record, Scope, TrainingLog, compare,
                     packet, sha)


class ReviewTests(unittest.TestCase):
    def test_compared_conditions_must_all_be_ready(self):
        from .review import Readiness
        ready=Readiness(scope=self.s,common=b'x',access=b'common',budget=b'original',
                        views=('H','P'),snapshot=self.seal(),host=self.log)
        ready.record('H',policy=b'first')
        with self.assertRaises(ValueError):
            ready.receipt()
        with self.assertRaises(ValueError):
            ready.record('H',policy=b'changed')
        ready.record('P',policy=b'second')
        self.assertEqual(ready.receipt()['conditions'],2)
        self.assertFalse(ready.receipt()['launch_enabled'])

    def test_all_nab_calibrations_required_before_receipt(self):
        from .review import Readiness
        scope=replace(self.s,task='nab')
        log=TrainingLog(scope,b'prior',reviewed_fields=frozenset())
        log.fit(stage='fit',evidence=b'fit')
        chosen=log.register(candidate=b'c',entries={})
        frozen=log.freeze(version=chosen,selection_record=b'review',materials=())
        ready=Readiness(scope=scope,common=b'x',access=b'common',budget=b'original',
                        views=('A','H'),snapshot=frozen,host=log)
        profiles={k:v['dev_threshold'] for k,v in read(BASE/'evidence/nab.json')['profiles'].items()}
        with self.assertRaises(ValueError):
            ready.record('A',policy=b'first',nab_data=BASE,dev_predictions=profiles)
        with patch('transfer_review.checks.nab.calibration',return_value=profiles):
            ready.record('A',policy=b'first',nab_data=BASE,dev_predictions={'fixture':[]})
        with self.assertRaises(ValueError):
            ready.record('H',policy=b'second')
        with self.assertRaises(ValueError):
            ready.receipt()
        with patch('transfer_review.checks.nab.calibration',return_value=profiles):
            ready.record('H',policy=b'second',nab_data=BASE,dev_predictions={'fixture':[]})
        self.assertEqual(ready.receipt()['conditions'],2)

    def setUp(self):
        self.s=Scope('macro',None,'claude','fixture',1,'fixture-only')
        self.log=TrainingLog(self.s,b'prior',reviewed_fields=frozenset({'HPWL'}))
        self.fit=self.log.fit(stage='fit',evidence=b'fixture fit')
        self.entries={'entry_1':b'law bytes','entry_2':b'procedure bytes'}
        self.v=self.log.register(candidate=b'candidate',entries=self.entries)
        def entry(key,role):
            body=self.entries[key]
            return Material(key,role,(),(self.fit,),self.s.identity(),self.v,sha(body),
                            'host review fixture',True,body)
        self.law,self.proc=entry('entry_1','law'),entry('entry_2','procedure')

    def seal(self,*materials):
        return self.log.freeze(version=self.v,selection_record=b'fixture decision',
                               materials=materials or (self.law,self.proc))

    def message(self,view,*,snapshot,scope=None):
        return packet(scope=scope or self.s,common=b'one common message',view=view,
                      snapshot=snapshot,host=self.log)

    def submit(self):
        return self.log.request_dev(version=self.v,prediction=b'predeclared prediction')

    def test_same_instructions_and_shared_bytes(self):
        snap=self.seal()
        a=packet(scope=self.s,common=b'one common message',view='A')
        h,r,p=[self.message(k,snapshot=snap) for k in ('H','R','P')]
        self.assertEqual([h[0],p[0],r[0]],[a[0]]*3)
        self.assertEqual(a[1],())
        self.assertEqual(h[1],r[1]+p[1])
        self.assertEqual(dict(h[1]),self.entries)
        self.assertNotIn(b'host review',repr(h).encode())
        with self.assertRaises(ValueError):
            self.message('A',snapshot=snap)

    def test_partial_projection_can_fail_independently(self):
        snap=self.seal(replace(self.law,needs=('entry_2',)),self.proc)
        self.assertTrue(self.message('P',snapshot=snap)[1])
        self.assertTrue(self.message('H',snapshot=snap)[1])
        with self.assertRaises(ValueError):
            self.message('R',snapshot=snap)

    def test_broken_removal_is_not_silently_scored(self):
        snap=self.seal(self.law,replace(self.proc,needs=('entry_1',)))
        with self.assertRaises(ValueError):
            compare(scope=self.s,common=b'x',left='H',right='P',snapshot=snap,host=self.log)

    def test_prior_is_not_discovery(self):
        prior=self.log.records[0].event_hash
        snap=self.seal(replace(self.law,evidence=(prior,)),self.proc)
        res=compare(scope=self.s,common=b'x',left='H',right='P',snapshot=snap,host=self.log)
        self.assertEqual(res['prior_only_laws'],1)
        self.assertFalse(res['usage_verified'] or res['discovery_verified'])

    def test_evidence_and_version_commitments(self):
        later=self.log.fit(stage='fit',evidence=b'second')
        replacement=b'new bytes added after registration'
        for law in (replace(self.law,evidence=(later,)),replace(self.law,content=replacement,digest=sha(replacement)),
                    replace(self.law,scope='wrong'),replace(self.law,version=later)):
            with self.assertRaises(ValueError):
                self.seal(law,self.proc)
        with self.assertRaises(ValueError):
            self.seal(self.proc)
        self.seal()

    def test_cyclic_missing_unapproved_mixed_and_aliased(self):
        cases=[(replace(self.law,needs=('entry_2',)),replace(self.proc,needs=('entry_1',))),
               (replace(self.law,needs=('entry_3',)),self.proc),
               (replace(self.law,release_checked=False),self.proc),
               (replace(self.law,role='mixed'),self.proc),
               (replace(self.law,reviewer_record=''),self.proc),
               (replace(self.law,content=self.proc.content,digest=self.proc.digest),self.proc),
               (self.law,self.law)]
        for args in cases:
            with self.assertRaises(ValueError):
                self.seal(*args)

    def test_no_external_paths_as_names(self):
        for name in ('..','entry_3.txt','CON','use_formulas','../test',''):
            with self.assertRaises(ValueError):
                self.log.register(candidate=b'c',entries={name:b'content'})

    def test_reject_relabelled_or_forged_snapshot(self):
        snap=self.seal()
        for edited in (replace(snap,lineage='abc'),
                       replace(snap,support=(Record('test',self.fit),)),
                       replace(snap,materials=(replace(self.law,role='procedure'),self.proc)),
                       replace(snap,selection_record='another')):
            with self.assertRaises(ValueError):
                self.message('P',snapshot=edited)
        fake=TrainingLog(self.s,b'prior',reviewed_fields=frozenset())
        with self.assertRaises(ValueError):
            packet(scope=self.s,common=b'x',view='P',snapshot=snap,host=fake)

    def test_scope_cannot_be_reused(self):
        snap=self.seal()
        for attrs in ({'task':'bbob'},{'client':'dsh'},{'model':'other'},{'repeat':2},{'lineage':'other'}):
            with self.assertRaises(ValueError):
                self.message('P',snapshot=snap,scope=replace(self.s,**attrs))

    def test_outer_and_repeat_validation(self):
        for task,k in (('aslib',None),('aslib',0),('aslib',True),('movielens',6),('macro',1)):
            with self.assertRaises(ValueError):
                replace(self.s,task=task,outer=k)
        with self.assertRaises(ValueError):
            replace(self.s,repeat=True)
        self.assertNotEqual(replace(self.s,task='aslib',outer=1).identity(),
                            replace(self.s,task='aslib',outer=2).identity())

    def test_request_is_single_use_and_precedes_feedback(self):
        req=self.submit()
        with self.assertRaises(ValueError):
            self.submit()
        with self.assertRaises(ValueError):
            self.seal()
        for stage,token,native in [('test',req,{'HPWL':1}),('dev','wrong',{'HPWL':1}),
                                   ('dev',req,{'HPWL':1,'raw':2}),('dev',req,{}),
                                   ('dev',req,{'HPWL':True}),('dev',req,{'HPWL':float('nan')}),
                                   ('dev',req,{'HPWL':[1]})]:
            with self.assertRaises(ValueError):
                self.log.receive(stage=stage,request_id=token,native=native)
        receipt,observed=self.log.receive(stage='dev',request_id=req,native={'HPWL':1})
        self.assertEqual(observed,{'HPWL':1})
        with self.assertRaises(ValueError):
            self.log.receive(stage='dev',request_id=req,native=observed)
        self.log.revision(b'decision')
        with self.assertRaises(ValueError):
            self.seal(replace(self.law,evidence=(receipt,)),self.proc)

    def test_native_special_values_are_task_specific(self):
        for task,key,value in [('bbob','ERT','inf'),('boptest','pdih_tot',None)]:
            fields=frozenset({key})
            audit=TrainingLog(replace(self.s,task=task),b'prior',reviewed_fields=fields,
                              nullable=fields if task=='boptest' else frozenset())
            audit.fit(stage='fit',evidence=b'x')
            v=audit.register(candidate=b'version',entries={})
            req=audit.request_dev(version=v,prediction=b'prior')
            audit.receive(request_id=req,stage='dev',native={key:value})

    def test_failure_can_be_recorded_only_once(self):
        req=self.submit()
        self.log.failure(request_id=req,technical_record=b'failure')
        with self.assertRaises(ValueError):
            self.log.failure(request_id=req,technical_record=b'failure')
        self.assertNotEqual(req,self.submit())

    def test_frozen_version_rejects_later_activity(self):
        self.seal()
        for fn in [self.submit,self.seal,
                   lambda:self.log.register(candidate=b'c',entries={}),
                   lambda:self.log.fit(stage='fit',evidence=b'extra')]:
            with self.assertRaises(ValueError):
                fn()

    def test_no_test_input_and_no_unrecorded_fit(self):
        log=TrainingLog(self.s,b'p',reviewed_fields=frozenset())
        v=log.register(candidate=b'v',entries={})
        with self.assertRaises(ValueError):
            log.fit(stage='test',evidence=b'forbidden')
        with self.assertRaises(ValueError):
            log.request_dev(version=v,prediction=b'p')


class DeliveryTests(unittest.TestCase):
    def test_prompt_templates(self):
        from .prompts import FIELDS, render, templates
        self.assertEqual(set(templates()),set(FIELDS))
        native='{"request":{"point":[1]}}'
        self.assertIn(native.encode(),render('prior',dict(task=native,access='fixture')))
        for phase,keys in FIELDS.items():
            fields = {k:'reviewed fixture' for k in keys}
            self.assertNotIn(b'{{',render(phase,fields))
            with self.assertRaises(ValueError):
                render(phase,{})
            with self.assertRaises(ValueError):
                render(phase,dict(fields,supplement='extra hint'))
            with self.assertRaises(ValueError):
                render(phase,dict.fromkeys(keys,'{{pending}}'))

    def test_check_runner_is_offline_and_rejects_overwrite(self):
        from .run_checks import commands
        with TemporaryDirectory() as folder:
            base=Path(folder)
            cmd=commands(TASKS,base,base)
            self.assertEqual(len(cmd),9)
            self.assertTrue(all(c[5].startswith('transfer_review.checks.') and '--fetch' not in c for c in cmd))
            (base/'folds.json').write_text('{}')
            with self.assertRaises(ValueError):
                commands(TASKS,base,base)

    def test_locked_inputs(self):
        self.assertEqual(verify()['tasks'],10)
        self.assertFalse(verify()['launch_enabled'])

    def test_unselected_is_not_first_fold(self):
        self.assertEqual(len(slots(TASKS)),90)
        self.assertEqual(len(slots(tuple(t for t in TASKS if t!='movielens'))),81)
        self.assertEqual(slots(['aslib'])[0]['outer'],'unselected')
        self.assertIsNone(slots(['bbob'])[0]['model_id'])
        with self.assertRaises(ValueError):
            slots(('bbob','bbob'))

    def test_budget_units(self):
        data=budgets()
        hp=next(v for v in data if v['benchmark']=='hpob')
        self.assertEqual((hp['outer'],hp['test_operations'],hp['test_new_max_with_native_stop']),
                         ('native',43000,39139))
        self.assertTrue(all(v['unit'] for v in data))

    def test_forms_do_not_authorize(self):
        with TemporaryDirectory() as folder:
            p=Path(folder)/'form.json'
            vals=read(BASE/'review.blank.json')
            for option in [1,10,{'method':'fixture'},{'excluded_reason':'fixture'}]:
                vals['aslib_outer']=option
                p.write_text(json.dumps(vals))
                self.assertFalse(review_status(p)['launch_enabled'])
            for option in (0,True,'1',11):
                vals['aslib_outer']=option
                p.write_text(json.dumps(vals))
                with self.assertRaises(ValueError):
                    review_status(p)
            p.write_text('{"x":1,"x":2}')
            with self.assertRaises(ValueError):
                read(p)

    def test_capped_call_rejects_even_a_repeated_final_point(self):
        class Objective:
            final_target_hit=False
            evaluations=0
            def __call__(self,x):
                self.evaluations+=1
                self.final_target_hit=True
                return x
        raw=Objective()
        gate=Capped(raw,1)
        gate(3)
        with self.assertRaises(LimitReached):
            gate(3)
        self.assertEqual((gate.calls,raw.evaluations,gate.first_hit),(1,1,1))

    def test_offline_never_fetches_or_replaces(self):
        with TemporaryDirectory() as folder, patch('transfer_review.prepare.urlopen') as net:
            p=Path(folder)/'input'
            with self.assertRaises(ValueError):
                obtain(p,'https://example.invalid',sha(b'x'),False)
            p.write_bytes(b'wrong')
            with self.assertRaises(ValueError):
                obtain(p,'https://example.invalid',sha(b'x'),True)
            with self.assertRaises(FileExistsError):
                publish({},p)
            self.assertEqual(p.read_bytes(),b'wrong')
            net.assert_not_called()

    def test_rehearsal_is_not_a_score(self):
        result=rehearse()
        self.assertTrue(result['result']['identical_access'])
        self.assertEqual(result['api_calls']+result['test_runs'],0)
        self.assertNotIn('score',result['result'])


if __name__=='__main__':
    unittest.main()
