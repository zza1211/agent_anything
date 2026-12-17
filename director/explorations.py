"""Persistent, user-scoped investigations for the personal chief."""
import hashlib
import json
from pathlib import Path
import re
import threading
import time

from . import indexer, profile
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


class Explorations:
    def __init__(self,lib):
        self.lib = lib
        self.events = {}
        with lib.db(True) as db:
            db.executescript(SCHEMA)
            # Never replay chargeable calls after process death.
            db.execute("UPDATE investigations SET status='interrupted' WHERE status='running'")

    def state(self):
        with self.lib.db() as db:
            rows = db.execute('SELECT id FROM investigations ORDER BY updated DESC,id DESC LIMIT 12')
            runs = []
            for row in rows:
                run = get_run(db,row['id'])
                if run['status']=='stale':
                    run.update(findings=[],ask=None,progress='材料已变化，请重新探索。')
                if run['status']=='interrupted':
                    run['progress']='上次服务中断，没有自动重发。'
                if run.get('saved'):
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
        return dict(runs=runs,**route())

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
        digest = hashlib.sha256(encode([message,local,data.get('target')]).encode()).hexdigest()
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
            run = dict(id=rid,question=req['question'],days=req['days'],since=started-req['days']*86400,
                       sources=sources,labels=labels,git=req['git'],route=None if local else data['target'],
                       findings=[],saved=[],refs=[],actions=[],calls=0,progress='准备读取工作目录',
                       warnings=warnings,coverage=[],ask=None,dialogue=[])
            store(db,run,'running')
        self._launch(run,True)
        return dict(id=rid)

    @staticmethod
    def _idle(db):
        require(not db.execute("SELECT 1 FROM investigations WHERE status='running'").fetchone(),
                '主脑正在探索，请等本次结束或停止它')

    def respond(self,data):
        rid = number(data.get('id'))
        with self.lib.db(True) as db:
            run = get_run(db,rid)
            require(run['status']=='waiting' and data.get('turn')==len(run['dialogue']),'该问题已处理或依据已变化')
            docs = self.lib.evidence(run['refs'],db)
            if data.get('skip') is True:
                run['ask']=None
                self._publish(db,run,docs)
                return dict(id=rid)
            self._idle(db)
            require_route(data,run['route'])
            answer = text(data,'answer',800)
            require(not indexer.SECRET.search(answer),'请移除回答中的疑似凭证')
            require(not LOCAL_REQUEST.search(answer),'没有发送回答。可以选择按现有证据收尾。')
            run['dialogue'].append(dict(question=run['ask']['question'],answer=clean(answer)))
            run.update(progress='根据你的补充重新核对',ask=None,findings=[])
            store(db,run,'running')
        self._launch(run,False)
        return dict(id=rid)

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
            docs = self.lib.evidence(run['refs'],db)
            require(all(d['source'] in run['sources'] for d in docs),'证据不在本次委托范围内')
            db.executemany('INSERT OR IGNORE INTO investigation_refs VALUES(?,?)',
                           ((run['id'],d['id']) for d in docs))
            run['progress'] = message
            store(db,run,'running')
            return docs

    def _publish(self,db,run,docs):
        if run['route'] and run['findings']:
            run['saved'] = profile.save_inferences(self.lib,db,run['findings'],docs,run['route'][1],reuse=True)
            run['findings'] = []
        run['progress'] = '探索完成' if run['route'] else '仅本机整理，未调用模型'
        store(db,run,'done')

    def _work(self,run,scan,event):
        try:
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
            tools = Explorer(self.lib,run['sources'])
            results,ask = investigate(run,tools,self._checkpoint)
            with self.lib.db(True) as db:
                require(get_run(db,run['id'])['status']=='running','已停止')
                docs = self.lib.evidence(run['refs'],db)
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
