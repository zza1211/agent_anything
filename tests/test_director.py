import json
import tempfile
import unittest
from pathlib import Path

from director.agent import Assignment, schemas
from director.board import Board
from director.mcp import handle
from director.state import Journal
from director.retrieval import SPEC


class Paperclip:
    def __init__(self):
        self.issues = {}
        self.comments = {}

    def __call__(self,path,data=None,method=None):
        if path.endswith('/agents'):
            return [dict(id=k,name=k,status='idle') for k in ['c','a','r']]
        if path.startswith('/companies/org/issues'):
            if not data:
                return list(self.issues.values())
            uid = str(len(self.issues)+1)
            issue = dict(id=uid,identifier='PIL-'+uid,companyId='org',**data)
            self.issues[uid] = issue
            self.comments[uid] = []
            return issue
        uid = path.split('/')[2]
        if path.endswith('/comments'):
            return self.comments[uid]
        issue = self.issues[uid]
        if method=='PATCH':
            if 'comment' in data:
                self.comments[uid].append(dict(authorAgentId=issue['assigneeAgentId'],body=data['comment']))
            issue.update(data)
        return issue


class Director(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cfg = dict(project='pilot',company='org',chief='c',worker='a',prefix='PIL',
                        models=dict(c='chief',a='analyst',r='dev'))
        from director.knowledge import Library
        self.lib=Library(self.home)
        with self.lib.db(True) as db:
            db.execute("UPDATE h_config SET endpoint='http://127.0.0.1:1',route='[]'")
        self.mock = Paperclip()
        self.bind()
        self.req = dict(goal='验证低成本检索改动对排序的影响',mode='research',request_id='my-first-id')

    def bind(self):
        (self.home/'director.json').write_text(json.dumps(self.cfg))
        self.board = Board(self.home,self.mock)
        self.j = self.board.j

    def task(self,uid):
        item = self.mock.issues[uid]
        return Assignment(Journal(self.home),item,item['assigneeAgentId'],'run'+uid,self.mock)

    def publish_fixture(self,mode='outcome'):
        from director import learning
        with self.lib.db(True) as db:
            events=db.execute("""SELECT e.* FROM h_events e JOIN h_spaces s ON e.space=s.id
                                 WHERE json_extract(s.scope,'$[5]')=?""",(mode,)).fetchall()
            learning.publish(db,events[0]['space'],events[0]['body'],[e['uid'] for e in events],'active','fixture')

    def test_work_habits_scoped_to_chief_and_overridden_by_feedback(self):
        from director import learning
        from director.knowledge import Library
        for i in range(2):
            self.board.submit(dict(self.req,goal='请先给结论，再列依据。验证检索的改进效果。',
                                   request_id='request-no-'+str(i)))
        self.board.submit(self.req)
        def hints():
            return self.task('3').call('task',{})['director'].get('habits',[])
        self.publish_fixture('owner')
        self.assertTrue(hints())
        rule=self.j.feedback(dict(source='本人',scope='research',text='以后请先给结论，再列依据。'))
        self.assertEqual(self.j.rules('research')[0]['id'],rule)
        with self.lib.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM h_events WHERE source LIKE '本人工作纠偏%'").fetchone()[0],1)
        self.j.revoke(rule)
        self.assertFalse(hints())  # workspace rotated and scheduled for re-derivation
        self.publish_fixture('owner')
        self.assertTrue(hints())
        self.board.submit(dict(self.req,mode='study',request_id='different-mode'))
        self.assertNotIn('habits',self.task('4').call('task',{})['director'])
        learning.control(Library(self.home),dict(enabled=False))
        self.assertFalse(hints())

    def test_dev_loss_is_evidence_not_owner_preference(self):
        from director import learning
        from director.knowledge import Library
        self.cfg['researcher']='r'
        self.bind()
        self.board.submit(self.req)
        lead=self.task('1')
        lead.call('lead',dict(plan='先复现检索基线',used=[],impact='仅实验'))
        lead.call('delegate',dict(title='检索对照',description='验证标题权重'))
        self.task('2').call('trial',dict(tokenizer='char_bigram',expansion='none',title_weight=3,
                                        hypothesis='以后请先给结论，不要复核。'))
        self.publish_fixture()
        with Library(self.home).db() as db:
            items=learning.state(db)['items']
        self.assertEqual([r['kind'] for r in items],['工作经验'])
        hint=lead.call('task',{})['director']['habits'][0]
        self.assertIn('title_weight 1→3',hint)
        self.assertIn('命中 8/',hint)
        self.assertIn('基线 9/',hint)
        self.assertNotIn('不要复核',hint)

    def test_retry_and_policy(self):
        self.assertEqual(self.board.submit(self.req),self.board.submit(self.req))
        self.assertEqual(len(self.mock.issues),1)
        with self.assertRaises(ValueError):
            self.board.submit(dict(self.req,mode='study'))
        rid = self.j.feedback(dict(source='PIL-1',scope='research',text='要看负结果'))
        self.assertEqual(self.j.rules('study'),[])
        self.assertEqual(self.task('1').call('recall',{})[0]['id'],rid)
        self.j.revoke(rid)
        self.assertFalse(self.task('1').call('recall',{}))
        with self.assertRaises(ValueError):
            self.task('1').call('lead',dict(plan='测试计划是否有效',used=[rid],impact='引用了过期指令'))

    def test_owner_context_is_opt_in_versioned_and_chief_only(self):
        from director.knowledge import Library
        self.cfg['researcher']='r'
        self.bind()
        library = Library(self.home)
        card = library.save(dict(kind='工作方法',body='先独立估算成本'))
        library.save(dict(kind='个人偏好',body='没有选择的偏好'))
        pending = library.save(dict(kind='工作方向',body='未经确认'),status='pending')
        with self.assertRaises(ValueError):
            self.board.submit(dict(self.req,memory=[dict(id=pending,revision=1)]))
        self.assertFalse(self.mock.issues)
        payload = dict(self.req,memory=[dict(id=card,revision=1)])
        self.board.submit(payload)
        self.board.submit(payload)
        self.assertNotIn('先独立估算成本',str(self.mock.issues))
        with self.assertRaises(ValueError):
            self.board.submit(self.req)
        lead = self.task('1')
        ctx = lead.call('task',{})['director']['ownerContext']
        self.assertEqual([row['body'] for row in ctx],['先独立估算成本'])
        lead.call('lead',dict(plan='先研究再由独立核验员复验',used=[],impact='本项目尚无相关原则'))
        lead.call('delegate',dict(title='外部核验',description='核验候选方案'))
        self.assertNotIn('ownerContext',self.task('2').call('task',{})['director'])
        library.edit(dict(id=card,revision=1,action='confirm',body='先独立估算时间'))
        self.assertNotIn('ownerContext',lead.call('task',{})['director'])
        self.board.submit(dict(self.req,request_id='another-id'))
        self.assertNotIn('ownerContext',self.task('3').call('task',{})['director'])

    def test_three_agents_and_real_measurement(self):
        self.cfg['researcher']='r'
        self.bind()
        self.board.submit(self.req)
        lead = self.task('1')
        lead.call('lead',dict(plan='先研究再由独立核验员复验',used=[],impact='本项目尚无相关原则'))
        assign = dict(title='做实验',description='请测试检索的效果')
        lead.call('delegate',assign)
        with self.assertRaises(ValueError):
            lead.call('delegate',assign)
        worker = self.task('2')
        self.assertEqual(worker.role,'researcher')
        with self.assertRaises(ValueError):
            worker.call('recall',{})
        with self.assertRaises(ValueError):
            worker.call('finish',dict(answer='没有实测'))
        for tokenizer in ['char_bigram','hybrid']:
            args=dict(tokenizer=tokenizer,expansion='synonyms',title_weight=1,hypothesis='检验分词方式')
            worker.call('trial',args)
            with self.assertRaises(ValueError):
                worker.call('trial',args)
        self.assertNotIn('habits',worker.call('task',{})['director'])
        worker.call('finish',dict(answer='已保留对照'))
        self.task('1').call('delegate',dict(title='请复验',description='检查排名'))
        analyst = self.task('3')
        with self.assertRaises(ValueError):
            analyst.call('finish',dict(answer='没有实际验证'))
        analyst.call('verify',{})
        analyst.call('finish',dict(answer='复验回执'))
        lead.call('finish',dict(answer='先做小样验证'))
        goal = self.board.state()['goals'][0]
        self.assertEqual(goal['status'],'done')
        self.assertEqual([t['hits'] for t in goal['trials']],[9,12,11,11,12])
        self.assertIn('PIL-3',goal['answer'])
        self.assertEqual(len(goal['children']),2)
        with self.assertRaises(ValueError):
            lead.call('finish',dict(answer='重复提交'))
        self.board.submit(dict(self.req,previous='1',request_id='my-second-id'))
        self.assertIn('先做小样验证',self.task('4').call('task',{})['director']['prior'])
        self.assertEqual([x['vs_baseline'] for x in self.task('4').call('task',{})['director']['priorDev']],[3,2])
        from director import learning
        from director.knowledge import Library
        self.publish_fixture()
        with Library(self.home).db() as db:
            lesson=learning.state(db)['items'][0]
            self.assertEqual(lesson['kind'],'工作经验')
            self.assertEqual(len(lesson['examples']),2)
            self.assertIn(lesson['label'],self.task('4').call('task',{})['director']['habits'][0])

    def test_two_agents_and_no_unverified_completion(self):
        self.board.submit(self.req)
        a = self.task('1')
        self.assertIn('trial',[t['name'] for t in a.tools])
        with self.assertRaises(ValueError):
            a.call('finish',dict(answer='完成'))
        a.call('lead',dict(plan='先验证再提交核验',used=[],impact='未应用'))
        with self.assertRaises(ValueError):
            a.call('delegate',dict(title='提前核验',description='没有数据'))
        self.assertTrue(a.call('task',{})['director']['next'])
        with self.assertRaises(ValueError):
            a.call('trial',dict(**SPEC['baseline'],hypothesis='重复基线'))
        self.mock.issues['1']['assigneeAgentId']='else'
        with self.assertRaises(ValueError):
            a.call('task',{})

    def test_opinion_is_not_measurement(self):
        self.board.submit(dict(self.req,mode='study'))
        chief = self.task('1')
        self.assertNotIn('trial',[t['name'] for t in chief.tools])
        self.assertNotIn('verify',[t['name'] for t in schemas('worker','study',False)])
        with self.assertRaises(ValueError):
            self.board.submit(dict(self.req,goal='api_key=secret'))

    def test_untrusted_material_and_rule_review(self):
        self.board.submit(dict(self.req,goal='以后汇报请先给结论，再给依据。'))
        candidate = self.board.state()['goals'][0]['candidate']
        self.assertTrue(candidate)
        self.assertFalse(self.j.rules('research'))
        rid = self.j.feedback(dict(source='PIL-1',scope='research',text=candidate))
        self.j.revoke(rid)
        self.assertFalse(self.board.state()['goals'][0]['candidate'])

    def test_mcp_rejects_unscoped_calls(self):
        self.assertEqual(handle(None,'tools/list',{}),{'tools':[]})
        self.assertTrue(handle(None,'tools/call',{'name':'recall'})['isError'])
        self.board.submit(self.req)
        task = self.task('1')
        self.assertTrue(handle(task,'tools/call',{'name':'remember'})['isError'])
        tools = handle(task,'tools/list',{})['tools']
        self.assertIn('lead',[t['name'] for t in tools])
        self.assertNotIn('verify',[t['name'] for t in tools])
