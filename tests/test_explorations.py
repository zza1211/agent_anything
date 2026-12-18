"""End-to-end chief loop over disposable files. No credentials or paid inference."""
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from director.knowledge import Library
from director.explorations import Explorations
from director import profile


class Explore(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.a = self.root/'研究 A'
        self.b = self.root/'评测'
        self.a.mkdir()
        self.b.mkdir()
        self.plan = self.a/'README.md'
        self.plan.write_text('计划核对 R7 失败原因，参见代号 NEBULA 的原始记录。','utf8')
        self.note = self.b/'progress.md'
        self.note.write_text('实际进展 R7 正在复核，需对照。','utf8')
        self.lib = Library(self.root/'runtime')
        # Pin the original bounded investigator as a compatibility regression suite.
        self.app = Explorations(self.lib,runtime='legacy')
        self.enterContext(patch.dict(os.environ,PROFILE_BASE_URL='http://127.0.0.1:1/v1',
                                     PROFILE_MODEL='mock',PROFILE_LOCAL_ONLY='0',PROFILE_API_KEY=''))
        self.target = list(profile.provider())
        self.req = dict(message=f'去看看 "{self.a}" 和 "{self.b}"，了解近两周我在做什么，不读 Git。',
                        send=True,target=self.target,request_id='new-exploration')
        self.calls = []
        self.mock = self.enterContext(patch('director.profile.call_model',side_effect=self.model))

    def model(self,payload,base,name,prompt):
        self.assertEqual([base,name],self.target)
        self.assertNotIn(str(self.root),payload)
        req = json.loads(payload)
        self.calls.append(req)
        return json.dumps(self.output(req))

    def output(self,req):
        return dict(action='report',cards=[dict(kind='项目进展',body='R7 尚待核对',refs=[req['excerpts'][0]['id']])])

    def get(self,wait=True):
        end = time.monotonic()+8
        while True:
            run = self.app.state()['runs'][0]
            if not wait or run['status']!='running':
                return run
            self.assertLess(time.monotonic(),end)
            time.sleep(.025)

    def test_investigate_ask_resume_after_restart(self):
        for i in range(20):
            (self.a/f'note{i}.txt').write_text(f'其他材料 {i}','utf8')
        target = self.a/'trace.txt'
        target.write_text('NEBULA 采样组\n\n结果回落 11%，暂缓上线。','utf8')
        os.utime(target,(time.time()-86400,)*2)
        outside = self.root/'unrelated'
        outside.mkdir()
        (outside/'notes.txt').write_text('NEBULA NEVER_SHARE','utf8')
        other = self.lib.add(self.lib.preview(dict(path=str(outside)))['key'])
        self.lib.start(other,False)
        self.lib.save(dict(kind='工作方向',body='NEVER_SHARE'))
        def model(q):
            self.assertNotIn('NEVER_SHARE',str(q))
            self.assertEqual(q['days'],14)
            index = {r['text']:r['id'] for r in q['excerpts']}
            if not q['actions'] and not q['only_report']:
                self.assertNotIn('NEBULA 采样组',index)
                self.assertEqual({d['project'] for d in q['excerpts']},{1,2})
                return dict(action='search',query='NEBULA')
            if len(q['actions'])==1 and not q['only_report']:
                return dict(action='around',id=index['NEBULA 采样组'])
            refs = [index['结果回落 11%，暂缓上线。'],index['实际进展 R7 正在复核，需对照。']]
            if not q['dialogue']:
                return dict(action='report',cards=[dict(kind='项目关联',body='R7 回落，正在复核',refs=refs)],
                            ask=dict(question='你负责复核还是上线决策？',refs=refs))
            self.assertEqual(q['dialogue'][0]['answer'],'我只负责复核')
            return dict(action='report',cards=[dict(kind='项目关联',body='本人只负责 R7 的复核',refs=refs)])
        self.output = model
        with patch('director.recent_git.recent_commits',side_effect=AssertionError):
            task = self.app.start(self.req)
            self.assertEqual(self.app.start(self.req),task)
            run = self.get()
        self.assertEqual(run['status'],'waiting',run)
        self.assertIn(run['calls'],(2,3))
        self.assertEqual(len(self.lib.cards('pending')),0)
        self.app = Explorations(self.lib)
        self.assertEqual(self.get()['ask']['question'],'你负责复核还是上线决策？')
        reply = dict(task,answer='我只负责复核',turn=0,send=True,target=self.target)
        self.app.respond(reply)
        self.assertRaises(ValueError,self.app.respond,reply)
        done = self.get()
        self.assertEqual(done['status'],'done',done)
        self.assertEqual(len(self.calls),run['calls']+1)
        self.assertIn('本人只负责',self.lib.cards('pending')[0]['body'])
        self.assertEqual(len(self.lib.cards('confirmed')),1)
        self.lib.remove(run['sources'][0])
        self.assertFalse(self.app.state()['runs'])
        self.assertFalse(self.lib.cards('pending'))

    def test_explicit_route_and_atomic_scope(self):
        for req in [dict(self.req,send=False),dict(self.req,target=['other','other']),
                    dict(self.req,message=f'"{self.a}"、"{self.root / "missing"}"')]:
            self.assertRaises(ValueError,self.app.start,req)
        self.assertFalse(self.lib.sources())
        self.mock.assert_not_called()

    def test_natural_local_only_and_refresh_with_reused_scope(self):
        self.app.start(dict(self.req,message=self.req['message']+'仅本机，不要发送。'))
        r = self.get()
        self.assertEqual(r['status'],'done')
        self.assertEqual(len(r['findings']),2)
        self.mock.assert_not_called()
        self.app.start(dict(self.req,request_id='new-exploration-2'))
        run = self.get()
        self.assertEqual(r['sources'],run['sources'])
        self.assertEqual(run['status'],'done')
        self.assertTrue(all(s['report']['reused']==1 for s in self.lib.sources()))
        self.assertFalse(any(s['automatic'] for s in self.lib.sources()))

    def test_out_of_scope_and_bad_citations(self):
        for i,action in enumerate([dict(action='around',id=999),dict(action='search',project=3,query='aa'),
                      dict(action='report',cards=[dict(kind='项目进展',body='引用无效',refs=[998])])]):
            self.output = lambda req:action
            self.app.start(dict(self.req,request_id='invalid-action-'+str(i)))
            self.assertEqual(self.get()['status'],'failed')
        self.assertFalse(self.lib.cards())

    def test_skip_does_not_call_provider(self):
        orig = self.output
        self.output = lambda req:dict(orig(req),ask=dict(question='你负责什么？',refs=[req['excerpts'][0]['id']]))
        task = self.app.start(self.req)
        self.assertEqual(self.get()['status'],'waiting')
        self.app.respond(dict(task,skip=True,turn=0))
        self.assertEqual(self.get()['status'],'done')
        self.assertEqual(len(self.calls),1)
        self.assertEqual(len(self.lib.cards('pending')),1)

    def test_inflight_stop_ignores_late_response(self):
        entered,release = threading.Event(),threading.Event()
        orig = self.output
        def slow(q):
            entered.set()
            release.wait(5)
            return orig(q)
        self.output = slow
        task = self.app.start(self.req)
        try:
            self.assertTrue(entered.wait(5))
            self.app.stop(task)
        finally:
            release.set()
        end = time.monotonic()+5
        while self.app.events and time.monotonic()<end:
            time.sleep(.02)
        self.assertFalse(self.lib.cards())
        self.assertEqual(self.get()['status'],'cancelled')

    def test_stale_evidence_stops_dialogue(self):
        self.output = lambda req:dict(action='report',cards=[],ask=dict(question='是什么？',refs=[req['excerpts'][0]['id']]))
        task = self.app.start(self.req)
        r = self.get()
        self.plan.write_text('全新计划','utf8')
        self.lib.start(r['sources'][0],False)
        self.assertEqual(self.get()['status'],'stale')
        self.assertRaises(ValueError,self.app.respond,dict(task,answer='答复',turn=0,send=True,target=self.target))
        self.assertEqual(len(self.calls),1)

    def test_no_results_enforces_budget(self):
        self.output = lambda q:dict(action='search',query='missing-xyz')
        self.app.start(self.req)
        self.assertEqual(self.get()['status'],'failed')
        self.assertEqual(len(self.calls),2)
        self.assertTrue(self.calls[-1]['only_report'])
        self.assertFalse(self.lib.cards())

    def test_recover_invalid_format_and_refuse_invalid_scope(self):
        raw = json.dumps(dict(cards=[dict(kind='项目进展',body='等待核对',refs=[1])]))
        self.mock.side_effect = ['not JSON',raw]
        self.app.start(self.req)
        self.assertEqual(self.get()['status'],'done')
        self.mock.side_effect = [json.dumps(dict(action='search',project='all',query='outside')),raw]
        self.app.start(dict(self.req,request_id='another-request'))
        run = self.get()
        self.assertEqual(run['status'],'done')
        self.assertTrue(run['warnings'])
        self.assertEqual(run['actions'],[])
        self.assertEqual(len(self.lib.cards()),1)

    def test_search_finds_context_in_second_project(self):
        from director.investigator import action
        from director.explore_tools import Explorer
        self.note.write_text('NIMBUS\n\n去重后下降','utf8')
        self.app.start(dict(self.req,local=True))
        run = self.get()
        run['refs'] = []
        tools = Explorer(self.lib,run['sources'])
        action(run,tools,dict(action='search',project=1,query='NIMBUS'))
        self.assertTrue(run['actions'][0]['expanded'])
        self.assertTrue(run['actions'][0]['context'])
        with self.lib.db() as db:
            docs = self.lib.evidence(run['refs'],db)
        self.assertTrue(any('去重后下降' in d['body'] for d in docs))
