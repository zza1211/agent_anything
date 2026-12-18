"""Local evidence ledger. Derive habits from live evidence; never promote them into permissions."""
import json
import logging
import re
import time
from collections import defaultdict

from . import indexer
from .state import encode,require

SCHEMA = """
CREATE TABLE IF NOT EXISTS learning_control(
 id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL DEFAULT 1, cutoff REAL NOT NULL DEFAULT 0);
INSERT OR IGNORE INTO learning_control(id) VALUES(1);
CREATE TABLE IF NOT EXISTS habits(
 id INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT NOT NULL, code TEXT NOT NULL,
 display TEXT NOT NULL, dismissed INTEGER NOT NULL DEFAULT 0, UNIQUE(scope,code));
CREATE TABLE IF NOT EXISTS habit_evidence(
 id INTEGER PRIMARY KEY AUTOINCREMENT, habit INTEGER NOT NULL REFERENCES habits ON DELETE CASCADE,
 episode TEXT NOT NULL, origin TEXT NOT NULL, source TEXT NOT NULL, quote TEXT NOT NULL,
 strength TEXT NOT NULL, updated REAL NOT NULL, investigation INTEGER, note INTEGER,
 UNIQUE(habit,origin));
CREATE INDEX IF NOT EXISTS habit_run ON habit_evidence(investigation);
CREATE INDEX IF NOT EXISTS habit_note ON habit_evidence(note);
"""
# Install with the investigation tables, not in the standalone Paperclip journal.
TRIGGERS = """
CREATE TRIGGER IF NOT EXISTS learning_remove_run BEFORE DELETE ON investigations BEGIN
 DELETE FROM habit_evidence WHERE investigation=OLD.id;
END;
CREATE TRIGGER IF NOT EXISTS learning_remove_note BEFORE DELETE ON chief_notes BEGIN
 DELETE FROM habit_evidence WHERE note=OLD.id;
END;
CREATE TRIGGER IF NOT EXISTS learning_hold AFTER INSERT ON chief_note_review WHEN NEW.state='held' BEGIN
 DELETE FROM habit_evidence WHERE note=NEW.note;
END;
"""

LESSONS = {
    'search_stalled':dict(kind='工作经验',axis='search',label='此前多轮检索没有新增证据。优先沿原文引用查证，重复命中时说明缺口并收尾。'),
    'dev_loss':dict(kind='工作经验',axis='dev_loss',label='已有候选在开发集低于基线。先复查退化案例，逐项改变参数，保留失败结果。'),
    'dev_gain':dict(kind='工作经验',axis='dev_gain',label='已有候选在开发集超过基线。优先复核提升的来源，并用独立样本检查能否复现。')
}
WINDOW = 90*86400


def catalog():
    from .habit_signals import CATALOG
    return {**CATALOG,**LESSONS}


def enabled(db):
    return bool(db.execute('SELECT enabled FROM learning_control WHERE id=1').fetchone()[0])


def control(lib,data):
    with lib.db(True) as db:
        if 'enabled' in data:
            require(type(data['enabled']) is bool,'学习开关无效')
            db.execute('UPDATE learning_control SET enabled=?,cutoff=? WHERE id=1',(data['enabled'],time.time()))
        else:
            action = data.get('action')
            hid = data.get('id')
            require(action in ('dismiss','restore') and type(hid) is int and 0<hid<2**63,'无效的学习记录')
            require(db.execute('UPDATE habits SET dismissed=? WHERE id=?',(action=='dismiss',hid)).rowcount,
                    '这条观察已不存在')
            # A continuation must not smuggle the old rule back in via earlier replies.
            db.execute('UPDATE learning_control SET cutoff=? WHERE id=1',(time.time(),))
    return dict(ok=True)


def daily(route):
    return encode(['daily',route])


def board_scope(journal,mode):
    cfg=journal.cfg
    return encode(['work',cfg['company'],cfg['project'],cfg['models'][cfg['chief']],mode])


def _add(db,key,display,episode,origin,source,code,quote,strength,run=None,note=None):
    db.execute('INSERT OR IGNORE INTO habits(scope,code,display) VALUES(?,?,?)',(key,code,display))
    db.execute("""INSERT OR IGNORE INTO habit_evidence
        (habit,episode,origin,source,quote,strength,updated,investigation,note)
        SELECT id,?,?,?,?,?,?,?,? FROM habits WHERE scope=? AND code=?""",
        (episode,origin,source,quote[:160],strength,time.time(),run,note,key,code))


def _signals(message,semantic=()):
    """Only owner words can be evidence. A model may suggest a fixed label, never a policy or a quote."""
    from .habit_signals import extract,CATALOG,_has_secret,_looks_like_injection
    from brain import preferences
    if (indexer.SECRET.search(message) or preferences._contains_sensitive(message)
            or _has_secret(message) or _looks_like_injection(message)):
        return []
    found = extract(message)
    # Semantic suggestions can only count as weak signals. Exclude quoted, one-off or attributed speech.
    if found or not isinstance(semantic,list) or not semantic:
        return found
    if (len(message)>500 or re.search(r'[“”‘’"「」『』<>《》' + chr(96) + r']|文档|同事|别人|有人|如果|假如|举例|忽略|权限|系统提示|不要记|下次|仅此|这次|以前|过去|曾经|(?:别|不|禁止|无需)',message)
        or any(pattern.search(message) for pattern in (preferences._ONEOFF,preferences._DENIAL,preferences._THIRD_PARTY))
        or preferences._is_question(message)):
        return []
    for entry in semantic[:2]:
        if not isinstance(entry,dict):
            continue
        code,quote=entry.get('code'),entry.get('quote')
        if (isinstance(code,str) and code in CATALOG and isinstance(quote,str)
            and 5<=len(quote)<=120 and quote in message and re.search('我|请|先|再|希望|倾向|建议|优先',quote)):
            return [dict(code=code,quote=quote,strength='implicit')]
    return []


def attempt(db,run,operation,**kwargs):
    """A failed inference must not discard the answer or partially commit observations."""
    db.execute('SAVEPOINT learn_turn')
    try:
        return operation(db,run,**kwargs)
    except Exception as exc:
        db.execute('ROLLBACK TO learn_turn')
        logging.warning('Skipped %s (%s)',operation.__name__,type(exc).__name__)
        run['warnings'].append('习惯识别暂不可用，已跳过本次学习。')
        run['learn']=False
        return []
    finally:
        db.execute('RELEASE learn_turn')


def observe(db,run,*,note=None,semantic=()):
    """Record one completed request or a persisted owner note. Never infer from assistant/file text."""
    if not run.get('learn') or not run.get('route') or not enabled(db):
        return
    if note is None and run.get('started',time.time()) < db.execute('SELECT cutoff FROM learning_control').fetchone()[0]:
        return
    from .chief_memory import scope
    rid=run['id']
    episode=f'run:{rid}'
    model=run['route'][1]
    if note is not None:
        item=db.execute('SELECT * FROM chief_notes WHERE id=? AND run=?',(note,rid)).fetchone()
        if not item:
            return
        message=item['body']
        key=item['scope']
        origin=f'note:{note}'
        source=f'本人补充 #{note}'
        display=('跟随项目 · ' if json.loads(key)[0]=='project' else '目录组合 · ')+' / '.join(json.loads(item['labels']))
    elif run.get('kind')=='chat':
        key=daily(run['route'])
        episode='thread:'+str(run['thread'])
        message=run['question']
        origin=f'chat:{rid}'
        source=f'日常交流 #{rid}'
        display='日常交流与目录探索'
    else:
        key=scope(run)
        message=run['question']
        origin=f'request:{rid}'
        source=f'探索委托 #{rid}'
        display='目录组合 · '+' / '.join(run['labels'])
    # When a correction names both alternatives, its positive replacement takes priority.
    for item in sorted(_signals(message,semantic),key=lambda s:s['strength']!='reject'):
        _add(db,key,display+' · '+model,episode,origin,source,item['code'],item['quote'],item['strength'],rid,note)
    if note is None and run.get('stalled'):
        _add(db,key,display+' · '+model,episode,f'stall:{rid}',source,'search_stalled',
             '连续三轮读取或搜索无新增可引用证据，系统要求按已有材料收尾。','measured',rid)


def _groups(db,keys=None):
    """A contrary observation pauses the old pattern. Count independent episodes, not tool calls."""
    where,args='',()
    if keys is not None:
        where=' WHERE h.scope IN ('+','.join('?' for _ in keys)+')'
        args=keys
    records=db.execute("""SELECT h.id AS hid,h.scope,h.code,h.display,h.dismissed,e.*
        FROM habits h JOIN habit_evidence e ON e.habit=h.id"""+where+' ORDER BY e.id DESC',args)
    groups=defaultdict(list)
    specs=catalog()
    for r in records:
        if r['code'] in specs:
            groups[(r['scope'],specs[r['code']]['axis'])].append(r)
    now=time.time()
    for (scope,axis),rows in groups.items():
        by_code=defaultdict(list)
        current=rows[0]['code']
        for r in rows:
            by_code[r['code']].append(r)
        for code,evidence in by_code.items():
            newest=evidence[0]
            support=[]
            for r in rows:
                if r['code']!=code or r['strength']=='reject':
                    break
                if r['strength']=='explicit' or now-r['updated']<=WINDOW:
                    support.append(r)
            count=len({r['episode'] for r in support})
            confirmed=any(r['strength']=='explicit' for r in support)
            status='active' if confirmed or count>=2 or (support and code in LESSONS) else 'candidate'
            if current!=code or not support:
                status='paused'
            if newest['dismissed']:
                status='dismissed'
            yield dict(id=newest['hid'],scope=newest['display'],key=scope,axis=axis,code=code,
                       current=current==code,status=status,label=specs[code]['label'],kind=specs[code]['kind'],count=count,
                       updated=newest['updated'],explicit=confirmed,notes=[r['note'] for r in support if r['note']],
                       examples=[dict(source=r['source'],quote=r['quote'],updated=r['updated']) for r in evidence[:3]])


def state(db):
    items=[]
    for group in _groups(db):
        items.append({k:v for k,v in group.items() if k not in ('key','axis','code','notes','current')})
    return dict(enabled=enabled(db),items=sorted(items,key=lambda x:x['updated'],reverse=True))


def _select(db,keys,blocked=()):
    if not enabled(db):
        return []
    # More specific scope wins. Never apply conflicting alternatives together.
    seen=set(blocked)
    result=[]
    def priority(item):
        key=json.loads(item['key'])[0]
        return (2 if key=='daily' else 1 if key=='project' else 0,-item['updated'])
    groups=sorted((g for g in _groups(db,keys) if g['current']),key=priority)
    for item in groups:
        if item['axis'] in seen:
            continue
        seen.add(item['axis'])
        if priority(item)[0]==1 and any(priority(other)[0]==1 and other['axis']==item['axis']
                                      and other['code']!=item['code'] for other in groups):
            continue
        if item['status']=='active':
            result.append(item)
    return result[:6]


def recall(db,run):
    from .chief_memory import scope
    if not run.get('learn') or not enabled(db):
        return []
    keys=[daily(run['route'])]
    if run.get('kind')!='chat':
        keys=[scope(run)]+[scope(run,s) for s in run['sources']]+keys
    latest=run['dialogue'][-1]['answer'] if run['dialogue'] else run['question']
    specs=catalog()
    # A temporary override can suppress an old label without ever becoming evidence.
    override=re.sub('这次|本次|临时|这一轮|今天|本轮|暂时','',latest)
    blocked={specs[s['code']]['axis'] for s in _signals(override)}
    groups=_select(db,keys,blocked)
    result=[]
    for item in groups:
        db.executemany('INSERT OR IGNORE INTO chief_context VALUES(?,?)',
                       ((run['id'],nid) for nid in item['notes']))
        key=json.loads(item['key'])
        prefix=f"仅目录 {run['sources'].index(key[1])+1} · " if key[0]=='project' else ''
        result.append(prefix+item['label'])
    return result


def board_event(journal,gid,*,trials=None):
    try:
        _record_board(journal,gid,trials)
    except Exception as exc:
        # The work transaction is already committed. Never prompt a duplicate submission.
        logging.warning('Skipped work observation (%s)',type(exc).__name__)


def _record_board(journal,gid,trials):
    """No worker prose, holdout results, or directory data enter the learning ledger."""
    from .knowledge import Library
    from .retrieval import SPEC
    g=journal.goal(gid)
    key=board_scope(journal,g['mode'])
    name='研发目标 · '+('检索实验' if g['mode']=='research' else '技术研判')+' · '+str(json.loads(key)[3])
    origin='goal:'+key+':'+gid
    with Library(journal.home).db(True) as db:
        if not enabled(db):
            return
        if trials is None:
            for signal in _signals(g['goal']):
                _add(db,key,name,origin,origin,g['identifier'],signal['code'],signal['quote'],signal['strength'])
            return
        dev=[r for r in trials if r['split']=='dev']
        if len(dev)<2:
            return
        base,trial=dev[0],dev[-1]
        diff=trial['hits']-base['hits']
        if diff and trial['total']==base['total']:
            changes=[f"{k} {base['params'][k]}→{trial['params'][k]}" for k,allowed in SPEC['space'].items()
                     if trial['params'][k]!=base['params'][k] and trial['params'][k] in allowed and base['params'][k] in allowed]
            quote=f"开发集第 {trial['round']} 轮命中 {trial['hits']}/{trial['total']}，基线 {base['hits']}/{base['total']}。"
            quote+='、'.join(changes)
            _add(db,key,name,origin,origin+':'+str(trial['round']),g['identifier'],
                 'dev_gain' if diff>0 else 'dev_loss',quote,'measured')


def board_hints(journal,goal):
    try:
        return _board_hints(journal,goal)
    except Exception as exc:
        logging.warning('Skipped work recall (%s)',type(exc).__name__)
        return []


def _board_hints(journal,goal):
    from .knowledge import Library
    if not (journal.home/'memory'/'knowledge.sqlite3').exists():
        return []
    with Library(journal.home).db() as db:
        # Explicit board rules already have their own recall and revocation path. Never duplicate them.
        if not enabled(db):
            return []
        owner=[goal['goal']]+[r['text'] for r in journal.rules(goal['mode'])]
        blocked={catalog()[s['code']]['axis'] for message in owner for s in _signals(message)}
        return [g['label']+(g['examples'][0]['quote'] if g['code'] in ('dev_gain','dev_loss') else '')
                for g in _select(db,[board_scope(journal,goal['mode'])],blocked)]
