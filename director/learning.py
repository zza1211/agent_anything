"""Durable owner evidence and local recall. Only the background service contacts Honcho."""
import hashlib
import json
import logging
import os
import re
import time
import uuid

from brain.preferences import _contains_sensitive
from . import indexer
from .state import encode,require,text

SCHEMA = """
CREATE TABLE IF NOT EXISTS learning_control(
 id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL DEFAULT 1, cutoff REAL NOT NULL DEFAULT 0);
INSERT OR IGNORE INTO learning_control(id) VALUES(1);
CREATE TABLE IF NOT EXISTS h_config(
 id INTEGER PRIMARY KEY CHECK(id=1), endpoint TEXT, route TEXT, problem TEXT NOT NULL DEFAULT '');
INSERT OR IGNORE INTO h_config(id) VALUES(1);
CREATE TABLE IF NOT EXISTS h_spaces(
 id INTEGER PRIMARY KEY, endpoint TEXT NOT NULL, route TEXT NOT NULL, scope TEXT NOT NULL,
 display TEXT NOT NULL, workspace TEXT NOT NULL UNIQUE, rev INTEGER DEFAULT 0,
 stage TEXT DEFAULT 'idle', due REAL DEFAULT 0, synced REAL, error TEXT DEFAULT '',
 force INTEGER DEFAULT 0, dream TEXT, dream_at REAL DEFAULT 0, failures INTEGER DEFAULT 0, last_event INTEGER DEFAULT 0,
 UNIQUE(endpoint,route,scope));
CREATE TABLE IF NOT EXISTS h_events(
 id INTEGER PRIMARY KEY AUTOINCREMENT, uid TEXT UNIQUE NOT NULL, space INTEGER NOT NULL REFERENCES h_spaces,
 origin TEXT NOT NULL, episode TEXT NOT NULL, source TEXT NOT NULL, body TEXT NOT NULL,
 created REAL NOT NULL, investigation INTEGER, note INTEGER, remote TEXT, priority INTEGER DEFAULT 0,
 UNIQUE(space,origin));
CREATE INDEX IF NOT EXISTS h_investigation ON h_events(investigation);
CREATE INDEX IF NOT EXISTS h_note ON h_events(note);
CREATE TABLE IF NOT EXISTS h_cleanup(
 workspace TEXT PRIMARY KEY, endpoint TEXT NOT NULL, due REAL DEFAULT 0, error TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS h_observations(
 id INTEGER PRIMARY KEY AUTOINCREMENT, space INTEGER NOT NULL REFERENCES h_spaces,
 signature TEXT NOT NULL, body TEXT NOT NULL, evidence TEXT NOT NULL, status TEXT NOT NULL,
 updated REAL NOT NULL, reason TEXT NOT NULL DEFAULT '', direct INTEGER DEFAULT 0,
 UNIQUE(space,signature));
CREATE TABLE IF NOT EXISTS h_suppressed(
 observation INTEGER REFERENCES h_observations ON DELETE CASCADE, uid TEXT REFERENCES h_events(uid) ON DELETE CASCADE,
 PRIMARY KEY(observation,uid));
CREATE TRIGGER IF NOT EXISTS h_invalidate BEFORE DELETE ON h_events BEGIN
 INSERT OR IGNORE INTO h_cleanup(workspace,endpoint)
 SELECT workspace,endpoint FROM h_spaces WHERE id=old.space AND (stage!='idle' OR synced IS NOT NULL);
 DELETE FROM h_observations WHERE space=old.space AND
    ((direct=0 AND id NOT IN (SELECT observation FROM h_suppressed)) OR EXISTS(SELECT 1 FROM json_each(evidence) WHERE value=old.uid));
 UPDATE h_events SET remote=NULL WHERE space=old.space AND id!=old.id;
 UPDATE h_spaces SET workspace='aa-chief-'||lower(hex(randomblob(16))),rev=rev+1,
  stage='dirty',due=0,synced=NULL,error='',force=0,dream=NULL,dream_at=0,last_event=0 WHERE id=old.space;
END;
"""
TRIGGERS = """
-- A correction entered via the observation panel may have no investigation FK.
CREATE TRIGGER IF NOT EXISTS h_remove_source BEFORE DELETE ON sources BEGIN
 DELETE FROM h_events WHERE space IN (
   SELECT id FROM (SELECT id,CASE WHEN json_extract(scope,'$[0]')='outcome'
                          THEN json_extract(scope,'$[1]') ELSE scope END AS k FROM h_spaces)
   WHERE (json_extract(k,'$[0]')='project' AND json_extract(k,'$[1]')=OLD.id)
      OR (json_type(k,'$[0]')='array' AND OLD.id IN (SELECT value FROM json_each(k,'$[0]')))
 );
END;
CREATE TRIGGER IF NOT EXISTS h_remove_run BEFORE DELETE ON investigations BEGIN
 DELETE FROM h_events WHERE investigation=OLD.id;
END;
CREATE TRIGGER IF NOT EXISTS h_remove_note BEFORE DELETE ON chief_notes BEGIN
 DELETE FROM h_events WHERE note=OLD.id;
END;
CREATE TRIGGER IF NOT EXISTS h_hold AFTER INSERT ON chief_note_review WHEN NEW.state='held' BEGIN
 DELETE FROM h_events WHERE note=NEW.note;
END;
"""

def configure(lib):
    """The HTTP owner process pins the destination. MCP children never receive its API key."""
    from . import profile
    endpoint=route=None
    problem=''
    if os.getenv('HONCHO_BASE_URL','').strip():
        try:
            from .honcho_client import Client
            route=encode(list(profile.provider()))
            endpoint=Client().base
        except Exception:
            problem='Honcho 配置不可用或当前仅本机，未启用同步。'
    with lib.db(True) as db:
        db.execute('UPDATE h_config SET endpoint=?,route=?,problem=? WHERE id=1',(endpoint,route,problem))


def enabled(db):
    return bool(db.execute('SELECT enabled FROM learning_control').fetchone()[0])


def config(db):
    return db.execute('SELECT * FROM h_config').fetchone()


def safe(value):
    return (isinstance(value,str) and value.strip() and not indexer.SECRET.search(value)
            and not _contains_sensitive(value) and not re.search(r'(?:^|[\s，。“"看读])/(?:[^/\s]+/|home\b|Users\b|tmp\b)',value)
            and not re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f]|[a-zA-Z]:[\\/]|\\\\',value))


def daily(route):
    return encode(['daily',route])


def board_scope(journal,mode,channel='owner'):
    cfg=journal.cfg
    return encode(['work',cfg['company'],cfg['project'],cfg['models'][cfg['chief']],mode,channel])


def _space(db,key,label):
    c=config(db)
    db.execute("""INSERT OR IGNORE INTO h_spaces(endpoint,route,scope,display,workspace)
                  VALUES(?,?,?,?,?)""",(c['endpoint'],c['route'],key,label,'aa-chief-'+uuid.uuid4().hex))
    return db.execute('SELECT id FROM h_spaces WHERE endpoint=? AND route=? AND scope=?',
                      (c['endpoint'],c['route'],key)).fetchone()[0]


def put(db,space,origin,episode,source,body,run=None,note=None,priority=False):
    from .explorations import LOCAL_REQUEST, learns
    if not enabled(db) or not safe(body) or LOCAL_REQUEST.search(body) or not learns({},body):
        return
    now=time.time()
    uid='ev-'+uuid.uuid4().hex
    if not db.execute("""INSERT OR IGNORE INTO h_events
        (uid,space,origin,episode,source,body,created,investigation,note,priority)
        VALUES(?,?,?,?,?,?,?,?,?,?)""",(uid,space,origin,episode,source,body,now,run,note,bool(priority))).rowcount:
        return
    # Coalesce nearby events without starving a continuously busy workspace.
    db.execute("""UPDATE h_spaces SET rev=rev+1,stage='dirty',
        due=CASE WHEN stage='dirty' THEN min(due,?) ELSE ? END,failures=0,error='' WHERE id=?""",
        (now+15,now+15,space))
    if priority:
        publish(db,space,priority if isinstance(priority,str) else body,[uid],'active','本人明确纠正',direct=True)
    return uid


def publish(db,space,body,uids,status,reason,direct=False):
    sig='direct:'+uids[0] if direct else hashlib.sha256(body.strip().encode()).hexdigest()
    db.execute("""INSERT INTO h_observations(space,signature,body,evidence,status,updated,reason,direct)
        VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(space,signature) DO UPDATE SET
        evidence=excluded.evidence,status=excluded.status,reason=excluded.reason,updated=excluded.updated""",
        (space,sig,body,encode(uids),status,time.time(),reason,direct))


def attempt(db,run,operation,**kwargs):
    db.execute('SAVEPOINT learn_turn')
    try:
        return operation(db,run,**kwargs)
    except Exception as exc:
        db.execute('ROLLBACK TO learn_turn')
        logging.warning('Skipped %s (%s)',operation.__name__,type(exc).__name__)
        run.setdefault('warnings',[]).append('持续认知暂不可用，本次未学习。')
        run['learn']=False
        return []
    finally:
        db.execute('RELEASE learn_turn')


def observe(db,run,*,note=None,corrections=None):
    from .chief_memory import scope
    c=config(db)
    if (not run.get('learn') or not run.get('route') or not enabled(db) or
            not c['endpoint'] or c['route']!=encode(run['route'])):
        return
    if note is None and run.get('started',0)<db.execute('SELECT cutoff FROM learning_control').fetchone()[0]:
        return
    rid=run['id']
    episode=f'run:{rid}'
    if note is not None:
        item=db.execute('SELECT * FROM chief_notes WHERE id=? AND run=?',(note,rid)).fetchone()
        if not item:
            return
        key=item['scope']
        body=item['body']
        source=f'本人补充 #{note}'
        origin=f'note:{note}'
        label=('跟随项目 · ' if json.loads(key)[0]=='project' else '目录组合 · ')+' / '.join(json.loads(item['labels']))
    elif run.get('kind')=='chat':
        key=daily(run['route'])
        body=run['question']
        episode='thread:'+str(run['thread'])
        source=f'日常交流 #{rid}'
        origin=f'chat:{rid}'
        label='日常交流与目录探索'
    else:
        key=scope(run)
        body=run['question']
        origin=f'request:{rid}'
        source=f'探索委托 #{rid}'
        label='目录组合 · '+' / '.join(run['labels'])
    if not safe(body):
        run['warnings'].append('内容可能含敏感信息，跳过持续学习。')
        return
    sid=_space(db,key,label+' · '+run['route'][1])
    # Corrections can address only observations the owner actually saw in this route.
    targets=[]
    quotes=[]
    if run.get('kind')=='chat' and isinstance(corrections,list):
        for entry in corrections:
            if not isinstance(entry,dict):
                continue
            i,quote=entry.get('index'),entry.get('quote')
            ids=run.get('observation_ids',[])
            if (type(i) is int and 1<=i<=len(ids) and isinstance(quote,str) and
                    len(quote.strip())>=3 and quote in body):
                targets.append(ids[i-1])
                if quote.strip() not in quotes:
                    quotes.append(quote.strip())
    if targets:
        for oid in targets:
            suppress(db,sid,oid)
        db.execute('UPDATE learning_control SET cutoff=?',(time.time(),))
    put(db,sid,origin,episode,source,body,rid,note,'。'.join(quotes) if targets else False)
    if note is None and run.get('stalled'):
        put(db,_space(db,encode(['outcome',key]),label+' · 探索经验'),f'stall:{rid}',episode,source,
            '检索或阅读连续三轮未增加可引用证据，按已有证据结束探索。',rid)


def suppress(db,space,oid):
    db.execute("""INSERT OR IGNORE INTO h_suppressed(observation,uid)
        SELECT o.id,j.value FROM h_observations o,json_each(o.evidence) j
        WHERE o.id=? AND o.space=?""",(oid,space))


def control(lib,data):
    from .explorations import LOCAL_REQUEST
    with lib.db(True) as db:
        c=config(db)
        action=data.get('action')
        if 'enabled' in data:
            require(type(data['enabled']) is bool,'学习开关无效')
            db.execute('UPDATE learning_control SET enabled=?',(data['enabled'],))
        elif action=='reflect':
            require(enabled(db) and c['endpoint'],'尚未启用 Honcho')
            db.execute("""UPDATE h_spaces SET force=1,due=0,stage=CASE WHEN stage='idle' THEN 'dirty' ELSE stage END
                          WHERE endpoint=? AND route=?""",(c['endpoint'],c['route']))
            return dict(ok=True)
        else:
            oid=data.get('id')
            require(action in ('correct','dismiss','restore') and type(oid) is int and 0<oid<2**63,'无效的观察')
            row=db.execute("""SELECT o.* FROM h_observations o JOIN h_spaces s ON s.id=o.space
                WHERE o.id=? AND s.endpoint=? AND s.route=?""",(oid,c['endpoint'],c['route'])).fetchone()
            require(row,'观察不存在或模型已改变')
            if action=='restore':
                db.execute('DELETE FROM h_suppressed WHERE observation=?',(oid,))
            else:
                suppress(db,row['space'],oid)
                if action=='correct':
                    body=text(data,'body',800)
                    require(enabled(db) and safe(body) and not LOCAL_REQUEST.search(body),'请开启学习并移除敏感或仅本地内容')
                    origin='correction:'+uuid.uuid4().hex
                    require(put(db,row['space'],origin,origin,'本人更正',body,priority=True),'纠正内容禁止学习。')
        db.execute('UPDATE learning_control SET cutoff=?',(time.time(),))
    return dict(ok=True)


def _rows(db,keys=None):
    sql="""SELECT o.*,s.scope,s.display FROM h_observations o
           JOIN h_spaces s ON s.id=o.space JOIN h_config c ON c.endpoint=s.endpoint AND c.route=s.route"""
    if keys:
        sql+=' WHERE s.scope IN ('+','.join('?' for _ in keys)+')'
    muted={r[0] for r in db.execute('SELECT uid FROM h_suppressed')}
    on=enabled(db)
    for row in db.execute(sql+' ORDER BY direct DESC,updated DESC,id DESC',keys or []):
        refs=json.loads(row['evidence'])
        events=db.execute("""SELECT * FROM h_events WHERE space=? AND uid IN
            (SELECT value FROM json_each(?)) ORDER BY id DESC""",(row['space'],row['evidence'])).fetchall()
        if not events or len(events)!=len(refs):
            continue
        status='dismissed' if muted.intersection(refs) else row['status'] if on else 'paused'
        k=json.loads(row['scope'])
        kind='工作经验' if k[0]=='outcome' or k[-1]=='outcome' else 'Honcho'
        yield dict(id=row['id'],kind='本人更正' if row['direct'] else kind,label=row['body'],
                   scope=row['display'],status=status,count=len({e['episode'] for e in events}),
                   examples=[dict(source=e['source'],quote=e['body'],updated=e['created']) for e in events[:4]],
                   updated=row['updated'],reason=row['reason']),row['scope'],events


def state(db):
    cfg=config(db)
    spaces=db.execute('SELECT * FROM h_spaces WHERE endpoint=? AND route=?',
                      (cfg['endpoint'],cfg['route'])).fetchall()
    cleanup=db.execute('SELECT endpoint,error FROM h_cleanup').fetchall()
    errors=[s['error'] for s in spaces if s['error']]+[s['error'] for s in cleanup if s['error']]
    if any(s['endpoint']!=cfg['endpoint'] for s in cleanup):
        errors.append('原 Honcho 地址尚有待清理数据，请恢复原配置后完成清理。')
    return dict(enabled=enabled(db),items=[item for item,_,_ in _rows(db)],
                engine='honcho' if cfg['endpoint'] else 'offline',endpoint=cfg['endpoint'] or '',
                error=cfg['problem'] or ' '.join(dict.fromkeys(errors)),cleanup=len(cleanup),
                pending=sum(s['stage']!='idle' for s in spaces),
                reflecting=any(s['stage']=='dreaming' for s in spaces),
                last_sync=max((s['synced'] for s in spaces if s['synced']),default=None))


def _select(db,keys,question):
    def pairs(s):
        return set(zip(s.lower(),s.lower()[1:]))
    wanted=pairs(question)
    def rank(group):
        item,key,events=group
        return (item['kind']=='本人更正',len(wanted & pairs(item['label'])),max(e['id'] for e in events))
    size=0
    for group in sorted(_rows(db,keys),key=rank,reverse=True):
        item=group[0]
        if item['status']=='active' and size+len(item['label'])<=3600:
            size+=len(item['label'])
            yield group


def recall(db,run):
    from .chief_memory import scope
    if (not run.get('learn') or not enabled(db) or config(db)['route']!=encode(run['route'])
            or run.get('started',0)<db.execute('SELECT cutoff FROM learning_control').fetchone()[0]):
        return []
    keys=[daily(run['route'])]
    if run.get('kind')!='chat':
        exact=scope(run)
        keys+=[exact,encode(['outcome',exact])]+[scope(run,s) for s in run['sources']]
    latest=run['dialogue'][-1]['answer'] if run.get('dialogue') else run['question']
    result=[]
    run['observation_ids']=[]
    for item,key,events in _select(db,keys,latest):
        db.executemany('INSERT OR IGNORE INTO chief_context VALUES(?,?)',
                       ((run['id'],e['note']) for e in events if e['note']))
        k=json.loads(key)
        prefix=f"仅目录 {run['sources'].index(k[1])+1} · " if k[0]=='project' else ''
        if k[0]=='outcome':
            prefix='探索经验 · '
        result.append(prefix+item['label'])
        run['observation_ids'].append(item['id'])
    return result


def board_event(journal,gid,*,trials=None):
    from .knowledge import Library
    from .retrieval import SPEC
    try:
        g=journal.goal(gid)
        mode=g['mode']
        key=board_scope(journal,mode,'owner' if trials is None else 'outcome')
        origin='goal:'+gid
        with Library(journal.home).db(True) as db:
            if not enabled(db) or not config(db)['endpoint']:
                return
            sid=_space(db,key,'工作 · '+mode+(' · 委托' if trials is None else ' · 实验经验'))
            if trials is None:
                put(db,sid,origin,origin,g['identifier'],g['goal'])
                return
            dev=[r for r in trials if r['split']=='dev']
            if not dev:
                return
            base=dev[0]
            for trial in dev[1:]:
                if trial['total']!=base['total']:
                    continue
                changes=[f"{k} {base['params'][k]}→{trial['params'][k]}" for k,allowed in SPEC['space'].items()
                         if trial['params'][k]!=base['params'][k] and trial['params'][k] in allowed and base['params'][k] in allowed]
                body=f"开发集命中 {trial['hits']}/{trial['total']}，基线 {base['hits']}/{base['total']}。"+'、'.join(changes)
                put(db,sid,origin+':'+str(trial['round']),origin,g['identifier'],body)
    except Exception as exc:
        logging.warning('Skipped work observation (%s)',type(exc).__name__)


def board_rule(journal,rid,rule=None,scope=None):
    from .knowledge import Library
    try:
        origin=encode(['rule',journal.cfg['company'],journal.cfg['project'],rid])
        with Library(journal.home).db(True) as db:
            if rule is None:
                db.execute('DELETE FROM h_events WHERE origin=?',(origin,))
            elif enabled(db) and config(db)['endpoint']:
                for mode in (['research','study'] if scope=='all' else [scope]):
                    if any(r['id']==rid for r in journal.rules(mode)):
                        put(db,_space(db,board_scope(journal,mode),'工作 · '+mode+' · 委托'),
                            origin,origin,f'本人工作纠偏 #{rid}',rule)
    except Exception as exc:
        logging.warning('Skipped feedback sync (%s)',type(exc).__name__)


def board_hints(journal,goal):
    from .knowledge import Library
    try:
        keys=[board_scope(journal,goal['mode'],ch) for ch in ('owner','outcome')]
        with Library(journal.home).db() as db:
            return [('开发集经验（非用户偏好） · ' if key==keys[1] else '')+item['label']
                    for item,key,_ in _select(db,keys,goal['goal'])]
    except Exception as exc:
        logging.warning('Skipped work recall (%s)',type(exc).__name__)
        return []
