"""Parse a local directory exploration request without touching the filesystem.

The parser only recognizes a deliberately conservative subset of Chinese
natural language.  It is a text boundary, not a replacement for validating
directory existence, permissions, links, or drive types in ``indexer``.
"""

from __future__ import annotations

import re

__all__ = ["parse_request"]

_MAX_PATHS = 8
_MAX_DAYS = 366
_DEFAULT_DAYS = 30
_MAX_QUESTION = 500
_MAX_PATH = 1024

_ERR_MISSING = (
    "没有找到本机绝对目录，请用盘符开头的 Windows 路径或斜杠开头的 POSIX 路径，"
    "并用引号或标点分隔。"
)
_ERR_BOUNDARY = (
    "无法确定路径的边界：未加引号的路径不能含空格。"
    "请用引号包住完整路径，或在路径与说明之间加逗号、换行。"
)
_ERR_DIRECTORY_EXCLUSION = (
    "检测到不去看、不要读或排除某目录的限定，无法确认授权范围；"
    "请只列出要查看的目录。"
)

# Closing quote pairs.  A quote is treated as a path wrapper only when its
# contents look like a path; ordinary quoted prose remains part of the request.
_QUOTE_PAIRS = {
    '"': '"',
    "'": "'",
    "“": "”",
    "‘": "’",
    "「": "」",
    "『": "』",
    "`": "`",
}

# Characters that end an unquoted path.  Dots, hyphens and plus signs stay in
# the token because they are common in directory names.
_PATH_STOP = frozenset(
    " \t\r\n\v\f\u00a0\u3000"
    "，,。；;：:！!？?、…—"
    "（）()【】[]{}｛｝〈〉《》「」『』“”‘’\"'`<>|*"
)
_HORIZONTAL_SPACE = frozenset(" \t\u00a0\u3000")


def _mask_spans(text: str, mentions: list[tuple[int, int, str, bool]], fill: str = " ") -> str:
    pieces: list[str] = []
    cursor = 0
    for start, end, _path, _quoted in mentions:
        pieces.append(text[cursor:start])
        pieces.append(fill)
        cursor = end
    pieces.append(text[cursor:])
    return "".join(pieces)


def _is_boundary(text: str, index: int) -> bool:
    if index == 0:
        return True
    previous = text[index - 1]
    if previous.isspace() or ord(previous) > 127:
        return True
    return not (previous.isalnum() or previous in "._-\\/")


def _is_posix_boundary(text: str, index: int) -> bool:
    """POSIX paths need real separation from preceding prose punctuation."""
    if index == 0:
        return True
    previous = text[index - 1]
    return previous.isspace() or previous in _PATH_STOP or previous in "=+"


def _reject_urls(text: str) -> None:
    # Reject a URL wherever it appears.  In particular, do not let the path
    # scanner mistake the slash portion of a URL for a POSIX path.
    if re.search(
        r"[A-Za-z][A-Za-z0-9+.-]*://|\bwww\.[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+",
        text,
        re.IGNORECASE,
    ):
        raise ValueError("不支持网址或网络地址，请只提供本机绝对目录。")


def _has_parent_traversal(raw: str) -> bool:
    return any(part == ".." for part in re.split(r"[\\/]", raw))


def _validate_windows_path(raw: str) -> None:
    if len(raw) > _MAX_PATH:
        raise ValueError("目录路径过长，请缩短后重试。")
    if not re.match(r"^[A-Za-z]:[\\/]", raw):
        raise ValueError("目录必须是带盘符和根斜线的 Windows 绝对路径。")
    if any(ord(ch) < 32 for ch in raw):
        raise ValueError("目录路径包含无效的控制字符。")
    if _has_parent_traversal(raw):
        raise ValueError("目录路径不能包含上级穿越（..），请使用明确的目录。")
    segments = re.split(r"[\\/]", raw[2:])
    # Windows strips trailing dots and spaces from path components.  Treat a
    # component made only of dots/spaces as unsafe rather than letting forms
    # such as ".. " act as an alias for a parent directory.
    if any(".." in part and part.rstrip(" .") == "" for part in segments):
        raise ValueError("目录路径不能包含上级穿越（..），请使用明确的目录。")
    if all(part in ("", ".") for part in segments):
        raise ValueError("不能直接使用磁盘根目录，请指定具体的工作目录。")
    body = raw[3:]
    if any(ch in "*?" for ch in body):
        raise ValueError("目录路径不支持通配符，请逐个指定具体目录。")
    if any(ch in '<>:"|' for ch in body):
        raise ValueError("目录路径包含无效字符，请检查后重试。")


def _validate_posix_path(raw: str) -> None:
    if len(raw) > _MAX_PATH:
        raise ValueError("目录路径过长，请缩短后重试。")
    if raw.startswith("//") or raw.startswith("\\\\"):
        raise ValueError("不支持 UNC 或网络共享路径，请使用本机绝对目录。")
    if not raw.startswith("/"):
        raise ValueError("目录必须是以斜杠开头的 POSIX 绝对路径。")
    if any(ord(ch) < 32 for ch in raw):
        raise ValueError("目录路径包含无效的控制字符。")
    if any(ch in "*?" for ch in raw):
        raise ValueError("目录路径不支持通配符，请逐个指定具体目录。")
    if any(part == ".." for part in raw.split("/")):
        raise ValueError("目录路径不能包含上级穿越（..），请使用明确的目录。")
    if all(part in ("", ".") for part in raw.split("/")):
        raise ValueError("不能直接使用磁盘根目录，请指定具体的工作目录。")


def _looks_like_quoted_path(content: str) -> bool:
    if not content:
        return False
    if re.match(r"^[A-Za-z]:", content):
        return True
    if content.startswith(("/", "\\", "./", ".\\", "../", "..\\", "~/", "~\\")):
        return True
    if "\\" in content and not any(char.isspace() for char in content):
        return True
    return bool(re.fullmatch(r"[A-Za-z0-9_.\-]+(?:/[A-Za-z0-9_.\-]+)+/?", content))


def _validate_quoted_path(raw: str) -> None:
    if raw.startswith("//") or raw.startswith("\\\\"):
        raise ValueError("不支持 UNC 或网络共享路径，请使用本机绝对目录。")
    if re.match(r"^[A-Za-z]:[\\/]", raw):
        _validate_windows_path(raw)
        return
    if raw.startswith("/"):
        _validate_posix_path(raw)
        return
    if re.match(r"^[A-Za-z]:", raw):
        raise ValueError("目录必须是带盘符和根斜线的 Windows 绝对路径。")
    if raw.startswith("~"):
        raise ValueError("不支持相对路径或主目录简写，请使用本机绝对目录。")
    if raw.startswith(("./", ".\\", "../", "..\\")) or "\\" in raw or "/" in raw:
        raise ValueError("不支持相对路径，请使用完整的本机绝对目录。")
    if raw.startswith("\\"):
        raise ValueError("不能使用只以反斜线开头的路径，请使用完整的 Windows 绝对路径。")
    raise ValueError("没有找到本机绝对目录，请提供完整的绝对路径。")


def _drive_starts_at(text: str, index: int) -> bool:
    return (
        index + 2 < len(text)
        and text[index].isascii()
        and text[index].isalpha()
        and text[index + 1] == ":"
        and text[index + 2] in "\\/"
    )


def _reject_following_glob(text: str, index: int) -> None:
    if index >= len(text):
        return
    following = text[index]
    if following in "*[":
        raise ValueError("目录路径不支持通配符，请逐个指定具体目录。")
    if following == "?":
        nxt = text[index + 1] if index + 1 < len(text) else ""
        # A question mark followed directly by path-like ASCII is probably a
        # wildcard; after whitespace, punctuation or Chinese it is punctuation.
        if nxt and nxt.isascii() and not nxt.isspace() and nxt not in _PATH_STOP:
            raise ValueError("目录路径不支持通配符，请逐个指定具体目录。")


def _scan_mentions(text: str) -> list[tuple[int, int, str, bool]]:
    mentions: list[tuple[int, int, str, bool]] = []
    cursor = 0
    length = len(text)
    while cursor < length:
        char = text[cursor]

        if char in _QUOTE_PAIRS:
            closing = text.find(_QUOTE_PAIRS[char], cursor + 1)
            if closing != -1:
                outside = text[cursor + 1 : closing]
                content = outside.strip()
                if _looks_like_quoted_path(content):
                    if "\n" in content or "\r" in content:
                        raise ValueError("引号内的目录不能包含换行，请每行写一个目录。")
                    _validate_quoted_path(content)
                    mentions.append((cursor, closing + 1, content, True))
                    cursor = closing + 1
                    continue
            cursor += 1
            continue

        boundary = _is_boundary(text, cursor)
        if boundary:
            if text.startswith("\\\\", cursor) or text.startswith("//", cursor):
                raise ValueError("不支持 UNC 或网络共享路径，请使用本机绝对目录。")
            if (
                char == "\\"
                and _is_posix_boundary(text, cursor)
                and cursor + 1 < length
            ):
                nxt = text[cursor + 1]
                if not nxt.isspace() and nxt not in _PATH_STOP:
                    raise ValueError(
                        "不能使用只以反斜线开头的路径，请使用完整的 Windows 绝对目录。"
                    )
            if text.startswith(("./", ".\\", "../", "..\\", "~/", "~\\"), cursor):
                raise ValueError("不支持相对路径或主目录简写，请使用本机绝对目录。")

        if boundary and _drive_starts_at(text, cursor):
            end = cursor + 3
            while end < length and text[end] not in _PATH_STOP:
                end += 1
            _reject_following_glob(text, end)
            raw = text[cursor:end]
            trimmed_end = end
            if raw.endswith(".") and not raw.endswith(".."):
                raw = raw[:-1]
                trimmed_end -= 1
            _validate_windows_path(raw)
            _reject_glued_time(raw)
            _reject_glued_intent(raw)
            mentions.append((cursor, trimmed_end, raw, False))
            cursor = trimmed_end
            continue

        if _is_posix_boundary(text, cursor) and char == "/" and not text.startswith("//", cursor):
            end = cursor + 1
            while end < length and text[end] not in _PATH_STOP:
                end += 1
            _reject_following_glob(text, end)
            raw = text[cursor:end]
            trimmed_end = end
            if raw.endswith(".") and not raw.endswith(".."):
                raw = raw[:-1]
                trimmed_end -= 1
            _validate_posix_path(raw)
            _reject_glued_time(raw)
            _reject_glued_intent(raw)
            mentions.append((cursor, trimmed_end, raw, False))
            cursor = trimmed_end
            continue

        # Drive-relative forms such as "D:project\src" are not absolute.  Do
        # not flag ordinary "A:说明" prose that lacks any path separator.
        if boundary and cursor + 1 < length and text[cursor].isascii() and text[cursor].isalpha():
            if text[cursor + 1] == ":" and not (
                cursor + 2 < length and text[cursor + 2] in "\\/"
            ):
                end = cursor + 2
                while end < length and text[end] not in _PATH_STOP:
                    end += 1
                candidate = text[cursor:end]
                after_colon = candidate[2:]
                if (
                    ("\\" in candidate or "/" in candidate)
                    or after_colon[:1].isascii()
                    and after_colon[:1].isalnum()
                ):
                    raise ValueError(
                        "目录必须是带盘符和根斜线的 Windows 绝对路径。"
                    )
        cursor += 1
    return mentions


# A duration expression.  Months and years use the documented fixed averages
# of 30 and 365 days; only integer results in 1..366 are accepted.
_NUM = r"(?:[0-9]+|[零〇一二两三四五六七八九十百]+)"
_DURATION_BODY = (
    r"(?:(?P<prefix>最近|近|过去|这|本|前)\s*)?"
    r"(?:(?P<num>" + _NUM + r")\s*"
    r"(?P<unit>个?月|个?星期|个?礼拜|个?周|个?季度|天|日|年)"
    r"|(?P<half>半)\s*个?\s*(?P<half_unit>月|年))"
    r"(?P<suffix>以内|之内|内)?"
)
_DURATION_RE = re.compile(
    r"(?<![0-9A-Za-z_.+\-])"
    + _DURATION_BODY
    + r"(?!\s*(?:半|又半|前|以前|之前|后|以后|之后))",
    re.IGNORECASE,
)
_DURATION_EMBED_RE = re.compile(_DURATION_BODY, re.IGNORECASE)
_HALF_COMPOUND_RE = re.compile(
    _NUM + r"\s*(?:个)?\s*(?:周|星期|礼拜|月|年|天|日)\s*(?:半|又半)"
)
_DECIMAL_OR_NEGATIVE_DURATION_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:-[0-9]+|[0-9]+\.[0-9]+)\s*"
    r"(?:个)?\s*(?:天|日|周|星期|礼拜|月|季度|年)"
)
_GLUED_INTENT_RE = re.compile(
    r"(?:在?做(?:了|过)?(?:什么|啥)|干(?:了|过)?(?:什么|啥)|"
    r"忙(?:了|过)?(?:什么|啥)|有哪些?|哪些|什么|怎么(?:样)?|如何|"
    r"为什么|为何|是否|有没有|了解一下|帮我(?:看看|查查|分析|总结|梳理|检查)|"
    r"看看|查看一下|分析一下|总结一下|梳理一下|检查一下|告诉我|说说|讲讲|"
    r"最近(?:在|有|做|干|忙|怎么|如何|哪些|什么|的|变化|工作|进展|情况)|"
    r"的工作(?:情况|进展)|工作情况|工作进展|不要读\s*(?:Git|git|\.git)|"
    r"不要看\s*(?:Git|git|\.git)|别读\s*(?:Git|git|\.git))"
)


def _number_value(token: str) -> int:
    if token.isascii() and token.isdigit():
        if len(token) > 12:
            raise ValueError("时间范围必须在 1 到 366 天之间，请调整后重试。")
        return int(token)
    digits = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3,
              "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
    total = 0
    current = 0
    for char in token:
        if char in digits:
            current = digits[char]
        elif char == "十":
            total += (current or 1) * 10
            current = 0
        elif char == "百":
            total += (current or 1) * 100
            current = 0
        else:
            raise ValueError("无法识别时间范围，请使用具体天数或常见中文数字。")
    return total + current


def _duration_days(match: re.Match[str]) -> int:
    half_unit = match.group("half_unit")
    if half_unit:
        return 15 if half_unit == "月" else 180
    number = _number_value(match.group("num"))
    unit = match.group("unit").lstrip("个")
    if unit in ("天", "日"):
        days = number
    elif unit in ("周", "星期", "礼拜"):
        days = number * 7
    elif unit == "月":
        days = number * 30
    elif unit == "季度":
        days = number * 90
    else:
        days = number * 365
    if not 1 <= days <= _MAX_DAYS:
        raise ValueError("时间范围必须在 1 到 366 天之间，请调整后重试。")
    return days


def _parse_days(masked_text: str) -> int:
    if _DECIMAL_OR_NEGATIVE_DURATION_RE.search(masked_text):
        raise ValueError("时间范围必须是 1 到 366 之间的整数天数，请调整后重试。")
    if _HALF_COMPOUND_RE.search(masked_text):
        raise ValueError("暂不支持带“半”的复合时间范围，请改用具体天数。")
    found: set[int] = set()
    for match in _DURATION_RE.finditer(masked_text):
        found.add(_duration_days(match))
    if len(found) > 1:
        raise ValueError("检测到多个不同的时间范围，请只保留一个。")
    return found.pop() if found else _DEFAULT_DAYS


def _reject_glued_time(raw: str) -> None:
    """Reject an unquoted time phrase glued to the end of a path token.

    For example, a missing separator in ``D:\\项目最近两周在做什么`` would
    otherwise make the whole sentence look like one directory name.  Quoting
    the directory makes the boundary explicit and is always accepted.
    """
    for match in _DURATION_EMBED_RE.finditer(raw):
        segment_start = max(raw.rfind("\\"), raw.rfind("/")) + 1
        # A duration expression in an earlier component is a directory name
        # followed by a separator, so it is safe.  In the final component it
        # must be the entire component; otherwise the path boundary is unclear.
        if match.start() >= segment_start and not (
            match.start() == segment_start and match.end() == len(raw)
        ):
            raise ValueError(_ERR_BOUNDARY)


def _reject_glued_intent(raw: str) -> None:
    """Reject an obvious request phrase swallowed into an unquoted path."""
    segment_start = max(raw.rfind("\\"), raw.rfind("/")) + 1
    for match in _GLUED_INTENT_RE.finditer(raw):
        if match.start() >= segment_start and match.start() != segment_start:
            raise ValueError(_ERR_BOUNDARY)


def _time_or_intent_at_start(rest: str) -> bool:
    if _DURATION_EMBED_RE.match(rest):
        return True
    if re.match(
        r"^(?:近期|近来|近来|这几天|这阵子|这段时间|这些天|这周|本周|本月|本季度|"
        r"今年|本年|这一周|这个月|这一年|"
        r"最近(?:在|有|做|干|忙|怎么|如何|哪些|什么|的|工作|进展|情况|都|又|是|还|也|变化|发生)|"
        r"过去(?:在|做|干|的|几|这|一|两|三|四|五|六|七|八|九|十|[0-9])|"
        r"近(?:来|期)|这(?:两|三|几|[0-9])|前(?:几|一|两|三|四|五|六|七|八|九|十|[0-9]))",
        rest,
    ):
        return True
    return False


_BOUNDARY_OK_RE = re.compile(
    r"^(?:"
    r"请(?:问|帮|看|查|了解|分析|总结|梳理|检查|探索|研究|回顾|整理|告诉|说明)?|"
    r"帮(?:我|忙|你看|看一下|看看|查看|了解|分析|总结|梳理|检查|探索|研究|回顾|整理)?|"
    r"你(?:去|来|帮|看|查|了解|分析|总结|梳理|检查|探索|研究|回顾|整理)?|"
    r"我们?|咱们|麻烦(?:你|帮我)?|"
    r"(?:看|查看|看看|看一下|看下|查|查查|查一下|了解|了解一下|分析|分析一下|"
    r"总结|总结一下|梳理|梳理一下|检查|检查一下|探索|探索一下|研究|研究一下|"
    r"回顾|回顾一下|整理|整理一下|告诉|告诉我|说说|讲讲|列出|找出|发现|汇报|"
    r"介绍|说明|读取|对比|比较|关注|确认|核对|排查|盘点|搜集|收集|归纳|概括|"
    r"描述|讲一讲|说一说|找找|找一下|翻翻|翻一下|做|做了|做过|干|干了|忙|在|"
    r"想|想要|需要|要)(?:一下|下|什么|啥|哪些|哪|过|了|的|个|些|工作|进展|情况)?|"
    r"(?:有没有|有哪些|哪些|什么|怎么|怎么样|如何|为什么|为何|是否|分别|都|也|全|全都|"
    r"再|还|又|同时|另外|此外|顺便|然后|随后|并且|并|而且|关于|针对|对于|"
    r"只|仅|只读|只看|只要|只需|仅看|仅读|仅查看|所有|全部)|"
    r"(?:里面|里|中|内|下|其中)|"
    r"(?:这|那|上述|以上|前面)(?:两|几|一)?(?:个|些)?(?:目录|项目|文件夹)?|"
    r"的(?=\s*(?:Git|git|\.git|代码|工作|项目|文件|内容|资料|提交|历史|记录|"
    r"情况|进展|变化|改动|变更|文档|配置|数据|日志|说明|结构|功能|实现|目录|"
    r"仓库|范围|最近|近|这|所|所有|任何|一切|相关|读|写|输入|输出|使用|运行|"
    r"测试|构建|开发|部署|访问|操作|表现|性能|状况|状态|动态|消息|更新|需求|"
    r"问题|任务|目标|计划|安排|总结|[0-9零〇一二两三四五六七八九十百]))|"
    r"(?:不要|别|不用|不必|不需要|无需|禁止|严禁|不准|不许|切勿|请勿|避免|"
    r"跳过|忽略|排除|不读|不看|不查|不访问|不打开|不要读|不要看|不要查|"
    r"不要访问|不要打开|不要读取|不要查看)|"
    r"(?:git|\.git)(?![A-Za-z0-9_])|"
    r"(?:please|can you|could you|would you|review|check|analy[sz]e|explore|"
    r"inspect|summari[sz]e|tell|what|which|how|last|recent|past|this|today|"
    r"yesterday|and|or|for|in|over|during|about|on|from|within|do|did|the|"
    r"also|then)\b"
    r")",
    re.IGNORECASE,
)


def _check_unquoted_boundaries(
    text: str, mentions: list[tuple[int, int, str, bool]]
) -> None:
    mention_starts = {start for start, _end, _path, _quoted in mentions}
    for _start, end, _path, quoted in mentions:
        if quoted or end >= len(text) or text[end] not in _HORIZONTAL_SPACE:
            continue
        following = end
        while following < len(text) and text[following] in _HORIZONTAL_SPACE:
            following += 1
        if following >= len(text) or text[following] in "\r\n":
            continue
        char = text[following]
        if char in _PATH_STOP or char in ".-–—*":
            continue
        if following in mention_starts or char in _QUOTE_PAIRS:
            continue
        connector = re.match(r"(?:以及|还有|或者|和|与|及|跟|同|或)\s*", text[following:])
        if connector and following + connector.end() in mention_starts:
            continue
        rest = text[following:]
        allowed_intent = _time_or_intent_at_start(rest) or bool(_BOUNDARY_OK_RE.match(rest))
        chunk = re.split(r"[\s，,。；;！!？?、：:（）()【】\[\]{}<>|]+", rest, maxsplit=1)[0]
        if "\\" in chunk or ("/" in chunk and not allowed_intent):
            raise ValueError(_ERR_BOUNDARY)
        if allowed_intent:
            continue
        raise ValueError(_ERR_BOUNDARY)


# Git exclusion phrases are removed before looking for directory exclusions.
# This makes "do not read Git" distinct from "do not read this directory",
# while still allowing "do not read Git for D:\project".
_DIR_MARK = "<DIR>"
_GIT_TERM = r"(?<![A-Za-z0-9_.])(?:\.git|git)(?![A-Za-z0-9_])"
_GIT_NOUN_SUFFIX = (
    r"(?:\s*(?:的|相关|有关|里|中|里面|全部|所有|任何|一切|提交|历史|记录|信息|"
    r"仓库|版本|日志|内容|数据|变更|文件|目录|资料|痕迹|功能|部分|东西|操作|"
    r"状态|差异|分支|标签|注释|配置|历史记录|相关资料|相关内容))*"
)
_OWNER_DIRS = (
    rf"{_DIR_MARK}(?:\s*(?:、|和|与|及|以及|还有|跟|同|或者|或)\s*{_DIR_MARK})*"
    r"\s*(?:这个|那个|这些|那些)?\s*(?:项目|目录|文件夹)?\s*"
    r"(?:的|里的|中的|里面的)\s*"
)
_GIT_TERM_PHRASE = rf"(?:(?:{_OWNER_DIRS})?{_GIT_TERM}{_GIT_NOUN_SUFFIX})"
_GIT_TERM_SEQUENCE = (
    rf"{_GIT_TERM_PHRASE}(?:\s*(?:、|和|与|及|以及|还有|跟|同|或者|或)\s*"
    rf"{_GIT_TERM_PHRASE})*"
)
_GIT_GENERIC_BEFORE = (
    r"(?:\s+|去|来|再|继续|直接|主动|擅自|帮我|帮忙|顺便|把|将|对|关于|对于|"
    r"涉及|读取|查看|阅读|检查|扫描|分析|访问|打开|进入|探索|研究|了解|浏览|"
    r"翻看|遍历|索引|采集|处理|使用|采用|启用|调用|参考|依赖|碰|动|管|读|看|"
    r"查|用|我|我们|咱们|本|此|该|每个|各个|不同|这几个|这两个|上述|以上|前面|刚才|之前|两个|几个|"
    r"这个|那个|这些|那些|这|那|项目|目录|文件夹|里面|里|中|相关|任何|所有|全部|"
    r"一切|的|其)*?"
)
_GIT_NEG_INTRO = (
    r"(?<!要)不要|(?<!用)不用|(?<!需)不需要|(?<!要)不必(?:要)?|无需|禁止|严禁|"
    r"不准|不许|切勿|请勿|勿|避免|不得|不能|不可|暂不|先不|不再|"
    r"跳过|忽略|排除|略过|"
    r"(?<![读看查])不(?:读取|查看|阅读|检查|扫描|分析|处理|访问|打开|进入|探索|"
    r"研究|了解|浏览|翻看|遍历|索引|采集|包含|纳入|计入|考虑|使用|采用|启用|"
    r"调用|参考|依赖|读|看|查|碰|动|管|翻|去|用)|"
    r"别(?!的|人|处|样|致|说|提)"
)
_GIT_EXCLUSION_INTRO = r"(?:除了|除去|除开|除(?!非)|撇开|抛开|排除)"
_GIT_BEFORE_RE = re.compile(
    rf"(?:{_GIT_NEG_INTRO}){_GIT_GENERIC_BEFORE}{_GIT_TERM_SEQUENCE}",
    re.IGNORECASE,
)
_GIT_EXCLUDE_BEFORE_RE = re.compile(
    rf"{_GIT_EXCLUSION_INTRO}{_GIT_GENERIC_BEFORE}{_GIT_TERM_SEQUENCE}\s*(?:以外|之外|外)?",
    re.IGNORECASE,
)
_GIT_REVERSE_MOD = (
    r"(?<!要)不要|(?<!用)不用|(?<!需)不需要|(?<!要)不必(?:要)?|无需|禁止|严禁|"
    r"不准|不许|切勿|请勿|勿|避免|不得|不能|不可|暂不|先不|不再|"
    r"别(?!的|人|处|样|致|说|提)|(?<![读看查])不"
)
_GIT_REVERSE_ACTION = (
    r"(?:读取|查看|阅读|检查|扫描|分析|处理|访问|打开|进入|探索|研究|了解|浏览|"
    r"翻看|遍历|索引|采集|包含|纳入|计入|包括|考虑|使用|采用|启用|调用|参考|"
    r"依赖|碰|动|管|读|看|查|翻|用|去)"
)
_GIT_REVERSE_BETWEEN = (
    r"(?:的|都|也|就|先|暂时|完全|一律|可以|需要|要|请|还是|全部|全都|干脆|"
    r"根本|就是|是|咱们|我们|你|我|\s)*"
)
_GIT_REVERSE_RE = re.compile(
    rf"{_GIT_TERM}{_GIT_NOUN_SUFFIX}\s*{_GIT_REVERSE_BETWEEN}"
    rf"(?:(?:{_GIT_REVERSE_MOD})\s*(?:再|继续|直接|帮我|帮忙|顺便|去|来)?\s*"
    rf"{_GIT_REVERSE_ACTION}|(?:跳过|忽略|排除|略过|除外|不计|不算|免了|算了))"
    r"(?:了|啦|吧|哈|就行|即可|就好|也行|也可以)?",
    re.IGNORECASE,
)
_GIT_SCOPE_RE = re.compile(
    rf"(?:{_GIT_BEFORE_RE.pattern})|(?:{_GIT_EXCLUDE_BEFORE_RE.pattern})|(?:{_GIT_REVERSE_RE.pattern})",
    re.IGNORECASE,
)
_STANDALONE_SKIP_START_RE = re.compile(r"^(?:跳过|忽略|排除|略过|免看|免读)")
_NEGATED_OR_QUESTION_PREFIX_RE = re.compile(
    r"(?:(?<!要)不要|别|不用|不必|不需要|无需|禁止|严禁|不准|不许|切勿|请勿|勿|"
    r"避免|不得|不能|不可|不|是否|能否|可否|可不可以|能不能|要不要|该不该|"
    r"需不需要|用不用|是不是)\s*$"
)


def _preceded_by_negated_or_question(prefix: str) -> bool:
    return bool(_NEGATED_OR_QUESTION_PREFIX_RE.search(prefix[-12:]))


_A_NOT_A_RE = re.compile(
    r"要不要|需不需要|用不用|读不读|看不看|查不查|该不该|能不能|可不可以|"
    r"是不是|用不用得着|值不值得|有无必要|有无需要"
)


def _overlaps_a_not_a_question(text: str, start: int, end: int) -> bool:
    window_start = max(0, start - 2)
    window = text[window_start : end + 4]
    return any(
        window_start + found.start() < end and window_start + found.end() > start
        for found in _A_NOT_A_RE.finditer(window)
    )


def _mask_git_scopes(masked_text: str) -> tuple[str, bool]:
    spans: list[tuple[int, int]] = []
    disabled = False
    for match in _GIT_SCOPE_RE.finditer(masked_text):
        if _overlaps_a_not_a_question(masked_text, match.start(), match.end()):
            # A-not-A questions ("should we read Git or not?") do not assert
            # an opt-out, even though a negative substring appears in them.
            continue
        prefix = masked_text[max(0, match.start() - 12) : match.start()]
        if _STANDALONE_SKIP_START_RE.match(match.group(0)) and _preceded_by_negated_or_question(prefix):
            # "do not ignore Git" is a double negative, not an opt-out.
            continue
        after = masked_text[match.end() :]
        if match.group(0).rstrip().endswith("不用") and re.match(
            r"\s*(?:忽略|跳过|排除|略过)", after
        ):
            # "Git 不用忽略" means Git should not be skipped; "不用" is a
            # modal here, not "do not use Git".
            continue
        if _preceded_by_negated_or_question(prefix):
            # A question such as "should we not read Git?" is not an explicit
            # instruction to skip it.
            continue
        following = masked_text[match.end() :]
        if re.match(
            r"^\s*(?:、|和|与|及|以及|还有|跟|同|或者|或)\s*" + re.escape(_DIR_MARK),
            following,
        ):
            raise ValueError(_ERR_DIRECTORY_EXCLUSION)
        spans.append((match.start(), match.end()))
        disabled = True
    if not spans:
        return masked_text, False
    pieces: list[str] = []
    cursor = 0
    for start, end in spans:
        pieces.append(masked_text[cursor:start])
        pieces.append(" ")
        cursor = end
    pieces.append(masked_text[cursor:])
    return "".join(pieces), disabled


_DIR_VIEW = (
    r"(?:读取|查看|阅读|检查|扫描|分析|处理|访问|打开|进入|探索|研究|了解|浏览|"
    r"翻看|遍历|索引|采集|包含|纳入|计入|包括|考虑|使用|采用|调用|参考|依赖|"
    r"碰|动|管|查|看|读|翻|去|用)"
)
_DIR_NEG_INTRO = (
    r"(?<!要)不要|(?<!用)不用|(?<!需)不需要|(?<!要)不必(?:要)?|无需|禁止|严禁|"
    r"不准|不许|切勿|请勿|勿|避免|不得|不能|不可|暂不|先不|不再|"
    r"跳过|忽略|排除|略过|免看|免读|"
    r"没有?(?:再|去|继续|读取|查看|读|看|检查|查|扫描|分析|访问|打开|碰|动|"
    r"管|处理|使用|用)?|"
    r"未(?:读取|查看|读|看|检查|查|访问|打开|使用|用)|"
    r"(?<![读看查])不(?:读取|查看|阅读|检查|扫描|分析|处理|访问|打开|进入|探索|"
    r"研究|了解|浏览|翻看|遍历|索引|采集|包含|纳入|计入|包括|含|考虑|使用|采用|"
    r"调用|参考|依赖|碰|动|管|查|看|读|翻|去|用)|"
    r"别(?!的|人|处|样|致|说|提)"
)
_DIR_FILL = (
    r"(?:(?:再|去|来|继续|直接|主动|帮我|帮忙|顺便|把|将|对|关于|任何|所有|"
    r"全部|一切|这个|那个|这些|那些|该|其|项目|目录|文件夹|里面|里的|中的|里|"
    r"中|的|掉|了|都|也|还|就|先|暂时|完全|一律|相关|读取|查看|阅读|检查|扫描|"
    r"分析|处理|访问|打开|进入|探索|研究|了解|浏览|翻看|遍历|索引|采集|包含|"
    r"纳入|计入|包括|考虑|使用|采用|调用|参考|依赖|碰|动|管|查|看|读|翻|去|用|"
    r"\s|：|:|<DIR>|、|和|与|及|以及|还有|跟|同|或者|或|\u3000))*?"
)
_DIR_NEG_BEFORE_RE = re.compile(
    rf"(?:{_DIR_NEG_INTRO}){_DIR_FILL}{re.escape(_DIR_MARK)}"
)
_DIR_EXCLUDE_RE = re.compile(
    rf"(?:除了|除去|除开|除(?!非)|撇开|抛开).*?{re.escape(_DIR_MARK)}|"
    rf"{re.escape(_DIR_MARK)}.*?(?:除外|以外|之外|不计|不算|被排除|被跳过|被忽略)",
    re.DOTALL,
)
_DIR_BETWEEN = (
    r"(?:的|都|也|就|先|暂时|完全|一律|可以|需要|要|请|还是|全部|全都|咱们|"
    r"我们|你|我|它|其|这个|那个|这些|那些|项目|目录|文件夹|相关|内容|任何|"
    r"所有|全部|\s)*"
)
_DIR_REVERSE_MOD = (
    r"(?<!要)不要|(?<!用)不用|(?<!需)不需要|(?<!要)不必(?:要)?|无需|禁止|严禁|"
    r"不准|不许|切勿|请勿|勿|避免|不得|不能|不可|暂不|先不|不再|"
    r"别(?!的|人|处|样|致|说|提)|(?<![读看查])不"
)
_DIR_NEG_AFTER_RE = re.compile(
    rf"{re.escape(_DIR_MARK)}{_DIR_BETWEEN}"
    rf"(?:(?:{_DIR_REVERSE_MOD})\s*(?:再|继续|直接|帮我|帮忙|顺便|去|来)?\s*"
    rf"{_DIR_VIEW}|(?:跳过|忽略|排除|略过|除外|不计|不算|被排除|被跳过|被忽略))"
)


def _reject_directory_exclusions(masked_text: str) -> None:
    for clause in re.split(r"[，,。；;！!？?]+", masked_text):
        if _DIR_MARK not in clause:
            continue
        for match in _DIR_NEG_BEFORE_RE.finditer(clause):
            if _overlaps_a_not_a_question(clause, match.start(), match.end()):
                continue
            prefix = clause[: match.start()]
            if _STANDALONE_SKIP_START_RE.match(match.group(0)) and _preceded_by_negated_or_question(prefix):
                continue
            if _preceded_by_negated_or_question(prefix):
                continue
            raise ValueError(_ERR_DIRECTORY_EXCLUSION)
        reverse_match = _DIR_NEG_AFTER_RE.search(clause)
        if reverse_match and not _overlaps_a_not_a_question(
            clause, reverse_match.start(), reverse_match.end()
        ):
            raise ValueError(_ERR_DIRECTORY_EXCLUSION)
        if _DIR_EXCLUDE_RE.search(clause):
            raise ValueError(_ERR_DIRECTORY_EXCLUSION)


def _is_bare_path_request(text: str, mentions: list[tuple[int, int, str, bool]]) -> bool:
    residue = _mask_spans(text, mentions, "")
    residue = re.sub(r"[\s，,、；;。.!！?？：:…—–\-]+", "", residue)
    residue = re.sub(r"(?:以及|还有|和|与|及|跟|同|或者|或|and|plus)", "", residue, flags=re.IGNORECASE)
    return not residue


def _default_question(path_count: int) -> str:
    aliases = "、".join(f"目录{index}" for index in range(1, path_count + 1))
    return f"请了解一下{aliases}近期都在做哪些工作？"


def _build_question(
    text: str,
    mentions: list[tuple[int, int, str, bool]],
    alias_for_path: dict[str, str],
    unique_paths: list[str],
) -> str:
    if _is_bare_path_request(text, mentions):
        return _default_question(len(unique_paths))
    pieces: list[str] = []
    cursor = 0
    for start, end, path, _quoted in mentions:
        pieces.append(text[cursor:start])
        pieces.append(alias_for_path[path])
        cursor = end
    pieces.append(text[cursor:])
    question = "".join(pieces).strip()
    if len(question) > _MAX_QUESTION:
        question = question[: _MAX_QUESTION - 1].rstrip() + "…"
    return question


def parse_request(message: str) -> dict:
    """Parse one Chinese natural-language exploration request.

    Return exactly ``paths``, ``days``, ``question`` and ``git``.  This function
    performs only regular-expression matching on the supplied text: it never
    opens, resolves, lists or creates a path, and it makes no network calls.
    Invalid or ambiguous authorization raises ``ValueError`` without including
    the supplied text or any extracted path in the error message.
    """
    if not isinstance(message, str):
        raise ValueError("请输入包含本机目录和需求的一句话。")
    if not message.strip():
        raise ValueError("请提供要查看的本机绝对目录和想了解的内容。")

    _reject_urls(message)
    mentions = _scan_mentions(message)
    if not mentions:
        raise ValueError(_ERR_MISSING)
    _check_unquoted_boundaries(message, mentions)

    unique_paths: list[str] = []
    alias_for_path: dict[str, str] = {}
    for _start, _end, path, _quoted in mentions:
        if path not in alias_for_path:
            if len(unique_paths) >= _MAX_PATHS:
                raise ValueError("最多只能指定 8 个目录，请减少后重试。")
            unique_paths.append(path)
            alias_for_path[path] = f"目录{len(unique_paths)}"

    masked_paths = _mask_spans(message, mentions, _DIR_MARK)
    masked_git, git_disabled = _mask_git_scopes(masked_paths)
    _reject_directory_exclusions(masked_git)
    days = _parse_days(masked_paths)
    question = _build_question(message, mentions, alias_for_path, unique_paths)

    return {
        "paths": unique_paths,
        "days": days,
        "question": question,
        "git": not git_disabled,
    }
