"""Local owner decisions and immutable experiment receipts. Paperclip owns work state."""
import json
import re
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from . import retrieval


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def text(obj, key, limit, minimum=1):
    value = obj.get(key)
    require(isinstance(value, str) and minimum <= len(value.strip()) <= limit
            and '\0' not in value, f'{key} 需要 {minimum} 至 {limit} 个字符')
    value.encode('utf8')
    return value.strip()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def public_input(s):
    require(not re.search(r'(?i)(?:sk-[\w-]{12,}|bearer\s+\S+|-----begin .*key|(?:密码|token|api[_-]?key)\s*[:=])',s),
            '疑似含有凭证，请移除后再提交')
    return s


class Journal:
    def __init__(self, home):
        self.home = Path(home)
        self.cfg = json.loads((self.home/'director.json').read_text('utf8'))
        self.path = self.home/'memory'/('director-'+self.cfg['project']+'.sqlite3')
        self.path.parent.mkdir(exist_ok=True)
        if not self.path.exists():
            self.init()

    def init(self):
        with self.db() as db:
            db.executescript("""
              CREATE TABLE IF NOT EXISTS goals(
                id TEXT PRIMARY KEY, identifier TEXT UNIQUE, request_id TEXT UNIQUE,
                goal TEXT, mode TEXT, previous TEXT, created_at TEXT,
                plan TEXT DEFAULT '', used TEXT DEFAULT '[]', impact TEXT DEFAULT '');
              CREATE TABLE IF NOT EXISTS rules(
                id INTEGER PRIMARY KEY, text TEXT, scope TEXT, source TEXT,
                active INTEGER DEFAULT 1, created_at TEXT, revoked_at TEXT);
              CREATE TABLE IF NOT EXISTS trials(
                id INTEGER PRIMARY KEY, goal TEXT REFERENCES goals, split TEXT, params TEXT,
                hypothesis TEXT, baseline INTEGER, result TEXT, issue TEXT, run TEXT, at TEXT,
                UNIQUE(goal,split,params));
            """)

    @contextmanager
    def db(self, write=False):
        with closing(sqlite3.connect(self.path,timeout=10)) as db,db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA foreign_keys=ON')
            if write:
                db.execute('BEGIN IMMEDIATE')
            yield db

    def rules(self, mode=None):
        with self.db() as db:
            rows = db.execute('SELECT * FROM rules ORDER BY id DESC')
            return [dict(dict(r),active=bool(r['active'])) for r in rows
                    if mode is None or r['active'] and r['scope'] in ('all',mode)]

    def feedback(self, data):
        scope = data.get('scope')
        require(scope in ('all','research','study'),'范围无效')
        rule = public_input(text(data,'text',300,2))
        source = text(data,'source',50)
        with self.db(True) as db:
            require(source=='本人' or db.execute('SELECT id FROM goals WHERE identifier=?',(source,)).fetchone(),
                    '找不到纠偏来源')
            old = db.execute('SELECT id FROM rules WHERE text=? AND scope=? AND active=1',(rule,scope)).fetchone()
            if old:
                return old[0]
            rid=db.execute('INSERT INTO rules(text,scope,source,created_at) VALUES(?,?,?,?)',
                              (rule,scope,source,now())).lastrowid

        from .learning import board_rule
        board_rule(self,rid,rule,scope)
        return rid

    def revoke(self, rid):
        require(type(rid) is int and 0<rid<2**63,'规则编号无效')
        with self.db(True) as db:
            require(db.execute('UPDATE rules SET active=0,revoked_at=? WHERE id=? AND active=1',
                               (now(),rid)).rowcount,'规则不存在或已撤销')

        from .learning import board_rule
        board_rule(self,rid)

    def observations(self, gid):
        """Only measured development outcomes transfer. Never expose holdout scores as tuning input."""
        with self.db() as db:
            prior = db.execute("""SELECT id FROM goals WHERE rowid < (SELECT rowid FROM goals WHERE id=?)
                AND EXISTS(SELECT 1 FROM trials WHERE trials.goal=goals.id AND split='confirm')
                ORDER BY rowid DESC LIMIT 3""",(gid,)).fetchall()
        notes = []
        for row in prior:
            old = self.goal(row['id'])
            dev = [t for t in old['trials'] if t['split']=='dev']
            base = dev[0]
            for t in dev[1:]:
                notes.append(dict(source=old['identifier'],params=t['params'],hits=t['hits'],
                                  total=t['total'],vs_baseline=t['hits']-base['hits']))
        return notes

    def goal(self, gid):
        with self.db() as db:
            row = db.execute('SELECT * FROM goals WHERE id=?',(gid,)).fetchone()
            require(row,'没有关联的研究目标')
            g = dict(row)
            g['used'] = json.loads(g['used'])
            g['trials'] = []
            for t in db.execute('SELECT * FROM trials WHERE goal=? ORDER BY id',(gid,)):
                g['trials'].append(dict(round=len(g['trials']),hypothesis=t['hypothesis'],
                                        params=json.loads(t['params']),baseline=bool(t['baseline']),
                                        split=t['split'],at=t['at'],issue=t['issue'],**json.loads(t['result'])))
            return g

    def plan(self, gid, args):
        proposal = text(args,'plan',1500,5)
        impact = text(args,'impact',600)
        used = args.get('used')
        require(isinstance(used,list) and all(type(i) is int for i in used),'used 需要规则编号数组')
        with self.db(True) as db:
            g = self.goal(gid)
            if g['plan']:
                return g['plan']
            allowed = {r['id'] for r in self.rules(g['mode'])}
            require(set(used)<=allowed,'只能引用本目标有效的本人原则')
            db.execute('UPDATE goals SET plan=?,used=?,impact=? WHERE id=?',
                       (proposal,encode(used),impact,gid))
        return proposal

    def experiment(self, gid, issue, run, params=None, hypothesis=None, confirm=False):
        with self.db(True) as db:
            g = self.goal(gid)
            require(g['mode']=='research' and g['plan'],'请先制定实验计划')
            trials = g['trials']
            base = retrieval.SPEC['baseline']
            def record(split, settings, reason, baseline=False):
                result = retrieval.evaluate(settings,split)
                db.execute('''INSERT INTO trials(goal,split,params,hypothesis,baseline,result,issue,run,at)
                              VALUES(?,?,?,?,?,?,?,?,?)''',
                           (gid,split,encode(settings),reason,baseline,encode(result),issue,run,now()))
                return result
            if confirm:
                if any(t['split']=='confirm' for t in trials):
                    return [t for t in trials if t['split']=='confirm']
                require(len(trials)>=3,'请先完成基线和两组不同实验')
                best = max(trials[1:],key=lambda t:t['score'])
                record('confirm',base,'复验开发基线',True)
                record('confirm',best['params'],'按开发集结果锁定候选后复验')
            else:
                require(not any(t['split']=='confirm' for t in trials),'已开始独立复验，开发集已封存')
                require(isinstance(params,dict) and params!=base,'基线自动运行，请提供不同的候选参数')
                require(not any(t['params']==params for t in trials),'重复方案，请改变实验参数')
                require(len(trials)<5,'本轮实验预算已用完，请交付现有证据')
                if not trials:
                    record('dev',base,'原始检索基线',True)
                record('dev',params,hypothesis)
        trials=self.goal(gid)['trials']
        if not confirm:
            from .learning import board_event
            board_event(self,gid,trials=trials)
        return trials
