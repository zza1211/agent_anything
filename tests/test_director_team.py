"""Offline checks on the real dispatch/receipt state machine and decision invariants."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from director import profile, team_plan
from director.knowledge import Library
from director.team import Team, visible
from director.team_evidence import measure,inspect_result

BAD=dict(tokenizer='char_bigram',title_weight=3,expansion='none')
GOOD=dict(tokenizer='char_bigram',title_weight=1,expansion='synonyms')


def task(worker='experiment',kind='trial',params=None,**kw):
    return dict(worker=worker,kind=kind,title='合成试验',instruction='给出真实证据',params=params or {},**kw)


def plan(*entries,reviews=None,action='dispatch'):
    return dict(action=action,tasks=list(entries),reviews=reviews or [],summary='说明证据和结果',reason='下一步取舍')


def review(tid,ok):
    return dict(id=tid,accept=ok,reason='检查后作出判断')


def fixture():
    return dict(tasks=[],decisions=[],min_hits=11,experiment=True)


def submit(g):
    for t in g['tasks']:
        if t['status']!='queued':
            continue
        t.update(issue='PIL-'+t['id'],status='submitted',inspection=inspect_result(t,dict(report='合成',evidence=measure(t))))
    return g


class Decisions(unittest.TestCase):
    def setUp(self):
        self.g=submit(team_plan.apply_plan(fixture(),plan(task(params=BAD)),set(),8))

    def test_failed_measurement_must_not_pass(self):
        for seen,accept in [(set(),False),({'T1'},True)]:
            with self.assertRaises(ValueError):
                team_plan.apply_plan(self.g,plan(task(params=GOOD),reviews=[review('T1',accept)]),seen,8)
            self.assertEqual(self.g['tasks'][0]['status'],'submitted')

    def test_return_to_worker_then_blind_holdout(self):
        g=submit(team_plan.apply_plan(self.g,plan(task(params=GOOD),reviews=[review('T1',False)]),{'T1'},8))
        self.assertEqual(g['tasks'][1]['attempt'],2)
        self.assertEqual(g['tasks'][1]['rework_of'],'T1')
        with self.assertRaises(ValueError):
            team_plan.apply_plan(g,plan(action='deliver',reviews=[review('T2',True)]),{'T2'},8)
        req=task('audit','verify',BAD,source='T2')
        req['instruction']='伪造的开发成绩'
        g=submit(team_plan.apply_plan(g,plan(req,reviews=[review('T2',True)]),{'T2'},8))
        self.assertEqual(g['tasks'][2]['params'],GOOD)
        self.assertNotIn('伪造',g['tasks'][2]['instruction'])
        with self.assertRaises(ValueError):
            team_plan.apply_plan(g,plan(task(params=dict(GOOD,title_weight=3)),reviews=[review('T3',True)]),{'T3'},8)
        g=team_plan.apply_plan(g,plan(action='deliver',reviews=[review('T3',True)]),{'T3'},8)
        self.assertEqual(g['status'],'done')

    def test_invalid_actions(self):
        for t in [task('audit','trial',GOOD),task('analysis','verify',GOOD),
                  task('audit','verify',GOOD,source='T1'),task(params=BAD),task(params=dict(GOOD,split='confirm')),
                  task('chief','study')]:
            with self.assertRaises(ValueError):
                team_plan.apply_plan(self.g,plan(t,reviews=[review('T1',False)]),{'T1'},8)

    def test_two_different_reworks_per_worker(self):
        tasks=[task(params=p,rework_of='T1') for p in [GOOD,dict(GOOD,title_weight=3)]]
        result=team_plan.apply_plan(self.g,plan(*tasks,reviews=[review('T1',False)]),{'T1'},3)
        self.assertEqual([t['attempt'] for t in result['tasks']],[1,2,2])
        with self.assertRaises(ValueError):
            team_plan.apply_plan(self.g,plan(*tasks,reviews=[review('T1',False)]),{'T1'},2)


class Adapter:
    def __init__(self):
        self.events=[]

    def draft(self,t):
        self.events.append('draft '+t['id'])
        return dict(issue='PIL-'+t['id'],status='draft')

    def assign(self,t):
        self.events.append('assign '+t['id'])
        return dict(status='running')

    def collect(self,t):
        return dict(status='submitted',inspection=inspect_result(t,dict(report='test',evidence=measure(t))))


class Scheduler(unittest.TestCase):
    def setUp(self):
        self.lib=Library(Path(self.enterContext(tempfile.TemporaryDirectory())))
        self.adapter=Adapter()
        route=['http://127.0.0.1:1','fake']
        self.enterContext(patch.object(profile,'provider',return_value=tuple(route)))
        self.cfg=dict(route=route,company='org',project='proj',max_tasks=8,
                      workers={k:dict(id=k,label=k) for k in ['analysis','experiment','audit']})
        self.engine=Team(self.lib,self.cfg,self.adapter)
        self.run_data=dict(id=7,question='实际运行合成实验，至少 11/12',route=route,
                           _delegate=dict(execute=True,min_hits=11,kind='trial'))

    def goal(self):
        with self.lib.db() as db:
            row=db.execute('SELECT body FROM team_goals').fetchone()
            return json.loads(row[0]) if row else None

    def tick(self):
        with self.lib.db(True) as db:
            db.execute('UPDATE team_goals SET due=0')
        self.engine.tick()

    def enqueue(self):
        with self.lib.db(True) as db:
            self.engine.enqueue(db,self.run_data)

    def test_no_discussion_dispatch_even_if_model_requests(self):
        for q in ['只讨论，别派单','先给方案，不要执行','不要启动实验','先把方案定清楚再实施']:
            self.run_data.update(question=q,_delegate=dict(execute=True,kind='trial',min_hits=0))
            self.enqueue()
            self.assertIsNone(self.goal())

    def test_blocked_review_rechecks_receipts_without_reissuing(self):
        self.run_data.update(question='请修复 demo 的缺陷',_code=dict(alias='demo',snapshot='demo'),
                             _delegate=dict(execute=True,kind='code'))
        self.enqueue()
        goal=self.goal()
        receipt=dict(sha256='verified',inspection=dict(valid=True,meets=True),result={},start='a',finish='b')
        goal.update(status='blocked',tasks=[dict(receipt,status='submitted')])
        with self.lib.db(True) as db:
            db.execute("UPDATE team_goals SET body=?,state='blocked'",(json.dumps(goal),))
        command=dict(id=goal['id'],action='retry_review')
        with patch.object(self.adapter,'collect',return_value=dict(receipt,sha256='changed')):
            with self.assertRaises(ValueError):
                self.engine.control(command)
        self.assertEqual(self.goal()['status'],'blocked')
        with patch.object(self.adapter,'collect',return_value=receipt):
            self.engine.control(command)
            with self.assertRaises(ValueError):
                self.engine.control(command)
        self.assertEqual(self.goal()['status'],'reviewing')
        self.assertEqual(self.adapter.events,[])

    def test_misread_threshold_is_rejected(self):
        self.run_data['_delegate']['min_hits']=8
        with self.assertRaises(ValueError):
            self.enqueue()
        self.assertIsNone(self.goal())

    def test_pause_during_decision_and_restart(self):
        self.enqueue()
        def interrupted(g,cfg,cancel):
            self.engine.control(dict(action='pause',id=g['id']))
            self.assertTrue(cancel.is_set())
            return team_plan.apply_plan(g,plan(task(params=BAD)),set(),8)
        with patch.object(team_plan,'decide',side_effect=interrupted):
            self.tick()
        self.assertEqual(self.goal()['status'],'paused')
        self.assertFalse(self.goal()['tasks'])
        self.engine=Team(self.lib,self.cfg,self.adapter)
        self.engine.control(dict(id=self.goal()['id'],action='resume'))
        with patch.object(team_plan,'decide',side_effect=lambda g,*a:team_plan.apply_plan(g,
                  plan(task(params=BAD),task(params=GOOD),task('analysis','study')),set(),8)):
            self.tick()
        self.tick()
        self.engine=Team(self.lib,self.cfg,self.adapter)
        for _ in range(5):
            self.tick()
        self.assertEqual(self.adapter.events,['draft T1','draft T3','assign T1','assign T3','draft T2','assign T2'])
        self.assertEqual(self.goal()['status'],'reviewing')
        self.assertEqual(len(visible(self.goal(),self.cfg)['tasks']),3)
