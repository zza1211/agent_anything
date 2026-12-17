"""Read-only, bounded exploration over authorized, already-indexed directories.

``Explorer`` is a thin query layer on top of :class:`director.knowledge.Library`.
It never scans files, reads source files, calls a model, uses the network, or
writes to SQLite.  Every call reads inside one Library transaction, and every
result row has the same eight columns as ``Library.search``.
"""
from collections import deque
from pathlib import Path
import time

from .indexer import ANCHOR
from .knowledge import JOIN, number
from .state import require

FIRST_LIMIT = 16
FIRST_SOURCES = 8
LOOKUP_LIMIT = 8
AROUND_LIMIT = 7
AROUND_BEFORE = 3
MAX_SOURCES = 64
QUERY_LIMIT = 180
TERM_LIMIT = 8


def _marks(count):
    return ','.join('?' * count)


class Explorer:
    """Explore only the indexed directories authorized at construction time.

    ``source_ids`` is validated, copied, and frozen.  Removing a directory or
    adding a new one later never expands this explorer's access: unavailable
    directories simply disappear from collective results, and references to
    anything outside the frozen set raise ``ValueError`` without returning
    any row.  Bad types, empty queries, and missing ids raise ``ValueError``;
    an ordinary search with no match returns ``[]``.
    """

    def __init__(self, lib, source_ids):
        require(isinstance(source_ids, list) and 1 <= len(source_ids) <= MAX_SOURCES,
                '请提供 1 至 64 个已授权目录')
        ids = [number(sid) for sid in source_ids]
        require(len(set(ids)) == len(ids), '授权目录不能重复')
        with lib.db() as db:
            found = {row[0] for row in db.execute(
                'SELECT id FROM sources WHERE id IN (%s)' % _marks(len(ids)), ids)}
        require(found == set(ids), '授权目录不存在或已移除')
        self.lib = lib
        self.source_ids = tuple(sorted(ids))

    def first(self):
        """Return up to 16 initial excerpts covering at most 8 directories.

        All authorized directories with readable evidence are represented
        first (the 8 most recently changed ones when there are more than 8).
        Within a directory, files are preferred over repeated excerpts from
        one file, and those representatives rotate through background
        documents (README/roadmap-like anchors), recent files, and other
        high-signal files.  Only after every distinct file has been shown
        does the budget go to extra fragments.
        """
        now = time.time()
        marks = _marks(len(self.source_ids))
        with self.lib.db() as db:
            newest = {
                row['source']: row['newest'] or 0 for row in db.execute(
                    "SELECT f.source,MAX(f.stamp) AS newest FROM files f "
                    "JOIN sources s ON s.id=f.source WHERE s.error='' AND f.source IN (%s) "
                    "AND EXISTS(SELECT 1 FROM evidence e WHERE e.file=f.id) GROUP BY f.source" % marks,
                    self.source_ids)}
            chosen = sorted(newest, key=lambda sid: (-newest[sid], sid))[:FIRST_SOURCES]
            if not chosen:
                return []
            plans = {sid: [] for sid in chosen}
            for row in db.execute(
                    "SELECT e.id,e.file,e.weight,f.name,f.stamp,f.kind,f.source,s.label,s.days "
                    "FROM files f JOIN sources s ON s.id=f.source "
                    "JOIN evidence e ON e.id=(SELECT id FROM evidence WHERE file=f.id "
                    "ORDER BY weight DESC,id LIMIT 1) "
                    "WHERE s.error='' AND f.source IN (%s)" % _marks(len(chosen)), chosen):
                plans[row['source']].append(dict(row))
            for sid in chosen:
                plans[sid] = self._first_plan(plans[sid], now)

            picks = []
            while len(picks) < FIRST_LIMIT:  # one distinct-file representative at a time
                progressed = False
                for sid in chosen:
                    if plans[sid]:
                        picks.append(plans[sid].pop(0))
                        progressed = True
                        if len(picks) >= FIRST_LIMIT:
                            break
                if not progressed:
                    break
            if not picks:
                return []
            if len(picks) < FIRST_LIMIT:
                # Every distinct file is already represented.  Spend the
                # remaining budget on extra fragments, rotating across files.
                file_rows = list(picks)
                extras = {}
                for row in file_rows:
                    extras[row['file']] = [dict(more) for more in db.execute(
                        "SELECT e.id,e.weight FROM evidence e "
                        "WHERE e.file=? AND e.id<>? ORDER BY e.weight DESC,e.id LIMIT ?",
                        (row['file'], row['id'], FIRST_LIMIT))]
                depth = 0
                while len(picks) < FIRST_LIMIT and depth < FIRST_LIMIT:
                    progressed = False
                    for row in file_rows:
                        more = extras[row['file']]
                        if depth < len(more):
                            picks.append(more[depth])
                            progressed = True
                            if len(picks) >= FIRST_LIMIT:
                                break
                    if not progressed:
                        break
                    depth += 1
            ids = [row['id'] for row in picks]
            rows = db.execute(JOIN + "WHERE e.id IN (%s) AND s.error=''" % _marks(len(ids)),
                              ids).fetchall()
            order = {eid: index for index, eid in enumerate(ids)}
            return [dict(row) for row in sorted(rows, key=lambda row: order[row['id']])]

    @staticmethod
    def _first_plan(reps, now):
        """Order one directory's file representatives by rotating three pools."""
        groups = ([], [], [])
        for rep in reps:
            stamp = rep['stamp'] or 0
            days = rep['days'] if rep['days'] else 30
            if rep['kind'] == 'doc' and ANCHOR.search(Path(rep['name']).name):
                bucket = 0  # background document, even when it is old
            elif stamp >= now - days * 86400:
                bucket = 1  # changed inside this directory's retention window
            else:
                bucket = 2  # other (usually older, high-signal) material
            groups[bucket].append(rep)
        groups[0].sort(key=lambda row: (-row['weight'], -(row['stamp'] or 0), row['id']))
        groups[1].sort(key=lambda row: (-(row['stamp'] or 0), -row['weight'], row['id']))
        groups[2].sort(key=lambda row: (-row['weight'], -(row['stamp'] or 0), row['id']))
        buckets = [deque(group) for group in groups]
        ordered = []
        while any(buckets):
            for bucket in buckets:
                if bucket:
                    ordered.append(bucket.popleft())
        return ordered

    def lookup(self, query, source=None):
        """Find at most 8 excerpts matching every whitespace-separated term.

        Matching mirrors ``Library.search``: case-insensitive literal
        substring matching in the excerpt body or file name, with at most 8
        distinct terms.  ``source`` must be one of the authorized directory
        ids; ``None`` searches every authorized directory.  Results rotate
        across matching files so one large file cannot fill the budget before
        every other matching file has contributed its best excerpt.
        """
        require(isinstance(query, str) and '\x00' not in query, '检索词无效')
        require(len(query) <= QUERY_LIMIT, '检索词过长')
        terms = list(dict.fromkeys(query.lower().split()))[:TERM_LIMIT]
        require(terms, '请输入检索词')
        if source is not None:
            source = number(source)
            require(source in self.source_ids, '该目录不在授权范围')
        args = list(self.source_ids)
        inner = ("SELECT e.id,e.body,e.locator,f.name,f.stamp,f.kind,f.source,s.label,e.weight,"
                 "ROW_NUMBER() OVER (PARTITION BY e.file ORDER BY e.weight DESC,e.id) AS depth "
                 "FROM evidence e JOIN files f ON f.id=e.file JOIN sources s ON s.id=f.source "
                 "WHERE s.error='' AND f.source IN (%s)" % _marks(len(self.source_ids)))
        if source is not None:
            inner += ' AND f.source=?'
            args.append(source)
        for term in terms:
            inner += ' AND (instr(lower(e.body),?) OR instr(lower(f.name),?))'
            args.extend((term, term))
        sql = ("SELECT id,body,locator,name,stamp,kind,source,label FROM (" + inner + ") "
               "ORDER BY depth,stamp DESC,weight DESC,id LIMIT ?")
        with self.lib.db() as db:
            return [dict(row) for row in db.execute(sql, (*args, LOOKUP_LIMIT))]

    def around(self, eid):
        """Return at most 7 fragments around ``eid`` in the same file.

        The target fragment is included.  When possible there are three
        fragments before and three after it, in original file order (evidence
        ids ascend in extraction order); near either end the window shifts so
        it still holds seven fragments.  Only the target's own file is read.
        """
        eid = number(eid)
        with self.lib.db() as db:
            target = db.execute(
                "SELECT e.id,e.file,f.source,s.error FROM evidence e "
                "JOIN files f ON f.id=e.file JOIN sources s ON s.id=f.source WHERE e.id=?",
                (eid,)).fetchone()
            require(target, '片段不存在或已失效')
            require(target['source'] in self.source_ids, '该片段不在授权目录范围')
            require(not target['error'], '该目录索引不可用，请更新后重试')
            total = db.execute('SELECT COUNT(*) FROM evidence WHERE file=?',
                               (target['file'],)).fetchone()[0]
            before = db.execute('SELECT COUNT(*) FROM evidence WHERE file=? AND id<?',
                                (target['file'], eid)).fetchone()[0]
            offset = max(0, min(before - AROUND_BEFORE, total - AROUND_LIMIT))
            rows = db.execute(JOIN + "WHERE e.file=? AND s.error='' ORDER BY e.id LIMIT ? OFFSET ?",
                              (target['file'], AROUND_LIMIT, offset)).fetchall()
            return [dict(row) for row in rows]
