"""A single decision owner per goal. No network or inference inside SQLite transactions."""
import json
import logging
import re
import threading
import time
import uuid

from . import learning, profile, team_plan
from .state import encode,require
from .team_paperclip import Dispatch
from .team_worker import read_json

SCHEMA="""
CREATE TABLE IF NOT EXISTS team_goals(
 id TEXT PRIMARY KEY, run INTEGER UNIQUE NOT NULL, rev INTEGER NOT NULL DEFAULT 0,
 state TEXT NOT NULL, updated REAL NOT NULL, due REAL NOT NULL, body TEXT NOT NULL,
 lease TEXT, expires REAL DEFAULT 0);
"""
ACTIVE=('planning','running','reviewing')
NO_ACTION=re.compile(r'先(?:别|不要|不|只|仅|讨论|设计)|只(?:讨论|分析思路|做方案|要方案|聊聊|想知道)|'
                     r'(?:不|勿|禁止|别|暂缓|不要|无需)(?:要|用|再|去|实际|真的|开始|自动|立即|直接|现在|让成员|启动|交给){0,3}'
                     r'(?:调度|启动|转交|开工|执行|操作|实施|交办|委派|派工|派单|建单|创建|调用|实验|跑|动手|做实验|分配|发给|改码|改代码|修改代码|修复)|'
                     r'先把.{0,18}(?:方案|设计).{0,10}(?:定|看|讨论)|do not (?:dispatch|execute)|discussion only',re.I)


def open_team(lib):
    file=lib.home/'team.json'
    if not file.exists():
        return None
    cfg=read_json(file)
    if not cfg.get('enabled'):
        return None
    return Team(lib,cfg)


def visible(g,cfg):
    tasks=[]
    for t in g['tasks']:
        result=t.get('result',{})
        artifact=result.get('artifact',{})
        tasks.append(dict(id=t['id'],worker=cfg['workers'][t['worker']]['label'],title=t['title'],
                          status=t['status'],issue=t.get('issue',''),url=t.get('url',''),attempt=t['attempt'],
                          reason=t.get('reason',''),artifact=artifact.get('report','')[:1500],kind=t['kind'],
                          evidence=artifact.get('evidence',{}),run_id=result.get('run'),model=result.get('model'),
                          source=t['source'],rework_of=t['rework_of'],sha256=t.get('sha256'),
                          start=t.get('start'),finish=t.get('finish')))
    return dict({k:g[k] for k in ('id','run','goal','summary','status','updated','decisions','min_hits')},tasks=tasks,
                delivery=g.get('delivery'),exploration=[x for c in g['cycles'] for x in c.get('exploration',[])])


class Team:
    def __init__(self,lib,cfg,adapter=None):
        self.lib=lib
        self.cfg=cfg
        self.adapter=adapter or Dispatch(lib.home,cfg)
        self.cancels={}
        workers=cfg['workers']
        require(set(workers)=={'experiment','analysis','audit'} and len({w['id'] for w in workers.values()})==3,
                '统一主脑需要三位不同成员')
        with lib.db(True) as db:
            db.executescript(SCHEMA)

    def state(self,db):
        rows=db.execute("""SELECT body FROM team_goals WHERE state NOT IN ('done','blocked')
                        OR id IN (SELECT id FROM team_goals ORDER BY updated DESC LIMIT 20)
                        ORDER BY updated DESC""")
        state=dict(enabled=True,goals=[visible(json.loads(r[0]),self.cfg) for r in rows])
        grant=self.lib.home/'project-grant.json'
        if grant.is_file():
            data=read_json(grant)
            if data.get('request_id') is None:
                state['project_alias']=data['alias']
        return state

    def enqueue(self,db,run):
        delegation=run.pop('_delegate',None)
        project=run.pop('_code',None)
        if not isinstance(delegation,dict):
            return
        question=run['question']
        if not (delegation.get('execute') is True and not NO_ACTION.search(question)
                and learning.safe(question) and self.cfg['route']==run['route']):
            run['reply']='未启动团队。请明确执行范围，并核对模型配置和可分享的内容。'
            return
        minimum=delegation.get('min_hits',0)
        kind=delegation.get('kind')
        require(kind in ('study','trial','code') and type(minimum) is int and 0<=minimum<=12,'任务类型或验收门槛无效，未派工')
        if kind=='code':
            require(project and re.search(r'修复|改码|改进|修改|修正|实现|开发|fix|implement',question,re.I),
                    '未授权此项目的代码修改')
        elif project:
            raise ValueError('未识别为项目改码，未派工')
        # Preserve explicit numeric thresholds independently of the model's transcription.
        specified=set(int(v) for v in re.findall(r'(?:至少|不低于|达到|不少于|>=|≥)\s*(\d{1,2})\s*/\s*12',question))
        require(not specified or specified=={minimum},'验收门槛有歧义，未派工')
        now=time.time()
        g=dict(id=uuid.uuid4().hex,run=run['id'],goal=question,route=run['route'],project=self.cfg['project'],
               company=self.cfg['company'],workers=self.cfg['workers'],status='planning',min_hits=minimum,
               experiment=kind=='trial',summary='已接收目标，主脑正在规划。',updated=now,tasks=[],cycles=[],decisions=[])
        if project:
            g['code']=project
        db.execute('INSERT INTO team_goals(id,run,state,updated,due,body) VALUES(?,?,?,?,?,?)',
                   (g['id'],g['run'],g['status'],now,now,encode(g)))
        run['goal_id']=g['id']
        run['reply']='已接收目标，将在独立项目中推进。进度和验收依据见下方任务卡。'

    def control(self,data):
        action=data.get('action')
        require(action in ('pause','resume','retry_review') and type(data.get('id')) is str,'无效控制请求')
        if action=='retry_review':
            return self.retry_review(data['id'])
        with self.lib.db(True) as db:
            row=db.execute('SELECT * FROM team_goals WHERE id=?',(data['id'],)).fetchone()
            require(row,'目标不存在')
            g=json.loads(row['body'])
            if action=='pause':
                require(g['status'] in ACTIVE,'该目标当前不在运行')
                g['before_pause']=g['status']
                g['status']='paused'
                g['summary']='已冻结新动作，已发出的任务可能继续运行。恢复时先核对回执。'
                ev=self.cancels.get(g['id'])
                if ev:
                    ev.set()
            else:
                require(g['status']=='paused','只能恢复已暂停目标')
                g['status']=g.pop('before_pause')
                g['summary']='已恢复，正在核对当前状态。'
            g['updated']=time.time()
            g['decisions'].append(dict(at=g['updated'],action='暂停' if action=='pause' else '恢复',reason=g['summary']))
            db.execute('UPDATE team_goals SET rev=rev+1,updated=?,state=?,body=?,due=0,lease=NULL,expires=0 WHERE id=?',
                       (g['updated'],g['status'],encode(g),g['id']))
        return dict(ok=True)

    def retry_review(self,goal_id):
        """Retry a blocked decision without reissuing existing work."""
        with self.lib.db() as db:
            row=db.execute('SELECT * FROM team_goals WHERE id=?',(goal_id,)).fetchone()
        require(row and row['state']=='blocked' and not row['lease'],'目标未阻塞或仍在执行')
        g=json.loads(row['body'])
        require(g.get('code') and any(t['status']=='submitted' for t in g['tasks'])
                and all(t['status'] in ('accepted','rejected','submitted') for t in g['tasks']),
                '只能重审已交付且尚未裁决的代码任务')
        for t in g['tasks']:
            fresh=self.adapter.collect(t)
            require(fresh and all(t[k]==fresh[k] for k in ('sha256','inspection','result','start','finish')),
                    '历史交付已变化，不能重审')
        g.update(status='reviewing',updated=time.time(),summary='已重新核对工单与证据，继续验收。')
        g['decisions'].append(dict(at=g['updated'],action='重审',reason=g['summary']))
        with self.lib.db(True) as db:
            result=db.execute("""UPDATE team_goals SET rev=rev+1,updated=?,state=?,body=?,due=0
                                 WHERE id=? AND rev=? AND state='blocked' AND lease IS NULL""",
                              (g['updated'],g['status'],encode(g),goal_id,row['rev']))
            require(result.rowcount==1,'任务状态已变化')
        return dict(ok=True)

    def run(self,stop):
        while not stop.wait(1):
            try:
                self.tick()
            except Exception as exc:
                logging.warning('Team scheduler unavailable (%s)',type(exc).__name__)

    def tick(self):
        now=time.time()
        token=uuid.uuid4().hex
        with self.lib.db(True) as db:
            row=db.execute("""SELECT * FROM team_goals WHERE state IN ('planning','running','reviewing')
                AND due<=? AND expires<=? ORDER BY due LIMIT 1""",(now,now)).fetchone()
            if not row:
                return
            g=json.loads(row['body'])
            db.execute('UPDATE team_goals SET lease=?,expires=? WHERE id=?',(token,now+600,g['id']))
        cancel=threading.Event()
        self.cancels[g['id']]=cancel
        before=encode(g)
        wait=1
        try:
            require(g['route']==list(profile.provider())==self.cfg['route'] and
                    all(g[k]==self.cfg[k] for k in ('project','company','workers')),'成员或模型已变化，停止原委托')
            if g['status'] in ('planning','reviewing'):
                if row['lease']:
                    g['before_pause']=g['status']
                    g.update(status='paused',summary='上次决策运行意外中断，恢复前请核实已产生的模型费用。')
                else:
                    if g.get('code'):
                        from .project_scope import snapshot
                        snap=snapshot(self.lib.home/'team-work',g['code']['snapshot'])
                        g=team_plan.decide(g,self.cfg,cancel,snap)
                    else:
                        g=team_plan.decide(g,self.cfg,cancel)
            else:
                # One durable remote transition per task. Retry reads, not unknown writes.
                occupied=set()
                for t in g['tasks']:
                    if t['status'] in ('accepted','rejected','submitted') or t['worker'] in occupied:
                        continue
                    occupied.add(t['worker'])
                    if cancel.is_set():
                        return
                    with self.lib.db() as db:
                        if not db.execute('SELECT 1 FROM team_goals WHERE id=? AND lease=?',(g['id'],token)).fetchone():
                            return
                    if t['status']=='queued':
                        t.update(self.adapter.draft(t))
                    elif t['status']=='draft':
                        t.update(self.adapter.assign(t))
                    elif t['status']=='running':
                        result=self.adapter.collect(t)
                        if result:
                            t.update(result)
                if all(t['status'] in ('accepted','rejected','submitted') for t in g['tasks']):
                    g.update(status='reviewing',summary='成员已交付，主脑正在逐项核验证据。')
                elif all(t['status']!='draft' for t in g['tasks']):
                    wait=3
            g.pop('failures',None)
        except Exception as exc:
            message=str(exc)[:160] if type(exc) is ValueError else type(exc).__name__
            if isinstance(exc,OSError):
                message+=' errno='+str(exc.errno)
                if g.get('code') and g['status'] in ('planning','reviewing') and not g.get('io_retry'):
                    g.update(io_retry=True,summary='决策进程异常，保留原交付并重新审阅。')
                    g['decisions'].append(dict(at=time.time(),action='重新审阅',reason=message))
                    wait=4
                    return
            if g['status']=='running' and message.startswith('本机 Paperclip 未就绪'):
                g['failures']=g.get('failures',0)+1
                wait=min(60,2**min(6,g['failures']))
                g['summary']='Paperclip 暂不可用，恢复连接后核对。'
            else:
                g.update(status='blocked',summary='未交付。'+message)
                g['decisions'].append(dict(at=time.time(),action='阻塞',reason=message))
        finally:
            self.cancels.pop(g['id'],None)
            if before!=encode(g):
                g['updated']=time.time()
            with self.lib.db(True) as db:
                db.execute("""UPDATE team_goals SET state=?,body=?,updated=?,due=?,lease=NULL,expires=0,
                              rev=rev+1 WHERE id=? AND lease=? AND rev=?""",
                           (g['status'],encode(g),g['updated'],time.time()+wait,g['id'],token,row['rev']))
