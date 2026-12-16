import csv, json, unittest, io, tempfile,contextlib
from pathlib import Path
from unittest.mock import patch
from . import protocol as p
from .build import rotating
class Checks(unittest.TestCase):
    def test_index(self):
        stats=p.check_index()
        self.assertEqual(sum(int(x['test']) for (name,i),x in stats.items() if name=='aslib'),1167)
        self.assertEqual(int(stats['bbob',1]['test_operations']),960000)
    def test_bad_folds(self):
        for name,i in [('aslib',0),('movielens',6),('bbob',2)]:
            with self.assertRaises(ValueError):
                list(p.memberships(name,i))
    def test_fold_counts(self):
        self.assertEqual([rotating(5,i,5,1) for i in range(1,6)],['dev','fit','fit','fit','test'])
        self.assertEqual([rotating(9,i,10,3) for i in [10,1,2]],['dev']*3)
    def test_macro_overlap(self):
        def leak(f):
            for i,row in enumerate(orig(f)):
                if f.name=='macro.csv' and i==0:
                    row['group']='bboplace_bigblue2_n32'
                yield row
        orig=p.reader
        with patch.object(p,'reader',leak), self.assertRaisesRegex(ValueError,'Group leakage'):
            p.check_index()
    def test_shifted_window(self):
        orig=p.reader
        def leak(f):
            for i,r in enumerate(orig(f)):
                if f.name=='m4.csv' and i==1:
                    r['dev_first']=r['fit_last']
                yield r
        with patch.object(p,'reader',leak), self.assertRaisesRegex(ValueError,'Time leakage'):
            p.check_index()
    def test_excess_limit(self):
        with self.assertRaises(ValueError):
            p.budget('bbob',1000,1001,'complete')
        with self.assertRaises(ValueError):
            p.budget('alchemy',200,199,'complete')
        self.assertEqual(p.budget('hpob',100,1,'complete'),1)
        self.assertEqual(p.budget('macro',200,20,'failed'),20)
    def test_note_leak(self):
        jobs=list(p.plan())
        p.validate_plan(jobs)
        for i in [0,1,2]:
            bad=list(p.plan())
            bad[i][8]=jobs[-1][8]
            with self.assertRaises(ValueError):
                p.validate_plan(bad)
    def test_ten_folds_independent(self):
        jobs=[r for r in p.plan() if r[1]=='aslib' and r[6]=='C']
        self.assertEqual(len(set(x[8] for x in jobs)),90)
    def test_cost(self):
        with tempfile.TemporaryDirectory() as d:
            dest=Path(d)/'mock.csv'
            def save(values):
                p.write(dest,['benchmark','outer','cli','C_fit_dev_note','A','C'],
                         ([n,i,c,*values] for n,m in p.OUTERS.items() for i in range(1,m+1) for c in p.MODELS))
            save(['1','1','1'])
            file=io.StringIO()
            with contextlib.redirect_stdout(file):
                p.cost(dest)
            self.assertEqual(file.getvalue().splitlines()[-1],'all,207,207,207,621')
            save(['1','-1','0'])
            with self.assertRaises(ValueError):
                p.cost(dest)
if __name__=='__main__':
    unittest.main()
