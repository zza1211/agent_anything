"""Verify the actual endpoints, headers, assignments and synthesis, not only UI labels."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from brain.config import load
from brain.server import create
from brain.store import Store
from brain.team import plan_jobs
import test_service


class Gateway(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.requests.append((body['model'], self.headers.get('Authorization'), body['messages']))
        code, reply = self.server.respond(body['model'], body['messages'])
        self.send_response(code)
        self.end_headers()
        self.wfile.write(json.dumps({'choices':[{'message':{'content':reply}}]}).encode())


class Team(unittest.TestCase):
    api = test_service.Service.api

    def gateway(self):
        server = ThreadingHTTPServer(('127.0.0.1',0),Gateway)
        server.requests = []
        server.respond = self.respond
        url = self.enterContext(test_service.running(server))
        return server.requests, url + '/v1'

    def setUp(self):
        self.main, base = self.gateway()
        self.secondary, other = self.gateway()
        self.jobs = [{'id':'review','task':'核算 48/(11-5)'},{'id':'code','task':'写一个除法测试'}]
        self.fail = set()
        self.barrier = None
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        settings = dict(OPENAI_BASE_URL=base,OPENAI_MODEL='planner',OPENAI_API_KEY='main-test',
                        WORKER_REVIEW_MODEL='math',WORKER_REVIEW_NAME='核验员',
                        WORKER_CODE_MODEL='dev',WORKER_CODE_BASE_URL=other,WORKER_CODE_API_KEY='code-test',
                        APP_PORT='0',APP_TOKEN='local-test-access')
        with patch.dict(os.environ,settings,clear=True):
            self.cfg = load(self.root)
        self.svc = create(self.cfg)
        self.url = self.enterContext(test_service.running(self.svc))
        self.http = test_service.http.build_opener(test_service.http.ProxyHandler({}))

    def respond(self, name, messages):
        if name in self.fail:
            return 503, 'private upstream error'
        if name == 'planner':
            if '分派任务' in messages[0]['content']:
                return 200, self.jobs if isinstance(self.jobs,str) else json.dumps(dict(jobs=self.jobs))
            return 200, '<think>private reasoning</think>主脑汇总'
        if self.barrier:
            self.barrier.wait(3)
        return 200, {'math':'结果为 8','dev':'assert 48//6 == 8'}[name]

    def ask(self,selection,expected=200):
        return self.api('/api/chat',{'project_id':1,'message':'复算并给测试','worker':selection},expected)

    def test_all_parallel_and_private_context(self):
        self.api('/api/feedback',{'project_id':1,'text':'我更喜欢私人格式'})
        self.api('/api/preferences',{'id':1,'status':'confirmed'})
        self.barrier = threading.Barrier(2)
        result = self.ask('all')
        self.assertEqual(result['answer'],'主脑汇总')
        self.assertEqual([(m,k) for m,k,_ in self.main],
                         [('planner','Bearer main-test'),('math','Bearer main-test'),('planner','Bearer main-test')])
        self.assertEqual([(m,k) for m,k,_ in self.secondary],[('dev','Bearer code-test')])
        self.assertEqual(self.main[1][2][-1]['content'],self.jobs[0]['task'])
        self.assertEqual(self.secondary[0][2][-1]['content'],self.jobs[1]['task'])
        self.assertNotIn('私人格式',str(self.main[:-1])+str(self.secondary))
        for text in ('私人格式','结果为 8','assert 48//6 == 8'):
            self.assertIn(text,str(self.main[-1]))
        state = Store(self.cfg).state()
        self.assertEqual(state['messages'][-1]['runs'],result['runs'])
        self.assertEqual([r['stage'] for r in result['runs']],['plan','work','work','final'])
        self.assertEqual([r['model'] for r in result['runs']],['planner','math','dev','planner'])
        for secret in ('main-test','code-test','private reasoning',self.cfg.base_url):
            self.assertNotIn(secret,str(state)+str(result))

    def test_automatic_subset_or_no_assignment(self):
        self.jobs = self.jobs[1:]
        result = self.api('/api/chat',{'project_id':1,'message':'写测试'})
        self.assertEqual([r['model'] for r in result['runs']],['planner','dev','planner'])
        self.jobs = []
        self.assertEqual([r['stage'] for r in self.ask('auto')['runs']],['plan','direct'])
        self.assertEqual(len(self.secondary),1)
        self.assertEqual(len(self.main),4)

    def test_direct_and_invalid_choice(self):
        for bad in ('absent',0,[],None,{'id':'code'}):
            self.ask(bad,400)
        self.assertEqual(self.main,[])
        self.assertEqual(self.ask('none')['runs'][0]['stage'],'direct')
        self.assertEqual(len(self.main),1)
        self.assertFalse(self.secondary)

    def test_planner_cannot_override_manual_selection(self):
        self.jobs = self.jobs[1:]
        answer = self.ask('review')
        self.assertIn('未返回有效分工',answer['answer'])
        self.assertEqual([m for m,_,_ in self.main],['planner','math','planner'])
        self.assertFalse(self.secondary)
        self.assertFalse(self.api('/api/brief')['风险'])

    def test_invalid_plans_are_never_dispatched_automatically(self):
        for plan in ('not json', '{"jobs":[{"id":"ghost","task":"test"}]}',
                     '{"jobs":[{"id":"code","task":"a"},{"id":"code","task":"b"}]}'):
            self.assertIsNone(plan_jobs(plan,{'code':None},True))
        self.jobs = 'bad format'
        self.assertIn('直接回答',self.ask('auto')['answer'])
        self.assertFalse(self.secondary)
        self.assertEqual([m for m,_,_ in self.main],['planner','planner'])

    def test_partial_failure_recovery_is_per_worker(self):
        self.fail = {'math'}
        result = self.ask('all')
        self.assertIn('核验员',result['answer'])
        self.assertIn('未完成',result['answer'])
        self.assertEqual(result['runs'][1]['status'],'failed')
        self.assertNotIn('private upstream error',str(result))
        self.ask('none')
        self.assertIn('核验员',str(self.api('/api/brief')['风险']))
        self.jobs = self.jobs[:1]
        self.fail.clear()
        self.ask('review')
        self.assertFalse(self.api('/api/brief')['风险'])

    def test_all_workers_failed_does_not_fabricate_delivery(self):
        self.fail = {'dev','math'}
        result = self.ask('all',502)
        self.assertEqual([s['status'] for s in result['runs']],['ok','failed','failed'])
        self.assertFalse(self.api('/api/state')['messages'])
        self.assertEqual(len(self.api('/api/brief')['风险']),2)
        self.assertNotIn('private upstream error',str(result))

    def test_chief_unavailable_prevents_dispatch(self):
        self.fail={'planner'}
        self.assertEqual(self.ask('all',502)['runs'][0]['stage'],'plan')
        self.assertFalse(self.secondary)
        self.assertEqual(len(self.main),1)
