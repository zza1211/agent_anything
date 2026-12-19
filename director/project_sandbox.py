"""Run a validated, single-directory Python snapshot in a real Linux sandbox.

The public entry point is :func:`run_suite`.  Snapshot code is never executed
by this process: on Windows it is sent over stdin to the installed non-root
WSL Ubuntu distro, and on Linux the same helper runs locally.  In both cases
the helper executes tests only inside bubblewrap.  If that runtime cannot be
verified, ``run_suite`` raises ``ValueError``; there is no host-Python
fallback.
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
from pathlib import Path


MAX_OUTPUT_CHARS = 3000
SUITE_TIMEOUT_SECONDS = 4.0
_HOST_GRACE_SECONDS = 12.0
_MAX_SNAPSHOT_FILES = 256
_MAX_SNAPSHOT_BYTES = 8 * 1024 * 1024
_TEST_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_TIMING_RE = re.compile(r"(?m)^Ran (\d+) tests? in [0-9]+(?:\.[0-9]+)?s$")
_TRUNCATION_MARK = "\n... [输出已截断] ...\n"


class _BackendError(Exception):
    pass


def _is_link_like(st):
    return stat.S_ISLNK(st.st_mode) or bool(
        getattr(st, "st_file_attributes", 0)
        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    )


def _snapshot_file_name(name):
    return (
        isinstance(name, str)
        and 3 < len(name) <= 255
        and name.endswith(".py")
        and "/" not in name
        and "\\" not in name
        and "\x00" not in name
        and name not in (".", "..")
    )


def _load_snapshot(folder):
    """Return ``[(filename, bytes), ...]`` after rejecting links and extra entries."""
    try:
        root = Path(folder)
    except (TypeError, ValueError) as exc:
        raise ValueError("folder 必须是有效的 pathlib.Path 快照目录") from exc
    try:
        root_stat = os.lstat(root)
    except OSError as exc:
        raise ValueError("快照目录不存在或不可访问") from exc
    if _is_link_like(root_stat):
        raise ValueError("快照目录不能是符号链接或重解析点")
    if not stat.S_ISDIR(root_stat.st_mode):
        raise ValueError("folder 必须是单目录快照")
    try:
        names = sorted(os.listdir(root))
    except OSError as exc:
        raise ValueError("无法读取快照目录") from exc
    if len(names) > _MAX_SNAPSHOT_FILES:
        raise ValueError("快照文件数量超过隔离上限")

    files = []
    total = 0
    for name in names:
        if not _snapshot_file_name(name):
            raise ValueError(
                "快照目录只允许文件名无路径的 *.py 普通文件，发现不允许的条目：%r"
                % (name,)
            )
        path = root / name
        try:
            link_stat = os.lstat(path)
        except OSError as exc:
            raise ValueError("无法安全读取快照条目：%r" % (name,)) from exc
        if _is_link_like(link_stat):
            raise ValueError("快照不能包含符号链接或重解析点：%r" % (name,))
        if not stat.S_ISREG(link_stat.st_mode):
            raise ValueError("快照条目必须是普通文件：%r" % (name,))
        if link_stat.st_nlink != 1:
            raise ValueError("快照不能包含硬链接文件：%r" % (name,))
        fd = None
        try:
            flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
            fd = os.open(path, flags)
            opened_stat = os.fstat(fd)
            if not stat.S_ISREG(opened_stat.st_mode):
                raise ValueError("快照条目必须是普通文件：%r" % (name,))
            chunks = []
            while True:
                chunk = os.read(fd, 1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > _MAX_SNAPSHOT_BYTES:
                    raise ValueError("快照总大小超过隔离上限")
                chunks.append(chunk)
            files.append((name, b"".join(chunks)))
        except OSError as exc:
            raise ValueError("无法安全读取快照条目：%r" % (name,)) from exc
        finally:
            if fd is not None:
                os.close(fd)
    return files


def _validate_tests(tests):
    if not isinstance(tests, list):
        raise ValueError("tests 必须是快照内测试模块名列表")
    seen = set()
    names = []
    for name in tests:
        if not isinstance(name, str) or not _TEST_NAME_RE.fullmatch(name):
            raise ValueError("测试模块名无效（应为不带 .py 或路径的 Python 模块名）：%r" % (name,))
        if name in seen:
            raise ValueError("测试模块名不能重复：%r" % (name,))
        seen.add(name)
        names.append(name)
    return names


def _strip_timing(text):
    def repl(match):
        count = match.group(1)
        return "Ran %s test%s" % (count, "" if count == "1" else "s")

    return _TIMING_RE.sub(repl, text.replace("\r\n", "\n").replace("\r", "\n"))


def _finalize_output(text):
    text = _strip_timing(text).strip()
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    remaining = MAX_OUTPUT_CHARS - len(_TRUNCATION_MARK)
    head = remaining // 2
    tail = remaining - head
    return text[:head] + _TRUNCATION_MARK + (text[-tail:] if tail else "")


def _helper_source():
    path = Path(__file__).resolve().with_name("project_sandbox_linux.py")
    try:
        source = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise _BackendError("隔离后端辅助文件不可读取") from exc
    if "_project_sandbox_entry" not in source:
        raise _BackendError("隔离后端辅助文件内容无效")
    return source


def _backend_command():
    if os.name == "nt":
        wsl = shutil.which("wsl.exe")
        if wsl is None:
            system_root = os.environ.get("SystemRoot", r"C:\Windows")
            candidate = os.path.join(system_root, "System32", "wsl.exe")
            if os.path.isfile(candidate):
                wsl = candidate
        if not wsl:
            raise _BackendError("未找到 wsl.exe，不能启动 Ubuntu bubblewrap 隔离后端")
        env = {
            "SystemRoot": os.environ.get("SystemRoot", r"C:\Windows"),
            "WINDIR": os.environ.get("WINDIR", r"C:\Windows"),
            "PATH": os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32"),
        }
        return (
            [wsl, "-d", "Ubuntu", "--", "/usr/bin/python3", "-B", "-I", "-"],
            env,
            getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    if sys.platform.startswith("linux"):
        return (["/usr/bin/python3", "-B", "-I", "-"], {}, 0)
    raise _BackendError("当前平台既不是 Windows+WSL 也不是 Linux，无法使用 bubblewrap 隔离")


def _kill_process_tree(proc):
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            proc.kill()
        except OSError:
            pass
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        try:
            proc.kill()
        except OSError:
            pass


def _short_diagnostic(data):
    text = data.decode("utf-8", "replace").strip() if isinstance(data, bytes) else str(data)
    text = text.replace("\x00", "").strip()
    if len(text) > 700:
        text = text[-700:]
    return text


def _invoke_backend(program, timeout):
    argv, env, creationflags = _backend_command()
    popen_kwargs = {
        "stdin": subprocess.PIPE,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "env": env,
        "creationflags": creationflags,
    }
    if os.name != "nt":
        popen_kwargs["start_new_session"] = True
    try:
        proc = subprocess.Popen(argv, **popen_kwargs)
    except OSError as exc:
        raise _BackendError("无法启动隔离后端进程：%s" % exc) from exc
    try:
        stdout, stderr = proc.communicate(input=program.encode("utf-8"), timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_process_tree(proc)
        try:
            proc.communicate(timeout=2)
        except (OSError, subprocess.SubprocessError):
            pass
        raise _BackendError("隔离后端超过宿主宽限时间，已终止") from None
    if proc.returncode != 0:
        detail = _short_diagnostic(stderr if stderr and stderr.strip() else stdout)
        raise _BackendError(
            "隔离后端进程异常退出（退出码 %s）%s"
            % (proc.returncode, "：" + detail if detail else "")
        )
    text = stdout.decode("utf-8", "replace").strip()
    if not text:
        detail = _short_diagnostic(stderr)
        raise _BackendError("隔离后端没有返回结果%s" % ("：" + detail if detail else ""))
    try:
        payload = json.loads(text.splitlines()[-1])
    except (ValueError, TypeError):
        detail = _short_diagnostic(text)
        raise _BackendError("隔离后端返回了无法解析的结果%s" % ("：" + detail if detail else ""))
    if isinstance(payload, dict) and "__project_sandbox_error__" in payload:
        message = str(payload["__project_sandbox_error__"])
        raise _BackendError(message)
    normalized = _normalize_result(payload)
    if normalized is None:
        raise _BackendError("隔离后端返回了无效结果")
    return normalized


def _normalize_result(payload):
    if not isinstance(payload, dict):
        return None
    keys = ("ok", "ran", "failures", "errors", "skipped", "output")
    if any(key not in payload for key in keys):
        return None
    if type(payload["ok"]) is not bool:
        return None
    for key in ("ran", "failures", "errors", "skipped"):
        if type(payload[key]) is not int or payload[key] < 0:
            return None
    if not isinstance(payload["output"], str):
        return None
    if payload["ran"] == 0 and payload["ok"]:
        return None
    return {
        "ok": payload["ok"],
        "ran": payload["ran"],
        "failures": payload["failures"],
        "errors": payload["errors"],
        "skipped": payload["skipped"],
        "output": _finalize_output(payload["output"]),
    }


def run_suite(folder: Path, tests: list[str]) -> dict:
    """Run the named test modules from ``folder`` in an isolated Linux sandbox.

    The snapshot must be a flat directory containing only regular ``*.py``
    files.  Test names are bare Python identifiers, not paths.  Test failures,
    import errors, empty suites and timeouts are returned as non-passing
    dictionaries.  Missing or unusable isolation infrastructure raises
    ``ValueError`` instead of running anything on the host.
    """
    files = _load_snapshot(folder)
    names = _validate_tests(tests)
    if not names:
        return {
            "ok": False,
            "ran": 0,
            "failures": 0,
            "errors": 1,
            "skipped": 0,
            "output": "未选择任何测试模块；空测试套件不可通过。",
        }
    try:
        helper = _helper_source()
        request = {
            "v": 1,
            "tests": names,
            "files": [
                [name, base64.b64encode(data).decode("ascii")] for name, data in files
            ],
            "timeout": SUITE_TIMEOUT_SECONDS,
            "limit": MAX_OUTPUT_CHARS,
        }
        encoded_request = base64.b64encode(
            json.dumps(request, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
        ).decode("ascii")
        program = (
            helper.rstrip()
            + "\n_project_sandbox_entry("
            + repr(encoded_request)
            + ")\n"
        )
        result = _invoke_backend(program, SUITE_TIMEOUT_SECONDS + _HOST_GRACE_SECONDS)
    except _BackendError as exc:
        raise ValueError("测试隔离基础设施不可用：" + str(exc)) from None
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("测试隔离基础设施不可用：%s" % exc) from None
    return result
