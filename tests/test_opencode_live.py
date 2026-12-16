"""Optional OpenCode v1 integration. Only the model gateway is simulated."""
import json
import os
from pathlib import Path
from dataclasses import replace
import tempfile
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from unittest.mock import patch

from brain.config import load
from brain.server import create
from test_service import running


class LocalGateway(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        messages = payload['messages']
        names = [tool['function']['name'] for tool in payload.get('tools',[])]
        self.server.seen.append((payload['model'],self.headers.get('Authorization'),names))
        self.send_response(200)
        if payload['model']=='chief':
            if '分派任务' in messages[0]['content']:
                text = json.dumps({'jobs':[{'id':'code','task':'创建 calc.py，定义 add(a,b) 返回 a+b'}]})
            else:
                self.server.synthesis = messages[-1]['content']
                text = '已核对执行记录'
            self.send_header('Content-Type','application/json')
            self.end_headers()
            self.wfile.write(json.dumps({'choices':[{'message':{'content':text}}]}).encode())
            return
        self.send_header('Content-Type','text/event-stream')
        self.end_headers()
        results = [m['content'] for m in messages if m['role']=='tool']
        self.server.tool_results.extend(results)
        tool = 'write' if 'write' in names else 'read' if 'read' in names else None
        use = tool and not results
        delta = {'role':'assistant','content':'已完成子任务'}
        if use:
            args = (dict(filePath='calc.py',content='def add(a,b): return '+self.server.expression+'\n')
                    if tool=='write' else dict(filePath='README.md'))
            call = dict(index=0,id='call_01',type='function',
                        function=dict(name=tool,arguments=json.dumps(args)))
            delta = {'role':'assistant','tool_calls':[call]}
        for part,reason in [(delta,None),({},'tool_calls' if use else 'stop')]:
            chunk = dict(id='chatcmpl-test',created=100,model='coder',object='chat.completion.chunk',
                         choices=[dict(index=0,delta=part,finish_reason=reason)])
            self.wfile.write(('data: '+json.dumps(chunk)+'\n\n').encode())
        self.wfile.write(b'data: [DONE]\n\n')


@unittest.skipUnless(os.environ.get('TEST_OPENCODE_BIN'),'set TEST_OPENCODE_BIN to an OpenCode v1 executable')
class Live(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.work = root/'example'
        (self.work/'tests').mkdir(parents=True)
        (self.work/'tests/test_add.py').write_text(
            'import unittest\nfrom calc import add\nclass Check(unittest.TestCase):\n'
            '    def test_add(self): self.assertEqual(add(3,5),8)\n',encoding='utf8')
        self.gateway = ThreadingHTTPServer(('127.0.0.1',0),LocalGateway)
        self.gateway.expression = 'a+b'
        self.gateway.seen = []
        self.gateway.tool_results = []
        url = self.enterContext(running(self.gateway))
        env = dict(OPENAI_MODEL='chief',OPENAI_BASE_URL=url+'/v1',OPENAI_API_KEY='chief-test',
                   WORKER_CODE_MODEL='coder',WORKER_CODE_API_KEY='worker-test',
                   WORKER_CODE_EXECUTOR='opencode',WORKER_CODE_PROJECT_ID='1',
                   WORKER_CODE_WORKSPACE=str(self.work),WORKER_CODE_MODE='edit',
                   WORKER_CODE_CHECK='unittest',OPENCODE_BIN=os.environ['TEST_OPENCODE_BIN'],
                   APP_PORT='0',MODEL_TIMEOUT='30')
        with patch.dict(os.environ,env,clear=True):
            self.config = load(root)
        self.service = create(self.config)
        self.address = self.enterContext(running(self.service))

    def ask(self, expected):
        data = json.dumps(dict(project_id=1,worker='code',message='写加法函数并验证')).encode()
        req = urllib.request.Request(self.address+'/api/chat',data=data,headers={'Content-Type':'application/json'})
        try:
            reply = urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req,timeout=65)
        except urllib.error.HTTPError as exc:
            reply = exc
        with reply:
            result = json.load(reply)
            self.assertEqual(reply.status,expected,result)
        self.assertNotIn('worker-test',str(result))
        return result['runs'][1]

    def test_real_write_and_check(self):
        run = self.ask(200)
        self.assertEqual(run['changed'],['calc.py'])
        self.assertIn('通过',run['check'])
        self.assertIn('write',run['tools'])
        self.assertIn('a+b',(self.work/'calc.py').read_text())
        self.assertIn('calc.py',self.gateway.synthesis)
        self.assertIn('unittest 通过',self.gateway.synthesis)
        self.assertTrue(any(m=='coder' and 'write' in tools for m,k,tools in self.gateway.seen))
        for name, key, tools in self.gateway.seen:
            self.assertEqual(key,'Bearer chief-test' if name=='chief' else 'Bearer worker-test')
            self.assertNotIn('bash',tools)
        self.assertEqual(self.service.store.state()['messages'][-1]['runs'][1],run)

    def test_failed_check_does_not_publish(self):
        self.gateway.expression = 'a-b'
        run = self.ask(502)
        self.assertEqual(run['status'],'failed')
        self.assertIn('write',run['tools'])
        self.assertIn('未通过',run['check'])
        self.assertEqual(run['changed'],[])
        self.assertFalse((self.work/'calc.py').exists())
        self.assertFalse(self.service.store.state()['messages'])

    def test_read_only_without_key(self):
        (self.work/'README.md').write_text('example-project-4289',encoding='utf8')
        worker = replace(self.config.workers[0],mode='read',check='none',api_key='')
        self.service.store.config = replace(self.config,workers=(worker,))
        run = self.ask(200)
        self.assertEqual(run['changed'],[])
        self.assertEqual(run['check'],'未运行')
        self.assertIn('read',run['tools'])
        self.assertIn('example-project-4289',str(self.gateway.tool_results))
        self.assertFalse((self.work/'calc.py').exists())
        requests = [(key,t) for m,key,t in self.gateway.seen if m=='coder' and t]
        self.assertTrue(requests)
        for key,tools in requests:
            self.assertIsNone(key)
            self.assertIn('read',tools)
            self.assertFalse({'write','edit','bash','task'} & set(tools))
