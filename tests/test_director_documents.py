import importlib.util
import io
import unittest
import zipfile
from unittest.mock import patch
from xml.sax.saxutils import escape

from director import documents as docs


W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
P = "http://schemas.openxmlformats.org/presentationml/2006/main"
S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_RELS = "http://schemas.openxmlformats.org/package/2006/relationships"
HAS_PYPDF = importlib.util.find_spec("pypdf") is not None
FAKE_PDF = b"%PDF-1.4\nfake\n%%EOF\n"


def _zip(parts):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in parts.items():
            archive.writestr(name, content)
    return stream.getvalue()


def _docx_body(body, extra=None):
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="%s"><w:body>%s</w:body></w:document>' % (W, body)
    )
    parts = {"word/document.xml": xml}
    if extra:
        parts.update(extra)
    return _zip(parts)


def _docx(paragraphs, extra=None):
    body = "".join(
        '<w:p><w:r><w:t xml:space="preserve">%s</w:t></w:r></w:p>'
        % escape(text)
        for text in paragraphs
    )
    return _docx_body(body, extra)


def _pptx(slides, order=None):
    parts = {}
    relationships = []
    for number, paragraphs in enumerate(slides, 1):
        body = "".join(
            "<a:p><a:r><a:t>%s</a:t></a:r></a:p>" % escape(text)
            for text in paragraphs
        )
        parts["ppt/slides/slide%d.xml" % number] = (
            '<p:sld xmlns:p="%s" xmlns:a="%s"><p:cSld><p:spTree><p:sp>'
            "<p:txBody>%s</p:txBody></p:sp></p:spTree></p:cSld></p:sld>"
            % (P, A, body)
        )
        relationships.append(
            '<Relationship Id="rId%d" '
            'Type="%s/slide" Target="slides/slide%d.xml"/>'
            % (number, R, number)
        )
    if order is None:
        order = list(range(1, len(slides) + 1))
    slide_ids = "".join(
        '<p:sldId id="%d" r:id="rId%d"/>' % (255 + index, number)
        for index, number in enumerate(order, 1)
    )
    parts["ppt/presentation.xml"] = (
        '<p:presentation xmlns:p="%s" xmlns:r="%s">'
        "<p:sldIdLst>%s</p:sldIdLst></p:presentation>" % (P, R, slide_ids)
    )
    parts["ppt/_rels/presentation.xml.rels"] = (
        '<Relationships xmlns="%s">%s</Relationships>'
        % (PKG_RELS, "".join(relationships))
    )
    return _zip(parts)


def _sheet(rows):
    return (
        '<worksheet xmlns="%s"><sheetData>%s</sheetData></worksheet>'
        % (S, rows)
    )


def _xlsx(sheets, shared_xml=None):
    parts = {}
    sheet_defs = []
    relationships = []
    for number, (name, sheet_xml) in enumerate(sheets, 1):
        rel_id = "rId%d" % number
        sheet_defs.append(
            '<sheet name="%s" sheetId="%d" r:id="%s"/>'
            % (escape(name, {'"': "&quot;"}), number, rel_id)
        )
        parts["xl/worksheets/sheet%d.xml" % number] = sheet_xml
        relationships.append(
            '<Relationship Id="%s" Type="%s/worksheet" '
            'Target="worksheets/sheet%d.xml"/>' % (rel_id, R, number)
        )
    if shared_xml is not None:
        rel_id = "rId%d" % (len(sheets) + 1)
        relationships.append(
            '<Relationship Id="%s" Type="%s/sharedStrings" '
            'Target="sharedStrings.xml"/>' % (rel_id, R)
        )
        parts["xl/sharedStrings.xml"] = shared_xml
    parts["xl/workbook.xml"] = (
        '<workbook xmlns="%s" xmlns:r="%s"><sheets>%s</sheets></workbook>'
        % (S, R, "".join(sheet_defs))
    )
    parts["xl/_rels/workbook.xml.rels"] = (
        '<Relationships xmlns="%s">%s</Relationships>'
        % (PKG_RELS, "".join(relationships))
    )
    return _zip(parts)


def _minimal_pdf(lines):
    stream_lines = ["BT", "/F1 12 Tf", "72 720 Td"]
    for line in lines:
        escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream_lines.extend(["(%s) Tj" % escaped, "0 -18 Td"])
    stream_lines.append("ET")
    stream = "\n".join(stream_lines).encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>"
        ),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        (
            b"<< /Length "
            + str(len(stream)).encode("ascii")
            + b" >>\nstream\n"
            + stream
            + b"\nendstream"
        ),
    ]
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for number, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out.extend(("%d 0 obj\n" % number).encode("ascii"))
        out.extend(obj)
        out.extend(b"\nendobj\n")
    xref = len(out)
    out.extend(("xref\n0 %d\n" % (len(objects) + 1)).encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        out.extend(("%010d 00000 n \n" % offset).encode("ascii"))
    out.extend(
        (
            "trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (len(objects) + 1, xref)
        ).encode("ascii")
    )
    return bytes(out)


class _FakePage:
    def __init__(self, value):
        self.value = value

    def extract_text(self):
        if isinstance(self.value, Exception):
            raise self.value
        return self.value


def _fake_reader(pages, encrypted=False):
    class Reader:
        is_encrypted = encrypted

        def __init__(self, _stream, strict=False):
            self.pages = [_FakePage(value) for value in pages]

    return Reader


class TextExtractionTests(unittest.TestCase):
    def test_extensions_are_lowercase_dotted_and_cover_requested_formats(self):
        self.assertTrue({".txt", ".md", ".csv", ".docx", ".pptx", ".xlsx", ".pdf"}.issubset(docs.EXTENSIONS))
        for extension in docs.EXTENSIONS:
            self.assertTrue(extension.startswith("."))
            self.assertEqual(extension, extension.lower())

    def test_utf8_paragraphs_keep_line_ranges(self):
        items = docs.extract(
            "notes.TXT",
            b"Title\n\nFirst line\ncontinued\n\nSecond paragraph\n",
        )
        self.assertEqual(
            items,
            [
                ("L1", "Title"),
                ("L3-L4", "First line continued"),
                ("L6", "Second paragraph"),
            ],
        )

    def test_gb18030_and_utf8_bom(self):
        chinese = docs.extract("说明.txt", "标题\n\n第一段。".encode("gb18030"))
        self.assertEqual(chinese, [("L1", "标题"), ("L3", "第一段。")])
        bom = docs.extract("bom.txt", b"\xef\xbb\xbfBOM text")
        self.assertEqual(bom, [("L1", "BOM text")])

    def test_markdown_headings_lists_and_fenced_code(self):
        text = "\n".join(
            [
                "# 标题",
                "",
                "开头一行",
                "接着一行",
                "",
                "## 小节",
                "- 项一",
                "- 项二",
                "",
                "```py",
                "# 不是标题",
                'print("ok")',
                "```",
            ]
        )
        items = docs.extract("readme.md", text.encode("utf-8"))
        self.assertEqual(
            [locator for locator, _ in items],
            ["L1", "L3-L4", "L6", "L7", "L8", "L10-L13"],
        )
        self.assertEqual(items[0][1], "# 标题")
        self.assertEqual(items[1][1], "开头一行 接着一行")
        self.assertEqual(items[4][1], "- 项二")
        self.assertEqual(
            items[5][1],
            '```py\n# 不是标题\nprint("ok")\n```',
        )

    def test_code_and_csv_keep_individual_lines(self):
        code = docs.extract(
            "example.py",
            b"def f():\n    return 1\n\n# end\n",
        )
        self.assertEqual(
            code,
            [("L1", "def f():"), ("L2", "    return 1"), ("L4", "# end")],
        )
        csv = docs.extract("people.csv", b"name,age\nAlice,30\n\n")
        self.assertEqual(csv, [("L1", "name,age"), ("L2", "Alice,30")])

    def test_long_paragraph_splits_at_about_500_chars(self):
        source = "甲" * 1201
        items = docs.extract("long.txt", source.encode("utf-8"))
        self.assertEqual(
            [locator for locator, _ in items],
            ["L1·片段1/3", "L1·片段2/3", "L1·片段3/3"],
        )
        self.assertEqual([len(text) for _, text in items], [500, 500, 201])
        self.assertEqual("".join(text for _, text in items), source)

    def test_whole_file_limit_has_explicit_marker_and_counts_it(self):
        source = "\n\n".join(["甲" * 400] * 200)
        items = docs.extract("big.txt", source.encode("utf-8"))
        self.assertEqual(items[-1], (docs.TRUNCATION_LOCATOR, docs.TRUNCATION_MARKER))
        self.assertIn("已截断", items[-1][1])
        self.assertEqual(sum(len(text) for _, text in items), docs.MAX_TOTAL_CHARS)
        self.assertTrue(all(len(text) <= docs.PARAGRAPH_CHARS for _, text in items[:-1]))

    def test_binary_encoding_and_empty_input_errors_do_not_leak_data(self):
        with self.assertRaises(ValueError) as caught:
            docs.extract("private_name.txt", b"\x89PNG\r\n\x1a\n\x00SECRET_BODY")
        self.assertEqual(str(caught.exception), docs.ERROR_ENCODING)
        self.assertNotIn("private_name", str(caught.exception))
        self.assertNotIn("SECRET", str(caught.exception))
        with self.assertRaises(ValueError) as caught:
            docs.extract("invalid.txt", b"\x81")
        self.assertEqual(str(caught.exception), docs.ERROR_ENCODING)
        with self.assertRaises(ValueError) as caught:
            docs.extract("blank.txt", b" \n\t\n")
        self.assertEqual(str(caught.exception), docs.ERROR_NO_TEXT)

    def test_unsupported_invalid_and_oversized_inputs(self):
        for name in ("legacy.docm", "program.exe", "no_extension"):
            with self.assertRaises(ValueError) as caught:
                docs.extract(name, b"not relevant")
            self.assertEqual(str(caught.exception), docs.ERROR_UNSUPPORTED)
        with self.assertRaises(ValueError) as caught:
            docs.extract("data.txt", "text instead of bytes")
        self.assertEqual(str(caught.exception), docs.ERROR_INVALID)
        with patch.object(docs, "MAX_INPUT_BYTES", 8):
            with self.assertRaises(ValueError) as caught:
                docs.extract("large.txt", b"x" * 9)
        self.assertEqual(str(caught.exception), docs.ERROR_TOO_LARGE)
        self.assertEqual(docs.extract("UPPER.TXT", b"ok"), [("L1", "ok")])


class OoxmlExtractionTests(unittest.TestCase):
    def test_docx_merges_runs_and_uses_paragraph_numbers(self):
        body = (
            "<w:p><w:r><w:t>标题</w:t></w:r></w:p>"
            "<w:p><w:r><w:t>第一</w:t></w:r><w:r><w:t>段</w:t></w:r>"
            "<w:r><w:tab/><w:t>内容</w:t></w:r></w:p>"
            "<w:p/>"
            "<w:p><w:r><w:t>第二段</w:t></w:r></w:p>"
        )
        items = docs.extract("report.docx", _docx_body(body))
        self.assertEqual(
            items,
            [("段落1", "标题"), ("段落2", "第一段 内容"), ("段落4", "第二段")],
        )

    def test_docx_nested_paragraph_is_not_duplicated_and_limits_apply(self):
        body = (
            "<w:p><w:r><w:t>外层</w:t></w:r><w:r><w:drawing><w:txbxContent>"
            "<w:p><w:r><w:t>框内</w:t></w:r></w:p>"
            "</w:txbxContent></w:drawing></w:r><w:r><w:t>末尾</w:t></w:r></w:p>"
        )
        self.assertEqual(
            docs.extract("nested.docx", _docx_body(body)),
            [("段落1", "外层末尾"), ("段落2", "框内")],
        )
        many = docs.extract("many.docx", _docx(["甲" * 400] * 151))
        self.assertEqual(many[-1], (docs.TRUNCATION_LOCATOR, docs.TRUNCATION_MARKER))
        self.assertEqual(sum(len(text) for _, text in many), docs.MAX_TOTAL_CHARS)

    def test_docx_rejects_macros_unsafe_zip_and_unsafe_xml(self):
        macro_doc = _docx(["text"], {"word/vbaProject.bin": b"not executed"})
        with self.assertRaises(ValueError) as caught:
            docs.extract("macro.docx", macro_doc)
        self.assertEqual(str(caught.exception), docs.ERROR_MACRO)

        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            archive.writestr(zipfile.ZipInfo("../escape.xml"), b"x")
        with self.assertRaises(ValueError) as caught:
            docs.extract("traversal.docx", stream.getvalue())
        self.assertEqual(str(caught.exception), docs.ERROR_UNSAFE_ZIP)

        dtd_xml = (
            '<!DOCTYPE document [<!ENTITY x "boom">]>'
            '<w:document xmlns:w="%s"><w:body><w:p><w:r><w:t>&x;</w:t>'
            "</w:r></w:p></w:body></w:document>" % W
        )
        with self.assertRaises(ValueError) as caught:
            docs.extract("entity.docx", _zip({"word/document.xml": dtd_xml}))
        self.assertEqual(str(caught.exception), docs.ERROR_XML_UNSAFE)

    def test_zip_limits_corruption_and_encrypted_container(self):
        three_members = _docx(["ok"], {"word/a.txt": b"a", "word/b.txt": b"b"})
        with patch.object(docs, "MAX_ZIP_MEMBERS", 2):
            with self.assertRaises(ValueError) as caught:
                docs.extract("many.docx", three_members)
        self.assertEqual(str(caught.exception), docs.ERROR_LIMIT)

        with patch.object(docs, "MAX_ZIP_UNCOMPRESSED_TOTAL", 10):
            with self.assertRaises(ValueError) as caught:
                docs.extract("huge.docx", _docx(["more than ten bytes"]))
        self.assertEqual(str(caught.exception), docs.ERROR_LIMIT)

        for payload in (b"not a zip", b"PK\x03\x04broken"):
            with self.assertRaises(ValueError) as caught:
                docs.extract("broken.docx", payload)
            self.assertEqual(str(caught.exception), docs.ERROR_CORRUPT)
        with self.assertRaises(ValueError) as caught:
            docs.extract("locked.docx", docs._OLE_SIGNATURE + b"\x00" * 32)
        self.assertEqual(str(caught.exception), docs.ERROR_ENCRYPTED)
        with self.assertRaises(ValueError) as caught:
            docs.extract("empty.docx", _docx(["", "   "]))
        self.assertEqual(str(caught.exception), docs.ERROR_NO_TEXT)

    def test_pptx_uses_presentation_slide_order(self):
        data = _pptx([["第一张", "第一张正文"], ["第二张", "第二张正文"]], [2, 1])
        items = docs.extract("slides.pptx", data)
        self.assertEqual(
            items,
            [
                ("第1页·段落1", "第二张"),
                ("第1页·段落2", "第二张正文"),
                ("第2页·段落1", "第一张"),
                ("第2页·段落2", "第一张正文"),
            ],
        )

    def test_xlsx_sheets_shared_strings_inline_values_and_row_numbers(self):
        shared = (
            '<sst xmlns="%s"><si><t>Hello</t></si><si><r><t>Rich</t></r>'
            '<r><t xml:space="preserve"> Text</t></r><rPh><t>skip</t></rPh></si></sst>'
            % S
        )
        rows = (
            '<row r="1"><c r="A1" t="s"><v>0</v></c>'
            '<c r="C1" t="inlineStr"><is><t>内联</t></is></c></row>'
            '<row r="3"><c r="A3"><v>42</v></c><c r="B3" t="b"><v>1</v></c>'
            '<c r="C3" t="str"><f>1+1</f><v>2</v></c></row>'
            '<row><c t="s"><v>1</v></c></row>'
        )
        other = '<row r="1"><c r="A1" t="inlineStr"><is><t>第二表</t></is></c></row>'
        data = _xlsx([("数据", _sheet(rows)), ("Other", _sheet(other))], shared)
        items = docs.extract("Book.XLSX", data)
        self.assertEqual(
            items,
            [
                ("工作表「数据」第1行", "A: Hello | C: 内联"),
                ("工作表「数据」第3行", "A: 42 | B: TRUE | C: 2"),
                ("工作表「数据」第4行", "A: Rich Text"),
                ("工作表「Other」第1行", "A: 第二表"),
            ],
        )

    def test_xlsx_bad_shared_index_and_dtd_are_fixed_errors(self):
        bad_index = _xlsx(
            [("Sheet1", _sheet('<row r="1"><c r="A1" t="s"><v>0</v></c></row>'))],
            '<sst xmlns="%s"></sst>' % S,
        )
        with self.assertRaises(ValueError) as caught:
            docs.extract("bad.xlsx", bad_index)
        self.assertEqual(str(caught.exception), docs.ERROR_CORRUPT)

        dtd = '<?xml version="1.0"?><!DOCTYPE worksheet [<!ENTITY x "boom">]><worksheet xmlns="%s"/>' % S
        with self.assertRaises(ValueError) as caught:
            docs.extract("entity.xlsx", _xlsx([("Sheet1", dtd)]))
        self.assertEqual(str(caught.exception), docs.ERROR_XML_UNSAFE)


class PdfExtractionTests(unittest.TestCase):
    def test_missing_pypdf_has_a_fixed_error(self):
        with patch.object(docs, "_load_pdf_reader", side_effect=ImportError):
            with self.assertRaises(ValueError) as caught:
                docs.extract("scan.pdf", FAKE_PDF)
        self.assertEqual(str(caught.exception), docs.ERROR_PDF_DEPENDENCY)

    def test_pdf_reader_pages_become_page_and_paragraph_locators(self):
        reader = _fake_reader(["第一段\n\n第二段", "Second page"])
        with patch.object(docs, "_load_pdf_reader", return_value=reader):
            items = docs.extract("paper.pdf", FAKE_PDF)
        self.assertEqual(
            items,
            [
                ("第1页·段落1", "第一段"),
                ("第1页·段落2", "第二段"),
                ("第2页·段落1", "Second page"),
            ],
        )

    def test_pdf_encrypted_scanned_garbled_and_broken_are_distinct(self):
        cases = [
            (_fake_reader(["hidden"], encrypted=True), docs.ERROR_ENCRYPTED),
            (_fake_reader([None, "  "]), docs.ERROR_SCANNED),
            (_fake_reader(["\ufffd" * 20]), docs.ERROR_PDF_GARBLED),
            (_fake_reader([RuntimeError("bad page")]), docs.ERROR_CORRUPT),
        ]
        for reader, message in cases:
            with patch.object(docs, "_load_pdf_reader", return_value=reader):
                with self.assertRaises(ValueError) as caught:
                    docs.extract("private.pdf", FAKE_PDF)
            self.assertEqual(str(caught.exception), message)
            self.assertNotIn("private", str(caught.exception))
        with self.assertRaises(ValueError) as caught:
            docs.extract("broken.pdf", b"%PDF-1.4\nmissing end marker")
        self.assertEqual(str(caught.exception), docs.ERROR_CORRUPT)

    @unittest.skipUnless(HAS_PYPDF, "本机未安装 pypdf")
    def test_real_pypdf_extracts_synthetic_text_pdf(self):
        items = docs.extract("synthetic.pdf", _minimal_pdf(["Hello PDF", "Second line"]))
        joined = " ".join(text for _, text in items)
        self.assertIn("Hello PDF", joined)
        self.assertIn("Second line", joined)
        self.assertEqual(items[0][0], "第1页·段落1")

    @unittest.skipUnless(HAS_PYPDF, "本机未安装 pypdf")
    def test_real_pypdf_encrypted_scanned_and_corrupt(self):
        from pypdf import PdfWriter

        writer = PdfWriter()
        writer.add_blank_page(width=72, height=72)
        writer.encrypt("secret")
        stream = io.BytesIO()
        writer.write(stream)
        with self.assertRaises(ValueError) as caught:
            docs.extract("locked.pdf", stream.getvalue())
        self.assertEqual(str(caught.exception), docs.ERROR_ENCRYPTED)

        writer = PdfWriter()
        writer.add_blank_page(width=72, height=72)
        stream = io.BytesIO()
        writer.write(stream)
        with self.assertRaises(ValueError) as caught:
            docs.extract("blank.pdf", stream.getvalue())
        self.assertEqual(str(caught.exception), docs.ERROR_SCANNED)

        with self.assertRaises(ValueError) as caught:
            docs.extract("broken.pdf", b"%PDF-1.4\nbroken\n%%EOF\n")
        self.assertEqual(str(caught.exception), docs.ERROR_CORRUPT)


if __name__ == "__main__":
    unittest.main()
