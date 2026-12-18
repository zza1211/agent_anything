"""User-authored facts scoped by source identities and approved provider, never by a model guess."""
import json
import time
from .knowledge import number, snapshot
from .state import encode,require

SCHEMA = """
CREATE TABLE IF NOT EXISTS chief_notes(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 run INTEGER NOT NULL REFERENCES investigations ON DELETE CASCADE,
 scope TEXT NOT NULL, labels TEXT NOT NULL, question TEXT NOT NULL,
 body TEXT NOT NULL, updated REAL NOT NULL);
CREATE INDEX IF NOT EXISTS notes_scope ON chief_notes(scope,id);
CREATE TABLE IF NOT EXISTS chief_context(
 run INTEGER REFERENCES investigations ON DELETE CASCADE,
 note INTEGER REFERENCES chief_notes ON DELETE CASCADE,
 PRIMARY KEY(run,note));
CREATE INDEX IF NOT EXISTS chief_context_note ON chief_context(note,run);
CREATE INDEX IF NOT EXISTS chief_notes_run ON chief_notes(run,id);
CREATE TABLE IF NOT EXISTS chief_note_review(
 note INTEGER PRIMARY KEY REFERENCES chief_notes ON DELETE CASCADE,
 state TEXT NOT NULL CHECK(state IN ('held','independent')));
"""


def scope(run,source=None):
    # Existing notes retain their exact-set key. Project sharing always requires explicit consent.
    if source is None:
        return encode([sorted(run['sources']),run['route']])
    require(number(source) in run['sources'],'只能选择本次已授权的项目。')
    return encode(['project',source,run['route']])


def remember(db,run,question,answer,source=None):
    key = scope(run,source)
    labels = run['labels'] if source is None else [run['labels'][run['sources'].index(source)]]
    # A generated question can quote a private turn, a different directory or another note.
    if source is not None or run.get('dialogue') or run.get('memory_ids'):
        question = '本人补充'
    return db.execute("""INSERT INTO chief_notes(run,scope,labels,question,body,updated)
                         VALUES(?,?,?,?,?,?)""",
                      (run['id'],key,encode(labels),question,answer,time.time())).lastrowid


def entries(db):
    result = []
    for row in db.execute("""SELECT n.*,h.note AS held FROM chief_notes n
                             LEFT JOIN chief_note_review h ON h.note=n.id AND h.state='held' ORDER BY n.id DESC"""):
        key = json.loads(row['scope'])
        result.append(dict(id=row['id'],run=row['run'],body=row['body'],updated=row['updated'],
                           labels=json.loads(row['labels']),project=key[0]=='project',target=key[-1],
                           held=row['held'] is not None))
    return result


def context(db,run):
    """Rebuild on every turn in chronological order, with explicit precedence for the latest correction."""
    keys = [scope(run)]+[scope(run,sid) for sid in run['sources']]
    marks = ','.join('?' for _ in keys)
    notes = db.execute(f"""SELECT n.id,n.scope,n.question,n.body,n.run,i.body AS original FROM chief_notes n
                           JOIN investigations i ON i.id=n.run WHERE n.scope IN ({marks})
                           AND NOT EXISTS(SELECT 1 FROM chief_note_review WHERE note=n.id AND state='held')
                           ORDER BY n.id DESC LIMIT 21""",keys).fetchall()
    if len(notes)>20:
        run['warnings'].append('本轮只带入最近 20 条本人补充。')
    rows = list(reversed(notes[:20]))
    db.executemany('INSERT OR IGNORE INTO chief_context VALUES(?,?)',((run['id'],r['id']) for r in rows))
    run['memory_ids'] = [r['id'] for r in rows]
    result = []
    for row in rows:
        key = json.loads(row['scope'])
        if key[0]=='project':
            result.append(dict(project=run['sources'].index(key[1])+1,answer=row['body']))
            continue
        sources = json.loads(row['original'])['sources']
        order = [run['sources'].index(sid)+1 for sid in sources]
        result.append(dict(question=row['question'],answer=row['body'],original_directory_order=order))
    return result


def removing_source(db,sid):
    """Invalidate consumers before the source cascade deletes the notes and their provenance."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chief_notes'").fetchone():
        return
    from .explorations import get_run,store
    rows = db.execute("""SELECT n.id FROM chief_notes n JOIN investigation_sources s
                         ON s.run=n.run WHERE s.source=?""",(sid,)).fetchall()
    for row in rows:
        forget(db,row['id'],get_run,store)


def retire(db,run):
    # Invalidate derived judgments without erasing the owner's version history.
    for cid in run['saved']:
        if db.execute("""UPDATE cards SET status='stale',revision=revision+1,updated=?
                          WHERE id=? AND status IN ('pending','confirmed')""",(time.time(),cid)).rowcount:
            snapshot(db,cid)
    run['saved']=[]


def forget(db,nid,get_run,store):
    note = db.execute('SELECT run FROM chief_notes WHERE id=?',(number(nid),)).fetchone()
    require(note,'本人补充已撤回或不存在')
    # A later answer may paraphrase the old fact even if its stored question is removed.
    # Suspend dependent answers transitively. A deliberate, standalone edit starts a new chain.
    pending = [nid]
    visited = set()
    ids = {note['run']}
    while pending:
        current = pending.pop()
        if current in visited:
            continue
        visited.add(current)
        consumers = [r[0] for r in db.execute('SELECT run FROM chief_context WHERE note=?',(current,))]
        ids.update(consumers)
        for rid in consumers:
            pending.extend(r[0] for r in db.execute(
                """SELECT n.id FROM chief_notes n WHERE n.run=? AND n.id>?
                   AND NOT EXISTS(SELECT 1 FROM chief_note_review WHERE note=n.id AND state='independent')""",
                (rid,current)))
    for child in visited-{nid}:
        db.execute("UPDATE chief_notes SET question='本人补充' WHERE id=?",(child,))
        db.execute("INSERT OR IGNORE INTO chief_note_review VALUES(?,'held')",(child,))
    for rid in ids:
        run = get_run(db,rid)
        retire(db,run)
        run.pop('previous_findings',None)
        run.update(dialogue=[],findings=[],ask=None,actions=[],progress='本人补充已撤回，相关判断已失效。')
        store(db,run,'stale')
    db.execute('DELETE FROM chief_notes WHERE id=?',(nid,))
    return ids
