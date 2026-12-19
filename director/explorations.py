"""Persistent, user-scoped investigations for the personal chief."""
import hashlib
import json
from pathlib import Path
import re
import threading
import time

from . import indexer, profile, chief, chief_runtime, chief_memory, conversation, learning
from .explore_request import parse_request
from .explore_tools import Explorer
from .investigator import investigate, clean
from .knowledge import number
from .state import encode, require, text


SCHEMA = """
CREATE TABLE IF NOT EXISTS investigations(
 id INTEGER PRIMARY KEY AUTOINCREMENT, nonce TEXT UNIQUE, digest TEXT, status TEXT, updated REAL, body TEXT);
CREATE TABLE IF NOT EXISTS investigation_sources(
 run INTEGER REFERENCES investigations ON DELETE CASCADE,
 source INTEGER REFERENCES sources ON DELETE CASCADE, PRIMARY KEY(source,run));
CREATE TABLE IF NOT EXISTS investigation_refs(
 run INTEGER REFERENCES investigations ON DELETE CASCADE,
 evidence INTEGER REFERENCES evidence ON DELETE CASCADE, PRIMARY KEY(evidence,run));
CREATE TRIGGER IF NOT EXISTS forget_investigation BEFORE DELETE ON sources BEGIN
 DELETE FROM investigations WHERE id IN (SELECT run FROM investigation_sources WHERE source=old.id);
END;
CREATE TRIGGER IF NOT EXISTS stale_investigation BEFORE DELETE ON evidence BEGIN
 UPDATE investigations SET status='stale' WHERE id IN
 (SELECT run FROM investigation_refs WHERE evidence=old.id);
END;
"""

LOCAL_REQUEST = re.compile(
    r'仅本机|仅本地|只在本[机地]|离线|不联网|不出网|不出本机|本地处理|'
    r'(?:不|别|禁止|勿|无需|不要|不可|不能|不得|严禁)[^，。；、\n]{0,15}(?:外发|发给|发送|外传|上传|调用模型|外部|云端|出网|联网)')


def learns(data,message):
    require(type(data.get('learn',True)) is bool,'学习选项无效')
    return data.get('learn',True) and not re.search(r'(?:不(?:要|用)?|别|禁止)(?:自动|再|从这次)?(?:记住|记录|学习|存入记忆)',message)


def route():
    try:
        return dict(target=list(profile.provider()),error='')
    except ValueError as e:
        return dict(target=None,error=str(e))


def require_route(data,target):
    require(data.get('target')==target and data.get('send') is True and
            list(profile.provider())==target,'请核对本次授权的模型地址后重新提交')


def get_run(db,rid):
    row = db.execute('SELECT * FROM investigations WHERE id=?',(number(rid),)).fetchone()
    require(row,'这次探索已移除')
    return dict(json.loads(row['body']),id=rid,status=row['status'],updated=row['updated'])


def store(db,run,status):
    db.execute('UPDATE investigations SET body=?,status=?,updated=? WHERE id=?',
               (encode(run),status,time.time(),run['id']))


def evidence(lib,run,db):
    # Library.evidence limits user selections to 24. A whole investigation can span many pages.
    ids = run['refs']
    return [d for i in range(0,len(ids),24) for d in lib.evidence(ids[i:i+24],db)]


class Explorations:
    def __init__(self,lib,*,runtime=chief_runtime.SDK):
        self.team = None
        self.lib = lib
        self.runtime = runtime
        self.events = {}
        with lib.db(True) as db:
            db.executescript(SCHEMA+chief_memory.SCHEMA+learning.TRIGGERS)
            # Never replay chargeable calls after process death.
            db.execute("UPDATE investigations SET status='interrupted' WHERE status='running'")

    def state(self):
        with self.lib.db() as db:
            rows = db.execute("""SELECT id FROM investigations WHERE status IN ('running','waiting')
                              OR id IN (SELECT id FROM investigations ORDER BY updated DESC,id DESC LIMIT 12)
                              ORDER BY updated DESC,id DESC""")
            runs = []
            for row in rows:
                run = get_run(db,row['id'])
                if run['status']=='stale':
                    run.update(findings=[],ask=None,progress='材料或本人补充已变化，请重新探索。')
                if run['status']=='interrupted':
                    run['progress']='上次服务中断，没有自动重发。'
                if run.get('saved') and run['status']=='done':
                    # Card corrections and revocations must also apply to the report.
                    current = []
                    for cid in run['saved']:
                        card = db.execute("SELECT kind,body FROM cards WHERE id=? AND status IN ('confirmed','pending')",
                                          (cid,)).fetchone()
                        if card:
                            refs = [r[0] for r in db.execute('SELECT evidence FROM refs WHERE card=?',(cid,))]
                            current.append(dict(card,refs=refs))
                    run['findings']=current
                runs.append(run)
            memories = chief_memory.entries(db)
            observations = learning.state(db)
            team=self.team.state(db) if self.team else None
        return dict(runs=runs,memories=memories,learning=observations,team=team,**route(),**chief_runtime.status())

    def _authorize(self,db,req):
        sources,labels,warnings = [],[],[]
        for i,path in enumerate(req['paths'],1):
            try:
                root = indexer.validate_root(path,self.lib.home)
                ident = indexer.identity(root)
            except (OSError,RuntimeError):
                raise ValueError(f'找不到第 {i} 个目录，请核对路径或用引号包住含空格的路径') from None
            sid = None
            for row in db.execute('SELECT * FROM sources'):
                other = Path(row['root'])
                if root==other:
                    require(row['identity']==ident,'已接入的目录被替换，请先核对原目录')
                    sid = row['id']
                    label = row['label']
                    if req['days']>row['days'] or (req['git'] and not row['use_git']):
                        warnings.append(f'目录 {i} 沿用先前的 {row["days"]} 天与 Git 读取权限，覆盖可能不全。')
                    break
                require(not (root.is_relative_to(other) or other.is_relative_to(root)),
                        f'第 {i} 个目录与其他目录有包含关系，请使用独立的项目路径')
            if sid is None:
                label = root.name[:60]
                sid = db.execute("""INSERT INTO sources(label,root,identity,days,excludes,use_git,automatic)
                         VALUES(?,?,?,?,'[]',?,0)""",(label,str(root),ident,req['days'],int(req['git']))).lastrowid
            require(sid not in sources,'请勿重复提供同一目录')
            require(sid not in self.lib.jobs,'目录正在更新，请稍后再试')
            sources.append(sid)
            labels.append(label)
        return sources,labels,warnings

    def start(self,data):
        message = text(data,'message',4000)
        nonce = text(data,'request_id',90,8)
        require(not indexer.SECRET.search(message),'委托包含疑似凭证，请先移除')
        req = parse_request(message)
        local = data.get('local') is True or bool(LOCAL_REQUEST.search(message))
        if not local:
            require_route(data,data.get('target'))
            if self.runtime==chief_runtime.SDK:
                chief_runtime.check_install()
                profile.provider_key()
        learn = learns(data,message) and not local and self.runtime==chief_runtime.SDK
        identity = [message,local,data.get('target')]
        if 'learn' in data:
            identity.append(learn)
        digest = hashlib.sha256(encode(identity).encode()).hexdigest()
        with self.lib.lock,self.lib.db(True) as db:
            prev = db.execute('SELECT * FROM investigations WHERE nonce=?',(nonce,)).fetchone()
            if prev:
                require(prev['digest']==digest,'委托编号已用于其他内容')
                return dict(id=prev['id'])
            self._idle(db)
            sources,labels,warnings = self._authorize(db,req)
            started = time.time()
            rid = db.execute("""INSERT INTO investigations(nonce,digest,status,updated,body)
                              VALUES(?,?,'running',?,'{}')""",(nonce,digest,started)).lastrowid
            db.executemany('INSERT INTO investigation_sources VALUES(?,?)',((rid,s) for s in sources))
            run = dict(id=rid,question=req['question'],started=started,days=req['days'],since=started-req['days']*86400,
                       runtime='local' if local else self.runtime,
                       learn=learn and learning.enabled(db),habits=[],
                       sources=sources,labels=labels,git=req['git'],route=None if local else data['target'],
                       findings=[],saved=[],refs=[],actions=[],calls=0,progress='准备读取工作目录',
                       warnings=warnings,coverage=[],ask=None,dialogue=[])
            store(db,run,'running')
        self._launch(run,True)
        return dict(id=rid)

    def chat(self,data):
        message = text(data,'message',4000)
        require(self.runtime==chief_runtime.SDK,'日常交流需要 OpenCode V2。')
        require(not re.search(r'[A-Za-z]:[\\/]|\\\\|(?:^|[\s，。“"看读])/(?:[^/\s]+/|home\b|Users\b|tmp\b)',message),
                '消息可能包含本机路径，请改用目录探索或移除路径后再发送。')
        nonce = text(data,'request_id',90,8)
        require(not data.get('local') and not LOCAL_REQUEST.search(message),'仅本机模式不发送对话。')
        require(not indexer.SECRET.search(message),'消息含有疑似凭证，请先移除。')
        require_route(data,data.get('target'))
        chief_runtime.check_install()
        profile.provider_key()
        previous = data.get('previous')
        learn = learns(data,message)
        digest = hashlib.sha256(encode(['chat',message,data['target'],previous,learn]).encode()).hexdigest()
        with self.lib.db(True) as db:
            old = db.execute('SELECT id,digest FROM investigations WHERE nonce=?',(nonce,)).fetchone()
            if old:
                require(old['digest']==digest,'消息编号已被其他请求使用。')
                return dict(id=old['id'])
            self._idle(db)
            parent=None
            if previous is not None:
                parent=get_run(db,number(previous))
                require(parent.get('kind')=='chat' and parent['status']=='done' and parent['route']==data['target'],
                        '仅能接续同一模型下已完成的日常交流，请开始新对话。')
            rid=db.execute("""INSERT INTO investigations(nonce,digest,status,updated,body)
                              VALUES(?,?,'running',?,'{}')""",(nonce,digest,time.time())).lastrowid
            run=dict(id=rid,runtime=chief_runtime.SDK,kind='chat',started=time.time(),question=message,previous=previous,
                     thread=parent['thread'] if parent else rid,route=data['target'],reply='',
                     learn=learn and learning.enabled(db),habits=[],sources=[],labels=[],refs=[],saved=[],
                     findings=[],ask=None,dialogue=[],warnings=[],coverage=[],actions=[],calls=0,progress='准备回复')
            store(db,run,'running')
        self._launch(run,False)
        return dict(id=rid)

    @staticmethod
    def _idle(db):
        require(not db.execute("SELECT 1 FROM investigations WHERE status='running'").fetchone(),
                '主脑正在探索，请等本次结束或停止它')

    def remove_chat(self,data):
        with self.lib.db(True) as db:
            self._idle(db)
            run=get_run(db,number(data.get('id')))
            require(run.get('kind')=='chat','仅可移除日常对话。')
            db.execute("""DELETE FROM investigations WHERE json_extract(body,'$.kind')='chat'
                          AND json_extract(body,'$.thread')=?""",(run['thread'],))
        return dict(ok=True)

    def respond(self,data):
        rid = number(data.get('id'))
        with self.lib.db(True) as db:
            run = get_run(db,rid)
            v2 = run.get('runtime')==chief_runtime.SDK
            correcting = v2 and run['status']=='done' and run.get('kind')!='chat'
            require((run['status']=='waiting' or correcting) and type(data.get('turn')) is int and
                    data['turn']==len(run['dialogue']),'该问题已处理或依据已变化')
            docs = evidence(self.lib,run,db)
            if data.get('skip') is True:
                require(not correcting,'这次探索已经完成。')
                run['ask']=None
                self._publish(db,run,docs)
                return dict(id=rid)
            self._idle(db)
            require_route(data,run['route'])
            answer = text(data,'answer',800)
            require(not indexer.SECRET.search(answer),'请移除回答中的疑似凭证')
            require(not LOCAL_REQUEST.search(answer),'没有发送回答。可以选择按现有证据收尾。')
            question = '本人主动纠正' if correcting else run['ask']['question']
            if v2:
                chief_runtime.check_install()
                profile.provider_key()
                require(type(data.get('remember',True)) is bool,'记忆选项无效')
                require('remember_for' not in data or (data.get('remember') is True and
                        data['remember_for'] is not None),'跟随项目需要明确同意记住并选择目录。')
                if data.get('remember',run.get('learn',True)) and learns(data,answer):
                    note=chief_memory.remember(db,run,question,clean(answer),data.get('remember_for'))
                    learning.attempt(db,run,learning.observe,note=note)
                if correcting:
                    prior = [db.execute("""SELECT body FROM cards WHERE id=?
                                           AND status IN ('pending','confirmed')""",(cid,)).fetchone()
                             for cid in run['saved']]
                    run['previous_findings'] = [clean(r['body']) for r in prior if r]
                else:
                    run['previous_findings'] = [clean(r['body']) for r in run['findings']]
                chief_memory.retire(db,run)
            run['dialogue'].append(dict(question=question,answer=clean(answer)))
            run.update(progress='根据你的补充重新核对',ask=None,findings=[])
            store(db,run,'running')
        self._launch(run,False)
        return dict(id=rid)

    def forget(self,data,*,revise=False):
        nid = number(data.get('id'))
        result = dict(ok=True)
        with self.lib.db(True) as db:
            if revise:
                body = text(data,'body',800)
                require(not indexer.SECRET.search(body) and not LOCAL_REQUEST.search(body),
                        '不能将疑似凭证或要求只在本机处理的内容设为自动带入。')
                old = db.execute('SELECT * FROM chief_notes WHERE id=?',(nid,)).fetchone()
                require(old and data.get('target')==json.loads(old['scope'])[-1],
                        '请核对原补充及模型目标后重试。')
            ids = chief_memory.forget(db,nid,get_run,store)
            if revise:
                result['id'] = db.execute("""INSERT INTO chief_notes(run,scope,labels,question,body,updated)
                    VALUES(?,?,?,'独立修订',?,?)""",
                    (old['run'],old['scope'],old['labels'],clean(body),time.time())).lastrowid
                db.execute("INSERT INTO chief_note_review VALUES(?,'independent')",(result['id'],))
                learning.attempt(db,get_run(db,old['run']),learning.observe,note=result['id'])
        for rid in ids:
            event = self.events.get(rid)
            if event:
                event.set()
        return result

    def stop(self,data):
        rid = number(data.get('id'))
        with self.lib.db(True) as db:
            run = get_run(db,rid)
            require(run['status'] in ('running','waiting'),'探索已结束')
            run.update(progress='已停止，不再发起新请求',ask=None,findings=[])
            store(db,run,'cancelled')
        event = self.events.get(rid)
        if event:
            event.set()
        return dict(ok=True)

    def _launch(self,run,scan):
        event = threading.Event()
        self.events[run['id']] = event
        threading.Thread(target=self._work,args=(run,scan,event),daemon=True).start()

    def _checkpoint(self,run,message):
        with self.lib.db(True) as db:
            require(get_run(db,run['id'])['status']=='running','本次探索已停止')
            docs = evidence(self.lib,run,db)
            require(all(d['source'] in run['sources'] for d in docs),'证据不在本次委托范围内')
            db.executemany('INSERT OR IGNORE INTO investigation_refs VALUES(?,?)',
                           ((run['id'],d['id']) for d in docs))
            run['progress'] = message
            store(db,run,'running')
            return docs

    def _publish(self,db,run,docs):
        if run['route'] and run['findings']:
            run['saved'] = profile.save_inferences(self.lib,db,run['findings'],docs,run['route'][1],
                                                   reuse=True,isolated=run.get('runtime')==chief_runtime.SDK)
            if run.get('runtime')==chief_runtime.SDK:
                db.executemany('INSERT OR IGNORE INTO origins VALUES(?,?)',
                               ((cid,sid) for cid in run['saved'] for sid in run['sources']))
            run['findings'] = []
        run['progress'] = '探索完成' if run['route'] else '仅本机整理，未调用模型'
        store(db,run,'done')

    def _work(self,run,scan,event):
        try:
            if run.get('kind')=='chat':
                with self.lib.db() as db:
                    run['learn']=run['learn'] and learning.enabled(db)
                    run['habits']=learning.attempt(db,run,learning.recall)
                    previous=conversation.history(db,run) if run['learn'] else []
                    if self.team:
                        run['team_enabled']=True
                        from .project_scope import authorization
                        nonce=db.execute('SELECT nonce FROM investigations WHERE id=?',(run['id'],)).fetchone()[0]
                        run['_code']=authorization(self.lib.home,run['question'],nonce)
                        if run.get('previous'):
                            parent=get_run(db,run['previous'])
                            if parent.get('goal_id'):
                                run['goal_id']=parent['goal_id']
                                row=db.execute('SELECT body FROM team_goals WHERE id=?',(parent['goal_id'],)).fetchone()
                                if row and run['learn'] and parent.get('learn'):
                                    goal=json.loads(row['body'])
                                    run['_team_context']=[{k:goal[k] for k in ('goal','status','summary')}]
                corrections=conversation.chat(run,previous,self._checkpoint,event)
                with self.lib.db(True) as db:
                    require(get_run(db,run['id'])['status']=='running','已停止')
                    if self.team:
                        self.team.enqueue(db,run)
                    learning.attempt(db,run,learning.observe,corrections=corrections)
                    run['progress']='已回复'
                    store(db,run,'done')
                return
            if scan:
                for i,sid in enumerate(run['sources'],1):
                    self._checkpoint(run,f'读取目录 {i} / {len(run["sources"])}')
                    self.lib.start(sid,False,cancel=event,skip_git=not run['git'])
                    source = next(s for s in self.lib.sources() if s['id']==sid)
                    require(not source['error'],f'目录 {i} 更新失败，请检查读取权限')
                    report = source['report']
                    if not source['total']:
                        run['warnings'].append(f'目录 {i} 没有可读取的材料，未据此推断。')
                    run['coverage'].append(dict(files=source['total']-report['commits'],
                        commits=report['commits'] if run['git'] else 0,skipped=report['skipped']))
            if run.get('runtime')==chief_runtime.SDK:
                with self.lib.db(True) as db:
                    require(get_run(db,run['id'])['status']=='running','已停止')
                    notes = chief_memory.context(db,run)
                    run['habits']=learning.attempt(db,run,learning.recall)
                results,ask = chief.investigate(self.lib,run,self._checkpoint,event,notes)
            else:
                tools = Explorer(self.lib,run['sources'])
                results,ask = investigate(run,tools,self._checkpoint)
            with self.lib.db(True) as db:
                require(get_run(db,run['id'])['status']=='running','已停止')
                docs = evidence(self.lib,run,db)
                if run.get('learn'):
                    learning.attempt(db,run,learning.observe)
                run.pop('previous_findings',None)
                run.update(findings=results,ask=ask)
                if ask:
                    run['progress']='有一处需要你判断'
                    store(db,run,'waiting')
                else:
                    self._publish(db,run,docs)
        except Exception as exc:
            with self.lib.db(True) as db:
                row = db.execute('SELECT status FROM investigations WHERE id=?',(run['id'],)).fetchone()
                if row and row[0]=='running':
                    run.update(progress=str(exc)[:180] if type(exc) is ValueError else '探索未完成，请检查模型配置与目录权限',
                               findings=[],ask=None)
                    store(db,run,'failed')
        finally:
            if self.events.get(run['id']) is event:
                self.events.pop(run['id'],None)
