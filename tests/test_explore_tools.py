"""Agent-facing unit tests for the read-only ``Explorer``.

All fixtures are synthetic rows seeded directly into a temporary Library
database.  Nothing scans a real working directory; no test opens a network
connection, uses credentials, or touches git.
"""
from collections import Counter
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from director.explore_tools import (
    AROUND_LIMIT,
    FIRST_LIMIT,
    FIRST_SOURCES,
    LOOKUP_LIMIT,
    Explorer,
)
from director.knowledge import Library

FIELDS = {'id', 'body', 'locator', 'name', 'stamp', 'kind', 'source', 'label'}
TABLES = ('sources', 'files', 'evidence', 'cards', 'refs', 'basis', 'attachments',
          'grants', 'parents', 'origins', 'changes')


class ExplorerCase(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.home = Path(tmp) / 'home'
        self.lib = Library(self.home)
        self.now = time.time()
        self._serial = 0

    def source(self, label, days=30, error=''):
        """Seed one synthetic directory without touching the filesystem."""
        self._serial += 1
        with self.lib.db(True) as db:
            return db.execute(
                'INSERT INTO sources(label,root,identity,days,excludes,use_git,automatic,error) '
                'VALUES(?,?,?,?,?,?,?,?)',
                (label, str(self.home.parent / ('synthetic-%d' % self._serial)), 'synthetic',
                 days, '[]', 0, 0, error)).lastrowid

    def file(self, source, name, stamp, bodies, kind='doc', weights=None):
        """Seed an ordered synthetic file; return its evidence ids in file order."""
        if isinstance(bodies, str):
            bodies = [bodies]
        if weights is None:
            weights = [1] * len(bodies)
        self.assertEqual(len(weights), len(bodies))
        with self.lib.db(True) as db:
            fid = db.execute(
                'INSERT INTO files(source,name,stamp,sha,size,kind) VALUES(?,?,?,?,?,?)',
                (source, name, stamp, '0' * 64, sum(len(body) for body in bodies), kind)).lastrowid
            return [db.execute(
                'INSERT INTO evidence(file,locator,body,weight) VALUES(?,?,?,?)',
                (fid, 'L%d' % (index + 1), body, weights[index])).lastrowid
                for index, body in enumerate(bodies)]

    def snapshot(self):
        with self.lib.db() as db:
            return {table: [tuple(row) for row in db.execute('SELECT * FROM ' + table)]
                    for table in TABLES}

    @staticmethod
    def ids(rows):
        return [row['id'] for row in rows]


class ContractTests(ExplorerCase):
    def test_all_methods_return_exactly_library_search_rows(self):
        sid = self.source('项目甲')
        eids = self.file(sid, 'README.md', self.now - 86400,
                         ['背景 alpha 一', '背景 alpha 二'], weights=[5, 1])
        ex = Explorer(self.lib, [sid])
        expected = {row['id']: row for row in self.lib.search('', sid=sid)}
        results = [ex.first(), ex.lookup('alpha'), ex.around(eids[0])]
        for rows in results:
            self.assertTrue(rows)
            for row in rows:
                self.assertIs(type(row), dict)
                self.assertEqual(set(row), FIELDS)
                self.assertEqual(row, expected[row['id']])
                self.assertIs(type(row['id']), int)
                self.assertIs(type(row['source']), int)
                self.assertIs(type(row['stamp']), float)
                for key in ('body', 'locator', 'name', 'kind', 'label'):
                    self.assertIs(type(row[key]), str)
        self.assertEqual(self.ids(results[0]), eids)
        self.assertEqual(set(self.ids(results[1])), set(eids))
        self.assertEqual(self.ids(results[2]), eids)


class FirstTests(ExplorerCase):
    def test_first_covers_every_directory_with_distinct_files(self):
        sources = []
        for label in ('甲', '乙', '丙'):
            sid = self.source(label)
            for index in range(6):
                self.file(sid, '%s-%d.md' % (label, index), self.now - (index + 1) * 3600,
                          ['%s 文档 %d 的进展' % (label, index)])
            sources.append(sid)
        ex = Explorer(self.lib, sources)
        rows = ex.first()
        self.assertEqual(len(rows), FIRST_LIMIT)
        self.assertEqual({row['source'] for row in rows}, set(sources))
        self.assertEqual({row['source'] for row in rows[:3]}, set(sources))
        self.assertEqual(len({(row['source'], row['name']) for row in rows}), len(rows))
        self.assertEqual(len({row['id'] for row in rows}), len(rows))
        self.assertEqual(rows, ex.first())

    def test_first_prefers_distinct_files_then_rotates_extra_fragments(self):
        small = self.source('小目录')
        many = self.source('多文件目录')
        only = self.file(small, 'only.md', self.now - 5, ['小目录唯一文档'])[0]
        for index in range(20):
            self.file(many, 'many-%02d.md' % index, self.now - index * 60,
                      ['多文件目录第 %d 份' % index])
        rows = Explorer(self.lib, [small, many]).first()
        self.assertEqual(len(rows), FIRST_LIMIT)
        self.assertEqual(len({(row['source'], row['name']) for row in rows}), 16)
        self.assertIn(only, self.ids(rows))
        self.assertEqual(sum(row['source'] == small for row in rows), 1)

        single = self.source('单文件目录')
        eids = self.file(single, 'long.md', self.now,
                         ['长文片段 %02d' % index for index in range(30)])
        rows = Explorer(self.lib, [single]).first()
        self.assertEqual(len(rows), FIRST_LIMIT)
        self.assertEqual(self.ids(rows), eids[:16])

    def test_first_rotates_extra_fragments_across_files(self):
        sid = self.source('甲')
        a = self.file(sid, 'a.md', self.now, ['a %d' % index for index in range(10)])
        b = self.file(sid, 'b.md', self.now - 1, ['b %d' % index for index in range(10)])
        rows = Explorer(self.lib, [sid]).first()
        self.assertEqual(self.ids(rows[:2]), [a[0], b[0]])
        self.assertEqual(self.ids(rows[2:8]),
                         [a[1], b[1], a[2], b[2], a[3], b[3]])

    def test_first_balances_old_background_documents_with_recent_changes(self):
        sources = []
        for index in range(4):
            sid = self.source('目录%d' % index)
            self.file(sid, 'README.md', self.now - 90 * 86400,
                      ['长期目标与背景 %d' % index], weights=[9])
            self.file(sid, 'notes.md', self.now - 120,
                      ['刚刚修改的进展 %d' % index], weights=[1])
            self.file(sid, 'old.md', self.now - 60 * 86400,
                      ['更早的判断 %d' % index], weights=[7])
            sources.append(sid)
        rows = Explorer(self.lib, sources).first()
        self.assertEqual(len(rows), 12)
        self.assertEqual([row['source'] for row in rows[:4]], sources)
        self.assertEqual([row['name'] for row in rows[:4]], ['README.md'] * 4)
        self.assertEqual([row['name'] for row in rows[4:8]], ['notes.md'] * 4)
        self.assertEqual([row['name'] for row in rows[8:12]], ['old.md'] * 4)
        self.assertEqual({row['source'] for row in rows}, set(sources))

    def test_first_prefers_recent_git_commits_and_uses_retention_window(self):
        repo = self.source('仓库', days=2)
        self.file(repo, 'README.md', self.now - 200 * 86400, ['很久以前的目标'], weights=[5])
        self.file(repo, 'Git@oldcommit', self.now - 3 * 86400, ['窗口外的改动'],
                  kind='git', weights=[9])
        self.file(repo, 'Git@newcommit', self.now - 60, ['窗口内的改动'],
                  kind='git', weights=[5])
        rows = Explorer(self.lib, [repo]).first()
        self.assertEqual([row['name'] for row in rows],
                         ['README.md', 'Git@newcommit', 'Git@oldcommit'])
        self.assertEqual([row['kind'] for row in rows], ['doc', 'git', 'git'])
        self.assertEqual(rows[1]['stamp'], self.now - 60)

    def test_first_caps_at_eight_directories_and_prefers_recently_changed_ones(self):
        sources = []
        for index in range(10):
            sid = self.source('目录%02d' % index)
            self.file(sid, 'first.md', self.now - (10 - index) * 86400, ['较早 %d' % index])
            self.file(sid, 'second.md', self.now - (10 - index) * 86400 - 60,
                      ['更早 %d' % index])
            sources.append(sid)
        rows = Explorer(self.lib, sources).first()
        self.assertEqual(len(rows), FIRST_LIMIT)
        seen = []
        for row in rows:
            if row['source'] not in seen:
                seen.append(row['source'])
        self.assertEqual(len(seen), FIRST_SOURCES)
        self.assertEqual(set(seen), set(sources[2:]))
        self.assertEqual(len({row['id'] for row in rows}), len(rows))
        self.assertEqual(len({(row['source'], row['name']) for row in rows}), 16)

    def test_first_shows_every_file_before_repeating_a_large_file(self):
        sid = self.source('甲')
        big = self.file(sid, 'huge.md', self.now,
                        ['中心 %d' % index for index in range(30)], weights=[9] * 30)
        others = [self.file(sid, 'z-%d.md' % index, self.now - index * 3600,
                            ['其他 %d' % index])[0] for index in range(3)]
        rows = Explorer(self.lib, [sid]).first()
        self.assertEqual(len(rows), 16)
        self.assertEqual([row['name'] for row in rows[:4]],
                         ['huge.md', 'z-0.md', 'z-1.md', 'z-2.md'])
        self.assertEqual(set(self.ids(rows[:4])), {big[0], *others})
        self.assertTrue(all(row['name'] == 'huge.md' for row in rows[4:]))


class IndexedLibraryTests(ExplorerCase):
    def test_explorer_reads_documents_indexed_from_a_temporary_synthetic_directory(self):
        root = self.home.parent / 'project-synthetic'
        root.mkdir()
        readme = root / 'README.md'
        readme.write_text('项目目标：验证检索实验。\n\n后续计划：核对成本。', 'utf8')
        os.utime(readme, (self.now - 100 * 86400, self.now - 100 * 86400))
        notes = root / 'notes.md'
        notes.write_text('最近的进展：实验 alpha 已经完成。', 'utf8')
        os.utime(notes, (self.now - 60, self.now - 60))
        request = self.lib.preview(dict(path=str(root), days=30))
        sid = self.lib.add(request['key'])
        self.lib.start(sid, False)
        self.assertFalse(self.lib.sources()[0]['error'])
        ex = Explorer(self.lib, [sid])
        rows = ex.first()
        self.assertLessEqual(len(rows), FIRST_LIMIT)
        self.assertEqual({row['source'] for row in rows}, {sid})
        self.assertEqual(rows[0]['name'], 'README.md')
        self.assertIn('notes.md', [row['name'] for row in rows])
        found = ex.lookup('实验')
        self.assertTrue(found)
        self.assertTrue(any('实验' in row['body'] for row in found))
        target = next(row for row in rows if row['name'] == 'README.md')
        context = ex.around(target['id'])
        self.assertIn(target['id'], self.ids(context))
        self.assertLessEqual(len(context), AROUND_LIMIT)


class LookupTests(ExplorerCase):
    def test_lookup_requires_every_term_in_body_or_file_name(self):
        a = self.source('甲')
        b = self.source('乙')
        a1 = self.file(a, 'alpha.md', self.now - 10, ['alpha beta 共同出现'])[0]
        a2 = self.file(a, 'solo.md', self.now - 20, ['alpha only 单词'])[0]
        b1 = self.file(b, 'both.md', self.now - 30, ['ALPHA BETA 大写也可'])[0]
        b2 = self.file(b, 'risks.md', self.now - 40, ['正文没有关键词'])[0]
        ex = Explorer(self.lib, [a, b])
        self.assertEqual(set(self.ids(ex.lookup('alpha beta'))), {a1, b1})
        self.assertEqual(set(self.ids(ex.lookup('  ALPHA\tbeta  '))), {a1, b1})
        self.assertEqual(self.ids(ex.lookup('alpha', source=a)), [a1, a2])
        self.assertEqual(set(self.ids(ex.lookup('risks'))), {b2})
        self.assertEqual(ex.lookup('greek'), [])
        self.assertEqual(self.ids(ex.lookup('alpha beta', source=b)), [b1])

    def test_lookup_diversifies_matches_instead_of_letting_one_file_flood(self):
        sid = self.source('甲')
        self.file(sid, 'huge.md', self.now, ['noise signal 大文件'] * 20, weights=[9] * 20)
        for index in range(3):
            self.file(sid, 'small-%d.md' % index, self.now - (index + 1) * 60,
                      ['signal 小文件 %d 甲' % index, 'signal 小文件 %d 乙' % index])
        ex = Explorer(self.lib, [sid])
        self.assertEqual({row['name'] for row in self.lib.search('signal')[:8]}, {'huge.md'})
        rows = ex.lookup('signal')
        self.assertEqual(len(rows), LOOKUP_LIMIT)
        counts = Counter(row['name'] for row in rows)
        self.assertEqual(counts, Counter({'huge.md': 2, 'small-0.md': 2,
                                         'small-1.md': 2, 'small-2.md': 2}))
        self.assertEqual(len({row['name'] for row in rows[:4]}), 4)

    def test_lookup_caps_at_eight_rows_and_fills_all_slots_when_few_files_match(self):
        many = self.source('多文件')
        for index in range(12):
            self.file(many, 'm-%02d.md' % index, self.now - index * 10,
                      ['needle 文件 %d' % index])
        rows = Explorer(self.lib, [many]).lookup('needle')
        self.assertEqual(len(rows), LOOKUP_LIMIT)
        self.assertEqual({row['name'] for row in rows},
                         {'m-%02d.md' % index for index in range(8)})

        only = self.source('单文件')
        self.file(only, 'only.md', self.now,
                  ['unique 片段 %d' % index for index in range(12)])
        rows = Explorer(self.lib, [only]).lookup('unique')
        self.assertEqual(len(rows), LOOKUP_LIMIT)
        self.assertEqual({row['name'] for row in rows}, {'only.md'})
        self.assertEqual(len({row['id'] for row in rows}), LOOKUP_LIMIT)

    def test_lookup_respects_the_authorized_scope_and_source_filter(self):
        a = self.source('授权目录')
        b = self.source('未授权目录')
        ea = self.file(a, 'a.md', self.now, ['shared alpha from a'])[0]
        eb = self.file(b, 'b.md', self.now, ['shared alpha from b'])[0]
        ex = Explorer(self.lib, [a])
        self.assertEqual(self.ids(ex.lookup('alpha')), [ea])
        self.assertEqual(self.ids(ex.lookup('alpha', source=None)), [ea])
        self.assertEqual(self.ids(ex.lookup('alpha', source=a)), [ea])
        with self.assertRaises(ValueError):
            ex.lookup('alpha', source=b)
        self.assertEqual(ex.lookup('from b'), [])
        self.assertEqual({row['source'] for row in ex.first()}, {a})

        both = Explorer(self.lib, [a, b])
        self.assertEqual(set(self.ids(both.lookup('alpha'))), {ea, eb})
        self.assertEqual(self.ids(both.lookup('alpha', source=b)), [eb])

    def test_lookup_treats_query_as_literal_text_not_sql(self):
        sid = self.source('甲')
        keep = self.file(sid, 'doc.md', self.now,
                         ["100% literal_match ' quoted; DROP TABLE evidence; --"])[0]
        ex = Explorer(self.lib, [sid])
        for query in ("' OR 1=1 --", "doc.md' --", '100% OR 1=1', '%_%',
                      '"; DELETE FROM evidence; --'):
            with self.subTest(query=query):
                self.assertEqual(ex.lookup(query), [])
        self.assertEqual(self.ids(ex.lookup('100%')), [keep])
        self.assertEqual(self.ids(ex.lookup('literal_match')), [keep])
        self.assertEqual(self.ids(ex.lookup('table')), [keep])

    def test_lookup_rejects_invalid_queries_and_sources(self):
        sid = self.source('甲')
        other = self.source('乙')
        eid = self.file(sid, 'doc.md', self.now, ['secret alpha'])[0]
        self.file(other, 'private.md', self.now, ['hidden beta'])
        ex = Explorer(self.lib, [sid])
        for query in ('', '   ', '\t\n', None, 3, True, ['alpha'], {'q': 'alpha'},
                      'x' * 181, 'alpha\x00beta'):
            with self.subTest(query=query):
                with self.assertRaises(ValueError):
                    ex.lookup(query)
        for source in (True, False, 0, -1, 2 ** 63, '1', 1.0, [sid], other, 999999):
            with self.subTest(source=source):
                with self.assertRaises(ValueError):
                    ex.lookup('alpha', source=source)
        self.assertEqual(self.ids(ex.lookup('alpha')), [eid])
        self.assertEqual(ex.lookup('beta'), [])


class AroundTests(ExplorerCase):
    def test_around_centers_and_clamps_a_seven_fragment_window(self):
        sid = self.source('甲')
        other = self.file(sid, 'other.md', self.now - 1, ['其他文件 alpha'])[0]
        ids = self.file(sid, 'long.md', self.now,
                        ['片段 %02d alpha' % index for index in range(10)])
        ex = Explorer(self.lib, [sid])
        self.assertEqual(self.ids(ex.around(ids[5])), ids[2:9])
        self.assertEqual(self.ids(ex.around(ids[0])), ids[:7])
        self.assertEqual(self.ids(ex.around(ids[1])), ids[:7])
        self.assertEqual(self.ids(ex.around(ids[8])), ids[3:10])
        self.assertEqual(self.ids(ex.around(ids[9])), ids[3:10])
        for eid in ids:
            rows = ex.around(eid)
            self.assertLessEqual(len(rows), AROUND_LIMIT)
            self.assertIn(eid, self.ids(rows))
            self.assertTrue(all(row['name'] == 'long.md' for row in rows))
            self.assertEqual(self.ids(rows), sorted(self.ids(rows)))
        self.assertNotIn(other, self.ids(ex.around(ids[5])))

    def test_around_handles_short_files_and_git_fragments(self):
        sid = self.source('甲')
        seven = self.file(sid, 'seven.md', self.now, ['七 %d' % index for index in range(7)])
        two = self.file(sid, 'two.md', self.now, ['二 0', '二 1'])
        one = self.file(sid, 'Git@abc123', self.now, ['一条提交'], kind='git')
        ex = Explorer(self.lib, [sid])
        self.assertEqual(self.ids(ex.around(seven[3])), seven)
        self.assertEqual(self.ids(ex.around(two[0])), two)
        self.assertEqual(self.ids(ex.around(one[0])), one)
        self.assertEqual(ex.around(one[0])[0]['kind'], 'git')
        self.assertEqual(set(ex.around(one[0])[0]), FIELDS)

    def test_around_rejects_invalid_missing_and_unauthorized_fragments(self):
        a = self.source('甲')
        b = self.source('乙')
        eid = self.file(a, 'a.md', self.now, ['甲 alpha'])[0]
        foreign = self.file(b, 'private.md', self.now, ['乙机密文本'])[0]
        ex = Explorer(self.lib, [a])
        for bad in (0, -1, True, False, 1.0, '1', None, [eid], {}, 2 ** 63):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    ex.around(bad)
        with self.assertRaises(ValueError) as caught:
            ex.around(foreign)
        self.assertNotIn('机密', str(caught.exception))
        self.assertNotIn('private.md', str(caught.exception))
        with self.assertRaises(ValueError):
            ex.around(999999)
        self.assertEqual(self.ids(Explorer(self.lib, [a, b]).around(foreign)), [foreign])


class LifecycleTests(ExplorerCase):
    def test_removed_directory_disappears_immediately_from_an_existing_explorer(self):
        a = self.source('甲')
        b = self.source('乙')
        eid_a = self.file(a, 'a.md', self.now, ['shared alpha from a'])[0]
        foreign = self.file(b, 'b.md', self.now, ['shared alpha from b'])[0]
        ex = Explorer(self.lib, [a, b])
        self.assertEqual({row['source'] for row in ex.lookup('alpha')}, {a, b})
        self.lib.remove(b)
        self.assertEqual({row['source'] for row in ex.first()}, {a})
        self.assertEqual({row['source'] for row in ex.lookup('alpha')}, {a})
        self.assertEqual(ex.lookup('alpha', source=b), [])
        with self.assertRaises(ValueError):
            ex.around(foreign)
        self.assertEqual(self.ids(ex.around(eid_a)), [eid_a])

        c = self.source('丙')
        eid_c = self.file(c, 'c.md', self.now, ['shared alpha from c'])[0]
        self.assertEqual({row['source'] for row in ex.lookup('alpha')}, {a})
        with self.assertRaises(ValueError):
            ex.lookup('alpha', source=c)
        self.assertTrue(all(row['source'] == a for row in ex.first()))
        self.lib.remove(a)
        self.assertEqual(ex.first(), [])
        self.assertEqual(ex.lookup('alpha'), [])
        with self.assertRaises(ValueError):
            ex.around(eid_a)
        self.assertNotIn(eid_c, [row['id'] for row in ex.first()])

    def test_unavailable_and_empty_directories_are_skipped_without_stale_data(self):
        good = self.source('可用')
        bad = self.source('出错')
        empty = self.source('空')
        e_good = self.file(good, 'good.md', self.now, ['可用 alpha'])[0]
        e_bad = self.file(bad, 'bad.md', self.now, ['出错 alpha'])[0]
        with self.lib.db(True) as db:
            db.execute("UPDATE sources SET error='更新失败' WHERE id=?", (bad,))
        ex = Explorer(self.lib, [good, bad, empty])
        self.assertEqual(self.ids(ex.first()), [e_good])
        self.assertEqual(self.ids(ex.lookup('alpha')), [e_good])
        self.assertEqual(ex.lookup('alpha', source=bad), [])
        with self.assertRaises(ValueError):
            ex.around(e_bad)
        self.assertEqual(self.ids(ex.around(e_good)), [e_good])
        with self.lib.db(True) as db:
            db.execute("UPDATE sources SET error='' WHERE id=?", (bad,))
        self.assertEqual(set(self.ids(ex.lookup('alpha'))), {e_good, e_bad})
        self.assertEqual({row['source'] for row in ex.first()}, {good, bad})

    def test_removed_or_unindexed_evidence_fails_safely(self):
        sid = self.source('甲')
        eid = self.file(sid, 'old.md', self.now, ['将被替换的旧内容'])[0]
        ex = Explorer(self.lib, [sid])
        with self.lib.db(True) as db:
            db.execute('DELETE FROM evidence WHERE id=?', (eid,))
        with self.assertRaises(ValueError):
            ex.around(eid)
        self.assertEqual(ex.lookup('旧内容'), [])
        self.assertEqual(ex.first(), [])
        new = self.file(sid, 'new.md', self.now, ['新的内容'])[0]
        self.assertEqual(self.ids(ex.lookup('新的内容')), [new])
        self.assertEqual(self.ids(ex.first()), [new])


class ConstructorTests(ExplorerCase):
    def test_constructor_validates_ids_and_freezes_authorization(self):
        a = self.source('甲')
        b = self.source('乙')
        for source_ids in (None, a, 'x', (a,), {a}, [True], [0], [-1], [2 ** 63],
                           [str(a)], [1.0], [], [a, a], [a, 999999], list(range(1, 66))):
            with self.subTest(source_ids=source_ids):
                with self.assertRaises(ValueError):
                    Explorer(self.lib, source_ids)
        self.file(a, 'a.md', self.now, ['alpha'])
        self.file(b, 'b.md', self.now, ['alpha'])
        ids = [b, a]
        ex = Explorer(self.lib, ids)
        self.assertEqual(ex.source_ids, (a, b))
        ids.append(999999)
        self.assertEqual({row['source'] for row in ex.first()}, {a, b})
        c = self.source('丙')
        self.file(c, 'c.md', self.now, ['alpha'])
        with self.assertRaises(ValueError):
            ex.lookup('alpha', source=c)
        self.assertEqual(len(ex.lookup('alpha', source=None)), 2)

    def test_calls_are_read_only_network_free_and_repeatable(self):
        a = self.source('甲')
        b = self.source('乙')
        eids = self.file(a, 'readme.md', self.now - 86400,
                         ['背景 alpha 一', '第二段 alpha 二', '第三段'], weights=[4, 2, 1])
        self.file(a, 'notes.md', self.now, ['新进展 alpha beta'], weights=[7])
        self.file(b, 'plan.md', self.now, ['计划 beta'], weights=[3])
        ex = Explorer(self.lib, [a, b])
        before = self.snapshot()
        forbidden = AssertionError('Explorer must not use network or scan source files')
        with patch('socket.socket', side_effect=forbidden), \
                patch('socket.create_connection', side_effect=forbidden), \
                patch('director.indexer.inventory', side_effect=forbidden), \
                patch('director.indexer.read', side_effect=forbidden):
            first = ex.first()
            lookup = ex.lookup('alpha')
            scoped = ex.lookup('beta', source=b)
            around = ex.around(eids[1])
            self.assertEqual(first, ex.first())
            self.assertEqual(lookup, ex.lookup('alpha'))
            self.assertEqual(around, ex.around(eids[1]))
        self.assertEqual(before, self.snapshot())
        self.assertTrue(first and lookup and scoped and around)
        self.assertIsNot(first, ex.first())
        first[0]['body'] = '篡改'
        first.clear()
        self.assertNotIn('篡改', str(ex.first()))
        self.assertTrue(ex.first())

    def test_order_is_stable_under_ties_and_unrelated_changes(self):
        a = self.source('甲')
        b = self.source('乙')
        self.file(a, 'a.md', 100.0, ['同样 alpha 的信号'], weights=[5])
        self.file(b, 'b.md', 100.0, ['同样 alpha 的信号'], weights=[5])
        ex = Explorer(self.lib, [a, b])
        first = ex.first()
        lookup = ex.lookup('alpha')
        self.assertEqual([row['source'] for row in first], [a, b])
        self.assertEqual([row['source'] for row in lookup], [a, b])
        c = self.source('丙')
        self.file(c, 'c.md', self.now, ['同样 alpha 的信号'], weights=[99])
        self.assertEqual(first, ex.first())
        self.assertEqual(lookup, ex.lookup('alpha'))
        ex2 = Explorer(self.lib, [b, a])
        self.assertEqual(first, ex2.first())
        self.assertEqual(lookup, ex2.lookup('alpha'))


if __name__ == '__main__':
    unittest.main()
