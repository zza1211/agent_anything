"""Read-only, bounded evidence tools for the OpenCode V2 chief model.

The caller owns the tool loop and persistence.  This module only queries the
SQLite index opened afresh by ``invoke`` on every call; it never scans a
working directory, opens a source file, calls a model, or uses the network.
Every returned body is cleaned before it reaches the model.  Only excerpts
whose complete body was returned receive an evidence id and are appended to
``run['refs']``.  File-list previews and truncated excerpts are explicitly
marked non-citable and never enter ``refs``.
"""
from datetime import datetime, timezone
import math

from .indexer import SECRET
from .investigator import clean, permitted
from .knowledge import number
from .state import encode, require, text

__all__ = ["TOOLS", "invoke"]

LIST_PAGE_SIZE = 12
READ_PAGE_SIZE = 5
SEARCH_PAGE_SIZE = 8
AROUND_LIMIT = 7
AROUND_BEFORE = 3

MAX_SOURCES = 64
MAX_PAGE = 100_000
MAX_QUERY_CHARS = 100
MAX_TERMS = 8
PREVIEW_CHARS = 140
PATH_CHARS = 320
LOCATOR_CHARS = 160
MAX_EXCERPT_CHARS = 4000
MAX_PAYLOAD_CHARS = 24_000

NOTICE = (
    "只有带整数 id 且 citable=true 的完整正文可以作为证据引用；"
    "preview、truncated 和列表中的 file 编号均不算证据。"
)

TOOLS = [
    {
        "name": "doc_list",
        "description": (
            "分页列出本次授权目录中可读的最近文件，含排序后的项目序号、相对路径、"
            "修改时间、文件编号和简短预览。列表预览不可引用；要读取可引用的正文和"
            "证据 id，请用 doc_read。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "page": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_PAGE,
                    "description": "页码，从 1 开始；每页固定 %d 个文件，省略时为 1。" % LIST_PAGE_SIZE,
                },
            },
            "required": [],
            "additionalProperties": False,
        },
    },
    {
        "name": "doc_read",
        "description": (
            "按文件编号分页读取正文片段，按文件内原始顺序返回证据 id、定位、"
            "项目和修改时间。只有完整且带 id 的正文可以引用；被截断的片段会明确标为"
            "不可引用。分页不会重复返回上一页的片段。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "file": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "doc_list 返回的文件编号（不是证据 id）。",
                },
                "page": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_PAGE,
                    "description": "页码，从 1 开始；每页固定 %d 个片段，省略时为 1。" % READ_PAGE_SIZE,
                },
            },
            "required": ["file"],
            "additionalProperties": False,
        },
    },
    {
        "name": "doc_search",
        "description": (
            "在本次授权目录的已索引片段中按关键词检索，多个由空白分隔的词必须全部"
            "出现在正文或文件名中（不区分大小写、按字面匹配）。结果分页并尽量轮转不同"
            "文件；只有带整数 id 的完整正文可以引用。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": MAX_QUERY_CHARS,
                    "description": "检索词；至多 8 个去重后的词，不支持通配符或正则。",
                },
                "page": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_PAGE,
                    "description": "页码，从 1 开始；每页最多 %d 个片段，省略时为 1。" % SEARCH_PAGE_SIZE,
                },
                "project": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "可选的项目序号（从 1 开始，对应本次 sources 的顺序），用于只检索一个项目。",
                },
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "doc_around",
        "description": (
            "查看此前已读证据 id 在同一文件中的上下文，返回顺序排列的相邻片段"
            "（最多 7 个，包含原片段）。原片段必须已在 run.refs 中；新片段只有带整数"
            "id 且完整返回时才能引用。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "id": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "此前已经返回给模型的整数证据 id。",
                },
            },
            "required": ["id"],
            "additionalProperties": False,
        },
    },
]

_ALLOWED = {
    "doc_list": {"page"},
    "doc_read": {"file", "page"},
    "doc_search": {"query", "page", "project"},
    "doc_around": {"id"},
}
_REQUIRED = {
    "doc_list": set(),
    "doc_read": {"file"},
    "doc_search": {"query"},
    "doc_around": {"id"},
}
_ACTIONS = {
    "doc_list": "list",
    "doc_read": "read",
    "doc_search": "search",
    "doc_around": "around",
}


def _marks(count):
    return ",".join("?" * count)


def _scope(run):
    """Validate the caller-owned scope without consulting any external state."""
    require(isinstance(run, dict), "调查状态无效")
    sources = run.get("sources")
    require(isinstance(sources, list) and 1 <= len(sources) <= MAX_SOURCES, "授权目录无效")
    for sid in sources:
        number(sid)
    require(len(set(sources)) == len(sources), "授权目录不能重复")
    since = run.get("since")
    if type(since) is float:
        require(math.isfinite(since), "时间范围无效")
    else:
        require(type(since) is int, "时间范围无效")
    require(0 <= since < 2**63, "时间范围无效")
    require(type(run.get("git")) is bool, "Git 授权无效")
    refs = run.get("refs")
    require(isinstance(refs, list), "证据列表无效")
    for eid in refs:
        number(eid)
    return tuple(sources)


def _arguments(name, args):
    require(isinstance(name, str) and name in _ALLOWED, "未知工具")
    require(isinstance(args, dict), "工具参数必须是对象")
    require(all(isinstance(key, str) for key in args), "工具参数名无效")
    require(set(args) <= _ALLOWED[name], "包含未知参数")
    require(_REQUIRED[name] <= set(args), "缺少必需参数")
    return args


def _page(args):
    page = number(args.get("page", 1))
    require(page <= MAX_PAGE, "页码超出范围")
    return page


def _project(run, sources, raw):
    project = number(raw)
    require(project <= len(sources), "项目序号超出授权范围")
    return project


def _clip(value, limit):
    if len(value) <= limit:
        return value
    return value[: limit - 1].rstrip() + "…"


def _one_line(value):
    return " ".join(value.split())


def _preview(value, limit=PREVIEW_CHARS):
    flat = _one_line(value)
    if len(flat) <= limit:
        return flat
    return flat[: limit - 1].rstrip() + "…"


def _modified(stamp):
    try:
        return datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError, OverflowError, OSError):
        return "未知"


def _admit(run, row):
    """Reuse investigator.permitted, with specific non-leaking rejections."""
    require(row["source"] in run["sources"], "该内容不在本次授权范围")
    require(not row.get("error"), "该目录索引不可用，请更新后重试")
    require(row["kind"] != "git" or run["git"], "未授权读取 Git 记录")
    require(permitted(run, row), "该内容超出本次授权的时间范围")


def _safe_row(row):
    """Return a cleaned copy, or None when a value could expose a secret."""
    raw_name = row.get("name") or ""
    raw_locator = row.get("locator") or ""
    raw_body = row.get("body") or ""
    name = clean(raw_name)
    locator = clean(raw_locator)
    body = clean(raw_body)
    if any(SECRET.search(value) for value in
           (raw_name, raw_locator, raw_body, name, locator, body)):
        return None
    out = dict(row)
    out.update(name=name, locator=locator, body=body)
    return out


def _take_page(rows, page, size):
    skip = (page - 1) * size
    picked = []
    accepted = 0
    has_more = False
    for row in rows:
        if accepted < skip:
            accepted += 1
            continue
        if len(picked) < size:
            picked.append(row)
            accepted += 1
        else:
            has_more = True
            break
    return picked, has_more


def _iter_files(db, run, sources):
    params = [*sources, run["since"]]
    sql = (
        "SELECT f.id AS file,f.source,f.name,f.stamp,f.kind,"
        "(SELECT COUNT(*) FROM evidence e WHERE e.file=f.id) AS fragments,"
        "substr((SELECT e.body FROM evidence e WHERE e.file=f.id "
        "ORDER BY e.weight DESC,e.id LIMIT 1),1,512) AS preview_body "
        "FROM files f JOIN sources s ON s.id=f.source "
        "WHERE s.error='' AND f.source IN (%s) "
        "AND (f.stamp>=? OR f.kind='doc') "
        "AND EXISTS(SELECT 1 FROM evidence e WHERE e.file=f.id)"
    ) % _marks(len(sources))
    if not run["git"]:
        sql += " AND f.kind<>'git'"
    sql += " ORDER BY f.stamp DESC,f.id DESC"
    for raw in db.execute(sql, params):
        row = dict(raw)
        if not permitted(run, row):
            continue
        raw_name = row.get("name") or ""
        raw_preview = row.get("preview_body") or ""
        name = clean(raw_name)
        preview = clean(raw_preview)
        if any(SECRET.search(value) for value in
               (raw_name, raw_preview, name, preview)):
            continue
        row["name"] = name
        row["preview_body"] = preview
        yield row


def _list(lib, run, args, sources):
    page = _page(args)
    with lib.db() as db:
        picked, has_more = _take_page(_iter_files(db, run, sources), page, LIST_PAGE_SIZE)
    project_of = {sid: index + 1 for index, sid in enumerate(sources)}
    files = []
    for row in picked:
        files.append({
            "file": row["file"],
            "project": project_of[row["source"]],
            "path": _clip(row["name"], PATH_CHARS),
            "kind": row["kind"],
            "modified": _modified(row["stamp"]),
            "background": row["stamp"] < run["since"],
            "fragments": row["fragments"],
            "citable": False,
            "preview": _preview(row["preview_body"]),
        })
    payload = {
        "page": page,
        "page_size": LIST_PAGE_SIZE,
        "has_more": has_more,
        "next_page": page + 1 if has_more else None,
        "files": files,
        "notice": NOTICE,
    }
    require(len(encode(payload)) <= MAX_PAYLOAD_CHARS, "返回内容过长")
    detail = "列出第 %d 页，返回 %d 个文件" % (page, len(files))
    return payload, [], detail


def _read(lib, run, args, sources):
    file_id = number(args["file"])
    page = _page(args)
    offset = (page - 1) * READ_PAGE_SIZE
    with lib.db() as db:
        found = db.execute(
            "SELECT f.id AS file,f.source,f.name,f.stamp,f.kind,s.error AS error "
            "FROM files f JOIN sources s ON s.id=f.source WHERE f.id=?",
            (file_id,)).fetchone()
        require(found, "文件不存在或已失效")
        meta = dict(found)
        _admit(run, meta)
        safe_meta = _safe_row(meta)
        require(safe_meta is not None, "内容包含疑似凭证，未返回")
        total = db.execute(
            "SELECT COUNT(*) FROM evidence e JOIN files f ON f.id=e.file "
            "JOIN sources s ON s.id=f.source WHERE e.file=? AND s.error=''",
            (file_id,)).fetchone()[0]
        raw_rows = db.execute(
            "SELECT e.id,e.body,e.locator,e.weight,f.id AS file,f.name,f.stamp,"
            "f.kind,f.source,s.label FROM evidence e JOIN files f ON f.id=e.file "
            "JOIN sources s ON s.id=f.source WHERE e.file=? AND s.error='' "
            "ORDER BY e.id LIMIT ? OFFSET ?",
            (file_id, READ_PAGE_SIZE + 1, offset)).fetchall()
    has_more = len(raw_rows) > READ_PAGE_SIZE
    raw_rows = raw_rows[:READ_PAGE_SIZE]
    prepared = []
    for raw in raw_rows:
        row = dict(raw)
        _admit(run, row)
        safe = _safe_row(row)
        require(safe is not None, "内容包含疑似凭证，未返回")
        prepared.append(safe)
    payload = {
        "file": file_id,
        "project": sources.index(meta["source"]) + 1,
        "path": _clip(safe_meta["name"], PATH_CHARS),
        "kind": meta["kind"],
        "modified": _modified(meta["stamp"]),
        "page": page,
        "page_size": READ_PAGE_SIZE,
        "total": total,
        "has_more": has_more,
        "next_page": page + 1 if has_more else None,
        "excerpts": [],
        "truncated": 0,
        "notice": NOTICE,
    }
    payload, citable = _finish_excerpts(payload, prepared, run, sources)
    detail = "读取目录 %d · %s 第 %d 页，返回 %d 个片段" % (
        payload["project"], payload["path"], page, len(payload["excerpts"]))
    return payload, citable, detail


def _search(lib, run, args, sources):
    query = text(args, "query", MAX_QUERY_CHARS)
    require(not SECRET.search(query) and clean(query) == query, "检索词包含敏感信息")
    terms = list(dict.fromkeys(query.lower().split()))[:MAX_TERMS]
    require(terms, "请输入检索词")
    page = _page(args)
    project = None
    if "project" in args:
        project = _project(run, sources, args["project"])
    where = [
        "s.error=''",
        "f.source IN (%s)" % _marks(len(sources)),
        "(f.stamp>=? OR f.kind='doc')",
    ]
    params = [*sources, run["since"]]
    if not run["git"]:
        where.append("f.kind<>'git'")
    if project is not None:
        where.append("f.source=?")
        params.append(sources[project - 1])
    for term in terms:
        where.append("(instr(lower(e.body),?) OR instr(lower(f.name),?))")
        params.extend((term, term))
    inner = (
        "SELECT e.id,e.body,e.locator,f.name,f.stamp,f.kind,f.source,s.label,"
        "e.weight,f.id AS file,ROW_NUMBER() OVER "
        "(PARTITION BY e.file ORDER BY e.weight DESC,e.id) AS depth "
        "FROM evidence e JOIN files f ON f.id=e.file "
        "JOIN sources s ON s.id=f.source WHERE " + " AND ".join(where)
    )
    sql = (
        "SELECT id,body,locator,name,stamp,kind,source,label,weight,file FROM ("
        + inner + ") ORDER BY depth,stamp DESC,weight DESC,id"
    )

    def allowed():
        for raw in db.execute(sql, params):
            row = dict(raw)
            if not permitted(run, row):
                continue
            safe = _safe_row(row)
            if safe is not None:
                yield safe

    with lib.db() as db:
        picked, has_more = _take_page(allowed(), page, SEARCH_PAGE_SIZE)
    payload = {
        "page": page,
        "page_size": SEARCH_PAGE_SIZE,
        "has_more": has_more,
        "next_page": page + 1 if has_more else None,
        "project": project,
        "excerpts": [],
        "truncated": 0,
        "notice": NOTICE,
    }
    payload, citable = _finish_excerpts(payload, picked, run, sources)
    detail = "搜索「%s」第 %d 页，返回 %d 个片段" % (query, page, len(payload["excerpts"]))
    return payload, citable, detail


def _around(lib, run, args, sources):
    eid = number(args["id"])
    require(eid in run["refs"], "只能查看已读片段的上下文")
    with lib.db() as db:
        found = db.execute(
            "SELECT e.id,e.body,e.locator,e.weight,f.id AS file,f.name,f.stamp,"
            "f.kind,f.source,s.label,s.error AS error FROM evidence e "
            "JOIN files f ON f.id=e.file JOIN sources s ON s.id=f.source "
            "WHERE e.id=?", (eid,)).fetchone()
        require(found, "片段不存在或已失效")
        target = dict(found)
        _admit(run, target)
        total = db.execute(
            "SELECT COUNT(*) FROM evidence WHERE file=?", (target["file"],)).fetchone()[0]
        before = db.execute(
            "SELECT COUNT(*) FROM evidence WHERE file=? AND id<?",
            (target["file"], eid)).fetchone()[0]
        offset = max(0, min(before - AROUND_BEFORE, total - AROUND_LIMIT))
        raw_rows = db.execute(
            "SELECT e.id,e.body,e.locator,e.weight,f.id AS file,f.name,f.stamp,"
            "f.kind,f.source,s.label FROM evidence e JOIN files f ON f.id=e.file "
            "JOIN sources s ON s.id=f.source WHERE e.file=? AND s.error='' "
            "ORDER BY e.id LIMIT ? OFFSET ?",
            (target["file"], AROUND_LIMIT, offset)).fetchall()
    prepared = []
    for raw in raw_rows:
        row = dict(raw)
        safe = _safe_row(row)
        if safe is None:
            if row["id"] == eid:
                raise ValueError("内容包含疑似凭证，未返回")
            continue
        if not permitted(run, row):
            continue
        prepared.append(safe)
    require(any(row["id"] == eid for row in prepared), "片段不存在或已失效")
    payload = {
        "id": eid,
        "excerpts": [],
        "truncated": 0,
        "notice": NOTICE,
    }
    payload, citable = _finish_excerpts(payload, prepared, run, sources)
    detail = "查看片段 %d 的上下文，返回 %d 个片段" % (eid, len(payload["excerpts"]))
    return payload, citable, detail


def _finish_excerpts(payload, rows, run, sources):
    """Attach only fully delivered, cleaned bodies as citable evidence."""
    project_of = {sid: index + 1 for index, sid in enumerate(sources)}
    payload = dict(payload)
    payload["excerpts"] = [
        {
            "file": row["file"],
            "project": project_of[row["source"]],
            "path": _clip(row["name"], PATH_CHARS),
            "kind": row["kind"],
            "modified": _modified(row["stamp"]),
            "locator": _clip(row["locator"], LOCATOR_CHARS),
            "background": row["stamp"] < run["since"],
            "citable": False,
        }
        for row in rows
    ]
    # Reserve room for the changing truncated counter and final safety check.
    budget = MAX_PAYLOAD_CHARS - 32
    require(len(encode(payload)) <= budget, "返回内容过长")
    citable = []
    truncated = 0
    for row, item in zip(rows, payload["excerpts"]):
        body = row["body"]
        if len(body) <= MAX_EXCERPT_CHARS:
            item.update({"id": row["id"], "text": body, "citable": True})
            if len(encode(payload)) <= budget:
                citable.append(row["id"])
                continue
            item.pop("id", None)
            item.pop("text", None)
            item["citable"] = False
        truncated += 1
        item["truncated"] = True
        item["preview"] = _preview(body)
        if len(encode(payload)) > budget:
            item.pop("preview", None)
            if len(encode(payload)) > budget:
                item.pop("truncated", None)
    payload["truncated"] = truncated
    require(len(encode(payload)) <= MAX_PAYLOAD_CHARS, "返回内容过长")
    return payload, citable


def invoke(lib, run, name, args):
    """Run one read-only evidence tool and return ``(payload, action)``.

    ``lib.db()`` is opened afresh inside each tool call.  A rejected call raises
    ``ValueError`` and leaves ``run['refs']`` unchanged.
    """
    sources = _scope(run)
    args = _arguments(name, args)
    if name == "doc_list":
        payload, citable, detail = _list(lib, run, args, sources)
    elif name == "doc_read":
        payload, citable, detail = _read(lib, run, args, sources)
    elif name == "doc_search":
        payload, citable, detail = _search(lib, run, args, sources)
    else:
        payload, citable, detail = _around(lib, run, args, sources)
    added = 0
    seen = set(run["refs"])
    for eid in citable:
        if eid not in seen:
            run["refs"].append(eid)
            seen.add(eid)
            added += 1
    return payload, {"action": _ACTIONS[name], "detail": detail, "added": added}
