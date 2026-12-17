"""只读读取项目根目录下本地 Git 的近期提交元数据。"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import time
from pathlib import Path

__all__ = ["recent_commits"]

_SUBJECT_LIMIT = 180
_SUBJECT_WIDTH = 512  # 足够容纳 180 个全角字符，同时给 Git 输出设上限
_TIMEOUT_SECONDS = 15
_SECONDS_PER_DAY = 86_400
_LOG_FORMAT = f"%H%x00%ct%x00%<({_SUBJECT_WIDTH},trunc)%s"

_WARNING_NOT_GIT = "不是 Git 仓库：根目录下需要普通 .git 目录"
_WARNING_UNSUPPORTED = "不支持的 Git 仓库布局：检测到 alternates、commondir 或链接对象目录"
_WARNING_NO_GIT = "未找到可用的 Git 可执行文件"
_WARNING_TIMEOUT = "读取 Git 历史超时，结果不完整"
_WARNING_PARSE = "Git 输出解析异常，结果不完整"
_WARNING_FAILED = "读取 Git 历史失败，结果不完整"
_WARNING_TRUNCATED = "提交数量超过上限，结果已截断"
_WARNING_SHALLOW = "仓库为浅克隆，历史已截断"

_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_REDACTED_SUBJECT = "[已隐去敏感内容]"
_SHA_RE = re.compile(rb"[0-9a-f]{40}(?:[0-9a-f]{24})?")
_TIMESTAMP_RE = re.compile(rb"-?[0-9]{1,20}")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_INVISIBLE_RE = re.compile(
    r"[\u061c\u200b\u200e\u200f\u202a-\u202e\u2060-\u206f\ufeff]"
)

# 只做保守的“明显凭据”识别。宁可多隐去标题，也不把疑似秘密写进结果。
_SECRET_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY(?: BLOCK)?-----", re.I),
    re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"),
    re.compile(r"\bgl(?:pat|rt|dt|ptt|soat|ft)[-_][A-Za-z0-9_-]{15,}\b"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(
        r"\b(?:AKIA|ASIA|AIDA|AROA|AIPA|ANPA|ANVA|APKA)[0-9A-Z]{16}\b"
    ),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{12,}\b"),
    re.compile(r"\bhf_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bnpm_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bpypi-[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bSG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\b(?:dop|doo)_v1_[a-f0-9]{32,}\b", re.I),
    re.compile(
        r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"
    ),
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{12,}", re.I),
    re.compile(
        r"\bAuthorization\s*:\s*(?:Basic|Token|Bearer)\s+\S{6,}", re.I
    ),
    re.compile(
        r"(?<![A-Za-z0-9])(?:secret[_-]?access[_-]?key|client[_-]?secret|"
        r"auth[_-]?token|access[_-]?token|refresh[_-]?token|private[_-]?key|"
        r"secret[_-]?key|api[_-]?key|apikey|access[_-]?key|password|passwd|"
        r"passphrase|pwd|secret|token)\s*(?:=|:|=>|：)\s*[\"']?[^\s\"',;]{3,}",
        re.I,
    ),
    re.compile(
        r"(?:^|\s)--?(?:password|passwd|passphrase|token|secret|api[-_]?key)"
        r"(?:=|\s+)[\"']?[^\s\"']{3,}",
        re.I,
    ),
    re.compile(r"(?:密码|口令|密钥|令牌)\s*(?:是|为|=|:|：)\s*\S{3,}"),
    re.compile(r"[a-z][a-z0-9+.-]*://[^\s/:@]+:[^\s/@]+@", re.I),
    re.compile(
        r"\bhttps://hooks\.slack\.com/services/[A-Za-z0-9/_-]{20,}", re.I
    ),
)


def _now() -> int:
    """单独封装时间，测试可固定时钟。"""

    return int(time.time())


def _positive_int(name: str, value: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} 必须是正整数")
    if value <= 0:
        raise ValueError(f"{name} 必须是正整数")


def _is_plain_directory(path: Path) -> bool:
    """只接受真正的目录：拒绝符号链接和带 reparse 属性的目录。"""

    try:
        info = os.lstat(path)
    except (OSError, ValueError):
        return False
    attributes = getattr(info, "st_file_attributes", 0)
    return (
        stat.S_ISDIR(info.st_mode)
        and not stat.S_ISLNK(info.st_mode)
        and not (attributes & _REPARSE_POINT)
    )


def _lexists(path: Path) -> bool:
    try:
        return os.path.lexists(path)
    except (OSError, ValueError):
        return False


def _uses_unsupported_layout(git_dir: Path) -> bool:
    """拒绝可能把对象/引用重定向到项目之外的普通仓库扩展。"""

    if _lexists(git_dir / "commondir"):
        return True
    objects = git_dir / "objects"
    if not _lexists(objects):
        return False
    if not _is_plain_directory(objects):
        return True
    info = objects / "info"
    if _lexists(info):
        if not _is_plain_directory(info):
            return True
        if _lexists(info / "alternates") or _lexists(info / "http-alternates"):
            return True
    pack = objects / "pack"
    return _lexists(pack) and not _is_plain_directory(pack)


def _shallow_state(git_dir: Path) -> tuple[bool, bool]:
    """返回 (是否浅克隆, 浅克隆标记布局是否异常)。"""

    shallow = git_dir / "shallow"
    if not _lexists(shallow):
        return False, False
    try:
        info = os.lstat(shallow)
    except (OSError, ValueError):
        return False, True
    attributes = getattr(info, "st_file_attributes", 0)
    if not stat.S_ISREG(info.st_mode) or attributes & _REPARSE_POINT:
        return False, True
    return True, False


def _find_git() -> str | None:
    try:
        found = shutil.which("git")
    except OSError:
        return None
    if not found:
        return None
    executable = os.path.abspath(found)
    # 批处理文件在 Windows 上可能被系统转交 shell；只接受真正的可执行文件。
    if os.name == "nt" and Path(executable).suffix.lower() not in {".exe", ".com"}:
        return None
    return executable if os.path.isfile(executable) else None


def _minimal_env(git_executable: str) -> dict[str, str]:
    """只保留启动本地 Git 所需的变量，不继承代理、令牌或 Git 注入变量。"""

    env = {
        "PATH": os.path.dirname(git_executable),
        "HOME": os.devnull,
        "LC_ALL": "C",
        "LANG": "C",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_NO_LAZY_FETCH": "1",
        "GIT_ALLOW_PROTOCOL": "",
        "GIT_GRAFT_FILE": os.devnull,
        "GIT_ATTR_NOSYSTEM": "1",
    }
    # Windows 上启动 Git for Windows 需要其系统目录。
    for name in ("SYSTEMROOT", "WINDIR"):
        value = os.environ.get(name)
        if value:
            env[name] = value
    return env


def _contains_obvious_secret(subject: str) -> bool:
    return any(pattern.search(subject) for pattern in _SECRET_PATTERNS)


def _clean_subject(raw: str) -> str:
    text = _CONTROL_RE.sub(" ", raw)
    text = _INVISIBLE_RE.sub("", text)
    subject = " ".join(text.split())
    if _contains_obvious_secret(subject):
        return _REDACTED_SUBJECT
    return subject[:_SUBJECT_LIMIT]


def _parse_log(stdout: bytes) -> list[dict] | None:
    """解析 -z 的 NUL 分隔记录；None 表示格式异常。"""

    if not stdout:
        return []
    chunks = stdout.split(b"\x00")
    if chunks[-1] != b"":
        return None
    chunks.pop()
    if not chunks or len(chunks) % 3:
        return None

    rows: list[dict] = []
    for offset in range(0, len(chunks), 3):
        sha_bytes, timestamp_bytes, subject_bytes = chunks[offset : offset + 3]
        if not _SHA_RE.fullmatch(sha_bytes):
            return None
        if not _TIMESTAMP_RE.fullmatch(timestamp_bytes):
            return None
        try:
            timestamp = int(timestamp_bytes)
            subject = subject_bytes.decode("utf-8", "strict")
        except (ValueError, UnicodeDecodeError):
            return None
        rows.append(
            {
                "sha": sha_bytes.decode("ascii"),
                "at": timestamp,
                "subject": _clean_subject(subject),
            }
        )
    return rows


def _success_warning(truncated: bool, shallow: bool) -> str:
    warnings = []
    if truncated:
        warnings.append(_WARNING_TRUNCATED)
    if shallow:
        warnings.append(_WARNING_SHALLOW)
    return "；".join(warnings)


def recent_commits(
    root: Path, days: int, limit: int = 40
) -> tuple[list[dict], str]:
    """返回 ``root`` 的当前 HEAD 在最近 ``days`` 天内可达的提交。

    - 只检查 ``root/.git`` 本身，要求它是普通目录；绝不向上查找父仓库。
    - 结果按提交者时间（Unix 秒）从新到旧排序，最多 ``limit`` 项。
    - 不返回正文或作者/提交者邮箱；疑似密钥的整个标题会被隐去。
    - 第二项是固定中文告警：完整成功且未截断时为空字符串。
    - ``days`` 和 ``limit`` 必须是正整数；非法值抛出 TypeError/ValueError。
    """

    _positive_int("days", days)
    _positive_int("limit", limit)
    try:
        root_path = Path(root)
    except TypeError:
        raise TypeError("root 必须是 pathlib.Path") from None

    root_abs = Path(os.path.abspath(os.fspath(root_path)))
    git_dir = root_abs / ".git"
    if not _is_plain_directory(git_dir):
        return [], _WARNING_NOT_GIT
    if _uses_unsupported_layout(git_dir):
        return [], _WARNING_UNSUPPORTED

    shallow, shallow_layout_bad = _shallow_state(git_dir)
    if shallow_layout_bad:
        return [], _WARNING_UNSUPPORTED

    git_executable = _find_git()
    if git_executable is None:
        return [], _WARNING_NO_GIT

    cutoff = _now() - days * _SECONDS_PER_DAY
    fetch_limit = limit + 1
    command = [
        git_executable,
        "--no-pager",
        "--no-optional-locks",
        "--no-replace-objects",
        "--no-lazy-fetch",
        f"--git-dir={git_dir}",
        "-c",
        "log.showSignature=false",
        "-c",
        "color.ui=false",
        "-c",
        "i18n.logOutputEncoding=UTF-8",
        "-c",
        "advice.graftFileDeprecated=false",
        "log",
        "--no-show-signature",
        "--no-color",
        "--no-decorate",
        "--no-notes",
        "--no-ext-diff",
        "--no-textconv",
        "--encoding=UTF-8",
        f"--max-count={fetch_limit}",
        f"--since=@{cutoff}",
        "-z",
        f"--format={_LOG_FORMAT}",
        "--",
    ]

    try:
        completed = subprocess.run(
            command,
            cwd=root_abs,
            env=_minimal_env(git_executable),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=_TIMEOUT_SECONDS,
            shell=False,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return [], _WARNING_TIMEOUT
    except FileNotFoundError:
        return [], _WARNING_NO_GIT
    except (OSError, ValueError):
        return [], _WARNING_FAILED

    if completed.returncode != 0:
        # 当前分支尚无提交是合法空仓库；其余错误一律给出非空告警。
        stderr = completed.stderr or b""
        if (
            b"does not have any commits yet" in stderr
            or b"bad default revision 'HEAD'" in stderr
        ):
            return [], _success_warning(False, shallow)
        return [], _WARNING_FAILED

    try:
        rows = _parse_log(completed.stdout or b"")
    except (UnicodeError, ValueError, TypeError, IndexError):
        rows = None
    if rows is None or len(rows) > fetch_limit:
        return [], _WARNING_PARSE

    rows = [row for row in rows if row["at"] >= cutoff]
    rows.sort(key=lambda row: row["at"], reverse=True)
    truncated = len(rows) > limit
    return rows[:limit], _success_warning(truncated, shallow)
