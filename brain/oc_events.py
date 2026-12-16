"""Parse OpenCode v1 ``run --format json`` output.

This module is a pure parser: it starts no process and does not retry work.
The returned text is only the final text delivered with a matching ``stop``;
it is not evidence that the task's business acceptance criteria were met.
"""
from __future__ import annotations

import json
import re

from .model import ModelError

__all__ = ["parse_events"]

_TOOL_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_THINK_OPEN = re.compile(r"<think>", re.IGNORECASE)
_THINK_BLOCK = re.compile(r"<think>.*?(?:</think>|$)", re.IGNORECASE | re.DOTALL)
_THINK_CLOSE = re.compile(r"</think>", re.IGNORECASE)


def _message_id(part) -> str:
    value = part.get("messageID")
    return value.strip() if isinstance(value, str) else ""


def _strip_thinking(text: str) -> str:
    # Keep this deliberately local: never rely on process output paths or logs.
    cleaned = _THINK_BLOCK.sub("", text)
    if _THINK_CLOSE.search(cleaned):
        # The opening tag may have belonged to an earlier text part that was
        # excluded as progress. Only text after the last close is usable.
        cleaned = _THINK_CLOSE.split(cleaned)[-1]
    # A stray opening tag (for example in an interrupted stream) is not text
    # we should expose as the final answer.
    if _THINK_OPEN.search(cleaned):
        cleaned = _THINK_OPEN.split(cleaned)[0]
    return cleaned.strip()


def _parse_events(raw: bytes) -> tuple[str, list[str]]:
    if not isinstance(raw, (bytes, bytearray, memoryview)):
        raise ModelError("OpenCode 事件流格式无效", kind="invalid_events")
    try:
        content = bytes(raw).decode("utf-8-sig")
    except (UnicodeDecodeError, ValueError):
        raise ModelError("OpenCode 事件流不是有效的 UTF-8 文本", kind="invalid_encoding") from None

    texts: dict[str, list[str]] = {}
    last_finish_reason = ""
    last_finish_message = ""
    tools: list[str] = []
    seen_tools: set[str] = set()

    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or not line.startswith("{"):
            # Underlying CLIs may emit a banner or a plain log line before the
            # JSONL stream. Those are not events.
            continue
        try:
            event = json.loads(line)
        except (json.JSONDecodeError, RecursionError):
            # A line that begins an event object but is not complete JSON is
            # indistinguishable from a cut-off stream and must not be ignored.
            raise ModelError("OpenCode 事件流被截断或格式无效", kind="truncated_events") from None
        if not isinstance(event, dict):
            continue

        event_type = event.get("type")
        if event_type == "error":
            # Never include event.error/message/data: those often contain
            # provider bodies, local paths, or request details.
            raise ModelError("OpenCode 返回了错误事件", kind="opencode_error")
        part = event.get("part")
        if event_type == "step_finish":
            part = part if isinstance(part, dict) else {}
            reason = part.get("reason")
            last_finish_reason = reason.strip() if isinstance(reason, str) else ""
            last_finish_message = _message_id(part)
            continue
        if not isinstance(part, dict):
            continue

        if event_type == "text":
            # Reasoning events use another top-level type and are ignored. Be
            # defensive about a text envelope carrying a reasoning part type.
            part_type = part.get("type")
            if part_type is not None and (
                not isinstance(part_type, str) or part_type.lower() in {"reasoning", "thinking"}
            ):
                continue
            message_id = _message_id(part)
            text = part.get("text")
            if message_id and isinstance(text, str):
                piece = text.strip()
                if piece:
                    texts.setdefault(message_id, []).append(piece)
        elif event_type == "tool_use":
            tool = part.get("tool")
            if isinstance(tool, str) and _TOOL_NAME.fullmatch(tool) and tool not in seen_tools:
                seen_tools.add(tool)
                tools.append(tool)

    if last_finish_reason != "stop" or not last_finish_message:
        raise ModelError("OpenCode 事件流缺少最终停止事件", kind="missing_stop")
    pieces = texts.get(last_finish_message)
    if not pieces:
        raise ModelError("OpenCode 最终消息没有可用文本", kind="missing_text")
    final_text = _strip_thinking("\n\n".join(pieces))
    if not final_text:
        raise ModelError("OpenCode 最终消息没有可用文本", kind="missing_text")
    return final_text, tools


def parse_events(raw: bytes) -> tuple[str, list[str]]:
    """Return ``(final_text, tools)`` from one OpenCode v1 JSONL byte stream.

    Blank and non-JSON log lines are ignored. Text is accepted only when its
    part has the same ``messageID`` as a ``step_finish`` whose reason is
    ``stop``. Reasoning/progress text is ignored and ``<think>`` blocks are
    removed from the final answer. Tool names come only from ``tool_use``
    events and must be ASCII identifiers; first-seen order is preserved.

    Any malformed/truncated event object, ``error`` event, missing stop, or
    missing final text raises a fixed-message :class:`ModelError`. No raw
    event text, path, tool name, or detailed error is included in an error.
    Tool errors do not prevent a later valid stop from being returned.
    """
    try:
        return _parse_events(raw)
    except ModelError as exc:
        safe_error = exc
    except Exception:
        safe_error = ModelError("OpenCode 事件流解析失败", kind="invalid_events")
    safe_error.__cause__ = None
    safe_error.__context__ = None
    safe_error.__suppress_context__ = True
    raise safe_error.with_traceback(None)
