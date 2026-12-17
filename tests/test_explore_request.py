"""explore_request 的离线纯文本测试：全部路径和语料均为临时合成字符串。"""

from __future__ import annotations

import builtins
import os
from pathlib import Path
import socket

import pytest

from director.explore_request import parse_request


def _cjk(text: str) -> bool:
    return any("\u4e00" <= char <= "\u9fff" for char in text)


def test_example_and_exact_fields() -> None:
    result = parse_request(
        r"你去看一下 D:\项目A、E:\工作\项目B，了解我近两周在做什么"
    )

    assert result == {
        "paths": [r"D:\项目A", r"E:\工作\项目B"],
        "days": 14,
        "question": "你去看一下 目录1、目录2，了解我近两周在做什么",
        "git": True,
    }
    assert set(result) == {"paths", "days", "question", "git"}
    assert type(result["paths"]) is list
    assert all(type(path) is str for path in result["paths"])
    assert type(result["days"]) is int
    assert type(result["question"]) is str
    assert type(result["git"]) is bool


def test_default_question_for_bare_paths_and_english_punctuation() -> None:
    for message in (
        "  D:\\项目A、E:\\工作\\项目B。 ",
        "D:\\项目A, E:\\工作\\项目B;",
        "D:\\项目A\nE:\\工作\\项目B\n",
    ):
        result = parse_request(message)
        assert result["paths"] == [r"D:\项目A", r"E:\工作\项目B"]
        assert result["days"] == 30
        assert result["git"] is True
        assert result["question"] == "请了解一下目录1、目录2近期都在做哪些工作？"


def test_dedup_order_repeated_alias_and_english_punctuation() -> None:
    result = parse_request(
        r"D:\A、/tmp/A、D:\A 最近7天，看看 E:\B，再对比 D:\A"
    )

    assert result["paths"] == [r"D:\A", "/tmp/A", r"E:\B"]
    assert result["days"] == 7
    assert result["question"] == "目录1、目录2、目录1 最近7天，看看 目录3，再对比 目录1"


@pytest.mark.parametrize(
    ("message", "paths", "question"),
    [
        (
            r'请查看 "D:\My Project\App" 和 "E:\Work Items\B" 最近一周的改动',
            [r"D:\My Project\App", r"E:\Work Items\B"],
            "请查看 目录1 和 目录2 最近一周的改动",
        ),
        (
            "请查看 'D:\\My Project\\App'、‘E:\\Work Items\\B’，了解近两周的工作",
            [r"D:\My Project\App", r"E:\Work Items\B"],
            "请查看 目录1、目录2，了解近两周的工作",
        ),
        (
            "请查看“D:\\My Project\\App”和「/tmp/my project」，近7天",
            [r"D:\My Project\App", "/tmp/my project"],
            "请查看目录1和目录2，近7天",
        ),
        (
            "请查看 `D:\\My Project\\App` 与 `/tmp/my project`，最近7天",
            [r"D:\My Project\App", "/tmp/my project"],
            "请查看 目录1 与 目录2，最近7天",
        ),
    ],
)
def test_quoted_paths_with_spaces(message: str, paths: list[str], question: str) -> None:
    result = parse_request(message)

    assert result["paths"] == paths
    assert result["question"] == question
    assert "My Project" not in result["question"]
    assert "Work Items" not in result["question"]
    assert "my project" not in result["question"]


def test_pasted_lines_and_posix_paths() -> None:
    result = parse_request(
        "请查看：\n  D:\\项目A\n  /tmp/project\n，了解最近两周在做什么"
    )

    assert result["paths"] == [r"D:\项目A", "/tmp/project"]
    assert result["days"] == 14
    assert "目录1" in result["question"] and "目录2" in result["question"]
    assert "D:\\项目A" not in result["question"]
    assert "/tmp/project" not in result["question"]


def test_outer_quotes_around_the_whole_request_are_preserved() -> None:
    result = parse_request("“请查看 D:\\项目A，最近7天”")

    assert result["paths"] == [r"D:\项目A"]
    assert result["days"] == 7
    assert result["question"] == "“请查看 目录1，最近7天”"


@pytest.mark.parametrize(
    ("expression", "days"),
    [
        ("最近一天", 1),
        ("过去七天", 7),
        ("近两周", 14),
        ("最近 3 周", 21),
        ("近半个月", 15),
        ("最近一个月", 30),
        ("过去三个月", 90),
        ("近一个季度", 90),
        ("近半年", 180),
        ("近一年", 365),
        ("最近 366 天", 366),
        ("最近 12 个月", 360),
        ("两周内", 14),
        ("前两周", 14),
    ],
)
def test_duration_expressions(expression: str, days: int) -> None:
    result = parse_request(r"请了解 D:\项目A，" + expression + "做了什么")
    assert result["days"] == days
    assert type(result["days"]) is int


def test_default_days_ignores_durations_inside_directory_names() -> None:
    result = parse_request(r"请了解 D:\最近7天项目\A，最近两周做了什么")
    assert result["days"] == 14

    result = parse_request(r"请了解 D:\最近7天项目\A，了解一下")
    assert result["days"] == 30


def test_equal_time_expressions_are_not_a_conflict() -> None:
    result = parse_request(r"请了解 D:\项目A，最近7天，也就是7天内做了什么")
    assert result["days"] == 7


@pytest.mark.parametrize(
    "expression",
    [
        "0天",
        "367天",
        "两年",
        "53周",
        "十三个月",
        "最近0天",
        "最近400天",
        "一周半",
        "1.5天",
        "-7天",
    ],
)
def test_invalid_duration_is_a_clear_chinese_value_error(expression: str) -> None:
    with pytest.raises(ValueError) as caught:
        parse_request(r"请了解 D:\项目A，" + expression + "做了什么")

    message = str(caught.value)
    assert _cjk(message)
    assert "项目A" not in message
    assert "D:\\" not in message


def test_conflicting_time_ranges_are_rejected() -> None:
    with pytest.raises(ValueError, match="多个不同"):
        parse_request(r"请了解 D:\项目A，最近7天和最近30天分别做了什么")


def test_eight_unique_paths_accepted_and_nine_rejected() -> None:
    eight = "、".join(fr"D:\合成{i}" for i in range(8))
    assert parse_request(eight)["paths"] == [fr"D:\合成{i}" for i in range(8)]

    nine = "、".join(fr"D:\合成{i}" for i in range(9))
    with pytest.raises(ValueError, match="最多"):
        parse_request(nine)


def test_repeated_mentions_do_not_count_twice() -> None:
    message = "、".join([r"D:\A", r"D:\A", r"E:\B", r"E:\B", r"D:\A"])
    result = parse_request(message)
    assert result["paths"] == [r"D:\A", r"E:\B"]
    assert result["question"] == "请了解一下目录1、目录2近期都在做哪些工作？"


@pytest.mark.parametrize(
    "message",
    [
        r"请看 \\server\share\项目，最近7天",
        r"请看 //server/share/项目，最近7天",
        r'请看 "\\server\share\项目"，最近7天',
        r"请看 https://example.com/project，最近7天",
        r"请看 file:///D:/secret，最近7天",
        r"请看 www.example.com/project，最近7天",
        r"请看 D:\项目A\..\秘密，最近7天",
        r"请看 D:/项目A/../秘密，最近7天",
        r"请看 /tmp/项目A/../秘密，最近7天",
        r'请看 "D:\项目A\..\秘密"，最近7天',
        r"请看 D:\，最近7天",
        r"请看 /，最近7天",
        r"请看 D:\项目A\*，最近7天",
        r"请看 /tmp/项目A/*，最近7天",
        r"请看 ./项目A，最近7天",
        r"请看 ../项目A，最近7天",
        r"请看 ~/项目A，最近7天",
        r"请看 D:relative\src，最近7天",
        r"请看 projects\A，最近7天",
        r'请看 "projects\A"，最近7天',
        r"请看 /tmp/正常，和 D:\项目A\..\秘密，最近30天",
    ],
)
def test_non_local_unsafe_or_invalid_paths_are_rejected(message: str) -> None:
    with pytest.raises(ValueError) as caught:
        parse_request(message)
    assert _cjk(str(caught.value))
    assert "秘密" not in str(caught.value)
    assert "relative\\src" not in str(caught.value)


@pytest.mark.parametrize("message", ["", "   \n\t "])
def test_empty_or_missing_path_is_rejected(message: str) -> None:
    with pytest.raises(ValueError) as caught:
        parse_request(message)
    assert _cjk(str(caught.value))


def test_no_path_and_non_string_inputs_raise_value_error() -> None:
    for message in ("帮我看看最近两周做了什么", None, 42, b"D:\\A"):
        with pytest.raises(ValueError) as caught:
            parse_request(message)  # type: ignore[arg-type]
        assert _cjk(str(caught.value))


@pytest.mark.parametrize(
    "message",
    [
        r"请看 D:\My Project\App 最近7天做了什么",
        r"请看 D:\我的 项目\App 最近7天做了什么",
    ],
)
def test_ambiguous_unquoted_space_requires_quotes(message: str) -> None:
    with pytest.raises(ValueError) as caught:
        parse_request(message)

    error = str(caught.value)
    assert "引号" in error
    for fragment in ("My Project", "App", "我的", "项目\\"):
        assert fragment not in error


def test_glued_time_without_separator_is_not_expanded_into_a_path() -> None:
    with pytest.raises(ValueError) as caught:
        parse_request(r"请看 D:\项目A最近两周在做什么")

    assert "引号" in str(caught.value)
    assert "项目A" not in str(caught.value)


def test_glued_intent_without_separator_is_not_expanded_into_a_path() -> None:
    with pytest.raises(ValueError) as caught:
        parse_request(r"请看 D:\项目A了解一下最近工作情况")

    assert "引号" in str(caught.value)
    assert "项目A" not in str(caught.value)
    assert "最近工作" not in str(caught.value)


def test_prose_slashes_are_not_mistaken_for_posix_paths() -> None:
    result = parse_request(r"看看 D:\项目A，分析读/写性能和输入/输出情况，最近7天")
    assert result["paths"] == [r"D:\项目A"]
    assert result["days"] == 7
    assert "读/写" in result["question"]

    result = parse_request(r"请查看 D:\项目A 的读/写性能，最近7天")
    assert result["paths"] == [r"D:\项目A"]
    assert result["question"] == "请查看 目录1 的读/写性能，最近7天"


@pytest.mark.parametrize(
    "message",
    [
        r"不要读 D:\秘密\私密，只看看 E:\公开 最近7天",
        r"看看 E:\公开，别去 D:\秘密\私密 最近7天",
        r"D:\秘密\私密 不要查看，E:\公开 最近7天",
        r"排除 D:\秘密\私密，看看 E:\公开",
        r"除了 D:\秘密\私密 都看，最近7天",
        r"不要包含 D:\秘密\私密，只看 E:\公开",
        r"不要读 Git 和 D:\秘密\私密，看看 E:\公开",
        "不要读\nD:\\秘密\\私密\n看看最近7天",
    ],
)
def test_negative_or_excluding_directory_authorization_is_rejected(message: str) -> None:
    with pytest.raises(ValueError) as caught:
        parse_request(message)

    error = str(caught.value)
    assert "授权" in error
    assert "秘密" not in error
    assert "私密" not in error
    assert "E:\\公开" not in error


@pytest.mark.parametrize(
    "message",
    [
        r"看看 D:\项目A，不要读 Git，最近7天",
        r"看看 D:\项目A，别查看 git 历史，最近7天",
        r"看看 D:\项目A，不用读取 .git 目录，最近7天",
        r"看看 D:\项目A，跳过 Git 提交记录，最近7天",
        r"看看 D:\项目A，Git 历史不用读，最近7天",
        r"看看 D:\项目A，不要读这个项目的 Git，最近7天",
        r"看看 D:\项目A，Git 记录别读了，最近7天",
        r"除了 Git 以外，看看 D:\项目A 最近7天",
        r"不要读 D:\项目A 的 Git，看看 D:\项目A 的代码，最近7天",
    ],
)
def test_explicit_git_opt_out_sets_git_false(message: str) -> None:
    result = parse_request(message)
    assert result["git"] is False
    assert result["paths"] == [r"D:\项目A"]
    assert "Git" in result["question"] or "git" in result["question"]
    assert "D:\\项目A" not in result["question"]


@pytest.mark.parametrize(
    "message",
    [
        r"看看 D:\项目A，最近7天",
        r"要不要读 Git 历史？看看 D:\项目A，最近7天",
        r"需不需要读 Git，看看 D:\项目A 最近7天",
        r"Git 读不读，看看 D:\项目A 最近7天",
        r"看看 Git 用不用读，D:\项目A 最近7天",
        r"用不用读 D:\项目A 的 Git，最近7天",
        r"不要忽略 Git，看看 D:\项目A 最近7天",
        r"Git 不用忽略，看看 D:\项目A 最近7天",
        r"请读 Git 历史，看看 D:\项目A 最近7天",
    ],
)
def test_git_questions_negated_skip_and_positive_requests_keep_git_true(message: str) -> None:
    assert parse_request(message)["git"] is True


def test_question_is_clipped_to_500_and_does_not_leak_path() -> None:
    message = r"请分析 D:\绝密ALPHA\私密BETA，" + ("工作进展" * 200) + "，最近7天"
    result = parse_request(message)

    assert len(result["question"]) == 500
    assert result["question"].endswith("…")
    assert "目录1" in result["question"]
    assert "绝密ALPHA" not in result["question"]
    assert "私密BETA" not in result["question"]
    assert "D:\\" not in result["question"]


def test_errors_do_not_echo_the_original_path_or_request() -> None:
    secret = r"D:\绝密TOKEN_123\私密TOKEN_456"
    messages = [
        "不要读 " + secret + r"，看看 E:\公开TOKEN_789，最近7天",
        "请看 " + secret + r"\..\越界，最近7天",
        "请看 " + secret + r" Extra\Part，最近7天",
    ]
    for message in messages:
        with pytest.raises(ValueError) as caught:
            parse_request(message)
        error = str(caught.value)
        for marker in ("TOKEN_123", "TOKEN_456", "TOKEN_789", message):
            assert marker not in error
        assert _cjk(error)


def test_only_paths_are_redacted_from_question() -> None:
    result = parse_request(r"请看看 D:\项目A 的 Git 提交并告诉我 E:\项目B 的 3 个风险")
    assert result["question"] == "请看看 目录1 的 Git 提交并告诉我 目录2 的 3 个风险"


def test_parser_is_pure_text_and_does_not_touch_io(monkeypatch: pytest.MonkeyPatch) -> None:
    def denied(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("parse_request must not perform I/O")

    monkeypatch.setattr(builtins, "open", denied)
    monkeypatch.setattr(os, "scandir", denied)
    monkeypatch.setattr(os, "listdir", denied)
    monkeypatch.setattr(os, "stat", denied)
    monkeypatch.setattr(Path, "stat", denied)
    monkeypatch.setattr(Path, "exists", denied)
    monkeypatch.setattr(socket, "socket", denied)
    monkeypatch.setattr(socket, "create_connection", denied)

    result = parse_request(r"看看并不存在的 D:\合成目录\A 和 /tmp/合成目录/B，最近两周")
    assert result["paths"] == [r"D:\合成目录\A", "/tmp/合成目录/B"]
    assert result["days"] == 14
