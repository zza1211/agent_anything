"""Run both HTTP endpoints on ephemeral loopback ports, without any vendor API."""
import json
import os
import tempfile
import threading
import unittest
import urllib.request as http
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from brain.config import Config, load
from brain.server import create
from brain.store import Store, Problem


@contextmanager
def running(server):
    t = threading.Thread(target=server.serve_forever, args=(0.05,),daemon=True)
    t.start()
    try:
        yield 'http://127.0.0.1:' + str(server.server_port)
    finally:
        server.shutdown()
        server.server_close()
        t.join(3)


class Model(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.seen.append((self.path,self.headers.get('Authorization'),data))
        status = self.server.code
        self.send_response(status)
        self.end_headers()
        body = {'choices':[{'message':{'content':'工作日为 8 天。'}}]} if status==200 else {'error':'private upstream details'}
        self.wfile.write(json.dumps(body).encode())


class Service(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.model = ThreadingHTTPServer(('127.0.0.1',0),Model)
        self.model.code = 200
        self.model.seen = []
        model_url = self.enterContext(running(self.model))
        self.cfg = Config(self.root, port=0, base_url=model_url+'/v1', api_key='test-only-model',
                          model='local-model', token='local-test-access')
        self.svc = create(self.cfg)
        self.url = self.enterContext(running(self.svc))
        self.http = http.build_opener(http.ProxyHandler({}))

    def api(self, path, payload=None, expected=200, token=True, **headers):
        if token:
            headers['Authorization']='Bearer '+self.cfg.token
        data = None if payload is None else json.dumps(payload).encode()
        headers.setdefault('Content-Type','application/json')
        req = http.Request(self.url+path,data=data,headers=headers)
        try:
            response = self.http.open(req,timeout=5)
        except HTTPError as exc:
            response = exc
        with response:
            self.assertEqual(response.status,expected)
            content = response.read().decode()
            self.assertNotIn(self.cfg.api_key,content)
            return json.loads(content) if path.startswith(('/api/','/health')) or expected>=400 else content

    def test_auth_static_and_bad_input(self):
        self.assertIn('主脑工作台',self.api('/',token=False))
        self.assertTrue(self.api('/health',token=False)['configured'])
        for path in ('/api/state','/api/brief','/api/chat'):
            self.api(path,token=False,expected=401)
        self.api('/api/state',Origin='https://other.invalid',expected=403)
        self.api('/.env',expected=404)
        self.api('/api/chat',{'project_id':99,'message':'no'},404)
        self.api('/api/projects',{'name':'   '},400)
        self.api('/api/work',{'project_id':True},400)
        self.api('/api/chat',{'project_id':1,'message':'x'*8001},400)
        self.api('/api/brief?date=wrong',expected=400)
        self.assertFalse(self.model.seen)

    def test_confirmation_isolation_withdrawal_and_restart(self):
        self.api('/api/chat',dict(project_id=1,message='太长了。'))
        path, auth, request = self.model.seen[-1]
        self.assertEqual((path,auth,request['model']),('/v1/chat/completions','Bearer test-only-model','local-model'))
        state = self.api('/api/state')
        self.assertEqual(state['messages'][-1]['content'],'工作日为 8 天。')
        pref = state['preferences'][0]
        self.assertEqual(pref['status'],'pending')
        self.api('/api/feedback',dict(project_id=1,text='太长了。'))
        self.assertEqual(self.api('/api/state')['preferences'][0]['count'],2)
        self.api('/api/chat',dict(project_id=1,message='分析进度'))
        self.assertNotIn(pref['text'],str(self.model.seen[-1][2]['messages'][0]))
        self.api('/api/preferences',dict(id=pref['id'],status='confirmed'))
        self.api('/api/work',dict(project_id=1,title='积压排期',detail='经验：先确认客户口径。',status='success'))
        self.api('/api/chat',dict(project_id=1,message='重新复算积压排期'))
        prompt = self.model.seen[-1][2]['messages'][0]['content']
        self.assertIn(pref['text'],prompt)
        self.assertIn('每日完成量',prompt)
        self.assertIn('先确认客户口径',prompt)
        pid = self.api('/api/projects',{'name':'第二项目'})['id']
        self.api('/api/chat',dict(project_id=pid,message='新的问题'))
        cross = self.model.seen[-1][2]['messages']
        self.assertEqual(len(cross),2)
        self.assertNotIn(pref['text'],str(cross))
        self.assertNotIn('客户口径',str(cross))
        self.api('/api/preferences',dict(id=pref['id'],status='dismissed'))
        self.api('/api/chat',dict(project_id=1,message='查询结果'))
        self.assertNotIn(pref['text'],str(self.model.seen[-1][2]['messages'][0]))
        reopened = Store(self.cfg).state()
        self.assertEqual(len(reopened['messages']),10)
        self.assertEqual(reopened['preferences'][0]['status'],'dismissed')
        self.assertNotIn('太长了',str(self.model.seen[-1][2]['messages']))

    def test_model_error_recovery(self):
        self.model.code = 401
        for _ in range(2):
            err = self.api('/api/chat',dict(project_id=1,message='test'),502)
            self.assertNotIn('private upstream details',str(err))
        state = self.api('/api/state')
        self.assertFalse(state['messages'])
        self.assertEqual(len(state['brief']['风险']),1)
        self.model.code = 200
        self.api('/api/chat',dict(project_id=1,message='重试'))
        self.assertFalse(self.api('/api/brief')['风险'])

    def test_brief_projects_resolution_and_archive(self):
        pid = self.api('/api/projects',{'name':'另一个项目'})['id']
        with patch('brain.store.now',return_value='2020-01-01T19:00:00+08:00'):
            self.api('/api/work',dict(project_id=1,status='success',title='测算积压排期',detail='完整工期为9天'))
            wid = self.api('/api/work',dict(project_id=pid,status='failure',title='排期有误',detail='减法算错'))['id']
            did = self.api('/api/work',dict(project_id=pid,status='decision',title='确认是否扩大试点'))['id']
            state=self.api('/api/state')
            self.assertEqual(len(state['opportunities']),1)
            self.assertIn('算术纠错',str(state['lessons']))
            self.svc.store.publish()
            self.svc.store.publish()
        today = self.api('/api/brief')
        self.assertFalse(today['成果'])
        self.assertTrue(today['待决策'])
        self.api('/api/resolve',{'id':wid})
        self.api('/api/resolve',{'id':did})
        self.assertFalse(self.api('/api/brief')['风险'])
        self.assertFalse(self.api('/api/brief')['待决策'])
        saved = self.api('/api/brief?date=2020-01-01')
        self.assertEqual(saved,state['brief'])
        self.assertEqual([len(saved[key]) for key in ('成果','风险','待决策')],[1,1,1])
        self.assertFalse(self.model.seen)

    def test_env_is_optional_and_listen_guard(self):
        with patch.dict(os.environ,{},clear=True):
            config = load(self.root)
            self.assertFalse(config.configured)
            with self.assertRaises(Problem):
                Store(config).chat(1,'hello')
            (self.root/'.env').write_text("APP_HOST=0.0.0.0\nAPP_TOKEN=short\n",encoding='utf8')
            with self.assertRaises(ValueError):
                load(self.root)
            with patch.dict(os.environ,{'APP_TOKEN':'a'*24}):
                self.assertEqual(load(self.root).host,'0.0.0.0')
