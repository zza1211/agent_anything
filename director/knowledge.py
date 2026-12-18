"""Private, per-instance knowledge base. Only explicitly attached cards reach work orders."""
from contextlib import closing, contextmanager
import json
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from . import indexer as ix, learning
from .state import encode, require, text

KINDS = ('工作方向','项目进展','关键判断','工作方法','个人偏好','风险与疑问','项目关联')
SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS sources(
 id INTEGER PRIMARY KEY AUTOINCREMENT,label TEXT,root TEXT UNIQUE,identity TEXT,days INTEGER,excludes TEXT,
 use_git INTEGER,automatic INTEGER,last REAL DEFAULT 0,report TEXT DEFAULT '{}',error TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS files(
 id INTEGER PRIMARY KEY AUTOINCREMENT,source INTEGER REFERENCES sources ON DELETE CASCADE,
 name TEXT,stamp REAL,sha TEXT,size INTEGER,kind TEXT,UNIQUE(source,name));
CREATE TABLE IF NOT EXISTS evidence(
 id INTEGER PRIMARY KEY AUTOINCREMENT,file INTEGER REFERENCES files ON DELETE CASCADE,
 locator TEXT,body TEXT,weight INTEGER);
CREATE INDEX IF NOT EXISTS evidence_file ON evidence(file);
CREATE INDEX IF NOT EXISTS evidence_best ON evidence(file,weight DESC,id);
CREATE TABLE IF NOT EXISTS cards(
 id INTEGER PRIMARY KEY AUTOINCREMENT,kind TEXT,body TEXT,status TEXT,origin TEXT,revision INTEGER,updated REAL);
CREATE TABLE IF NOT EXISTS refs(
 card INTEGER REFERENCES cards ON DELETE CASCADE,evidence INTEGER REFERENCES evidence ON DELETE CASCADE,
 PRIMARY KEY(card,evidence));
CREATE INDEX IF NOT EXISTS ref_evidence ON refs(evidence);
CREATE TABLE IF NOT EXISTS basis(card INTEGER REFERENCES cards ON DELETE CASCADE,
 evidence INTEGER REFERENCES evidence ON DELETE CASCADE, PRIMARY KEY(card,evidence));
CREATE INDEX IF NOT EXISTS basis_evidence ON basis(evidence);
CREATE TABLE IF NOT EXISTS attachments(goal TEXT,card INTEGER REFERENCES cards ON DELETE CASCADE,
 revision INTEGER,PRIMARY KEY(goal,card));
CREATE TABLE IF NOT EXISTS grants(goal TEXT PRIMARY KEY,digest TEXT);
CREATE TABLE IF NOT EXISTS parents(
 card INTEGER REFERENCES cards ON DELETE CASCADE,parent INTEGER REFERENCES cards ON DELETE CASCADE,
 PRIMARY KEY(card,parent));
CREATE TRIGGER IF NOT EXISTS retire_dependents BEFORE UPDATE OF revision ON cards BEGIN
 UPDATE cards SET status='stale',revision=revision+1,updated=new.updated
 WHERE id IN (SELECT card FROM parents WHERE parent=old.id) AND status!='stale';
 INSERT OR IGNORE INTO changes SELECT id,revision,body,status,updated FROM cards
 WHERE id IN (SELECT card FROM parents WHERE parent=old.id);
END;
CREATE TRIGGER IF NOT EXISTS delete_dependents BEFORE DELETE ON cards BEGIN
 DELETE FROM cards WHERE id IN (SELECT card FROM parents WHERE parent=old.id);
END;
CREATE TABLE IF NOT EXISTS origins(
 card INTEGER REFERENCES cards ON DELETE CASCADE, source INTEGER REFERENCES sources ON DELETE CASCADE,
 PRIMARY KEY(card,source));
CREATE TABLE IF NOT EXISTS changes(
 card INTEGER REFERENCES cards ON DELETE CASCADE,revision INTEGER,body TEXT,status TEXT,at REAL,
 PRIMARY KEY(card,revision));
"""
JOIN = """SELECT e.id,e.body,e.locator,f.name,f.stamp,f.kind,f.source,s.label
          FROM evidence e JOIN files f ON f.id=e.file JOIN sources s ON s.id=f.source """
SIGNAL = re.compile(r'目标|重点|下一步|风险|方案|复盘|结论|原因|我希望|我倾向|优先|进展|验证|已完成|问题|计划|决策|baseline|roadmap|decision|TODO',re.I)


def number(n):
    require(type(n) is int and 0<n<2**63,'编号无效')
    return n


def snapshot(db, card):
    db.execute('INSERT INTO changes SELECT id,revision,body,status,updated FROM cards WHERE id=?',(card,))


def invalidate(db,source,name=None):
    ids = [r[0] for r in db.execute("""SELECT DISTINCT r.card FROM basis r JOIN evidence e ON r.evidence=e.id
        JOIN files f ON f.id=e.file JOIN cards c ON c.id=r.card WHERE f.source=? AND (? IS NULL OR f.name=?)
        AND c.status!='stale'""",(source,name,name))]
    for i in ids:
        if db.execute("UPDATE cards SET status='stale',revision=revision+1,updated=? WHERE id=? AND status!='stale'",(time.time(),i)).rowcount:
            snapshot(db,i)


class Library:
    def __init__(self,home):
        self.home = Path(home).resolve()
        self.file = self.home/'memory'/'knowledge.sqlite3'
        self.file.parent.mkdir(exist_ok=True,parents=True)
        self.lock = threading.RLock()
        self.previews = {}
        self.jobs = {}
        with self.db() as db:
            db.executescript(SCHEMA+learning.SCHEMA)

    @contextmanager
    def db(self,write=False):
        with closing(sqlite3.connect(self.file,timeout=12)) as db,db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('PRAGMA recursive_triggers=ON')
            db.execute('PRAGMA secure_delete=ON')
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield db

    def preview(self,data):
        root = ix.validate_root(text(data,'path',1024), self.home)
        days = number(data.get('days',30))
        require(days<=366,'最多查看最近 366 天')
        label = text(data,'label',60) if data.get('label') else root.name[:60]
        patterns = [s.strip().lower().replace('\\','/') for s in str(data.get('exclude','')).splitlines() if s.strip()]
        require(len(patterns)<=40 and all(len(p)<=160 for p in patterns),'最多 40 个排除项，每项 160 字')
        identity = ix.identity(root)
        candidates,counts = ix.inventory(root,days,patterns)
        require(ix.identity(root)==identity,'目录已更换，请重新预览')
        key = secrets.token_hex(16)
        with self.lock:
            self.previews = {k:v for k,v in self.previews.items() if v[0]>time.time()}
            require(len(self.previews)<64,'预览过多，请稍后重试')
            self.previews[key] = (time.time()+600, (label,str(root),identity,days,
                encode(patterns),int(data.get('git') is True),int(data.get('automatic') is True)))
        return dict(key=key,label=label,path=str(root),files=len(candidates),bytes=sum(f[2] for f in candidates),
                    examples=[f[0] for f in candidates],skipped=dict(counts))

    def add(self,key):
        with self.lock,self.db(True) as db:
            entry = self.previews.pop(key,None)
            require(entry and entry[0]>time.time(),'预览已过期，请重新选择')
            values = entry[1]
            root = ix.validate_root(values[1],self.home)
            require(ix.identity(root)==values[2],'目录已更换，请重新预览')
            for row in db.execute('SELECT root FROM sources'):
                other = Path(row[0])
                require(not (root.is_relative_to(other) or other.is_relative_to(root)),'与已接入目录重复或重叠')
            return db.execute('INSERT INTO sources(label,root,identity,days,excludes,use_git,automatic) VALUES(?,?,?,?,?,?,?)',
                              values).lastrowid

    def remove(self,sid):
        from .chief_memory import removing_source
        with self.lock,self.db(True) as db:
            removing_source(db,sid)
            # Remove derived statements as well, including already invalidated ones.
            db.execute('DELETE FROM cards WHERE id IN (SELECT card FROM origins WHERE source=?)',(sid,))
            require(db.execute('DELETE FROM sources WHERE id=?',(sid,)).rowcount,'不存在该目录')
            self.jobs.pop(sid,None)

    def start(self,sid,background=True,*,cancel=None,skip_git=False):
        with self.lock, self.db() as db:
            require(sid not in self.jobs,'此目录正在更新')
            row = db.execute('SELECT * FROM sources WHERE id=?',(number(sid),)).fetchone()
            require(row,'目录不存在')
            progress = dict(done=0,total=0)
            self.jobs[sid] = progress
        source = dict(row,cancel=cancel,skip_git=skip_git)
        if background:
            threading.Thread(target=self._run,args=(source,progress),daemon=True).start()
        else:
            self._run(source,progress)

    def _run(self,source,job):
        sid = source['id']
        try:
            self._scan(source,job)
        except Exception as exc:
            with self.db(True) as db:
                invalidate(db,sid)
                db.execute("UPDATE sources SET error=?,last=? WHERE id=?",
                           ('更新失败，原索引暂停使用。请检查目录、权限与解析依赖。'+type(exc).__name__,time.time(),sid))
        finally:
            with self.lock:
                if self.jobs.get(sid) is job:
                    self.jobs.pop(sid)

    def _scan(self,s,job):
        root = ix.validate_root(s['root'],self.home)
        sid = s['id']
        def stopped():
            return self.jobs.get(sid) is not job or (s.get('cancel') and s['cancel'].is_set())
        require(ix.identity(root)==s['identity'],'目录已替换')
        items,counts = ix.inventory(root,s['days'],json.loads(s['excludes']))
        job['total'] = len(items)
        with self.db() as db:
            old = {r['name']:dict(r) for r in db.execute("""SELECT f.*,count(e.id) fragments,
                   max(e.locator='截断提示') truncated FROM files f LEFT JOIN evidence e ON e.file=f.id
                   WHERE f.source=? GROUP BY f.id""",(sid,))}
        planned, size, fragments = {}, 0, 0
        def include(name,stamp,sha,kind,chunks):
            nonlocal size,fragments
            length = old[name]['size'] if chunks is None else sum(len(t.encode('utf8')) for _,t in chunks)
            count = old[name]['fragments'] if chunks is None else len(chunks)
            if size+length>ix.MAX_TEXT or fragments+count>60000:
                counts['索引文本容量上限'] += 1
                return
            fragments += count
            size += length
            planned[name] = (stamp,sha,kind,chunks,length)
        for i,(rel,stamp,_) in enumerate(items):
            if stopped():
                return
            try:
                sha,raw = ix.read(root,rel)
                unchanged = old.get(rel,{}).get('sha')==sha
                chunks = None if unchanged else ix.extract_safe(rel,raw)
                if (chunks and chunks[-1][0]=='截断提示') or (unchanged and old[rel]['truncated']):
                    counts['文档超过字数上限，仅读取前段'] += 1
                include(rel,stamp,sha,'doc',chunks)
            except (ValueError,OSError,UnicodeError) as exc:
                message = str(exc) if type(exc) is ValueError and len(str(exc))<=90 else '文件读取失败'
                counts[message] += 1
            job['done'] = i+1
        if s.get('skip_git'):
            for name,item in old.items():
                if item['kind']=='git':
                    include(name,item['stamp'],item['sha'],'git',None)
        elif s['use_git'] and not stopped():
            from .recent_git import recent_commits
            commits,warning = recent_commits(root,s['days'])
            if warning:
                counts[warning]+=1
            for c in commits:
                if ix.SECRET.search(c['subject']):
                    counts['疑似敏感提交'] += 1
                    continue
                name = 'Git@'+c['sha']
                include(name,c['at'],c['sha'],'git',None if name in old else [(c['sha'][:12],c['subject'])])
        require(ix.identity(root)==s['identity'],'目录已更换')
        with self.lock,self.db(True) as db:
            if stopped():
                return
            removed = old.keys()-planned.keys()
            changed = {n for n in old.keys()&planned.keys() if planned[n][3] is not None}
            for name in removed|changed:
                invalidate(db,sid,name)
                db.execute('DELETE FROM files WHERE source=? AND name=?',(sid,name))
            for name,(stamp,sha,kind,chunks,length) in planned.items():
                if chunks is None:
                    db.execute('UPDATE files SET stamp=? WHERE id=?',(stamp,old[name]['id']))
                    continue
                fid = db.execute('INSERT INTO files(source,name,stamp,sha,size,kind) VALUES(?,?,?,?,?,?)',
                                 (sid,name,stamp,sha,length,kind)).lastrowid
                priority = 5 if kind=='git' or ix.ANCHOR.search(Path(name).name) else (
                    3 if Path(name).suffix.lower() in ix.PROSE else 0)
                db.executemany('INSERT INTO evidence(file,locator,body,weight) VALUES(?,?,?,?)',(
                    (fid,where,body, priority + min(6,len(SIGNAL.findall(body))) + int(i==0))
                    for i,(where,body) in enumerate(chunks)))
            summary = dict(added=len(planned.keys()-old.keys()),changed=len(changed),removed=len(removed),
                           reused=len(planned.keys()&old.keys())-len(changed),skipped=counts,
                           commits=sum(v[2]=='git' for v in planned.values()))
            db.execute("UPDATE sources SET last=?,report=?,error='' WHERE id=?",(time.time(),encode(summary),sid))

    def sources(self):
        with self.lock,self.db() as db:
            rows = db.execute("""SELECT s.*,count(f.id) AS total FROM sources s LEFT JOIN files f ON f.source=s.id
                               GROUP BY s.id ORDER BY s.id DESC""")
            return [dict(dict(row),report=json.loads(row['report']),job=self.jobs.get(row['id'])) for row in rows]

    def tick(self):
        for s in self.sources():
            if s['automatic'] and not s['job'] and time.time()-s['last']>=3600:
                try:
                    self.start(s['id'])
                except ValueError:
                    pass

    def evidence(self,ids,db):
        require(isinstance(ids,list) and len(ids)<=24 and len({number(i) for i in ids})==len(ids),'最多选择 24 条不同证据')
        docs = []
        for eid in ids:
            row = db.execute(JOIN+"WHERE e.id=? AND s.error=''",(eid,)).fetchone()
            require(row,'证据已变更或不可用，请重新选择')
            docs.append(dict(row))
        return docs

    def search(self,query='',sid=None,limit=30):
        require(isinstance(query,str) and len(query)<=180,'检索词过长')
        terms = list(dict.fromkeys(query.lower().split()))[:8]
        sql = JOIN+"WHERE s.error=''"
        args = []
        if sid:
            sql += ' AND f.source=?'
            args.append(number(sid))
        for term in terms:
            sql += ' AND (instr(lower(e.body),?) OR instr(lower(f.name),?))'
            args.extend([term,term])
        sql += ' ORDER BY f.stamp DESC,e.weight DESC,e.id LIMIT ?'
        with self.db() as db:
            return [dict(r) for r in db.execute(sql,(*args,limit))]

    def highlights(self,sid):
        with self.db() as db:
            return [dict(r) for r in db.execute(JOIN+"""WHERE f.source=? AND s.error=''
                AND e.id=(SELECT id FROM evidence WHERE file=f.id ORDER BY weight DESC,id LIMIT 1)
                ORDER BY e.weight DESC, f.stamp DESC LIMIT 14""",(sid,))]

    def recent(self):
        with self.db() as db:
            return [dict(r) for r in db.execute(JOIN+"""WHERE s.error='' AND f.stamp>=?-s.days*86400
                AND e.id=(SELECT id FROM evidence WHERE file=f.id ORDER BY weight DESC,id LIMIT 1)
                ORDER BY f.stamp DESC,e.weight DESC LIMIT 12""",(time.time(),))]

    def cards(self,status=None):
        with self.db() as db:
            cards = []
            for r in db.execute('SELECT * FROM cards ORDER BY updated DESC,id DESC'):
                if status and r['status']!=status:
                    continue
                cid = r['id']
                ids = [ref[0] for ref in db.execute('SELECT evidence FROM refs WHERE card=?',(cid,))]
                parents = [p[0] for p in db.execute('SELECT parent FROM parents WHERE card=?',(cid,))]
                cards.append(dict(dict(r),refs=ids,parents=parents,history=[dict(h) for h in db.execute(
                    'SELECT * FROM changes WHERE card=? ORDER BY revision DESC',(cid,))]))
            return cards

    def save(self,data,origin='本人',status='confirmed',db=None):
        if db is None:
            with self.db(True) as conn:
                return self.save(data,origin,status,conn)
        kind = data.get('kind')
        require(kind in KINDS,'请选择认知类别')
        body = text(data,'body',600)
        require(not ix.SECRET.search(body),'可能含有凭证，请移除')
        docs = self.evidence(data.get('refs',[]),db)
        require(origin=='本人' or docs,'推断必须有依据')
        cid = db.execute('INSERT INTO cards(kind,body,status,origin,revision,updated) VALUES(?,?,?,?,1,?)',
                         (kind,body,status,origin,time.time())).lastrowid
        for d in docs:
            db.execute('INSERT INTO refs VALUES(?,?)',(cid,d['id']))
            db.execute('INSERT INTO basis VALUES(?,?)',(cid,d['id']))
            db.execute('INSERT OR IGNORE INTO origins VALUES(?,?)',(cid,d['source']))
        snapshot(db,cid)
        return cid

    def edit(self,data):
        cid,version = number(data.get('id')), number(data.get('revision'))
        action = data.get('action')
        with self.db(True) as db:
            old = db.execute('SELECT * FROM cards WHERE id=? AND revision=?',(cid,version)).fetchone()
            require(old,'记录已变化，请刷新')
            if action=='delete':
                db.execute('DELETE FROM cards WHERE id=?',(cid,))
                return
            require(action in ('confirm','dismiss'),'未知操作')
            require(old['status']!='stale','证据已失效，请重新核对后另存')
            body = text(data,'body',600) if action=='confirm' else old['body']
            require(not ix.SECRET.search(body),'可能含有凭证，请移除')
            db.execute('UPDATE cards SET body=?,status=?,revision=revision+1,updated=? WHERE id=?',
                       (body,'confirmed' if action=='confirm' else 'dismissed',time.time(),cid))
            snapshot(db,cid)
