"""In-memory extraction of readable paragraphs from one authorized file.

This module never opens a path.  Callers are responsible for authorization,
size checks before reading a file, and deciding whether the returned excerpts
may leave the local process.  Office packages are OOXML zip files: XML is
parsed with DTD and entity declarations disabled, macro/embedded-object parts
are rejected, and no Office code is executed.  PDF support is optional and
uses a locally installed ``pypdf``.
"""

import io
import posixpath
import re
import stat
import unicodedata
import zipfile
from urllib.parse import unquote
from xml.etree import ElementTree as ET
from xml.parsers import expat


PARAGRAPH_CHARS = 500
MAX_TOTAL_CHARS = 60_000
MAX_INPUT_BYTES = 16 * 1024 * 1024
MAX_ZIP_MEMBERS = 512
MAX_ZIP_UNCOMPRESSED_TOTAL = 64 * 1024 * 1024
MAX_ZIP_READ_BYTES = 32 * 1024 * 1024
MAX_PART_BYTES = 16 * 1024 * 1024
MAX_XML_ELEMENTS = 750_000
MAX_XML_DEPTH = 256
MAX_PDF_PAGES = 1000
MAX_SLIDES = 2000

TRUNCATION_MARKER = "……内容超过 60000 字，已截断……"
TRUNCATION_LOCATOR = "截断提示"

ERROR_UNSUPPORTED = "不支持的文件类型"
ERROR_TOO_LARGE = "文件过大，无法提取"
ERROR_LIMIT = "文档超出安全限制"
ERROR_INVALID = "文件内容无效"
ERROR_CORRUPT = "文档已损坏或格式无效"
ERROR_ENCODING = "文本编码无法识别或内容已乱码"
ERROR_ENCRYPTED = "文档已加密，无法提取"
ERROR_MACRO = "不支持包含宏或嵌入对象的文档"
ERROR_UNSAFE_ZIP = "压缩文档包含不安全的成员"
ERROR_XML_UNSAFE = "文档包含不安全的 XML 内容"
ERROR_PDF_DEPENDENCY = "缺少 PDF 解析依赖"
ERROR_PDF_GARBLED = "PDF 文本内容已乱码"
ERROR_SCANNED = "PDF 是扫描件或没有可提取的文字"
ERROR_NO_TEXT = "未提取到可读文本"


_PROSE = frozenset({
    ".txt", ".text", ".log", ".md", ".markdown", ".rst",
})
_MARKDOWN = frozenset({".md", ".markdown"})
_RST = frozenset({".rst"})
_LINES = frozenset({
    ".csv", ".tsv", ".py", ".pyw", ".js", ".jsx", ".mjs", ".cjs", ".ts",
    ".tsx", ".json", ".jsonl", ".ndjson", ".yaml", ".yml", ".toml", ".ini",
    ".cfg", ".conf", ".html", ".htm", ".css", ".scss", ".less", ".xml",
    ".sql", ".sh", ".bash", ".zsh", ".ps1", ".bat", ".cmd", ".java", ".c",
    ".h", ".cc", ".cpp", ".hpp", ".cs", ".go", ".rs", ".rb", ".php", ".swift",
    ".kt", ".kts", ".scala", ".r", ".lua", ".vue", ".svelte", ".dart",
    ".gradle",
})
_DELIMITED = frozenset({".csv", ".tsv"})
_OOXML = frozenset({".docx", ".pptx", ".xlsx"})

EXTENSIONS = frozenset(_PROSE | _LINES | _OOXML | {".pdf"})

_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
_S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_RELS = "http://schemas.openxmlformats.org/package/2006/relationships"

_OLE_SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_RAW_CONTROLS = re.compile(rb"[\x00-\x08\x0b\x0e-\x1f\x7f]")
_TEXT_CONTROLS = re.compile(r"[\x00-\x08\x0b\x0e-\x1f\x7f-\x84\x86-\x9f]")
_WHITESPACE = re.compile(r"\s+")
_ATX_HEADING = re.compile(r"^ {0,3}#{1,6}(?:[ \t]+.*)?$")
_MD_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_MD_LIST_ITEM = re.compile(r"^ {0,3}(?:[-+*]|\d{1,9}[.)])[ \t]+")
_MD_UNDERLINE = re.compile(r"^ {0,3}(?:=+|-+)[ \t]*$")
_RST_UNDERLINE = re.compile(r"^ {0,3}([=\-~^\"'`#*+])\1{2,}[ \t]*$")
_CELL_REF = re.compile(r"([A-Za-z]{1,3})[1-9][0-9]{0,6}")
_ROW_NUMBER = re.compile(r"[1-9][0-9]{0,6}")
_RELATIONSHIP = "{%s}Relationship" % _RELS
_R_ID = "{%s}id" % _R


class _ExtractError(Exception):
    """Internal fixed-message error, translated to ValueError at the boundary."""


def _fail(message):
    raise _ExtractError(message)


def _extension(name):
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    dot = base.rfind(".")
    return base[dot:].lower() if dot >= 0 else ""


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _compact(text):
    return _WHITESPACE.sub(" ", text).strip()


class _Collector:
    """Collect chunks under both the per-paragraph and whole-document caps."""

    def __init__(self):
        self.items = []
        self.used = 0
        self.truncated = False

    def add(self, locator, text):
        if not text or self.truncated:
            return
        remaining = MAX_TOTAL_CHARS - self.used
        if remaining <= 0:
            self.truncated = True
            return
        part = text[:remaining]
        if part:
            self.items.append((locator, part))
            self.used += len(part)
        if len(text) > remaining:
            self.truncated = True

    def _trim(self, cap):
        excess = self.used - cap
        while excess > 0 and self.items:
            locator, text = self.items[-1]
            if len(text) <= excess:
                self.items.pop()
                self.used -= len(text)
                excess -= len(text)
            else:
                self.items[-1] = (locator, text[:-excess])
                self.used -= excess
                excess = 0

    def finish(self):
        if self.truncated:
            self._trim(MAX_TOTAL_CHARS - len(TRUNCATION_MARKER))
            self.items.append((TRUNCATION_LOCATOR, TRUNCATION_MARKER))
            self.used += len(TRUNCATION_MARKER)
        return list(self.items)


def _finished(out):
    items = out.finish()
    if not items:
        _fail(ERROR_NO_TEXT)
    return items


def _emit(out, base_locator, text):
    """Emit text as <= PARAGRAPH_CHARS pieces with readable segment suffixes."""

    if not text or not text.strip():
        return
    total = (len(text) + PARAGRAPH_CHARS - 1) // PARAGRAPH_CHARS
    for index in range(total):
        part = text[index * PARAGRAPH_CHARS:(index + 1) * PARAGRAPH_CHARS]
        locator = base_locator
        if total > 1:
            locator = "%s·片段%d/%d" % (base_locator, index + 1, total)
        out.add(locator, part)
        if out.truncated:
            break


def _looks_like_text(text):
    if _TEXT_CONTROLS.search(text) or "\ufffd" in text:
        return False
    bad = 0
    allowed = max(1, len(text) // 50)
    for char in text:
        if unicodedata.category(char) in ("Co", "Cn", "Cs"):
            bad += 1
            if bad > allowed:
                return False
    return True


def _decode_text(raw):
    if not raw:
        return ""
    if _RAW_CONTROLS.search(raw):
        _fail(ERROR_ENCODING)
    if raw.startswith(b"\xef\xbb\xbf"):
        encodings = ("utf-8-sig",)
    else:
        encodings = ("utf-8", "gb18030")
    text = None
    for encoding in encodings:
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None or not _looks_like_text(text):
        _fail(ERROR_ENCODING)
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _closes_fence(line, char, minimum):
    if len(line) - len(line.lstrip(" ")) > 3:
        return False
    run = line.lstrip(" ").rstrip(" \t")
    return len(run) >= minimum and set(run) == {char}


def _prose_blocks(text, markdown=False, rst=False):
    """Yield (first line, last line, body, preserve whitespace)."""

    pending = []
    fence_char = None
    fence_minimum = 0
    fence_start = 0
    fence_lines = []
    last_line = 0

    def take_pending():
        nonlocal pending
        if not pending:
            return None
        block = (
            pending[0][0],
            pending[-1][0],
            "\n".join(line for _, line in pending),
            False,
        )
        pending = []
        return block

    for line_number, raw_line in enumerate(io.StringIO(text), 1):
        last_line = line_number
        line = raw_line.rstrip("\n")
        if fence_char is not None:
            fence_lines.append(line)
            if _closes_fence(line, fence_char, fence_minimum):
                yield (fence_start, line_number, "\n".join(fence_lines), True)
                fence_char = None
                fence_minimum = 0
                fence_start = 0
                fence_lines = []
            continue

        if markdown:
            match = _MD_FENCE.match(line)
            if match and not (match.group(1)[0] == "`" and "`" in match.group(2)):
                block = take_pending()
                if block is not None:
                    yield block
                fence_char = match.group(1)[0]
                fence_minimum = len(match.group(1))
                fence_start = line_number
                fence_lines = [line]
                continue

        if not line.strip():
            block = take_pending()
            if block is not None:
                yield block
            continue

        if markdown and _ATX_HEADING.match(line):
            block = take_pending()
            if block is not None:
                yield block
            yield (line_number, line_number, line, False)
            continue

        if pending and (
            (markdown and _MD_UNDERLINE.match(line))
            or (rst and _RST_UNDERLINE.match(line))
        ):
            start = pending[0][0]
            body = "\n".join(line for _, line in pending)
            pending = []
            yield (start, line_number, body, False)
            continue

        if markdown and _MD_LIST_ITEM.match(line):
            block = take_pending()
            if block is not None:
                yield block
            pending = [(line_number, line)]
            continue

        pending.append((line_number, line))

    block = take_pending()
    if block is not None:
        yield block
    if fence_char is not None:
        yield (fence_start, last_line, "\n".join(fence_lines), True)


def _extract_text(raw, extension):
    text = _decode_text(raw)
    out = _Collector()
    if extension in _LINES:
        strip_edges = extension in _DELIMITED
        for line_number, raw_line in enumerate(io.StringIO(text), 1):
            line = raw_line.rstrip("\n")
            body = line.strip() if strip_edges else line.rstrip()
            if not body.strip():
                continue
            _emit(out, "L%d" % line_number, body)
            if out.truncated:
                break
    else:
        markdown = extension in _MARKDOWN
        rst = extension in _RST
        for first, last, body, preserve in _prose_blocks(text, markdown, rst):
            if preserve:
                body = body.strip("\n")
            else:
                body = _compact(body)
            if not body.strip():
                continue
            locator = "L%d" % first if first == last else "L%d-L%d" % (first, last)
            _emit(out, locator, body)
            if out.truncated:
                break
    return _finished(out)


def _expanded_name(name):
    if "}" in name:
        uri, local = name.rsplit("}", 1)
        return "{%s}%s" % (uri, local)
    return name


def _parse_xml(data):
    """Build an ElementTree with expat while refusing DTDs and entities."""

    parser = expat.ParserCreate(namespace_separator="}")
    parser.buffer_text = True
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    root = None
    stack = []
    count = 0

    def reject(*_args):
        _fail(ERROR_XML_UNSAFE)

    def start(name, attributes):
        nonlocal root, count
        count += 1
        if count > MAX_XML_ELEMENTS or len(stack) >= MAX_XML_DEPTH:
            _fail(ERROR_LIMIT)
        tag = _expanded_name(name)
        attrs = {_expanded_name(key): value for key, value in attributes.items()}
        element = ET.Element(tag, attrs)
        if stack:
            stack[-1].append(element)
        else:
            root = element
        stack.append(element)

    def end(_name):
        if stack:
            stack.pop()

    def characters(text):
        if stack:
            stack[-1].text = (stack[-1].text or "") + text

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = characters
    parser.StartDoctypeDeclHandler = reject
    parser.EntityDeclHandler = reject
    parser.UnparsedEntityDeclHandler = reject
    parser.NotationDeclHandler = reject
    parser.ExternalEntityRefHandler = reject
    try:
        parser.Parse(data, True)
    except _ExtractError:
        raise
    except (expat.ExpatError, ValueError, TypeError):
        _fail(ERROR_CORRUPT)
    if root is None:
        _fail(ERROR_CORRUPT)
    return root


def _safe_zip_name(name):
    if not name or len(name) > 1024 or "\\" in name or ":" in name:
        return False
    if name.startswith("/") or any(ord(char) < 32 or ord(char) == 127 for char in name):
        return False
    trimmed = name[:-1] if name.endswith("/") else name
    if not trimmed:
        return False
    return all(part not in ("", ".", "..") for part in trimmed.split("/"))


def _macro_member(name):
    lowered = name.lower()
    base = lowered.rsplit("/", 1)[-1]
    prefixed = "/" + lowered
    return (
        "vbaproject" in base
        or "vbadata" in base
        or "/activex/" in prefixed
        or "/embeddings/" in prefixed
        or "/macrosheets/" in prefixed
    )


class _Package:
    """Bounded, validating view over an in-memory OOXML zip package."""

    def __init__(self, raw):
        self._zf = None
        self._members = {}
        self._read_used = 0
        try:
            self._zf = zipfile.ZipFile(io.BytesIO(raw))
            infos = self._zf.infolist()
            if len(infos) > MAX_ZIP_MEMBERS:
                _fail(ERROR_LIMIT)
            seen = set()
            total = 0
            for info in infos:
                name = info.filename
                if not _safe_zip_name(name) or name in seen:
                    _fail(ERROR_UNSAFE_ZIP)
                seen.add(name)
                if info.flag_bits & 0x1:
                    _fail(ERROR_ENCRYPTED)
                mode = (info.external_attr >> 16) & 0xFFFF
                is_macro = _macro_member(name)
                if stat.S_ISLNK(mode) or is_macro:
                    _fail(ERROR_MACRO if is_macro else ERROR_UNSAFE_ZIP)
                total += info.file_size
                if total > MAX_ZIP_UNCOMPRESSED_TOTAL:
                    _fail(ERROR_LIMIT)
                if not info.is_dir():
                    self._members[name] = info
        except _ExtractError:
            self.close()
            raise
        except Exception:
            self.close()
            _fail(ERROR_CORRUPT)

    def close(self):
        if self._zf is not None:
            try:
                self._zf.close()
            except Exception:
                pass

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()
        return False

    def has(self, name):
        return name in self._members

    def read(self, name, limit=None):
        if limit is None:
            limit = MAX_PART_BYTES
        info = self._members.get(name)
        if info is None:
            _fail(ERROR_CORRUPT)
        allowed = min(limit, MAX_ZIP_READ_BYTES - self._read_used)
        if info.file_size > allowed:
            _fail(ERROR_LIMIT)
        try:
            with self._zf.open(info) as stream:
                data = stream.read(allowed + 1)
        except Exception:
            _fail(ERROR_CORRUPT)
        if len(data) > allowed:
            _fail(ERROR_LIMIT)
        if len(data) != info.file_size:
            _fail(ERROR_CORRUPT)
        self._read_used += len(data)
        return data

    def xml(self, name):
        return _parse_xml(self.read(name))


def _relationships(package, source):
    folder = posixpath.dirname(source)
    rels_name = posixpath.join(
        folder, "_rels", posixpath.basename(source) + ".rels"
    )
    if not package.has(rels_name):
        return {}
    root = package.xml(rels_name)
    if _local(root.tag) != "Relationships":
        _fail(ERROR_CORRUPT)
    result = {}
    for rel in root.iter(_RELATIONSHIP):
        rel_id = rel.get("Id")
        target = rel.get("Target")
        rel_type = rel.get("Type", "")
        if not rel_id or not target:
            _fail(ERROR_CORRUPT)
        if rel.get("TargetMode", "").lower() == "external":
            continue
        target = unquote(target.split("#", 1)[0])
        if not target or "\\" in target:
            _fail(ERROR_CORRUPT)
        if target.startswith("/"):
            resolved = target.lstrip("/")
        else:
            resolved = posixpath.normpath(posixpath.join(folder, target))
        if resolved.startswith("../") or resolved.startswith("/"):
            _fail(ERROR_CORRUPT)
        result[rel_id] = (resolved, rel_type)
    return result


def _docx_text(paragraph):
    parts = []
    stack = list(reversed(list(paragraph)))
    while stack:
        element = stack.pop()
        tag = element.tag
        if tag == "{%s}p" % _W:
            continue
        if tag == "{%s}t" % _W:
            parts.append(element.text or "")
            continue
        if tag == "{%s}tab" % _W:
            parts.append("\t")
        elif tag in ("{%s}br" % _W, "{%s}cr" % _W):
            parts.append("\n")
        elif tag == "{%s}noBreakHyphen" % _W:
            parts.append("\u2011")
        elif tag == "{%s}softHyphen" % _W:
            parts.append("\u00ad")
        stack.extend(reversed(list(element)))
    return "".join(parts)


def _extract_docx(package, out):
    root = package.xml("word/document.xml")
    if _local(root.tag) != "document":
        _fail(ERROR_CORRUPT)
    paragraph_tag = "{%s}p" % _W
    paragraph_number = 0
    for paragraph in root.iter(paragraph_tag):
        paragraph_number += 1
        text = _compact(_docx_text(paragraph))
        if not text:
            continue
        _emit(out, "段落%d" % paragraph_number, text)
        if out.truncated:
            break


def _drawing_text(paragraph):
    parts = []
    stack = list(reversed(list(paragraph)))
    while stack:
        element = stack.pop()
        tag = element.tag
        if tag == "{%s}t" % _A:
            parts.append(element.text or "")
            continue
        if tag == "{%s}br" % _A:
            parts.append("\n")
        elif tag == "{%s}tab" % _A:
            parts.append("\t")
        stack.extend(reversed(list(element)))
    return "".join(parts)


def _extract_pptx(package, out):
    presentation = package.xml("ppt/presentation.xml")
    if _local(presentation.tag) != "presentation":
        _fail(ERROR_CORRUPT)
    relationships = _relationships(package, "ppt/presentation.xml")
    slide_targets = []
    slide_tag = "{%s}sld" % _P
    for slide_id in presentation.iter("{%s}sldId" % _P):
        rel_id = slide_id.get(_R_ID)
        if not rel_id or rel_id not in relationships:
            _fail(ERROR_CORRUPT)
        target, rel_type = relationships[rel_id]
        if not rel_type.endswith("/slide"):
            _fail(ERROR_CORRUPT)
        slide_targets.append(target)
    if len(slide_targets) > MAX_SLIDES:
        _fail(ERROR_LIMIT)
    paragraph_tag = "{%s}p" % _A
    for page_number, target in enumerate(slide_targets, 1):
        root = package.xml(target)
        if root.tag != slide_tag:
            _fail(ERROR_CORRUPT)
        paragraph_number = 0
        for paragraph in root.iter(paragraph_tag):
            paragraph_number += 1
            text = _compact(_drawing_text(paragraph))
            if not text:
                continue
            _emit(out, "第%d页·段落%d" % (page_number, paragraph_number), text)
            if out.truncated:
                break
        if out.truncated:
            break


def _xlsx_rich_text(element):
    parts = []
    stack = list(reversed(list(element)))
    text_tag = "{%s}t" % _S
    while stack:
        node = stack.pop()
        tag = node.tag
        if tag in ("{%s}rPh" % _S, "{%s}phoneticPr" % _S):
            continue
        if tag == text_tag:
            parts.append(node.text or "")
            continue
        stack.extend(reversed(list(node)))
    return "".join(parts)


def _shared_strings(package, path):
    root = package.xml(path)
    if _local(root.tag) != "sst":
        _fail(ERROR_CORRUPT)
    return [_xlsx_rich_text(item) for item in root.iter("{%s}si" % _S)]


def _column_index(letters):
    index = 0
    for char in letters.upper():
        index = index * 26 + ord(char) - 64
    if index < 1 or index > 16384:
        _fail(ERROR_CORRUPT)
    return index - 1


def _column_letters(index):
    value = index + 1
    letters = ""
    while value:
        value, remainder = divmod(value - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters


def _xlsx_cell_text(cell, shared):
    cell_type = cell.get("t", "n")
    if cell_type == "inlineStr":
        inline = next(
            (child for child in cell if child.tag == "{%s}is" % _S), None
        )
        return _xlsx_rich_text(inline) if inline is not None else ""
    value = next((child for child in cell if child.tag == "{%s}v" % _S), None)
    raw = value.text if value is not None and value.text is not None else ""
    if cell_type == "s":
        index_text = raw.strip()
        if not index_text.isdigit() or len(index_text) > 9:
            _fail(ERROR_CORRUPT)
        index = int(index_text)
        if index >= len(shared):
            _fail(ERROR_CORRUPT)
        return shared[index]
    if cell_type == "b":
        flag = raw.strip().lower()
        if flag in ("1", "true"):
            return "TRUE"
        if flag in ("0", "false"):
            return "FALSE"
        return raw
    return raw


def _sheet_label(name):
    label = _compact(name)
    if not label:
        label = "（未命名）"
    if len(label) > 80:
        label = label[:79] + "…"
    return label


def _extract_worksheet(package, target, name, shared, out):
    root = package.xml(target)
    if _local(root.tag) != "worksheet":
        _fail(ERROR_CORRUPT)
    label = _sheet_label(name)
    next_row = 1
    for row in root.iter("{%s}row" % _S):
        row_attr = row.get("r")
        if row_attr is not None:
            if not _ROW_NUMBER.fullmatch(row_attr) or int(row_attr) > 1048576:
                _fail(ERROR_CORRUPT)
            row_number = int(row_attr)
        else:
            row_number = next_row
        next_row = row_number + 1
        next_column = 0
        cells = []
        for cell in row:
            if cell.tag != "{%s}c" % _S:
                continue
            reference = cell.get("r")
            if reference is not None:
                match = _CELL_REF.fullmatch(reference)
                if not match:
                    _fail(ERROR_CORRUPT)
                column = _column_index(match.group(1))
                next_column = column + 1
            else:
                column = next_column
                next_column += 1
            value = _compact(_xlsx_cell_text(cell, shared))
            if value:
                cells.append("%s: %s" % (_column_letters(column), value))
        if cells:
            _emit(
                out,
                "工作表「%s」第%d行" % (label, row_number),
                " | ".join(cells),
            )
            if out.truncated:
                break


def _extract_xlsx(package, out):
    workbook = package.xml("xl/workbook.xml")
    if _local(workbook.tag) != "workbook":
        _fail(ERROR_CORRUPT)
    relationships = _relationships(package, "xl/workbook.xml")
    shared_path = None
    for target, rel_type in relationships.values():
        if rel_type.endswith("/sharedStrings"):
            shared_path = target
            break
    if shared_path is None and package.has("xl/sharedStrings.xml"):
        shared_path = "xl/sharedStrings.xml"
    shared = _shared_strings(package, shared_path) if shared_path else []
    for sheet in workbook.iter("{%s}sheet" % _S):
        name = sheet.get("name")
        rel_id = sheet.get(_R_ID)
        if name is None or not rel_id or rel_id not in relationships:
            _fail(ERROR_CORRUPT)
        target, rel_type = relationships[rel_id]
        if rel_type.endswith("/chartsheet"):
            continue
        if not rel_type.endswith("/worksheet"):
            _fail(ERROR_CORRUPT)
        _extract_worksheet(package, target, name, shared, out)
        if out.truncated:
            break


def _extract_ooxml(raw, extension):
    if raw.startswith(_OLE_SIGNATURE):
        # Password-protected OOXML is stored in an OLE compound container.
        _fail(ERROR_ENCRYPTED)
    out = _Collector()
    with _Package(raw) as package:
        if extension == ".docx":
            _extract_docx(package, out)
        elif extension == ".pptx":
            _extract_pptx(package, out)
        else:
            _extract_xlsx(package, out)
    return _finished(out)


def _load_pdf_reader():
    from pypdf import PdfReader

    return PdfReader


def _pdf_garbled(text):
    if "\x00" in text or _TEXT_CONTROLS.search(text):
        return True
    allowed = max(2, len(text) // 50)
    bad = 0
    for char in text:
        if char == "\ufffd" or unicodedata.category(char) in ("Co", "Cn", "Cs"):
            bad += 1
            if bad > allowed:
                return True
    return False


def _extract_pdf(raw, out):
    try:
        reader_class = _load_pdf_reader()
    except ImportError:
        _fail(ERROR_PDF_DEPENDENCY)
    if b"%PDF-" not in raw[:1024] or b"%%EOF" not in raw:
        _fail(ERROR_CORRUPT)
    try:
        reader = reader_class(io.BytesIO(raw), strict=False)
    except _ExtractError:
        raise
    except Exception:
        _fail(ERROR_CORRUPT)
    try:
        if bool(getattr(reader, "is_encrypted", False)):
            _fail(ERROR_ENCRYPTED)
        pages = reader.pages
        page_count = len(pages)
    except _ExtractError:
        raise
    except Exception:
        _fail(ERROR_CORRUPT)
    if page_count > MAX_PDF_PAGES:
        _fail(ERROR_LIMIT)
    for page_index in range(page_count):
        try:
            text = pages[page_index].extract_text()
        except _ExtractError:
            raise
        except Exception:
            _fail(ERROR_CORRUPT)
        if text is None:
            continue
        if not isinstance(text, str):
            _fail(ERROR_PDF_GARBLED)
        if not text.strip():
            continue
        if _pdf_garbled(text):
            _fail(ERROR_PDF_GARBLED)
        normalized = text.replace("\r\n", "\n").replace("\r", "\n")
        paragraph_number = 0
        for raw_block in re.split(r"\n[ \t]*\n", normalized):
            block = _compact(raw_block)
            if not block:
                continue
            paragraph_number += 1
            _emit(
                out,
                "第%d页·段落%d" % (page_index + 1, paragraph_number),
                block,
            )
            if out.truncated:
                break
        if out.truncated:
            break
    if not out.items:
        _fail(ERROR_SCANNED)


def extract(name: str, data: bytes) -> list[tuple[str, str]]:
    """Return ``(locator, original excerpt)`` pairs without touching disk.

    ``name`` is used only for its lower-case extension.  Callers must check
    authorization before passing file contents.  All failures raise
    ``ValueError`` with one of the module's fixed Chinese messages.
    """

    try:
        if not isinstance(name, str):
            _fail(ERROR_UNSUPPORTED)
        extension = _extension(name)
        if extension not in EXTENSIONS:
            _fail(ERROR_UNSUPPORTED)
        if not isinstance(data, (bytes, bytearray, memoryview)):
            _fail(ERROR_INVALID)
        if isinstance(data, memoryview) and data.ndim != 1:
            _fail(ERROR_INVALID)
        raw = bytes(data)
        if len(raw) > MAX_INPUT_BYTES:
            _fail(ERROR_TOO_LARGE)
        if extension in _PROSE or extension in _LINES:
            return _extract_text(raw, extension)
        if extension in _OOXML:
            return _extract_ooxml(raw, extension)
        out = _Collector()
        _extract_pdf(raw, out)
        return _finished(out)
    except _ExtractError as error:
        raise ValueError(str(error)) from None
    except Exception:
        # Parser failures must never leak a path, source text, or internal repr.
        raise ValueError(ERROR_CORRUPT) from None
