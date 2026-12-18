"""Contract and security tests for the read-only chief evidence tools.

Every fixture below is synthetic data seeded directly into a temporary
``Library`` database.  No real working directory is inspected, no model or
network client is called, and no source file is opened.
"""
from collections import Counter
import json
import re
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from director import chief_tools as ct
from director.knowledge import Library

TABLES = ("sources", "files", "evidence", "cards", "refs", "basis", "attachments",
          "grants", "parents", "origins", "changes")


class ChiefCase(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.home = Path(tmp) / "home"
        self.lib = Library(self.home)
        self.now = time.time()
        self.serial = 0
        self.roots = {}

    def source(self, label="合成项目", days=30, error="", use_git=0):
        self.serial += 1
        root = str(self.home.parent / ("synthetic-%d" % self.serial))
        with self.lib.db(True) as db:
            sid = db.execute(
                "INSERT INTO sources(label,root,identity,days,excludes,use_git,automatic,error) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (label, root, "synthetic", days, "[]", use_git, 0, error)).lastrowid
        self.roots[sid] = root
        return sid

    def file(self, source, name, stamp, bodies, kind="doc", weights=None, locators=None):
        """Seed one synthetic file; return ``(file id, evidence ids)``."""
        if isinstance(bodies, str):
            bodies = [bodies]
        if weights is None:
            weights = [1] * len(bodies)
        if locators is None:
            locators = ["L%d" % (index + 1) for index in range(len(bodies))]
        self.assertEqual(len(weights), len(bodies))
        self.assertEqual(len(locators), len(bodies))
        with self.lib.db(True) as db:
            fid = db.execute(
                "INSERT INTO files(source,name,stamp,sha,size,kind) VALUES(?,?,?,?,?,?)",
                (source, name, stamp, "0" * 64,
                 sum(len(body.encode("utf8")) for body in bodies), kind)).lastrowid
            ids = [db.execute(
                "INSERT INTO evidence(file,locator,body,weight) VALUES(?,?,?,?)",
                (fid, locators[index], body, weights[index])).lastrowid
                for index, body in enumerate(bodies)]
        return fid, ids

    def make_run(self, sources, *, since=None, git=False, refs=None):
        return {
            "id": 77,
            "sources": list(sources),
            "since": self.now - 30 * 86400 if since is None else since,
            "git": git,
            "refs": [] if refs is None else list(refs),
        }

    def call(self, run, name, **args):
        return ct.invoke(self.lib, run, name, args)

    def snapshot(self):
        with self.lib.db() as db:
            return {table: [tuple(row) for row in db.execute("SELECT * FROM " + table)]
                    for table in TABLES}


class ToolSchemaTests(ChiefCase):
    def test_tools_constant_has_strict_object_schemas(self):
        self.assertIsInstance(ct.TOOLS, list)
        self.assertEqual([tool["name"] for tool in ct.TOOLS],
                         ["doc_list", "doc_read", "doc_search", "doc_around"])
        for tool in ct.TOOLS:
            with self.subTest(tool=tool.get("name")):
                self.assertEqual(set(tool), {"name", "description", "parameters"})
                self.assertIsInstance(tool["name"], str)
                self.assertIsInstance(tool["description"], str)
                self.assertTrue(tool["description"].strip())
                schema = tool["parameters"]
                self.assertIsInstance(schema, dict)
                self.assertEqual(schema["type"], "object")
                self.assertIs(schema["additionalProperties"], False)
                self.assertIsInstance(schema["properties"], dict)
                self.assertIsInstance(schema["required"], list)
                self.assertLessEqual(set(schema["required"]), set(schema["properties"]))
                for prop in schema["properties"].values():
                    self.assertIn("type", prop)
                    self.assertIsInstance(prop.get("description", ""), str)
        # The constant must be directly usable as an OpenAI-compatible tool list.
        encoded = json.dumps(ct.TOOLS, ensure_ascii=False)
        self.assertEqual(json.loads(encoded), ct.TOOLS)

    def test_schema_arguments_match_runtime_whitelist(self):
        by_name = {tool["name"]: tool for tool in ct.TOOLS}
        self.assertEqual(set(by_name["doc_list"]["parameters"]["properties"]), {"page"})
        self.assertEqual(set(by_name["doc_read"]["parameters"]["properties"]), {"file", "page"})
        self.assertEqual(set(by_name["doc_search"]["parameters"]["properties"]),
                         {"query", "page", "project"})
        self.assertEqual(set(by_name["doc_around"]["parameters"]["properties"]), {"id"})
        self.assertEqual(by_name["doc_read"]["parameters"]["required"], ["file"])
        self.assertEqual(by_name["doc_search"]["parameters"]["required"], ["query"])
        self.assertEqual(by_name["doc_around"]["parameters"]["required"], ["id"])


class ListTests(ChiefCase):
    def test_list_filters_time_git_scope_error_and_sorts_recent_files(self):
        a = self.source("甲")
        b = self.source("乙")
        outside = self.source("未授权")
        old = self.now - 100 * 86400
        recent_a, _ = self.file(a, "recent.md", self.now - 1000, ["最近进展"])
        old_a, _ = self.file(a, "old.md", old, ["时间范围外"])
        anchor, _ = self.file(a, "README.md", old, ["长期背景"])
        old_git, _ = self.file(a, "Git@oldgit", self.now - 2000, ["近期提交"], kind="git")
        _far_git, _ = self.file(a, "Git@far", old, ["更早提交"], kind="git")
        recent_b, _ = self.file(b, "progress.md", self.now - 500, ["乙项目进展"])
        outside_file, _ = self.file(outside, "outside.md", self.now - 10, ["不应出现"])
        run = self.make_run([a, b], since=self.now - 10 * 86400, git=False)
        payload, action = self.call(run, "doc_list", page=1)
        files = payload["files"]
        self.assertEqual([item["path"] for item in files],
                         ["progress.md", "recent.md", "README.md"])
        self.assertEqual([item["file"] for item in files[:2]], [recent_b, recent_a])
        self.assertEqual(files[0]["project"], 2)
        self.assertEqual(files[1]["project"], 1)
        self.assertEqual(files[2]["project"], 1)
        self.assertTrue(files[2]["background"])
        self.assertFalse(files[1]["background"])
        self.assertTrue(all(item["citable"] is False for item in files))
        self.assertTrue(all("id" not in item for item in files))
        self.assertTrue(all(item["kind"] == "doc" for item in files))
        self.assertTrue(all(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ",
                                         item["modified"]) for item in files))
        for item in files:
            self.assertIn("preview", item)
            self.assertIsInstance(item["fragments"], int)
        self.assertEqual(payload["page"], 1)
        self.assertEqual(payload["page_size"], ct.LIST_PAGE_SIZE)
        self.assertFalse(payload["has_more"])
        self.assertIsNone(payload["next_page"])
        self.assertEqual(run["refs"], [])
        self.assertEqual(set(action), {"action", "detail", "added"})
        self.assertEqual(action["action"], "list")
        self.assertEqual(action["added"], 0)
        self.assertIsInstance(action["detail"], str)
        self.assertTrue(action["detail"])
        serialized = json.dumps(payload, ensure_ascii=False)
        self.assertNotIn("old.md", serialized)
        self.assertNotIn("outside.md", serialized)
        self.assertNotIn("Git@", serialized)
        self.assertTrue(any(item["file"] == anchor for item in files))
        self.assertNotIn(old_a, [item["file"] for item in files])
        self.assertNotIn(outside_file, [item["file"] for item in files])

        with_git = self.make_run([a, b], since=self.now - 10 * 86400, git=True)
        git_payload, _ = self.call(with_git, "doc_list", page=1)
        self.assertEqual([item["path"] for item in git_payload["files"]],
                         ["progress.md", "recent.md", "Git@oldgit", "README.md"])
        self.assertEqual(git_payload["files"][2]["kind"], "git")
        self.assertNotIn("Git@far", json.dumps(git_payload, ensure_ascii=False))

    def test_list_pagination_is_stable_complete_and_empty_after_end(self):
        sid = self.source("甲")
        ids = []
        for index in range(25):
            fid, _ = self.file(sid, "f-%02d.md" % index, self.now - index, ["正文 %d" % index])
            ids.append(fid)
        run = self.make_run([sid])
        pages = []
        for page in (1, 2, 3, 4):
            payload, action = self.call(run, "doc_list", page=page)
            pages.append(payload)
            self.assertEqual(payload["page"], page)
            self.assertEqual(payload["page_size"], ct.LIST_PAGE_SIZE)
            self.assertEqual(action["added"], 0)
            self.assertEqual(run["refs"], [])
        self.assertEqual([len(page["files"]) for page in pages], [12, 12, 1, 0])
        self.assertEqual([page["has_more"] for page in pages], [True, True, False, False])
        self.assertEqual([page["next_page"] for page in pages], [2, 3, None, None])
        returned = [item["file"] for page in pages for item in page["files"]]
        self.assertEqual(returned, ids)
        self.assertEqual(len(set(returned)), 25)
        self.assertEqual(pages[0], self.call(self.make_run([sid]), "doc_list", page=1)[0])

    def test_list_skips_errored_removed_and_unauthorized_sources(self):
        good = self.source("可用")
        bad = self.source("坏目录", error="更新失败")
        gone = self.source("已移除")
        _new = self.source("后来加入")
        g_file, _ = self.file(good, "good.md", self.now - 10, ["可见"])
        b_file, _ = self.file(bad, "bad.md", self.now - 10, ["错误目录的数据"])
        gone_file, _ = self.file(gone, "gone.md", self.now - 10, ["已移除的数据"])
        new_file, _ = self.file(_new, "new.md", self.now - 10, ["新目录的数据"])
        self.lib.remove(gone)
        run = self.make_run([good, bad, gone, 999999])
        payload, action = self.call(run, "doc_list")
        self.assertEqual([item["file"] for item in payload["files"]], [g_file])
        self.assertEqual(payload["files"][0]["project"], 1)
        self.assertEqual(action["added"], 0)
        serialized = json.dumps(payload, ensure_ascii=False)
        for text in ("bad.md", "gone.md", "new.md", "错误目录的数据", "新目录的数据"):
            self.assertNotIn(text, serialized)
        self.assertNotIn(b_file, [item["file"] for item in payload["files"]])
        self.assertNotIn(gone_file, [item["file"] for item in payload["files"]])
        self.assertNotIn(new_file, [item["file"] for item in payload["files"]])

    def test_list_preview_is_short_non_citable_and_cleaned(self):
        sid = self.source("甲")
        long = "PREVIEW-START " + ("内容 " * 200) + " D:\\private\\workspace\\secret.txt tail"
        self.file(sid, "docs/note.md", self.now - 30, [long])
        self.file(sid, "leaky.md", self.now - 20, ["api_key=super-secret-value"])
        self.file(sid, "D:\\Users\\me\\secret\\absolute.md", self.now - 10, ["安全正文"])
        run = self.make_run([sid])
        payload, action = self.call(run, "doc_list")
        serialized = json.dumps(payload, ensure_ascii=False)
        self.assertEqual(action["added"], 0)
        self.assertEqual(run["refs"], [])
        self.assertNotIn("api_key=super-secret-value", serialized)
        self.assertNotIn("leaky.md", serialized)
        self.assertNotIn("D:\\\\private", serialized)
        self.assertNotIn("Users\\\\me", serialized)
        self.assertNotIn(self.roots[sid], serialized)
        self.assertIn("【路径】", serialized)
        long_item = next(item for item in payload["files"] if item["path"] == "docs/note.md")
        self.assertLessEqual(len(long_item["preview"]), ct.PREVIEW_CHARS)
        self.assertTrue(long_item["preview"].endswith("…"))
        self.assertNotIn("id", long_item)
        self.assertIs(long_item["citable"], False)
        self.assertEqual(long_item["preview"].count("\n"), 0)

    def test_list_rejects_invalid_arguments_and_pages(self):
        sid = self.source("甲")
        self.file(sid, "a.md", self.now, ["正文"])
        run = self.make_run([sid])
        for page in (0, -1, True, False, 1.0, "1", None, [1], {}, ct.MAX_PAGE + 1, 2**63):
            with self.subTest(page=page):
                with self.assertRaises(ValueError):
                    self.call(run, "doc_list", page=page)
        for args in ({"extra": 1}, None, [], "page"):
            with self.subTest(args=args):
                with self.assertRaises(ValueError):
                    ct.invoke(self.lib, run, "doc_list", args)
        self.assertEqual(run["refs"], [])


class ReadTests(ChiefCase):
    def test_read_paginates_in_file_order_and_appends_unique_refs(self):
        sid = self.source("项目甲")
        bodies = ["正文片段 %d alpha" % index for index in range(12)]
        locators = ["第%d段" % (index + 1) for index in range(12)]
        fid, ids = self.file(sid, "notes.md", self.now - 1000, bodies, locators=locators)
        run = self.make_run([sid])
        first, first_action = self.call(run, "doc_read", file=fid, page=1)
        self.assertEqual(first["file"], fid)
        self.assertEqual(first["project"], 1)
        self.assertEqual(first["path"], "notes.md")
        self.assertEqual(first["kind"], "doc")
        self.assertTrue(first["modified"].endswith("Z"))
        self.assertEqual(first["page"], 1)
        self.assertEqual(first["page_size"], ct.READ_PAGE_SIZE)
        self.assertEqual(first["total"], 12)
        self.assertTrue(first["has_more"])
        self.assertEqual(first["next_page"], 2)
        self.assertEqual([row["id"] for row in first["excerpts"]], ids[:5])
        self.assertEqual([row["locator"] for row in first["excerpts"]], locators[:5])
        self.assertEqual([row["text"] for row in first["excerpts"]], bodies[:5])
        self.assertTrue(all(row["citable"] is True for row in first["excerpts"]))
        self.assertTrue(all(row["file"] == fid for row in first["excerpts"]))
        self.assertEqual(first_action["action"], "read")
        self.assertEqual(first_action["added"], 5)
        self.assertEqual(run["refs"], ids[:5])

        second, second_action = self.call(run, "doc_read", file=fid, page=2)
        self.assertEqual([row["id"] for row in second["excerpts"]], ids[5:10])
        self.assertEqual(second_action["added"], 5)
        self.assertEqual(run["refs"], ids[:10])
        third, third_action = self.call(run, "doc_read", file=fid, page=3)
        self.assertEqual([row["id"] for row in third["excerpts"]], ids[10:12])
        self.assertFalse(third["has_more"])
        self.assertIsNone(third["next_page"])
        self.assertEqual(third_action["added"], 2)
        self.assertEqual(run["refs"], ids)

        fourth, fourth_action = self.call(run, "doc_read", file=fid, page=4)
        self.assertEqual(fourth["excerpts"], [])
        self.assertEqual(fourth["total"], 12)
        self.assertFalse(fourth["has_more"])
        self.assertEqual(fourth_action["added"], 0)
        self.assertEqual(run["refs"], ids)
        again, again_action = self.call(run, "doc_read", file=fid, page=1)
        self.assertEqual(again["excerpts"], first["excerpts"])
        self.assertEqual(again_action["added"], 0)
        self.assertEqual(run["refs"], ids)

    def test_read_has_no_total_24_evidence_limit(self):
        sid = self.source("长文件")
        fid, ids = self.file(sid, "long.md", self.now - 100,
                            ["片段 %02d" % index for index in range(30)])
        run = self.make_run([sid])
        for page in range(1, 7):
            payload, action = self.call(run, "doc_read", file=fid, page=page)
            self.assertEqual(len(payload["excerpts"]), 5)
            self.assertEqual(action["added"], 5)
            self.assertEqual(len(run["refs"]), page * 5)
        self.assertEqual(run["refs"], ids)
        self.assertEqual(len(run["refs"]), 30)
        self.assertGreater(len(run["refs"]), 24)

    def test_read_enforces_source_git_time_error_and_missing_checks(self):
        a = self.source("甲")
        b = self.source("乙")
        oldest = self.now - 100 * 86400
        fa, ea = self.file(a, "a.md", self.now - 100, ["甲项目正文"])
        f_old, _ = self.file(a, "old.md", oldest, ["时间外正文"])
        f_anchor, anchor_ids = self.file(a, "README.md", oldest, ["长期背景"])
        f_git, git_ids = self.file(a, "Git@abc", self.now - 100, ["提交正文"], kind="git")
        fb, _ = self.file(b, "b-private-doc.md", self.now - 100, ["乙项目正文"])
        bad = self.source("坏目录", error="失败")
        f_bad, _ = self.file(bad, "bad.md", self.now - 100, ["错误正文"])
        gone = self.source("移除")
        f_gone, _ = self.file(gone, "gone.md", self.now - 100, ["移除正文"])
        self.lib.remove(gone)
        since = self.now - 10 * 86400

        run = self.make_run([a], since=since, git=False)
        with self.assertRaises(ValueError) as caught:
            self.call(run, "doc_read", file=fb)
        self.assertNotIn("b-private-doc.md", str(caught.exception))
        self.assertEqual(run["refs"], [])
        with self.assertRaises(ValueError):
            self.call(run, "doc_read", file=f_old)
        with self.assertRaises(ValueError):
            self.call(run, "doc_read", file=f_git)
        with self.assertRaises(ValueError):
            self.call(run, "doc_read", file=f_bad)
        with self.assertRaises(ValueError):
            self.call(run, "doc_read", file=f_gone)
        with self.assertRaises(ValueError):
            self.call(run, "doc_read", file=999999999)
        self.assertEqual(run["refs"], [])

        payload, action = self.call(run, "doc_read", file=f_anchor)
        self.assertEqual([row["id"] for row in payload["excerpts"]], anchor_ids)
        self.assertEqual(action["added"], len(anchor_ids))
        payload, action = self.call(run, "doc_read", file=fa)
        self.assertEqual(payload["excerpts"][0]["id"], ea[0])

        git_run = self.make_run([a], since=since, git=True)
        payload, action = self.call(git_run, "doc_read", file=f_git)
        self.assertEqual([row["id"] for row in payload["excerpts"]], git_ids)
        self.assertEqual(action["added"], len(git_ids))

        scoped = self.make_run([b], since=since)
        with self.assertRaises(ValueError):
            self.call(scoped, "doc_read", file=fa)
        with self.assertRaises(ValueError):
            self.call(scoped, "doc_read", file=f_old)
        self.assertEqual(scoped["refs"], [])

    def test_read_uses_a_fresh_index_snapshot_on_every_call(self):
        sid = self.source("甲")
        fid, ids = self.file(sid, "live.md", self.now - 100, ["旧正文", "第二段"])
        run = self.make_run([sid])
        first, _ = self.call(run, "doc_read", file=fid, page=1)
        self.assertEqual([row["text"] for row in first["excerpts"]], ["旧正文", "第二段"])
        self.assertEqual(run["refs"], ids)
        with self.lib.db(True) as db:
            db.execute("UPDATE evidence SET body=?,locator=? WHERE id=?",
                       ("更新后的正文", "新定位", ids[0]))
            added_id = db.execute(
                "INSERT INTO evidence(file,locator,body,weight) VALUES(?,?,?,?)",
                (fid, "追加定位", "第三段", 1)).lastrowid
        second, action = self.call(run, "doc_read", file=fid, page=1)
        self.assertEqual(second["total"], 3)
        self.assertEqual(second["excerpts"][0]["text"], "更新后的正文")
        self.assertEqual(second["excerpts"][0]["locator"], "新定位")
        self.assertEqual(second["excerpts"][2]["id"], added_id)
        self.assertEqual(action["added"], 1)
        self.assertEqual(run["refs"][-1], added_id)
        self.assertEqual(len(run["refs"]), len(set(run["refs"])))

        with self.lib.db(True) as db:
            db.execute("DELETE FROM evidence WHERE file=?", (fid,))
        empty, empty_action = self.call(run, "doc_read", file=fid, page=1)
        self.assertEqual(empty["total"], 0)
        self.assertEqual(empty["excerpts"], [])
        self.assertFalse(empty["has_more"])
        self.assertEqual(empty_action["added"], 0)

        with self.lib.db(True) as db:
            fresh_id = db.execute(
                "INSERT INTO evidence(file,locator,body,weight) VALUES(?,?,?,?)",
                (fid, "全新定位", "全新正文", 1)).lastrowid
        fresh, fresh_action = self.call(run, "doc_read", file=fid, page=1)
        self.assertEqual([row["id"] for row in fresh["excerpts"]], [fresh_id])
        self.assertEqual(fresh_action["added"], 1)

    def test_a_new_source_never_expands_an_existing_run(self):
        a = self.source("甲")
        fa, ea = self.file(a, "a.md", self.now - 100, ["needle from a"])
        run = self.make_run([a])
        b = self.source("后来新增")
        fb, eb = self.file(b, "new-secret.md", self.now - 10, ["needle from new source"])
        payload, _ = self.call(run, "doc_list")
        self.assertEqual([item["file"] for item in payload["files"]], [fa])
        found, action = self.call(run, "doc_search", query="needle")
        self.assertEqual([row["id"] for row in found["excerpts"]], ea)
        self.assertEqual(action["added"], len(ea))
        with self.assertRaises(ValueError):
            self.call(run, "doc_read", file=fb)
        self.assertNotIn(eb[0], run["refs"])

    def test_read_rejects_invalid_file_ids_pages_and_arguments(self):
        sid = self.source("甲")
        fid, ids = self.file(sid, "a.md", self.now, ["正文"])
        run = self.make_run([sid])
        for bad in (0, -1, True, False, 1.0, "1", None, [fid], {}, 2**63):
            with self.subTest(file=bad):
                with self.assertRaises(ValueError):
                    self.call(run, "doc_read", file=bad)
        for page in (0, -1, True, 1.0, "1", None, [1], ct.MAX_PAGE + 1):
            with self.subTest(page=page):
                with self.assertRaises(ValueError):
                    self.call(run, "doc_read", file=fid, page=page)
        for args in ({}, {"file": fid, "extra": 1}, {"page": 1}, None, []):
            with self.subTest(args=args):
                with self.assertRaises(ValueError):
                    ct.invoke(self.lib, run, "doc_read", args)
        self.assertEqual(run["refs"], [])

    def test_read_marks_partial_bodies_non_citable_and_respects_budget(self):
        sid = self.source("长片段")
        too_long = "X" * (ct.MAX_EXCERPT_CHARS + 1)
        fid, ids = self.file(sid, "long.md", self.now - 100, [too_long, "短正文"])
        run = self.make_run([sid])
        payload, action = self.call(run, "doc_read", file=fid, page=1)
        first, second = payload["excerpts"]
        self.assertIs(first["citable"], False)
        self.assertNotIn("id", first)
        self.assertNotIn("text", first)
        self.assertTrue(first["truncated"])
        self.assertTrue(first["preview"].startswith("XXXX"))
        self.assertLessEqual(len(first["preview"]), ct.PREVIEW_CHARS)
        self.assertIs(second["citable"], True)
        self.assertEqual(second["id"], ids[1])
        self.assertEqual(second["text"], "短正文")
        self.assertEqual(run["refs"], [ids[1]])
        self.assertEqual(action["added"], 1)
        self.assertEqual(payload["truncated"], 1)

        quoted = '"' * ct.MAX_EXCERPT_CHARS
        other = self.source("预算")
        budget_fid, _ = self.file(other, "budget.md", self.now - 50, [quoted] * 5)
        budget_run = self.make_run([other])
        budget_payload, budget_action = self.call(
            budget_run, "doc_read", file=budget_fid, page=1)
        self.assertLessEqual(len(ct.encode(budget_payload)), ct.MAX_PAYLOAD_CHARS)
        self.assertEqual(len(budget_payload["excerpts"]), ct.READ_PAGE_SIZE)
        citable = [item["id"] for item in budget_payload["excerpts"] if item["citable"]]
        self.assertTrue(citable)
        self.assertTrue(any(not item["citable"] for item in budget_payload["excerpts"]))
        for item in budget_payload["excerpts"]:
            if item["citable"]:
                self.assertIn("id", item)
                self.assertLessEqual(len(item["text"]), ct.MAX_EXCERPT_CHARS)
            else:
                self.assertNotIn("id", item)
                self.assertNotIn("text", item)
        self.assertEqual(budget_run["refs"], citable)
        self.assertEqual(budget_action["added"], len(citable))
        self.assertEqual(budget_payload["truncated"],
                         sum(not item["citable"] for item in budget_payload["excerpts"]))

    def test_read_cleans_paths_and_rejects_secret_bodies(self):
        sid = self.source("甲")
        fid, ids = self.file(
            sid, "notes.md", self.now - 100,
            ["结果 D:\\Users\\me\\secret\\plan.txt 完成"],
            locators=["/home/me/secret/plan.txt:3"])
        run = self.make_run([sid])
        payload, _ = self.call(run, "doc_read", file=fid)
        serialized = json.dumps(payload, ensure_ascii=False)
        self.assertNotIn("D:\\\\Users", serialized)
        self.assertNotIn("/home/me/secret", serialized)
        self.assertNotIn(self.roots[sid], serialized)
        self.assertIn("【路径】", payload["excerpts"][0]["text"])
        self.assertIn("【路径】", payload["excerpts"][0]["locator"])
        self.assertEqual(run["refs"], ids)

        leak = self.source("凭证")
        leak_fid, _ = self.file(
            leak, "leak.md", self.now - 100, ["普通文本 api_key=super-secret-value 尾部"])
        leak_run = self.make_run([leak])
        with self.assertRaises(ValueError) as caught:
            self.call(leak_run, "doc_read", file=leak_fid)
        self.assertNotIn("super-secret-value", str(caught.exception))
        self.assertEqual(leak_run["refs"], [])

    def test_read_empty_file_returns_empty_page(self):
        sid = self.source("空")
        with self.lib.db(True) as db:
            fid = db.execute(
                "INSERT INTO files(source,name,stamp,sha,size,kind) VALUES(?,?,?,?,?,?)",
                (sid, "empty.md", self.now, "0" * 64, 0, "doc")).lastrowid
        run = self.make_run([sid])
        payload, action = self.call(run, "doc_read", file=fid)
        self.assertEqual(payload["total"], 0)
        self.assertEqual(payload["excerpts"], [])
        self.assertEqual(action["added"], 0)
        self.assertEqual(run["refs"], [])


class SearchTests(ChiefCase):
    def test_search_requires_every_term_and_matches_literally(self):
        sid = self.source("甲")
        f1, e1 = self.file(sid, "Alpha-Notes.md", self.now - 100, ["first alpha body"])
        f2, e2 = self.file(sid, "plain.md", self.now - 200, ["Alpha BETA both"])
        f3, e3 = self.file(
            sid, "literal.md", self.now - 300,
            ["100% literal_match ' quoted; DROP TABLE evidence; --"])
        self.file(sid, "other.md", self.now - 400, ["nothing relevant"])
        run = self.make_run([sid])
        found, action = self.call(run, "doc_search", query="  ALPHA\tbeta  ")
        self.assertEqual([row["id"] for row in found["excerpts"]], e2)
        self.assertEqual(found["excerpts"][0]["text"], "Alpha BETA both")
        self.assertEqual(found["excerpts"][0]["path"], "plain.md")
        self.assertEqual(found["excerpts"][0]["file"], f2)
        self.assertEqual(found["excerpts"][0]["project"], 1)
        self.assertTrue(found["excerpts"][0]["citable"])
        self.assertEqual(found["excerpts"][0]["locator"], "L1")
        self.assertEqual(action["action"], "search")
        self.assertEqual(action["added"], 1)
        self.assertEqual(run["refs"], e2)
        self.assertEqual(run["refs"], list(dict.fromkeys(run["refs"])))

        alpha, alpha_action = self.call(self.make_run([sid]), "doc_search", query="alpha")
        self.assertEqual([row["id"] for row in alpha["excerpts"]], [e1[0], e2[0]])
        self.assertEqual(alpha_action["added"], 2)
        name_match, _ = self.call(self.make_run([sid]), "doc_search", query="alpha-notes")
        self.assertEqual([row["id"] for row in name_match["excerpts"]], e1)
        percent, _ = self.call(self.make_run([sid]), "doc_search", query="100%")
        self.assertEqual([row["id"] for row in percent["excerpts"]], e3)
        literal, _ = self.call(self.make_run([sid]), "doc_search", query="literal_match")
        self.assertEqual([row["id"] for row in literal["excerpts"]], e3)
        for query in ("' OR 1=1 --", "plain.md' --", "%_%", '"; DELETE FROM evidence; --'):
            with self.subTest(query=query):
                none, none_action = self.call(self.make_run([sid]), "doc_search", query=query)
                self.assertEqual(none["excerpts"], [])
                self.assertEqual(none_action["added"], 0)
        repeat, repeat_action = self.call(run, "doc_search", query="ALPHA\tbeta")
        self.assertEqual(repeat_action["added"], 0)
        self.assertEqual(run["refs"], e2)

    def test_search_enforces_project_git_time_error_and_authorization(self):
        a = self.source("甲")
        b = self.source("乙")
        outside = self.source("未授权")
        bad = self.source("坏", error="失败")
        old = self.now - 100 * 86400
        _fa, ea = self.file(a, "recent.md", self.now - 100, ["needle recent a"])
        _fold, eold = self.file(a, "old.md", old, ["needle old a"])
        _fanchor, eanchor = self.file(a, "README.md", old, ["needle anchor a"])
        _fgit, egit = self.file(a, "Git@abc", self.now - 100, ["needle git a"], kind="git")
        _fb, eb = self.file(b, "b.md", self.now - 50, ["needle b"])
        _fc, ec = self.file(outside, "c.md", self.now - 60, ["needle c"])
        _fbad, ebad = self.file(bad, "bad.md", self.now - 70, ["needle bad"])
        run = self.make_run([a, b, bad], since=self.now - 10 * 86400, git=False)
        payload, _ = self.call(run, "doc_search", query="needle")
        got = [row["id"] for row in payload["excerpts"]]
        self.assertEqual(set(got), {ea[0], eanchor[0], eb[0]})
        self.assertEqual(set(got), {row["id"] for row in payload["excerpts"]})
        for absent in eold + egit + ec + ebad:
            self.assertNotIn(absent, got)
        projects = {row["id"]: row["project"] for row in payload["excerpts"]}
        self.assertEqual(projects[ea[0]], 1)
        self.assertEqual(projects[eb[0]], 2)
        self.assertEqual(projects[eanchor[0]], 1)

        only_b, _ = self.call(self.make_run([a, b, bad], since=self.now - 10 * 86400),
                              "doc_search", query="needle", project=2)
        self.assertEqual([row["id"] for row in only_b["excerpts"]], eb)
        only_a, _ = self.call(self.make_run([a, b, bad], since=self.now - 10 * 86400),
                              "doc_search", query="needle", project=1)
        self.assertEqual(set(row["id"] for row in only_a["excerpts"]),
                         {ea[0], eanchor[0]})
        none_project, _ = self.call(self.make_run([a, b, bad], since=self.now - 10 * 86400),
                                    "doc_search", query="needle", project=3)
        self.assertEqual(none_project["excerpts"], [])
        with self.assertRaises(ValueError):
            self.call(self.make_run([a, b, bad]), "doc_search", query="needle", project=4)

        with_git, _ = self.call(self.make_run([a, b], since=self.now - 10 * 86400, git=True),
                                "doc_search", query="needle")
        self.assertIn(egit[0], [row["id"] for row in with_git["excerpts"]])

    def test_search_paginates_diversifies_and_never_repeats(self):
        sid = self.source("甲")
        _fid, huge = self.file(
            sid, "huge.md", self.now, ["needle huge %d" % index for index in range(20)],
            weights=[9] * 20)
        small_ids = []
        for index in range(3):
            _, ids = self.file(
                sid, "small-%d.md" % index, self.now - 100 - index,
                ["needle small %d a" % index, "needle small %d b" % index])
            small_ids.extend(ids)
        expected = set(huge + small_ids)
        run = self.make_run([sid])
        pages = []
        for page in range(1, 8):
            payload, action = self.call(run, "doc_search", query="needle", page=page)
            pages.append((payload, action))
            if not payload["has_more"]:
                break
        self.assertEqual(len(pages), 4)
        first = pages[0][0]
        self.assertEqual(len(first["excerpts"]), ct.SEARCH_PAGE_SIZE)
        counts = Counter(row["path"] for row in first["excerpts"])
        self.assertEqual(counts, Counter({"huge.md": 2, "small-0.md": 2,
                                          "small-1.md": 2, "small-2.md": 2}))
        self.assertEqual([len(page["excerpts"]) for page, _ in pages], [8, 8, 8, 2])
        self.assertEqual([page["has_more"] for page, _ in pages], [True, True, True, False])
        self.assertEqual([page["next_page"] for page, _ in pages], [2, 3, 4, None])
        returned = [row["id"] for page, _ in pages for row in page["excerpts"]]
        self.assertEqual(len(returned), 26)
        self.assertEqual(len(set(returned)), 26)
        self.assertEqual(set(returned), expected)
        self.assertEqual(run["refs"], returned)
        self.assertEqual(sum(action["added"] for _, action in pages), 26)
        self.assertEqual(pages[3][1]["added"], 2)

    def test_search_appends_beyond_24_refs_and_skips_secret_rows(self):
        sid = self.source("甲")
        _safe_file, safe_ids = self.file(
            sid, "safe.md", self.now - 20,
            ["needle with path D:\\Users\\me\\secret\\file.txt done"])
        _bad_file, bad_ids = self.file(
            sid, "leak.md", self.now - 10, ["needle api_key=super-secret-value"])
        dummy = list(range(900000, 900024))
        run = self.make_run([sid], refs=dummy)
        payload, action = self.call(run, "doc_search", query="needle")
        self.assertEqual([row["id"] for row in payload["excerpts"]], safe_ids)
        self.assertEqual(action["added"], len(safe_ids))
        self.assertEqual(run["refs"][:24], dummy)
        self.assertEqual(run["refs"][24:], safe_ids)
        serialized = json.dumps(payload, ensure_ascii=False)
        self.assertNotIn("super-secret-value", serialized)
        self.assertNotIn("D:\\\\Users", serialized)
        self.assertIn("【路径】", payload["excerpts"][0]["text"])
        self.assertNotIn(bad_ids[0], [row["id"] for row in payload["excerpts"]])
        hidden, hidden_action = self.call(self.make_run([sid]), "doc_search",
                                          query="super-secret-value")
        self.assertEqual(hidden["excerpts"], [])
        self.assertEqual(hidden_action["added"], 0)

    def test_search_rejects_invalid_queries_pages_projects_and_arguments(self):
        sid = self.source("甲")
        self.file(sid, "a.md", self.now, ["alpha safe"])
        run = self.make_run([sid])
        for query in ("", "   ", None, 3, True, ["alpha"], {"q": "alpha"},
                      "x" * (ct.MAX_QUERY_CHARS + 1), "alpha\x00beta",
                      "sk-abcdefghijklmnopqrst", "api_key=super-secret-value",
                      "D:\\secret\\private"):
            with self.subTest(query=query):
                with self.assertRaises(ValueError):
                    self.call(run, "doc_search", query=query)
        for page in (0, -1, True, 1.0, "1", None, [1], ct.MAX_PAGE + 1):
            with self.subTest(page=page):
                with self.assertRaises(ValueError):
                    self.call(run, "doc_search", query="alpha", page=page)
        for project in (0, -1, True, 1.0, "1", None, [1], 2, 2**63):
            with self.subTest(project=project):
                with self.assertRaises(ValueError):
                    self.call(run, "doc_search", query="alpha", project=project)
        for args in ({}, {"query": "alpha", "extra": 1}, {"page": 1}, None, []):
            with self.subTest(args=args):
                with self.assertRaises(ValueError):
                    ct.invoke(self.lib, run, "doc_search", args)
        self.assertEqual(run["refs"], [])

    def test_search_with_no_match_is_a_normal_empty_page(self):
        sid = self.source("甲")
        self.file(sid, "a.md", self.now, ["alpha safe"])
        run = self.make_run([sid])
        payload, action = self.call(run, "doc_search", query="no-match-anywhere")
        self.assertEqual(payload["excerpts"], [])
        self.assertFalse(payload["has_more"])
        self.assertEqual(action["added"], 0)
        self.assertEqual(run["refs"], [])


class AroundTests(ChiefCase):
    def test_around_centers_and_clamps_seven_fragments_and_only_uses_same_file(self):
        sid = self.source("甲")
        fid, ids = self.file(
            sid, "long.md", self.now - 100,
            ["片段 %02d 上下文" % index for index in range(10)])
        _other, other_ids = self.file(sid, "other.md", self.now - 50, ["其他文件"])
        run = self.make_run([sid], refs=[ids[5]])
        payload, action = self.call(run, "doc_around", id=ids[5])
        self.assertEqual(payload["id"], ids[5])
        self.assertEqual([row["id"] for row in payload["excerpts"]], ids[2:9])
        self.assertTrue(all(row["file"] == fid for row in payload["excerpts"]))
        self.assertEqual([row["locator"] for row in payload["excerpts"]],
                         ["L%d" % (index + 1) for index in range(2, 9)])
        self.assertTrue(all(row["citable"] for row in payload["excerpts"]))
        self.assertNotIn(other_ids[0], [row["id"] for row in payload["excerpts"]])
        self.assertEqual(action["action"], "around")
        self.assertEqual(action["added"], 6)
        self.assertEqual(run["refs"], [ids[5], ids[2], ids[3], ids[4], ids[6], ids[7], ids[8]])
        self.assertEqual(len(run["refs"]), len(set(run["refs"])))
        again, again_action = self.call(run, "doc_around", id=ids[5])
        self.assertEqual(again["excerpts"], payload["excerpts"])
        self.assertEqual(again_action["added"], 0)
        self.assertEqual(len(run["refs"]), 7)

        first_run = self.make_run([sid], refs=[ids[0]])
        first, first_action = self.call(first_run, "doc_around", id=ids[0])
        self.assertEqual([row["id"] for row in first["excerpts"]], ids[:7])
        self.assertEqual(first_action["added"], 6)
        last_run = self.make_run([sid], refs=[ids[9]])
        last, last_action = self.call(last_run, "doc_around", id=ids[9])
        self.assertEqual([row["id"] for row in last["excerpts"]], ids[3:10])
        self.assertEqual(last_action["added"], 6)
        self.assertIn(ids[9], last_run["refs"])
        self.assertEqual(len(last_run["refs"]), 7)

    def test_around_preserves_short_files_and_git_context_within_scope(self):
        sid = self.source("甲")
        _fid, short = self.file(sid, "two.md", self.now - 10, ["一", "二"])
        run = self.make_run([sid], refs=[short[1]])
        payload, action = self.call(run, "doc_around", id=short[1])
        self.assertEqual([row["id"] for row in payload["excerpts"]], short)
        self.assertEqual(action["added"], 1)
        self.assertEqual(run["refs"], [short[1], short[0]])

        _git_file, git_ids = self.file(
            sid, "Git@abc", self.now - 20, ["提交一", "提交二", "提交三"], kind="git")
        git_run = self.make_run([sid], git=True, refs=[git_ids[1]])
        payload, action = self.call(git_run, "doc_around", id=git_ids[1])
        self.assertEqual([row["id"] for row in payload["excerpts"]], git_ids)
        self.assertEqual(action["added"], 2)
        self.assertEqual(set(row["kind"] for row in payload["excerpts"]), {"git"})

    def test_around_rejects_unread_missing_out_of_scope_and_bad_ids(self):
        a = self.source("甲")
        b = self.source("乙")
        bad = self.source("坏", error="失败")
        _fa, ea = self.file(a, "a.md", self.now - 100, ["片段 %d" % index for index in range(5)])
        _fb, eb = self.file(b, "b.md", self.now - 100, ["乙文件正文"])
        _fbad, ebad = self.file(bad, "bad.md", self.now - 100, ["错误目录正文"])
        _fgit, egit = self.file(a, "Git@abc", self.now - 100, ["提交"], kind="git")
        _fold, eold = self.file(a, "old.md", self.now - 100 * 86400, ["旧内容"])

        run = self.make_run([a], refs=[])
        with self.assertRaises(ValueError):
            self.call(run, "doc_around", id=ea[2])
        self.assertEqual(run["refs"], [])
        for bad_id in (0, -1, True, False, 1.0, "1", None, [ea[2]], {}, 2**63):
            with self.subTest(id=bad_id):
                with self.assertRaises(ValueError):
                    self.call(run, "doc_around", id=bad_id)
        for args in ({}, {"id": ea[2], "extra": 1}, {"page": 1}, None, []):
            with self.subTest(args=args):
                with self.assertRaises(ValueError):
                    ct.invoke(self.lib, run, "doc_around", args)

        unread_missing = self.make_run([a], refs=[ea[4]])
        with self.lib.db(True) as db:
            db.execute("DELETE FROM evidence WHERE id=?", (ea[4],))
        with self.assertRaises(ValueError):
            self.call(unread_missing, "doc_around", id=ea[4])
        self.assertEqual(unread_missing["refs"], [ea[4]])

        out_of_scope = self.make_run([b], refs=[ea[2]])
        with self.assertRaises(ValueError):
            self.call(out_of_scope, "doc_around", id=ea[2])
        self.assertEqual(out_of_scope["refs"], [ea[2]])
        error_run = self.make_run([bad], refs=[ebad[0]])
        with self.assertRaises(ValueError):
            self.call(error_run, "doc_around", id=ebad[0])
        git_run = self.make_run([a], git=False, refs=[egit[0]])
        with self.assertRaises(ValueError):
            self.call(git_run, "doc_around", id=egit[0])
        old_run = self.make_run([a], since=self.now - 10 * 86400, refs=[eold[0]])
        with self.assertRaises(ValueError):
            self.call(old_run, "doc_around", id=eold[0])
        removed = self.source("移除")
        _fgone, egone = self.file(removed, "gone.md", self.now - 100, ["会被移除"])
        gone_run = self.make_run([removed], refs=[egone[0]])
        self.lib.remove(removed)
        with self.assertRaises(ValueError):
            self.call(gone_run, "doc_around", id=egone[0])
        self.assertEqual(gone_run["refs"], [egone[0]])

        # A target authorized in a sibling source is still usable.
        own = self.make_run([a, b], refs=[eb[0]])
        payload, _ = self.call(own, "doc_around", id=eb[0])
        self.assertEqual([row["id"] for row in payload["excerpts"]], eb)


class SafetyAndContractTests(ChiefCase):
    def test_all_four_tools_are_read_only_and_do_not_scan_or_use_network(self):
        sid = self.source("D:\\private\\project-label")
        fid, ids = self.file(
            sid, "README.md", self.now - 100,
            ["needle 文档 %d" % index for index in range(10)])
        run = self.make_run([sid])
        before = self.snapshot()
        forbidden = AssertionError("chief evidence tools must stay index-only")
        with patch("socket.socket", side_effect=forbidden), \
                patch("socket.create_connection", side_effect=forbidden), \
                patch("director.indexer.inventory", side_effect=forbidden), \
                patch("director.indexer.read", side_effect=forbidden), \
                patch("director.indexer.identity", side_effect=forbidden), \
                patch("director.profile.call_model", side_effect=forbidden):
            listing, list_action = self.call(run, "doc_list")
            reading, read_action = self.call(run, "doc_read", file=fid, page=1)
            searching, search_action = self.call(run, "doc_search", query="needle")
            target = reading["excerpts"][0]["id"]
            around, around_action = self.call(run, "doc_around", id=target)
        self.assertEqual(before, self.snapshot())
        self.assertTrue(listing["files"] and reading["excerpts"]
                        and searching["excerpts"] and around["excerpts"])
        self.assertEqual(list_action["action"], "list")
        self.assertEqual(read_action["action"], "read")
        self.assertEqual(search_action["action"], "search")
        self.assertEqual(around_action["action"], "around")
        for payload, action in ((listing, list_action), (reading, read_action),
                                (searching, search_action), (around, around_action)):
            self.assertIsInstance(payload, dict)
            self.assertIsInstance(action, dict)
            self.assertEqual(set(action), {"action", "detail", "added"})
            self.assertIsInstance(action["detail"], str)
            self.assertTrue(action["detail"])
            self.assertIs(type(action["added"]), int)
            self.assertGreaterEqual(action["added"], 0)
            self.assertEqual(json.loads(json.dumps(payload, ensure_ascii=False)), payload)
            serialized = json.dumps(payload, ensure_ascii=False)
            self.assertNotIn(self.roots[sid], serialized)
            self.assertNotIn("D:\\\\private\\\\project-label", serialized)
        self.assertEqual(len(run["refs"]), len(set(run["refs"])))
        self.assertTrue(run["refs"])

    def test_scope_validation_rejects_malformed_run_without_mutation(self):
        sid = self.source("甲")
        fid, _ = self.file(sid, "a.md", self.now, ["正文"])
        base = self.make_run([sid])
        bad_runs = []
        for value in (None, sid, [], [sid, sid], [True], [0], [-1], [2**63],
                      ["1"], [1.0], list(range(1, 66))):
            bad = dict(base, sources=value)
            bad_runs.append(bad)
        for value in (None, True, "100", float("nan"), float("inf"), float("-inf"),
                      -1, 2**63, [1]):
            bad_runs.append(dict(base, since=value))
        for value in (0, 1, "true", None, []):
            bad_runs.append(dict(base, git=value))
        for value in (None, (1,), "1", [True], [0], [-1], ["1"], [1.0], [2**63]):
            bad_runs.append(dict(base, refs=value))
        for bad in bad_runs:
            with self.subTest(bad=bad):
                refs = bad.get("refs")
                before = list(refs) if isinstance(refs, list) else refs
                with self.assertRaises(ValueError):
                    ct.invoke(self.lib, bad, "doc_list", {})
                if isinstance(refs, list):
                    self.assertEqual(refs, before)
        good = self.make_run([sid])
        for name, args in (("doc_nope", {}), (None, {}), ("doc_list", None),
                           ("doc_list", []), ("doc_list", {"extra": 1}),
                           ("doc_list", {"page": "1"}), ("doc_read", {}),
                           ("doc_search", {}), ("doc_around", {})):
            with self.subTest(name=name, args=args):
                with self.assertRaises(ValueError):
                    ct.invoke(self.lib, good, name, args)
        self.assertEqual(good["refs"], [])

    def test_actions_count_only_newly_appended_citable_ids(self):
        sid = self.source("甲")
        fid, ids = self.file(sid, "a.md", self.now - 100,
                            ["needle %d" % index for index in range(8)])
        run = self.make_run([sid], refs=[ids[0], ids[1]])
        payload, action = self.call(run, "doc_read", file=fid, page=1)
        self.assertEqual(action["action"], "read")
        self.assertEqual(action["added"], 3)
        self.assertEqual(run["refs"], ids[:5])
        payload, action = self.call(run, "doc_around", id=ids[2])
        self.assertEqual(action["action"], "around")
        self.assertEqual(action["added"], 2)
        self.assertEqual(run["refs"], ids[:7])
        payload, action = self.call(run, "doc_search", query="needle")
        self.assertEqual(action["action"], "search")
        self.assertEqual(action["added"], 1)
        self.assertEqual(run["refs"], ids)
        payload, action = self.call(run, "doc_list")
        self.assertEqual(action["action"], "list")
        self.assertEqual(action["added"], 0)
        self.assertEqual(run["refs"], ids)
        self.assertEqual(len(run["refs"]), len(set(run["refs"])))


if __name__ == "__main__":
    unittest.main()
