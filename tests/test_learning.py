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
                                     PROFILE_API_KEY='private-test-key',PROFILE_LOCAL_ONLY='0'))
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
        answer=encode(dict(reply='以后先给结论。',signals=self.semantic))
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

    def test_turns_and_retries_do_not_inflate_independent_support(self):
        self.offline()
        first=self.talk('请先给结论，再列依据。')
        self.talk('请先给结论，再列依据。',previous=first['id'])
        self.assertEqual(self.messages[-1]['history'][0]['user'],first['question'])
        self.assertEqual(self.items()[0]['count'],1)
        self.assertEqual(self.items()[0]['status'],'candidate')
        self.talk('请先给结论，再列依据。')
        self.assertEqual(self.items()[0]['count'],2)
        self.restart()
        r=self.talk('比较甲乙两个方案。')
        self.assertEqual(r['habits'],[self.items()[0]['label']])
        self.assertEqual(self.messages[-1]['history'],[])
        self.assertEqual(self.messages[-1]['habits'],r['habits'])
        os.environ['PROFILE_MODEL']='another'
        self.assertFalse(self.talk('比较甲乙两个方案。')['habits'])
        with self.assertRaises(ValueError):
            self.talk('补充。',previous=r['id'])

    def test_control_withdrawal_and_one_off(self):
        self.offline()
        r=self.talk('以后请先给结论，再列依据。')
        self.assertEqual(self.items()[0]['status'],'active')
        self.assertFalse(self.talk('请先给结论。',learn=False,previous=r['id'])['habits'])
        self.assertFalse(self.messages[-1]['history'])
        self.assertFalse(self.talk('不要记住，以后每次详细展开。')['learn'])
        self.assertEqual(len(self.items()),1)
        record=self.items()[0]
        self.app.post('/api/profile/learning',dict(id=record['id'],action='dismiss'))
        self.assertFalse(self.talk('怎么看？',previous=r['id'])['habits'])
        self.assertFalse(self.messages[-1]['history'])
        self.app.post('/api/profile/learning',dict(id=record['id'],action='restore'))
        self.assertTrue(self.talk('再想一下。')['habits'])
        self.app.post('/api/profile/learning',dict(enabled=False))
        self.assertFalse(self.talk('以后请先给结论，再列依据。')['habits'])
        self.assertEqual(self.items(),[record])
        self.app.post('/api/profile/learning',dict(enabled=True))
        self.assertTrue(self.talk('再想一下。')['habits'])

    def test_no_self_teaching_and_weak_model_suggestions(self):
        self.offline()
        self.semantic=[dict(code='baseline',quote='我希望量化提升幅度')]
        for s in ['好的。','这次我希望量化提升幅度。','同事说我希望量化提升幅度。','“我希望量化提升幅度”']:
            self.talk(s)
        self.assertEqual(self.items(),[])
        self.talk('我希望量化提升幅度。')
        self.assertEqual(self.items()[0]['status'],'candidate')
        self.assertEqual(self.items()[0]['examples'][0]['quote'],'我希望量化提升幅度')
        with self.assertRaises(ValueError):
            self.talk(r'请去看看 D:\private')
        with self.assertRaises(ValueError):
            self.talk('仅本地处理')

    def test_conflict_is_not_a_vote_for_two_opposite_habits(self):
        self.offline()
        with self.app.profile.lib.db(True) as db:
            key=learning.daily(list(profile.provider()))
            def add(code,strength,i):
                learning._add(db,key,'合成测试',str(i),str(i),'本人',code,'合成片段',strength)
            add('concise','explicit',1)
            self.assertEqual(learning._select(db,[key])[0]['code'],'concise')
            add('detailed','implicit',2)
            self.assertEqual(learning._select(db,[key]),[])
            add('detailed','explicit',3)
            self.assertEqual(learning._select(db,[key])[0]['code'],'detailed')
            add('detailed','reject',4)
            self.assertEqual(learning._select(db,[key]),[])
            add('concise','implicit',5)
            db.execute('UPDATE habit_evidence SET updated=0')
            self.assertEqual(learning._select(db,[key]),[])

    def test_real_sdk_no_directory_tools(self):
        try:
            runtime.check_install()
        except ValueError as err:
            self.skipTest(str(err))
        self.talk('以后请先给结论，再列依据。')
        self.assertEqual(self.items()[0]['status'],'active')

    def test_rejection_replacement_and_deletion(self):
        self.offline()
        self.talk('以后先给结论。')
        self.assertFalse(self.talk('这次先列依据。')['habits'])
        self.assertTrue(self.talk('怎么做？')['habits'])
        change=self.talk('纠正一下，以后先说依据，别再先给结论。')
        r=self.talk('怎么做？',previous=change['id'])
        self.assertEqual(r['habits'],[learning.catalog()['process_first']['label']])
        self.app.post('/api/profile/remove-chat',dict(id=r['id']))
        self.assertNotIn(change['id'],[r['id'] for r in self.x.state()['runs']])
        self.assertEqual(len(self.items()),1)
        self.assertEqual(self.talk('怎么做？')['habits'],[learning.catalog()['conclusion_first']['label']])

    def test_failed_recognition_does_not_break_reply(self):
        self.offline()
        with patch.object(learning,'_signals',side_effect=RuntimeError('private failure')),self.assertLogs():
            r=self.talk('请先看基线。')
        self.assertTrue(r['warnings'])
        self.assertNotIn('private failure',str(r))
        self.assertFalse(self.items())
