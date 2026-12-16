"""Offline synthetic tests for the OpenCode v1 JSONL result parser."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from brain.model import ModelError  # noqa: E402
from brain.oc_events import parse_events  # noqa: E402


def lines(*items):
    parts = []
    for item in items:
        parts.append(item if isinstance(item, str) else json.dumps(item, ensure_ascii=False))
    return "\n".join(parts).encode("utf-8")


def text(message_id, value, **part_extra):
    part = dict(messageID=message_id, text=value)
    part.update(part_extra)
    return dict(type="text", part=part)


def finish(message_id, reason="stop"):
    return dict(type="step_finish", part=dict(messageID=message_id, reason=reason))


def tool(name, state="completed", **extra):
    part = dict(tool=name, state=dict(status=state))
    part.update(extra)
    return dict(type="tool_use", part=part)


class ParseSuccessTests(unittest.TestCase):
    def test_only_matching_final_message_text_is_returned(self):
        raw = lines(
            "INFO banner: synthetic path C:/PRIVATE_BANNER should be ignored",
            text("msg-progress", "先调用工具，这段中间说明不应返回"),
            dict(type="tool_use", part={"messageID": "msg-progress", "tool": "read"}),
            finish("msg-progress", "tool-calls"),
            text("msg-final", "最终第一段"),
            text("msg-final", "最终第二段"),
            finish("msg-final", "stop"),
            "trailing plain log line C:/PRIVATE_TRAILER",
        )
        result = parse_events(raw)
        self.assertEqual(result, ("最终第一段\n\n最终第二段", ["read"]))
        self.assertIsInstance(result, tuple)
        self.assertIsInstance(result[1], list)
        self.assertNotIn("PRIVATE", str(result))

    def test_missing_trailing_newline_and_blank_lines_are_valid(self):
        raw = lines("", text("m", "无尾换行也可解析"), finish("m"))
        self.assertEqual(parse_events(raw), ("无尾换行也可解析", []))

    def test_non_json_and_non_event_json_lines_are_ignored(self):
        raw = lines(
            "plain warning without JSON",
            "null",
            "42",
            '"scalar"',
            "[]",
            dict(type="unknown-event", part=dict(messageID="m", text="ignored")),
            dict(type="reasoning", part=dict(messageID="m", text="chain of thought")),
            text("m", "答案", **{"type": "reasoning"}),
            text("m", "枚举字段不是字符串也忽略", **{"type": []}),
            text("m", None),
            text("m", 123),
            text("", "no message id"),
            text("m", "真正答案"),
            finish("m", " stop "),
        )
        self.assertEqual(parse_events(raw), ("真正答案", []))

    def test_think_blocks_are_removed_from_final_text(self):
        raw = lines(
            text("m", "<think>PRIVATE_REASONING 路径 /secret/private</think>答案"),
            finish("m"),
        )
        result = parse_events(raw)
        self.assertEqual(result, ("答案", []))
        self.assertNotIn("PRIVATE_REASONING", str(result))

    def test_think_across_text_parts_and_unclosed_think_are_removed(self):
        raw = lines(
            text("m", "<THINK>隐藏第一段"),
            text("m", "仍然隐藏</think>最终结论"),
            finish("m"),
        )
        self.assertEqual(parse_events(raw), ("最终结论", []))

        raw = lines(text("m", "可交付部分<think>未闭合的推理内容"), finish("m"))
        self.assertEqual(parse_events(raw), ("可交付部分", []))

        raw = lines(text("m", "遗留的思维片段</think>最终答案"), finish("m"))
        self.assertEqual(parse_events(raw), ("最终答案", []))

    def test_only_think_text_is_missing_final_text(self):
        raw = lines(text("m", "<think>只有隐藏推理</think>   "), finish("m"))
        self._assert_safe_error(raw, "missing_text", ["隐藏推理"])

    def test_tool_names_are_valid_identifiers_deduplicated_in_first_order(self):
        raw = lines(
            tool("read"),
            tool("grep"),
            tool("read"),
            tool("read_file2"),
            tool("_private_tool"),
            tool("A1"),
            tool("bad name"),
            tool("../escape"),
            tool("bash;id"),
            tool("工具"),
            tool("1read"),
            tool("read.tool"),
            tool("read-tool"),
            tool(""),
            tool(None),
            tool(123),
            dict(type="tool_use", part={"messageID": "m", "tool": "read"}, root_tool="root_only"),
            dict(type="tool_use", tool="root_only", part={}),
            text("m", "完成"),
            finish("m"),
        )
        self.assertEqual(
            parse_events(raw),
            ("完成", ["read", "grep", "read_file2", "_private_tool", "A1"]),
        )

    def test_tool_errors_can_be_retried_and_final_stop_is_still_text_only(self):
        raw = lines(
            dict(
                type="tool_use",
                part={
                    "messageID": "m",
                    "tool": "bash",
                    "state": {
                        "status": "error",
                        "error": "ENOENT /private/path PRIVATE_TOOL_ERROR",
                    },
                },
            ),
            tool("bash", state="completed"),
            tool("read", state="error"),
            text("m", "重试后返回的交付文本"),
            finish("m"),
        )
        text_out, tools = parse_events(raw)
        self.assertEqual(text_out, "重试后返回的交付文本")
        self.assertEqual(tools, ["bash", "read"])
        self.assertNotIn("PRIVATE_TOOL_ERROR", text_out + "".join(tools))
        # The parser returns delivered text, not a business-success verdict.
        self.assertNotIn("成功", text_out)

    def test_last_valid_stop_selects_its_own_message(self):
        raw = lines(
            text("old", "旧停止消息"),
            finish("old", "stop"),
            text("new", "新的最终消息"),
            finish("new", "stop"),
        )
        self.assertEqual(parse_events(raw), ("新的最终消息", []))

    def test_stop_followed_by_non_stop_finish_is_not_final(self):
        raw = lines(
            text("old", "旧停止消息"),
            finish("old", "stop"),
            text("new", "后续进度"),
            finish("new", "tool-calls"),
        )
        with self.assertRaises(ModelError) as caught:
            parse_events(raw)
        self.assertEqual(caught.exception.kind, "missing_stop")
        self.assertNotIn("旧停止消息", str(caught.exception))

    def test_bom_crlf_and_large_utf8_text_are_supported(self):
        raw = b"\xef\xbb\xbf" + lines(
            text("m", "第一行\r\n第二行"),
            finish("m"),
        ).replace(b"\n", b"\r\n")
        self.assertEqual(parse_events(raw), ("第一行\r\n第二行", []))

    def _assert_safe_error(self, raw, kind, needles):
        with self.assertRaises(ModelError) as caught:
            parse_events(raw)
        error = caught.exception
        self.assertEqual(error.kind, kind)
        self.assertTrue(str(error))
        for value in (str(error), repr(error), repr(error.args)):
            for needle in needles:
                self.assertNotIn(needle, value)
        self.assertIsNone(error.__cause__)
        self.assertIsNone(error.__context__)


class ParseFailureTests(unittest.TestCase):
    def assert_safe_error(self, raw, kind, needles=()):
        with self.assertRaises(ModelError) as caught:
            parse_events(raw)
        error = caught.exception
        self.assertEqual(error.kind, kind)
        self.assertTrue(str(error))
        for value in (str(error), repr(error), repr(error.args)):
            for needle in needles:
                self.assertNotIn(needle, value)
        self.assertIsNone(error.__cause__)
        self.assertIsNone(error.__context__)

    def test_error_event_is_rejected_without_leaking_details_or_paths(self):
        secret = "PRIVATE_PROVIDER_BODY_TOKEN=abc123"
        path = "C:/private/customer-secret/file.txt"
        raw = lines(
            text("m", "部分文本"),
            {
                "type": "error",
                "error": {"message": secret, "data": {"message": path}},
            },
        )
        self.assert_safe_error(raw, "opencode_error", [secret, path, "error"])

    def test_error_event_after_stop_still_fails(self):
        raw = lines(
            text("m", "已生成文本"),
            finish("m", "stop"),
            {"type": "error", "error": {"message": "PRIVATE_LATE_ERROR"}},
        )
        self.assert_safe_error(raw, "opencode_error", ["PRIVATE_LATE_ERROR", "已生成文本"])

    def test_missing_stop_and_non_stop_reasons_fail(self):
        raw = lines(text("m", "没有结束事件"), finish("m", "tool-calls"))
        self.assert_safe_error(raw, "missing_stop", ["没有结束事件"])

        raw = lines(text("m", "旧 reason"), finish("m", "done"))
        self.assert_safe_error(raw, "missing_stop", ["旧 reason"])

        raw = lines(text("m", "空 stop 的 messageID"), {"type": "step_finish", "part": {"reason": "stop"}})
        self.assert_safe_error(raw, "missing_stop", ["空 stop 的 messageID"])

    def test_stop_without_text_for_that_message_is_missing_final_text(self):
        raw = lines(
            text("progress", "中间进度不应作为最终文本"),
            text("other", "不匹配的文本"),
            finish("progress", "tool-calls"),
            finish("final", "stop"),
        )
        self.assert_safe_error(raw, "missing_text", ["中间进度", "不匹配的文本"])

    def test_text_without_any_stop_is_rejected(self):
        raw = lines(text("m", "只有文本"), "plain non-json line")
        self.assert_safe_error(raw, "missing_stop", ["只有文本"])

    def test_completely_non_json_stream_is_not_mistaken_for_an_empty_success(self):
        self.assert_safe_error(b"banner\nplain text\n", "missing_stop", ["banner", "plain text"])

    def test_truncated_event_line_raises_safe_error(self):
        broken = '{"type":"text","part":{"messageID":"m","text":"PRIVATE_TRUNCATED_CONTENT_PATH'
        raw = lines(text("m", "ok"), finish("m", "stop")) + b"\n" + broken.encode("utf-8")
        self.assert_safe_error(
            raw,
            "truncated_events",
            ["PRIVATE_TRUNCATED_CONTENT_PATH", '"type":"text"', "messageID"],
        )

    def test_truncated_utf8_raises_safe_encoding_error(self):
        raw = lines(text("m", "正常"), finish("m", "stop")) + b"\n\xff\xfe"
        self.assert_safe_error(raw, "invalid_encoding", ["PRIVATE", "\udcff"])

    def test_invalid_raw_type_is_a_model_error(self):
        for raw in (None, "text", 42, [], {}):
            with self.subTest(raw=raw):
                self.assert_safe_error(raw, "invalid_events", ["text"])

    def test_stop_requires_text_and_invalid_text_shapes_do_not_crash(self):
        raw = lines(
            dict(type="text", part="not-a-dict"),
            dict(type="text", part={"messageID": "m", "text": ["not", "string"]}),
            finish("m"),
        )
        self.assert_safe_error(raw, "missing_text", ["not-a-dict", "not string"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
