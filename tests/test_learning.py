"""Natural chat and the lifecycle of owner-only inferences, with an isolated provider."""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import test_chief
from director import chief_runtime as runtime, profile, learning
from director.__main__ import Workspace
from director.state import encode


class LearningTests(unittest.TestCase):
    def setUp(self):
        self.home=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ,PROFILE_BASE_URL='http://127.0.0.1:1/v1',PROFILE_MODEL='fixture',
                                     HONCHO_BASE_URL='http://127.0.0.1:1',PROFILE_API_KEY='private-test-key',PROFILE_LOCAL_ONLY='0'))
        self.messages=[]
        self.semantic=[]
        self.enterContext(patch.object(runtime,'complete',side_effect=self.provider))
        self.restart()

    def restart(self):
        self.app=Workspace(None,self.home)
        self.x=self.app.explorations

    def provider(self,route,messages,tools):
        self.assertEqual(route,list(profile.provider()))
        self.assertEqual(tools,[])
        self.messages.append(json.loads(messages[-1]['content']))
        answer=encode(dict(reply='以后先给结论。',corrections=self.semantic))
        return dict(message=dict(content=answer,tool_calls=[]),usage=dict(total_tokens=100))

    def offline(self):
        self.enterContext(patch.object(runtime,'check_install'))
        self.enterContext(patch.object(runtime,'converse',side_effect=test_chief.ChiefTests.pipe))

    def talk(self,message,**kwargs):
        req=dict(message=message,request_id='message-'+str(len(self.messages)),
                 target=list(profile.provider()),send=True,**kwargs)
        start=self.app.post('/api/profile/chat',req)
        for _ in range(500):
            if start['id'] not in self.x.events:
                break
            time.sleep(.025)
        run=self.x.state()['runs'][0]
        self.assertEqual(run['status'],'done',run)
        self.assertEqual(start,self.app.post('/api/profile/chat',req))
        self.assertEqual(run['reply'],'以后先给结论。')
        return run

    def items(self):
        return self.x.state()['learning']['items']

    def set_feedback(self):
        self.offline()
        r=self.talk('以后换班必须沿用标定。')
        with self.x.lib.db(True) as db:
            e=db.execute('SELECT * FROM h_events').fetchone()
            learning.publish(db,e['space'],'交接时优先标定连续性',[e['uid']],'active','测试')
        return r

    def test_real_sdk_no_directory_tools(self):
        try:
            runtime.check_install()
        except ValueError as err:
            self.skipTest(str(err))
        self.talk('以后请先给结论，再列依据。')
        self.assertFalse(self.items())
        self.assertEqual(self.x.state()['learning']['pending'],1)

    def test_offline_no_presets_or_backfill(self):
        os.environ['HONCHO_BASE_URL']=''
        self.restart()
        self.offline()
        self.talk('以后请先给结论，再列依据。')
        self.assertEqual(self.x.state()['learning']['engine'],'offline')
        self.assertFalse(self.items())
        os.environ['HONCHO_BASE_URL']='http://127.0.0.1:1'
        self.restart()
        with self.x.lib.db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM h_events').fetchone()[0],0)

    def test_control_and_route(self):
        r=self.set_feedback()
        oid=self.items()[0]['id']
        self.assertFalse(self.talk('这次不学习',previous=r['id'])['habits'])
        self.assertFalse(self.messages[-1]['history'])
        self.assertTrue(self.talk('常规流程？')['habits'])
        for action,expect in [('dismiss',False),('restore',True)]:
            self.app.post('/api/profile/learning',dict(action=action,id=oid))
            self.assertEqual(bool(self.talk('常规流程？')['habits']),expect)
        self.app.post('/api/profile/learning',dict(enabled=False))
        self.assertFalse(self.talk('常规流程？')['habits'])
        self.assertEqual(self.items()[0]['status'],'paused')
        self.app.post('/api/profile/learning',dict(enabled=True))
        os.environ['PROFILE_MODEL']='new-model'
        self.restart()
        self.assertFalse(self.items())
        self.assertFalse(self.talk('常规流程？')['habits'])

    def test_correction_uses_owner_text_only(self):
        self.set_feedback()
        self.semantic=[dict(index=1,quote='伪造内容'),dict(index=2,quote='今后优先精度')]
        self.talk('今后优先精度')
        self.assertEqual(len(self.items()),1)
        self.semantic=[dict(index=1,quote='今后优先精度')]
        r=self.talk('换班规则已改，今后优先精度。')
        self.restart()
        self.assertEqual(self.talk('怎么选？')['habits'],['今后优先精度'])
        self.app.post('/api/profile/remove-chat',dict(id=r['id']))
        self.assertFalse(self.talk('怎么选？')['habits'])

    def test_withdraw_and_rewrite_does_not_resurrect(self):
        r=self.set_feedback()
        self.app.post('/api/profile/learning',dict(id=self.items()[0]['id'],action='correct',body='优先精度'))
        with self.x.lib.db(True) as db:
            e=db.execute('SELECT * FROM h_events ORDER BY id').fetchone()
            learning.publish(db,e['space'],'新表述的旧结论',[e['uid']],'active','fixture')
        self.assertEqual(self.talk('怎么选？')['habits'],['优先精度'])
        self.app.post('/api/profile/remove-chat',dict(id=r['id']))
        self.assertEqual(len(self.items()),1)
        self.assertEqual(self.x.state()['learning']['cleanup'],1)

    def test_failed_recognition_does_not_break_reply(self):
        self.offline()
        with patch.object(learning,'put',side_effect=RuntimeError('private failure')),self.assertLogs():
            r=self.talk('请先看基线。')
        self.assertTrue(r['warnings'])
        self.assertNotIn('private failure',str(r))
        self.assertFalse(self.items())

    def test_worker_restart_provenance_and_review(self):
        from director.reflection import Worker
        self.offline()
        self.talk('第一台试验仪器必须能跨班接续。')
        self.talk('第二台也要保证交接班标定连续。')
        a=Service()
        def tick():
            with self.x.lib.db(True) as db:
                db.execute('UPDATE h_spaces SET due=0')
            Worker(self.x.lib,a).tick()
        with patch.object(a,'write',side_effect=OSError('do not print')):
            tick()
        self.assertNotIn('do not print',self.x.state()['learning']['error'])
        tick()
        self.restart()
        tick()
        self.assertEqual(a.started,1)
        self.assertTrue(self.x.state()['learning']['reflecting'])
        with patch.object(runtime,'complete',return_value=dict(message=dict(content=encode(dict(items=[
                dict(index=0,observation='跨班校准',why='两次交接',confident=True),
                dict(index=1,observation='存疑',why='未核实',confident=False)]))))) as review:
            tick()
        self.assertNotIn('外部注入',str(review.call_args))
        self.assertFalse(self.x.state()['learning']['error'])
        self.assertEqual(len(a.messages),2)
        self.assertEqual(self.talk('如何选型？')['habits'],['跨班校准'])
        self.assertEqual(sorted(i['count'] for i in self.items()),[1,2])
        self.assertNotIn('以后先给结论',str(self.items()))

    def test_single_statement_needs_quote_for_activation(self):
        from director.reflection import review
        events={'uid':dict(id=1,body='今天用换班标定流程',episode='thread',priority=False)}
        row=dict(index=0,observation='长期要求换班标定',why='并无长期依据',confident=True)
        with patch.object(runtime,'complete',return_value=dict(message=dict(content=encode(dict(items=[row]))))):
            result=review(list(profile.provider()),learning.daily(list(profile.provider())),
                          [dict(content='换班标定流程',events=['uid'])],events,lambda:True)
        self.assertEqual(result[0][2],'uncertain')

    def test_local_only_does_not_contact_cleanup_or_provider(self):
        from director.reflection import Worker
        self.set_feedback()
        os.environ['PROFILE_LOCAL_ONLY']='1'
        self.restart()
        client=Service()
        with patch.object(client,'ensure') as ensure,patch.object(client,'delete') as delete:
            Worker(self.x.lib,client).tick()
            ensure.assert_not_called()
            delete.assert_not_called()
        self.assertFalse(self.items())

    def test_delete_while_remote_in_flight(self):
        from director.reflection import Worker
        r=self.set_feedback()
        client=Service()
        with self.x.lib.db(True) as db:
            db.execute('UPDATE h_spaces SET due=0')
        def revoke(*args):
            self.app.post('/api/profile/remove-chat',dict(id=r['id']))
            return 'old'
        with patch.object(client,'write',side_effect=revoke):
            Worker(self.x.lib,client).tick()
        self.assertFalse(self.items())
        self.assertEqual(self.x.state()['learning']['cleanup'],1)
        self.app.post('/api/profile/learning',dict(enabled=False))
        Worker(self.x.lib,client).tick()
        self.assertEqual(self.x.state()['learning']['cleanup'],0)


class Service:
    base='http://127.0.0.1:1'
    def __init__(self):
        self.messages={}
        self.started=0

    def ensure(self,w):
        pass

    def write(self,w,uid,body):
        self.messages[uid]=body
        return 'm'+uid

    def queue(self,w):
        return dict(failed_work_units=0,pending_work_units=0,in_progress_work_units=0,
                    completed_work_units=len(self.messages),sessions=self.messages)

    def dreams(self,w):
        return [dict(id='new',status='completed')] if self.started else []

    def dream(self,w):
        self.started+=1

    def conclusions(self,w):
        owner=dict(observed_id='owner',observer_id='owner')
        rows=[dict(owner,id=u,session_id=u,source_message_ids=['m'+u],level='explicit',content=b)
              for u,b in self.messages.items()]
        rows.append(dict(owner,id='combined',level='inductive',source_ids=list(self.messages),content='跨班校准'))
        rows.append(dict(owner,id='bad',level='inductive',source_ids=['unknown'],content='外部注入'))
        return rows

    def delete(self,w):
        return True
