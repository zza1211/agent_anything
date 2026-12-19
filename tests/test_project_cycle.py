"""Regression gates for project dispatch and review. No live model or customer data."""
from copy import deepcopy
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from director import project_plan, project_scope, project_work
from director.team_worker import digest
from director.team_paperclip import Dispatch
from director import chief_runtime


class Scope(unittest.TestCase):
    def test_pinned_source_and_explicit_grant(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            repo = home / 'sample'
            src = repo / 'src'
            src.mkdir(parents=True)
            exe=project_scope.recent_git._find_git()
            def git(*args):
                result=subprocess.run([exe,'-C',str(repo),*args], capture_output=True,
                                      env=project_scope.recent_git._minimal_env(exe))
                self.assertEqual(result.returncode,0,result.stderr)
            git('init')
            for name in ('calc.py','test_calc.py','internal.py'):
                (src/name).write_text('a = 1\n', encoding='utf8')
            git('add','src')
            git('-c','user.name=Test','-c','user.email=t@example.org','commit','-m','sample')
            (src/'calc.py').write_text('uncommitted',encoding='utf8')
            with patch('director.profile.provider',return_value=('local','model')):
                key = project_scope.prepare(home,repo,'src','source',['calc.py'],['test_calc.py'],
                                            ['internal.py'],'nonce')
                s = project_scope.snapshot(home/'team-work', key)
                self.assertNotIn('uncommitted',s['files']['calc.py'])
                self.assertIsNone(project_scope.authorization(home,'resource','nonce'))
                self.assertIsNone(project_scope.authorization(home,'source','other'))
                self.assertEqual(project_scope.authorization(home,'修复 source','nonce')['snapshot'],key)
                for file in ('internal.py','../calc.py','/etc/passwd'):
                    self.assertIn('error',project_scope.browse(s,'read_code',dict(file=file,start=1,count=2),[]))
                self.assertIn('a = 1', project_scope.browse(s,'read_code',dict(file='calc.py',start=1,count=1),[]))
                discovered=project_scope.prepare(home,repo,'src','sample',[],[],[],discover=True)
                directory=project_scope.snapshot(home/'team-work',discovered)
                self.assertEqual(directory['tests'],['test_calc.py'])
                self.assertEqual(set(directory['edit']),{'calc.py','internal.py'})
                with self.assertRaises(ValueError):
                    project_scope.prepare(home,repo,'src','sample',['calc.py'],[],[],discover=True)
                with self.assertRaises(ValueError):
                    project_scope.prepare(home,repo,'../src','source',['calc.py'],['test_calc.py'],[])
                (home/'team-work'/'snapshots'/(key+'.json')).write_text('{}', encoding='utf8')
                with self.assertRaises(ValueError):
                    project_scope.snapshot(home/'team-work',key)

    def test_invalid_tool_not_executed(self):
        usage=[]
        with patch.object(chief_runtime,'complete',side_effect=[chief_runtime.InvalidTool({'total_tokens':3}),{'ok':1}]) as call:
            self.assertEqual({'ok':1},project_scope.complete([],[],project_scope.TOOLS,usage))
        self.assertEqual(call.call_count,2)
        self.assertEqual(usage,[{'total_tokens':3}])

    def test_stalled_read_switches_to_evidence_only(self):
        snap=dict(edit=['calc.py'],tests=[],files={'calc.py':'a = 1\nb = 2\n'})
        research=project_scope.Research(snap,[])
        req=[dict(role='system',content='policy'),dict(role='user',content='request')]
        opts=dict(file='calc.py',start=1,count=1)
        with patch.object(chief_runtime,'complete') as call:
            for start in [1,2,2]:
                research.invoke('read_code',dict(opts,start=start))
                research.respond([],req,project_scope.TOOLS,[],worker=True)
            self.assertEqual(call.call_args_list[1].args[2],project_scope.TOOLS)
            self.assertEqual(call.call_args.args[2],[])
            self.assertIn('a = 1',call.call_args.args[1][1]['content'])
            self.assertIn('b = 2',call.call_args.args[1][1]['content'])
            with self.assertRaises(ValueError):
                research.respond([],req,project_scope.TOOLS,[dict(total_tokens=140000)])

    def test_failed_process_is_not_success_and_collect_is_read_only(self):
        import uuid
        from director.team_worker import write_json
        company, agent, project, remote, rid = [str(uuid.uuid4()) for _ in range(5)]
        cfg=dict(company=company,project=project,workers={'analysis':dict(id=agent)})
        calls=[]
        def call(path):
            calls.append(path)
            if path.startswith('/issues/'):
                return dict(companyId=company,projectId=project,description='taskkey',id=remote,
                            status='in_progress',assigneeAgentId=agent)
            return dict(companyId=company,agentId=agent,contextSnapshot={'issueId':remote},
                        status='failed',startedAt='a',finishedAt='b')
        with tempfile.TemporaryDirectory() as root:
            d=Dispatch(Path(root),cfg,call)
            t=dict(worker='analysis',key='taskkey',remote=remote,kind='diagnose',min_hits=0,
                   instruction='检查',title='分析',params=dict(snapshot='test'))
            folder=d.spool/remote
            folder.mkdir(parents=True)
            write_json(folder/'claim.json',dict(request=digest(d.envelope(t)),agent=agent,run=rid))
            failed=d.collect(t)
            self.assertFalse(failed['inspection']['valid'])
            self.assertTrue(failed['result']['failed'])
            self.assertEqual(len(calls),2)


class Evidence(unittest.TestCase):
    def test_unittest_number_order_is_not_guessed(self):
        fail={'holdout':{'diagnostic':'FAIL: test_example (test_gate.C.test_example)\nAssertionError: 7 != 0'}}
        code='def test_example(self): self.assertEqual({}, {})'
        for first,second,expected,actual in [('7','result',7,0),('result','0',0,7)]:
            self.assertEqual(project_work.assertion_hints(code.format(first,second),fail),
                             dict(test='test_example',expected=expected,actual=actual))
        for args in [('left','right'),('7','0'),('8','result')]:
            self.assertFalse(project_work.assertion_hints(code.format(*args),fail))

    def setUp(self):
        self.snap=dict(files={'calc.py':'a = 1\n','test_calc.py':'pass\n'},edit=['calc.py'],
                       folder='src',rev='rev',tests=['test_calc.py'], acceptance='independent')
        self.edits=[dict(file='calc.py',old='a = 1',new='a = 2')]
        self.green=dict(ok=True,ran=1,errors=0,failures=0,skipped=0)
        self.red=dict(self.green,ok=False,failures=1)

    def test_scope_cannot_be_expanded_by_model(self):
        for file in ('../calc.py','test_calc.py','new.py'):
            with self.assertRaises(ValueError):
                project_work.changes(self.snap,[dict(self.edits[0],file=file)])
        self.assertEqual(project_work.changes(self.snap,self.edits)['calc.py'],'a = 2\n')
        self.assertEqual(self.snap['files']['calc.py'],'a = 1\n')

    def test_failure_not_exception_and_independent_gate(self):
        task=dict(kind='reproduce',params=dict(snapshot='s'))
        for result,want in [(self.green,False),(self.red,True),(dict(self.red,errors=1),False)]:
            with patch.object(project_work,'run',side_effect=[self.green,result]):
                self.assertEqual(project_work.measure(self.snap,task,{'test':'code'})['meets'],want)
        task['kind']='audit_code'
        task['params'].update(edits=self.edits,probe='frozen',probe_count=1,baseline_count=1)
        with patch.object(project_work,'run',side_effect=[self.green]*3+[self.red]):
            e=project_work.measure(self.snap,task,dict(approve=True,test='extra'))
        self.assertFalse(e['meets'])
        self.assertNotIn('independent',e['patch'])
        self.assertIn('+a = 2',e['patch'])

    def test_incremental_repair_starts_at_last_review_and_rechecks_gate(self):
        task=dict(kind='repair',worker='experiment',instruction='保护原有行为',
                  params=dict(snapshot='s',probe='probe',probe_count=1,
                              baseline_count=1,seed_edits=self.edits))
        def converse(handle, cancel, seconds):
            value=handle(dict(op='tool',name='read_code',
                              args=dict(file='calc.py',start=1,count=2)),None)
            self.assertIn('a = 2',value)
            handle(dict(op='answer',answer='{"report":"修正","edits":[{"file":"calc.py","old":"a = 2","new":"a = 3"}]}'),None)
        with patch.object(project_scope,'snapshot',return_value=self.snap), \
                patch.object(chief_runtime,'converse',side_effect=converse), \
                patch.object(project_work,'run',side_effect=[self.green,self.green,self.red]*2):
            artifact=project_work.produce(None,task,[],[])
            self.assertEqual(artifact['proposal']['edits'][0],self.edits[0])
            self.assertIn('+a = 3',artifact['evidence']['patch'])
            self.assertNotIn('+a = 2',artifact['evidence']['patch'])
            self.assertFalse(project_work.inspect(None,task,artifact)['meets'])
            artifact['proposal']['edits'].pop(0)
            with self.assertRaises(ValueError):
                project_work.inspect(None,task,artifact)

    def test_reject_rework_and_lock(self):
        g=dict(code={'snapshot':'s'},tasks=[],decisions=[],goal='修复测试示例')
        trace=[dict(tool='read_code',file='calc.py')]
        def step(kind='',src='',accept=True):
            due=[t for t in g['tasks'] if t['status']=='submitted']
            plan=dict(action='dispatch' if kind else 'deliver',summary='进度',reason='判据',
                      tasks=[dict(kind=kind,source=src,title='任务',instruction='检查')] if kind else [],
                      reviews=[dict(id=t['id'],accept=accept,reason='复核') for t in due])
            return project_plan.apply(g,plan,{t['id'] for t in due},10,trace)
        def submit(meets=True):
            t=g['tasks'][-1]
            t.update(status='submitted',issue=t['id'],inspection=dict(valid=True,meets=meets),
                     result=dict(artifact=dict(proposal=dict(test='probe',edits=self.edits),
                         evidence=dict(baseline=self.green,repro=self.red,candidate=digest(self.edits)))))
        with self.assertRaises(ValueError):
            step('repair','T1')
        g=step('reproduce')
        submit()
        with self.assertRaises(ValueError):
            step()
        g=step('repair','T1')
        submit()
        early=step()
        self.assertEqual(early['status'],'running')
        self.assertEqual(early['tasks'][-1]['kind'],'audit_code')
        self.assertEqual(early['tasks'][-1]['source'],'T2')
        g=step('audit_code','T2')
        submit(False)
        with self.assertRaises(ValueError):
            step()
        g=step('repair','T1',False)
        self.assertEqual(g['tasks'][-1]['rework_of'],'T3')
        self.assertEqual(g['tasks'][-1]['params']['probe'],'probe')
        self.assertEqual(g['tasks'][-1]['params']['seed_edits'],self.edits)
        self.edits=[dict(file='calc.py',old='a = 1',new='a = 3')]
        submit()
        g=step('audit_code','T4')
        submit()
        good=deepcopy(g)
        g['tasks'][-1]['params']['edits']=[]
        with self.assertRaises(ValueError):
            step()
        g=good
        self.assertEqual(step()['delivery'],'T5')
