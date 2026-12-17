import json
import os
import tempfile
import zipfile
import threading
import time
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from director.__main__ import create
from director.profile import Profile, validate_output
from director import indexer


class Onboarding(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.base = Path(tmp)
        self.home = self.base/'runtime'
        self.p = Profile(self.home)
        self.lib = self.p.lib
        self.root = self.base/'project-A'
        self.root.mkdir()
        self.plan = self.root/'README.md'
        self.plan.write_text('项目目标 #orion 验证实验成本。','utf8')
        self.enterContext(patch.dict(os.environ,PROFILE_BASE_URL='http://127.0.0.1:1/v1',
                                     PROFILE_MODEL='fake',PROFILE_API_KEY='',PROFILE_LOCAL_ONLY='0'))

    def scan(self,root=None,**opts):
        req = self.lib.preview(dict(path=str(root or self.root),**opts))
        sid = self.lib.add(req['key'])
        self.lib.start(sid,False)
        self.assertFalse(self.lib.sources()[0]['error'])
        return sid

    def send(self,ids,**kwargs):
        ticket = self.p.prepare(dict(question='最近在做什么？',refs=ids,**kwargs))
        return dict(ticket=ticket['ticket'],send=True)

    def test_metadata_only_exclusions_and_no_implicit_network(self):
        for f in ('skip.md','auth.txt','other.txt','old.txt','.env','events.jsonl','cache.log'):
            (self.root/f).write_text('password=shouldNotAppear','utf8')
        os.utime(self.root/'old.txt',(1,1))
        os.utime(self.plan,(1,1))
        with patch('director.indexer.read',side_effect=AssertionError),patch('director.profile.call_model',side_effect=AssertionError):
            d = self.lib.preview(dict(path=str(self.root),exclude='skip.*'))
            self.assertEqual(d['files'],2)
            self.assertEqual(self.lib.sources(),[])
            self.assertEqual(self.lib.search(),[])
            self.assertFalse(self.p.overview()['cards'])
        sid = self.lib.add(d['key'])
        self.assertRaises(ValueError,self.lib.add,d['key'])
        with patch('director.profile.call_model',side_effect=AssertionError):
            self.lib.start(sid,False)
            self.assertEqual(len(self.lib.search()),1)
            self.assertFalse(self.lib.search('shouldNotAppear'))
            self.assertIn('疑似敏感内容，整份跳过',self.lib.sources()[0]['report']['skipped'])
            self.assertFalse(self.p.overview()['cards'])

    def test_root_and_overlap(self):
        for path in ('.',str(self.home),str(self.base),str(self.root.anchor),'//server/share/project'):
            self.assertRaises(ValueError,self.lib.preview,dict(path=path))
        self.scan()
        child = self.root/'sub'
        child.mkdir()
        self.assertRaises(ValueError,self.scan,child)
        self.assertRaises(ValueError,self.scan)
        self.assertRaises(ValueError,indexer.read,self.root,'../runtime')

    def test_archived_context_is_not_recent_activity(self):
        os.utime(self.plan,(1,1))
        self.scan()
        self.assertFalse(self.p.overview()['recent'])
        self.assertIn('orion',self.p.overview()['highlights'][0]['body'])

    def test_office_and_git_in_same_index(self):
        with zipfile.ZipFile(self.root/'notes.docx','w') as doc:
            doc.writestr('word/document.xml',
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                '<w:body><w:p><w:r><w:t>进展记录</w:t></w:r></w:p></w:body></w:document>')
        with patch('director.recent_git.recent_commits',return_value=(
                [dict(at=int(time.time()),sha='e'*40,subject='核对方案')],'历史不完整')):
            self.scan(git=True)
        self.assertEqual(self.lib.search('进展记录')[0]['name'],'notes.docx')
        self.assertEqual(self.lib.search('核对方案')[0]['kind'],'git')
        self.assertIn('历史不完整',self.lib.sources()[0]['report']['skipped'])

    def test_local_only_and_incomplete_gateway_prevent_sending(self):
        self.scan()
        eid = self.lib.search()[0]['id']
        consent = self.send([eid])
        with patch('director.profile.call_model') as model:
            with patch.dict(os.environ,PROFILE_LOCAL_ONLY='1'):
                self.assertRaises(ValueError,self.p.analyze,consent)
                self.assertRaises(ValueError,self.send,[eid])
            with patch.dict(os.environ,PROFILE_BASE_URL=''):
                self.assertRaises(ValueError,self.send,[eid])
            model.assert_not_called()

    def test_incremental_changes_deletion_and_retirement(self):
        sid = self.scan()
        e = self.lib.search('实验 成本')[0]
        self.assertTrue(e['locator'])
        cid = self.lib.save(dict(kind='关键判断',body='先比较成本',refs=[e['id']]))
        self.lib.start(sid,False)
        self.assertEqual(self.lib.sources()[0]['report']['reused'],1)
        self.assertEqual(Profile(self.home).lib.cards()[0]['status'],'confirmed')
        self.plan.write_text('已改用新指标。','utf8')
        self.lib.start(sid,False)
        self.assertEqual(self.lib.sources()[0]['report']['changed'],1)
        self.assertFalse(self.lib.search('orion'))
        self.assertEqual(self.lib.cards()[0]['status'],'stale')
        self.assertRaises(ValueError,self.lib.edit,dict(id=cid,revision=2,action='confirm',body='再采用'))
        self.plan.unlink()
        self.lib.start(sid,False)
        self.assertFalse(self.lib.search())
        self.assertEqual(self.lib.sources()[0]['report']['removed'],1)
        self.lib.remove(sid)
        self.assertFalse(self.lib.cards())

    def test_unavailable_source_disables_old_results(self):
        sid = self.scan()
        self.lib.save(dict(kind='项目进展',body='正在核对',refs=[self.lib.search()[0]['id']]))
        self.root.rename(self.base/'gone')
        self.lib.start(sid,False)
        self.assertTrue(self.lib.sources()[0]['error'])
        self.assertFalse(self.lib.search())
        self.assertFalse(self.lib.cards('confirmed'))

    def test_auto_is_explicit(self):
        sid = self.scan()
        with patch('director.knowledge.time.time',return_value=time.time()+3700),patch.object(self.lib,'start') as start:
            self.lib.tick()
            start.assert_not_called()
            self.p.post('auto',dict(id=sid,enabled=True))
            self.lib.tick()
            start.assert_called_once_with(sid)
            self.p.post('auto',dict(id=sid,enabled=False))
            self.lib.tick()
            start.assert_called_once()

    def test_revision_and_derived_status(self):
        self.scan()
        eid = self.lib.search()[0]['id']
        owner = self.lib.save(dict(kind='工作方法',body='先做小实验'))
        consent = self.send([eid],cards=[dict(id=owner,revision=1)])
        with patch('director.profile.call_model',return_value=json.dumps(
                dict(cards=[dict(kind='关键判断',body='小样本验证',refs=[eid])]))):
            derived = self.p.analyze(consent)['saved'][0]
        self.lib.edit(dict(id=derived,revision=1,action='confirm',body='用小样本估算成本'))
        self.lib.edit(dict(id=owner,revision=1,action='dismiss'))
        self.assertFalse(self.lib.cards('confirmed'))
        self.assertEqual(self.lib.cards('stale')[0]['id'],derived)
        self.assertEqual(len(self.lib.cards('stale')[0]['history']),3)
        self.assertRaises(ValueError,self.lib.edit,dict(id=owner,revision=1,action='dismiss'))
        self.lib.edit(dict(id=owner,revision=2,action='delete'))
        self.assertFalse(self.lib.cards())

    def test_no_external_call_after_refresh_or_without_consent(self):
        sid = self.scan()
        eid = self.lib.search()[0]['id']
        p = self.send([eid])
        self.assertRaises(ValueError,self.p.analyze,dict(p,send=False))
        self.plan.write_text('changed')
        self.lib.start(sid,False)
        with patch('director.profile.call_model') as caller:
            self.assertRaises(ValueError,self.p.analyze,p)
            caller.assert_not_called()
        self.assertFalse(self.lib.cards())

    def test_consent_expires_and_no_blind_provider_swap(self):
        self.scan()
        eid = self.lib.search()[0]['id']
        p = self.send([eid])
        q = self.send([eid])
        with patch('director.profile.call_model') as call:
            with patch('director.profile.time.time',return_value=time.time()+301):
                self.assertRaises(ValueError,self.p.analyze,p)
            with patch.dict(os.environ,PROFILE_MODEL='swapped'):
                self.assertRaises(ValueError,self.p.analyze,q)
            call.assert_not_called()

    def test_external_response_after_removal(self):
        sid = self.scan()
        eid = self.lib.search()[0]['id']
        def late(*args):
            self.lib.remove(sid)
            return json.dumps(dict(cards=[dict(kind='关键判断',body='late',refs=[eid])]))
        with patch('director.profile.call_model',side_effect=late):
            self.assertRaises(ValueError,self.p.analyze,self.send([eid]))
        self.assertFalse(self.lib.cards())

    def test_links_and_invalid_citations(self):
        self.scan()
        two = self.base/'project-B'
        two.mkdir()
        (two/'report.md').write_text('另一个方向 #orion','utf8')
        sid = self.scan(two)
        link = self.p.overview()['links'][0]
        self.assertEqual(link['term'],'#orion')
        docs = self.lib.search('orion')
        valid = dict(kind='项目关联',body='可能复用成本口径',refs=link['refs'])
        for bad in (dict(valid,refs=[docs[0]['id']]),dict(valid,refs=[1234567]),dict(valid,refs=[True])):
            self.assertRaises(ValueError,validate_output,json.dumps(dict(cards=[valid,bad])),docs)
        with patch('director.profile.call_model',return_value=json.dumps(dict(cards=[valid]))):
            self.p.analyze(self.send(link['refs']))
        self.assertEqual(len(self.lib.cards('pending')),1)
        self.lib.remove(sid)
        self.assertFalse(self.lib.cards())

    def test_gateway_sees_only_preview_and_outputs_are_pending(self):
        (self.root/'unrelated.txt').write_text('DO_NOT_INCLUDE','utf8')
        self.scan()
        self.lib.save(dict(kind='个人偏好',body='unselected note'))
        eid = self.lib.search('orion')[0]['id']
        requests = []
        class Gateway(BaseHTTPRequestHandler):
            def do_POST(server):
                requests.append((server.path,server.headers.get('Authorization'),
                                 json.loads(server.rfile.read(int(server.headers['Content-Length'])))))
                raw = json.dumps(dict(cards=[dict(kind='工作方向',body='关注验证成本',refs=[eid])]))
                server.send_response(200)
                server.end_headers()
                server.wfile.write(json.dumps(dict(choices=[dict(message=dict(content=raw))])).encode())
            def log_message(server,*args):
                pass
        gateway = self.enterContext(ThreadingHTTPServer(('127.0.0.1',0),Gateway))
        self.addCleanup(gateway.shutdown)
        threading.Thread(target=gateway.serve_forever,daemon=True).start()
        with patch.dict(os.environ,PROFILE_BASE_URL='http://127.0.0.1:%s/v1'%gateway.server_port,
                        DEEPSEEK_API_KEY='must-never-be-used-for-custom-base'):
            preview = self.p.prepare(dict(question='请阅读',refs=[eid]))
            self.assertFalse(requests)
            consent = dict(send=True,ticket=preview['ticket'])
            self.p.analyze(consent)
            self.assertRaises(ValueError,self.p.analyze,consent)
        self.assertEqual(len(requests),1)
        path,auth,body = requests[0]
        self.assertEqual(path,'/v1/chat/completions')
        self.assertIsNone(auth)
        self.assertEqual(body['messages'][1]['content'],preview['payload'])
        self.assertEqual(body['messages'][0]['content'],preview['prompt'])
        for forbidden in ('project-A','README.md','DO_NOT_INCLUDE','unselected note'):
            self.assertNotIn(forbidden,str(body))
        self.assertEqual(len(self.lib.cards('pending')),1)

    def test_profile_http_alone(self):
        server = self.enterContext(create(self.home,0,True))
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        local = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        base = 'http://127.0.0.1:%s'%server.server_port
        with local.open(base+'/api/profile') as response:
            self.assertFalse(json.load(response)['work'])
        with local.open(base+'/') as response:
            self.assertIn('添加工作目录',response.read().decode())
        for req in [urllib.request.Request(base+'/api/profile/save',b'{}'),
                    urllib.request.Request(base+'/api/profile',headers=dict(Origin='http://other.invalid'))]:
            with self.assertRaises(urllib.error.HTTPError) as err:
                local.open(req)
            self.assertEqual(err.exception.code,403)
            err.exception.close()
