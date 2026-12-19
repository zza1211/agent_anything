"""Linux side of :mod:`director.project_sandbox`.

The host sends this file plus one validated request over stdin to
``/usr/bin/python3 -B -I -``.  This module only prepares a private snapshot and
runs tests through bubblewrap; it never imports or executes snapshot code in
this (trusted) process.
"""

import base64
import json
import math
import os
import re
import secrets
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import sysconfig


_BWRAP = "/usr/bin/bwrap"
_PYTHON = "/usr/bin/python3"
_CAPTURE_BYTES = 512 * 1024
_TMPFS_BYTES = 16 * 1024 * 1024
_MEMORY_BYTES = 256 * 1024 * 1024
_FILE_BYTES = 8 * 1024 * 1024
_MAX_FILES = 256
_MAX_TOTAL_BYTES = 8 * 1024 * 1024
_MAX_TIMEOUT = 60.0
_TRUNCATION_MARK = "\n... [输出已截断] ...\n"
_TIMING_RE = re.compile(r"(?m)^Ran (\d+) tests? in [0-9]+(?:\.[0-9]+)?s$")
_FAIL_SEPARATOR_RE = re.compile(r"(?m)^={20,}[ \t]*$")
_SUMMARY_RE = re.compile(r"(?m)^-{20,}[ \t]*\nRan \d+ tests?\b")
_TEST_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class _InfrastructureError(Exception):
    pass


def _strip_timing(text):
    def repl(match):
        count = match.group(1)
        return "Ran %s test%s" % (count, "" if count == "1" else "s")

    return _TIMING_RE.sub(repl, text.replace("\r\n", "\n").replace("\r", "\n"))


def _clip_middle(text, limit):
    if len(text) <= limit:
        return text
    if limit <= len(_TRUNCATION_MARK):
        return text[: max(0, limit)]
    remaining = limit - len(_TRUNCATION_MARK)
    head = remaining // 2
    tail = remaining - head
    return text[:head] + _TRUNCATION_MARK + (text[-tail:] if tail else "")


def _limit_output(text, limit):
    """Prefer failure blocks (plus the final summary) when output is long."""
    text = _strip_timing(text).strip()
    if len(text) <= limit:
        return text
    separator = _FAIL_SEPARATOR_RE.search(text)
    if separator is None:
        return _clip_middle(text, limit)
    region = text[separator.start():]
    if len(region) <= limit:
        return region
    summary_match = _SUMMARY_RE.search(region)
    if summary_match is None:
        return _clip_middle(region, limit)
    summary = region[summary_match.start():]
    max_summary = max(300, limit // 3)
    if len(summary) > max_summary:
        summary = _clip_middle(summary, max_summary)
    budget = limit - len(summary)
    if budget < 140:
        return _clip_middle(region, limit)
    blocks = [
        part
        for part in re.split(r"(?m)(?=^={20,}[ \t]*$)", region[:summary_match.start()])
        if part.strip()
    ]
    if not blocks:
        return _clip_middle(region, limit)
    note_max = len(
        "\n... [另有 %d 个失败详情因输出限制省略] ...\n" % len(blocks)
    )
    reserve = note_max if len(blocks) > 1 else 0
    available = budget - reserve
    if available < 80:
        return _clip_middle(region, limit)
    # Give the first few failure blocks enough room for the test header and
    # the exception text; remaining failures are represented by the summary.
    share = max(260, available // min(len(blocks), 4))
    pieces = []
    used = 0
    included = 0
    for block in blocks:
        remaining = budget - reserve - used
        if remaining < 60:
            break
        cap = min(len(block), share, remaining)
        piece = block if len(block) <= cap else _clip_middle(block, cap)
        pieces.append(piece)
        used += len(piece)
        included += 1
    omitted = len(blocks) - included
    if omitted:
        pieces.append(
            "\n... [另有 %d 个失败详情因输出限制省略] ...\n" % omitted
        )
    result = "".join(pieces) + summary
    if len(result) > limit:
        result = _clip_middle(result, limit)
    return result


def _safe_snapshot_name(name):
    return (
        isinstance(name, str)
        and 3 < len(name) <= 255
        and name.endswith(".py")
        and "/" not in name
        and "\\" not in name
        and "\x00" not in name
        and name not in (".", "..")
        and os.path.basename(name) == name
    )


def _decode_request(request_b64):
    try:
        raw = base64.b64decode(request_b64.encode("ascii"), validate=True)
        request = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise _InfrastructureError("隔离请求编码无效") from exc
    if not isinstance(request, dict) or request.get("v") != 1:
        raise _InfrastructureError("隔离请求版本无效")
    tests = request.get("tests")
    files = request.get("files")
    if not isinstance(tests, list) or not tests or len(tests) > _MAX_FILES:
        raise _InfrastructureError("测试模块列表无效")
    if not all(isinstance(name, str) and _TEST_NAME_RE.fullmatch(name) for name in tests):
        raise _InfrastructureError("测试模块名无效")
    if len(set(tests)) != len(tests):
        raise _InfrastructureError("测试模块名重复")
    if not isinstance(files, list) or len(files) > _MAX_FILES:
        raise _InfrastructureError("快照文件清单无效")
    decoded_files = []
    seen = set()
    total = 0
    for item in files:
        if not isinstance(item, list) or len(item) != 2:
            raise _InfrastructureError("快照文件条目无效")
        name, encoded = item
        if not _safe_snapshot_name(name) or name in seen or not isinstance(encoded, str):
            raise _InfrastructureError("快照文件名无效或重复")
        try:
            data = base64.b64decode(encoded.encode("ascii"), validate=True)
        except Exception as exc:
            raise _InfrastructureError("快照文件编码无效") from exc
        total += len(data)
        if total > _MAX_TOTAL_BYTES:
            raise _InfrastructureError("快照总大小超过隔离上限")
        seen.add(name)
        decoded_files.append((name, data))
    timeout = request.get("timeout")
    limit = request.get("limit")
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
        raise _InfrastructureError("隔离超时配置无效")
    timeout = float(timeout)
    if not math.isfinite(timeout) or not 0.1 <= timeout <= _MAX_TIMEOUT:
        raise _InfrastructureError("隔离超时配置超出范围")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 500 <= limit <= 20000:
        raise _InfrastructureError("隔离输出上限配置无效")
    return tests, decoded_files, timeout, limit


def _readonly_system_mounts():
    """Return the small read-only runtime subset Python needs, not all of /usr."""
    candidates = ["/usr/bin", "/usr/lib64"]
    for path in (sysconfig.get_path("stdlib"), sysconfig.get_config_var("LIBDIR")):
        if path:
            candidates.append(path)
    mounts = []
    for path in candidates:
        if not path or not os.path.isdir(path):
            continue
        real = os.path.realpath(path)
        if not real.startswith("/usr/") or real in mounts:
            continue
        mounts.append(real)
    if not mounts or "/usr/bin" not in mounts:
        raise _InfrastructureError("找不到 Python 运行所需的系统目录")
    return mounts


def _bwrap_prefix():
    argv = [
        _BWRAP,
        "--die-with-parent",
        "--new-session",
        "--unshare-user",
        "--unshare-ipc",
        "--unshare-pid",
        "--unshare-net",
        "--unshare-uts",
        "--unshare-cgroup-try",
        "--hostname",
        "sandbox",
        "--cap-drop",
        "ALL",
        "--disable-userns",
        "--uid",
        "65534",
        "--gid",
        "65534",
        "--clearenv",
    ]
    for path in _readonly_system_mounts():
        argv.extend(["--ro-bind", path, path])
    argv.extend(
        [
            "--symlink", "usr/bin", "/bin",
            "--symlink", "usr/lib", "/lib",
            "--symlink", "usr/lib64", "/lib64",
            "--proc", "/proc",
            "--dev", "/dev",
            "--size", str(_TMPFS_BYTES),
            "--perms", "0777",
            "--tmpfs", "/tmp",
            "--chdir", "/tmp",
            "--setenv", "PATH", "/usr/bin:/bin",
            "--setenv", "HOME", "/tmp",
            "--setenv", "LANG", "C.UTF-8",
            "--setenv", "LC_ALL", "C.UTF-8",
        ]
    )
    return argv


def _count_user_tasks():
    """Count live tasks for this uid so RLIMIT_NPROC leaves a bounded margin."""
    uid = os.getuid()
    total = 0
    try:
        entries = os.listdir("/proc")
    except OSError:
        return None
    for name in entries:
        if not name.isdigit() or name == str(os.getpid()):
            continue
        try:
            with open("/proc/%s/status" % name, "r", encoding="ascii", errors="ignore") as fh:
                status = fh.read()
            match = re.search(r"(?m)^Uid:\s+(\d+)", status)
            if match and int(match.group(1)) == uid:
                total += len(os.listdir("/proc/%s/task" % name))
        except OSError:
            continue
    return total + len(os.listdir("/proc/%d/task" % os.getpid()))


def _make_limits(timeout):
    cpu = max(1, int(math.ceil(timeout)))
    limits = {
        "cpu": (cpu, cpu + 1),
        "memory": (_MEMORY_BYTES, _MEMORY_BYTES),
        "file": (_FILE_BYTES, _FILE_BYTES),
        "nofile": (128, 128),
    }
    baseline = _count_user_tasks()
    if baseline is not None:
        # 48 slots cover bwrap/Python plus a bounded number of test children.
        cap = baseline + 48
        try:
            current = __import__("resource").getrlimit(__import__("resource").RLIMIT_NPROC)
            if current[1] != __import__("resource").RLIM_INFINITY:
                cap = min(cap, int(current[1]))
        except Exception:
            pass
        limits["nproc"] = (cap, cap)
    return limits


def _apply_limits(limits):
    import resource

    setters = (
        (resource.RLIMIT_CORE, (0, 0)),
        (resource.RLIMIT_CPU, limits["cpu"]),
        (resource.RLIMIT_AS, limits["memory"]),
        (resource.RLIMIT_FSIZE, limits["file"]),
        (resource.RLIMIT_NOFILE, limits["nofile"]),
    )
    if "nproc" in limits:
        setters += ((resource.RLIMIT_NPROC, limits["nproc"]),)
    for item, value in setters:
        try:
            soft, hard = resource.getrlimit(item)
            if hard != resource.RLIM_INFINITY:
                value = (min(value[0], hard), min(value[1], hard))
            resource.setrlimit(item, value)
        except (OSError, ValueError):
            continue


def _run_bwrap(argv, timeout, limits):
    """Run bwrap with a wall deadline and keep only the tail of its output."""
    try:
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            close_fds=True,
            start_new_session=True,
            env={},
            preexec_fn=lambda: _apply_limits(limits),
        )
    except OSError as exc:
        raise _InfrastructureError("无法启动 bubblewrap：%s" % exc) from exc
    fd = proc.stdout.fileno()
    os.set_blocking(fd, False)
    captured = bytearray()
    timed_out = False
    eof = False
    deadline = time.monotonic() + timeout
    try:
        while True:
            now = time.monotonic()
            if now >= deadline:
                timed_out = True
                break
            readable, _, _ = select.select([fd], [], [], min(0.05, max(0.0, deadline - now)))
            if readable:
                while True:
                    try:
                        chunk = os.read(fd, 65536)
                    except BlockingIOError:
                        break
                    if not chunk:
                        eof = True
                        break
                    captured.extend(chunk)
                    if len(captured) > _CAPTURE_BYTES:
                        del captured[: len(captured) - _CAPTURE_BYTES]
                if eof:
                    break
            if proc.poll() is not None:
                # Data written before exit may still be sitting in the pipe.
                while True:
                    try:
                        chunk = os.read(fd, 65536)
                    except BlockingIOError:
                        break
                    if not chunk:
                        break
                    captured.extend(chunk)
                    if len(captured) > _CAPTURE_BYTES:
                        del captured[: len(captured) - _CAPTURE_BYTES]
                break
    finally:
        if timed_out:
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except OSError:
                    pass
        elif proc.poll() is None:
            # EOF normally precedes process exit by a few microseconds.
            try:
                proc.wait(timeout=0.25)
            except subprocess.TimeoutExpired:
                pass
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except OSError:
                    pass
        try:
            proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            proc.kill()
            try:
                proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                pass
        try:
            proc.stdout.close()
        except OSError:
            pass
    return proc.returncode, bytes(captured), timed_out


def _probe_runtime():
    if not (os.path.isfile(_BWRAP) and os.access(_BWRAP, os.X_OK)):
        raise _InfrastructureError("未找到可执行的 /usr/bin/bwrap")
    if not (os.path.isfile(_PYTHON) and os.access(_PYTHON, os.X_OK)):
        raise _InfrastructureError("未找到可执行的 /usr/bin/python3")
    nonce = secrets.token_hex(16)
    token = "PSBX_PROBE_" + nonce
    code = (
        "import ctypes,os,socket\n"
        "assert os.getuid()==65534 and os.getgid()==65534, 'uid'\n"
        "assert set(os.environ)<= {'PATH','HOME','LANG','LC_ALL','PWD'}, 'env'\n"
        "assert not os.access('/', os.W_OK), 'root-readonly'\n"
        "assert not any(os.path.lexists(p) for p in ('/mnt','/home','/root','/run/WSL','/proc/sys/fs/binfmt_misc/WSLInterop')), 'host-path'\n"
        "interfaces=[line.split(':',1)[0].strip() for line in open('/proc/net/dev').read().splitlines()[2:] if line.strip()]\n"
        "assert interfaces==['lo'], 'network-namespace'\n"
        "pids=[int(x) for x in os.listdir('/proc') if x.isdigit()]\n"
        "assert pids and max(pids)<10, 'pid-namespace'\n"
        "libc=ctypes.CDLL(None); libc.syscall.restype=ctypes.c_long\n"
        "assert libc.syscall(444, None, 0, 1) >= 1, 'landlock'\n"
        "s=socket.socket(); s.settimeout(0.2)\n"
        "try:\n"
        " s.connect(('127.0.0.1',9)); raise SystemExit('network')\n"
        "except OSError: pass\n"
        "print(%r)\n" % token
    )
    argv = _bwrap_prefix() + ["--remount-ro", "/", _PYTHON, "-B", "-I", "-c", code]
    rc, output, timed_out = _run_bwrap(argv, 3.0, _make_limits(2.0))
    text = output.decode("utf-8", "replace")
    if timed_out or rc != 0 or token not in text:
        detail = _limit_output(text, 600)
        raise _InfrastructureError(
            "bubblewrap 实际可用性验证失败（退出码 %s）%s"
            % (rc, "：" + detail if detail else "")
        )


def _materialize_snapshot(files):
    root = tempfile.mkdtemp(prefix="project-sandbox-")
    try:
        os.chmod(root, 0o700)
        snapshot = os.path.join(root, "snapshot")
        os.mkdir(snapshot, 0o755)
        os.chmod(snapshot, 0o755)
        for name, data in files:
            if not _safe_snapshot_name(name):
                raise _InfrastructureError("快照文件名不安全")
            path = os.path.join(snapshot, name)
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
            try:
                view = memoryview(data)
                while view:
                    written = os.write(fd, view)
                    view = view[written:]
                os.fchmod(fd, 0o444)
            finally:
                os.close(fd)
        return root, snapshot
    except Exception:
        shutil.rmtree(root, ignore_errors=True)
        raise


def _extract_report(output, marker):
    index = output.rfind(marker)
    if index < 0:
        return None
    start = index + len(marker)
    end = output.find("\n", start)
    if end < 0:
        return None
    try:
        value = json.loads(output[start:end])
    except (ValueError, TypeError):
        return None
    return value


def _validate_report(report, limit):
    if not isinstance(report, dict):
        return None
    required = ("ok", "ran", "failures", "errors", "skipped", "output")
    if any(key not in report for key in required):
        return None
    if type(report["ok"]) is not bool:
        return None
    for key in ("ran", "failures", "errors", "skipped"):
        if type(report[key]) is not int or report[key] < 0:
            return None
    if not isinstance(report["output"], str):
        return None
    if report["ran"] == 0 and report["ok"]:
        return None
    return {
        "ok": report["ok"],
        "ran": report["ran"],
        "failures": report["failures"],
        "errors": report["errors"],
        "skipped": report["skipped"],
        "output": _limit_output(report["output"], limit),
    }


def _failure_result(message, raw_output, limit):
    text = message
    if raw_output.strip():
        text += "\n\n--- 测试输出 ---\n" + raw_output
    return {
        "ok": False,
        "ran": 0,
        "failures": 0,
        "errors": 1,
        "skipped": 0,
        "output": _limit_output(text, limit),
    }


_INNER_RUNNER = r'''
import base64
import collections
import io
import json
import os
import re
import sys
import tempfile
import traceback
import unittest

_TRUNCATION_MARK = "\n... [输出已截断] ...\n"
_TIMING_RE = re.compile(r"(?m)^Ran (\d+) tests? in [0-9]+(?:\.[0-9]+)?s$")
_FAIL_SEPARATOR_RE = re.compile(r"(?m)^={20,}[ \t]*$")
_SUMMARY_RE = re.compile(r"(?m)^-{20,}[ \t]*\nRan \d+ tests?\b")

def _strip_timing(text):
    def repl(match):
        count = match.group(1)
        return "Ran %s test%s" % (count, "" if count == "1" else "s")
    return _TIMING_RE.sub(repl, text.replace("\r\n", "\n").replace("\r", "\n"))

def _clip_middle(text, limit):
    if len(text) <= limit:
        return text
    if limit <= len(_TRUNCATION_MARK):
        return text[:max(0, limit)]
    remaining = limit - len(_TRUNCATION_MARK)
    head = remaining // 2
    tail = remaining - head
    return text[:head] + _TRUNCATION_MARK + (text[-tail:] if tail else "")

def _limit_output(text, limit):
    text = _strip_timing(text).strip()
    if len(text) <= limit:
        return text
    separator = _FAIL_SEPARATOR_RE.search(text)
    if separator is None:
        return _clip_middle(text, limit)
    region = text[separator.start():]
    if len(region) <= limit:
        return region
    summary_match = _SUMMARY_RE.search(region)
    if summary_match is None:
        return _clip_middle(region, limit)
    summary = region[summary_match.start():]
    max_summary = max(300, limit // 3)
    if len(summary) > max_summary:
        summary = _clip_middle(summary, max_summary)
    budget = limit - len(summary)
    if budget < 140:
        return _clip_middle(region, limit)
    blocks = [p for p in re.split(r"(?m)(?=^={20,}[ \t]*$)", region[:summary_match.start()]) if p.strip()]
    if not blocks:
        return _clip_middle(region, limit)
    note_max = len("\n... [另有 %d 个失败详情因输出限制省略] ...\n" % len(blocks))
    reserve = note_max if len(blocks) > 1 else 0
    available = budget - reserve
    if available < 80:
        return _clip_middle(region, limit)
    share = max(260, available // min(len(blocks), 4))
    pieces = []
    used = 0
    included = 0
    for block in blocks:
        remaining = budget - reserve - used
        if remaining < 60:
            break
        cap = min(len(block), share, remaining)
        piece = block if len(block) <= cap else _clip_middle(block, cap)
        pieces.append(piece)
        used += len(piece)
        included += 1
    omitted = len(blocks) - included
    if omitted:
        pieces.append("\n... [另有 %d 个失败详情因输出限制省略] ...\n" % omitted)
    result = "".join(pieces) + summary
    if len(result) > limit:
        result = _clip_middle(result, limit)
    return result

class _BoundedCapture(io.TextIOBase):
    def __init__(self, head_limit=8192, tail_limit=49152):
        self._head_limit = head_limit
        self._tail_limit = tail_limit
        self._head = []
        self._head_len = 0
        self._tail = collections.deque()
        self._tail_len = 0
        self._total = 0
    @property
    def encoding(self):
        return "utf-8"
    @property
    def errors(self):
        return "replace"
    def writable(self):
        return True
    def isatty(self):
        return False
    def flush(self):
        return None
    def write(self, text):
        if not isinstance(text, str):
            text = str(text)
        original = len(text)
        self._total += original
        if self._head_len < self._head_limit:
            take = min(len(text), self._head_limit - self._head_len)
            self._head.append(text[:take])
            self._head_len += take
            text = text[take:]
        if text:
            if len(text) >= self._tail_limit:
                self._tail.clear()
                self._tail.append(text[-self._tail_limit:])
                self._tail_len = self._tail_limit
            else:
                self._tail.append(text)
                self._tail_len += len(text)
                while self._tail_len > self._tail_limit:
                    chunk = self._tail.popleft()
                    excess = self._tail_len - self._tail_limit
                    if len(chunk) <= excess:
                        self._tail_len -= len(chunk)
                    else:
                        self._tail.appendleft(chunk[excess:])
                        self._tail_len -= excess
        return original
    def getvalue(self):
        head = "".join(self._head)
        tail = "".join(self._tail)
        if self._total <= self._head_limit + self._tail_limit:
            return head + tail
        return head + _TRUNCATION_MARK + tail
    @property
    def truncated(self):
        return self._total > self._head_limit + self._tail_limit

def _rebuild_failure_output(result, ran, skipped):
    """Recover failure blocks from TestResult when captured stdout overflowed."""
    parts = []
    for test, tb in result.failures:
        parts.append(
            "=" * 70 + "\nFAIL: " + str(test) + "\n" + "-" * 70 + "\n" + tb
        )
    for test, tb in result.errors:
        parts.append(
            "=" * 70 + "\nERROR: " + str(test) + "\n" + "-" * 70 + "\n" + tb
        )
    for test in getattr(result, "unexpectedSuccesses", []):
        parts.append(
            "=" * 70 + "\nUNEXPECTED SUCCESS: " + str(test) + "\n" + "-" * 70 + "\n"
        )
    for test, reason in result.skipped:
        parts.append("SKIPPED: " + str(test) + " (" + str(reason) + ")")
    status_parts = []
    if result.failures:
        status_parts.append("failures=" + str(len(result.failures)))
    if result.errors:
        status_parts.append("errors=" + str(len(result.errors)))
    if getattr(result, "unexpectedSuccesses", []):
        status_parts.append(
            "unexpected successes=" + str(len(result.unexpectedSuccesses))
        )
    if skipped:
        status_parts.append("skipped=" + str(skipped))
    status = "FAILED (" + ", ".join(status_parts) + ")" if status_parts else "OK"
    parts.append(
        "-" * 70 + "\nRan " + str(ran) + " test" + ("" if ran == 1 else "s")
        + "\n\n" + status
    )
    return "\n".join(parts)

def _apply_execution_guard():
    """Limit executable files to read-only /usr and deny anonymous-exec syscalls."""
    import ctypes

    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long

    class _RulesetAttr(ctypes.Structure):
        _fields_ = [("handled_access_fs", ctypes.c_uint64)]

    class _PathBeneathAttr(ctypes.Structure):
        _pack_ = 1
        _fields_ = [("allowed_access", ctypes.c_uint64), ("parent_fd", ctypes.c_int32)]

    abi = libc.syscall(444, None, ctypes.c_size_t(0), ctypes.c_uint32(1))
    if abi < 0:
        raise OSError(ctypes.get_errno(), "Landlock unavailable")
    access = ctypes.c_uint64(1)  # LANDLOCK_ACCESS_FS_EXECUTE
    ruleset_fd = libc.syscall(
        444, ctypes.byref(access), ctypes.c_size_t(ctypes.sizeof(access)), ctypes.c_uint32(0)
    )
    if ruleset_fd < 0:
        raise OSError(ctypes.get_errno(), "cannot create Landlock ruleset")
    parent_fd = os.open("/usr", os.O_PATH | os.O_CLOEXEC)
    rule = _PathBeneathAttr(1, parent_fd)
    try:
        added = libc.syscall(
            445, ctypes.c_int(ruleset_fd), ctypes.c_uint32(1), ctypes.byref(rule), ctypes.c_uint32(0)
        )
        if added < 0:
            raise OSError(ctypes.get_errno(), "cannot add Landlock rule")
    finally:
        os.close(parent_fd)
    libc.prctl.argtypes = [ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong]
    libc.prctl.restype = ctypes.c_int
    if libc.prctl(38, 1, 0, 0, 0) != 0:  # PR_SET_NO_NEW_PRIVS
        os.close(ruleset_fd)
        raise OSError(ctypes.get_errno(), "cannot set no_new_privs")
    restricted = libc.syscall(446, ctypes.c_int(ruleset_fd), ctypes.c_uint32(0))
    os.close(ruleset_fd)
    if restricted < 0:
        raise OSError(ctypes.get_errno(), "cannot enforce Landlock")

    machine = os.uname().machine.lower()
    if machine in ("x86_64", "amd64"):
        audit_arch = 0xC000003E
        blocked = (319, 322)  # memfd_create, execveat
    elif machine in ("aarch64", "arm64"):
        audit_arch = 0xC00000B7
        blocked = (279, 281)  # memfd_create, execveat
    else:
        raise OSError("unsupported sandbox architecture for execution guard: " + machine)

    class _SockFilter(ctypes.Structure):
        _fields_ = [
            ("code", ctypes.c_ushort), ("jt", ctypes.c_ubyte),
            ("jf", ctypes.c_ubyte), ("k", ctypes.c_uint32),
        ]

    class _SockFprog(ctypes.Structure):
        _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.POINTER(_SockFilter))]

    instructions = [
        (0x20, 0, 0, 4),                  # BPF_LD|W|ABS: seccomp_data.arch
        (0x15, 1, 0, audit_arch),         # BPF_JMP|JEQ|K: skip kill if expected
        (0x06, 0, 0, 0x80000000),         # SECCOMP_RET_KILL_PROCESS
        (0x20, 0, 0, 0),                  # BPF_LD|W|ABS: seccomp_data.nr
    ]
    for number in blocked:
        instructions.append((0x15, 0, 1, number))
        instructions.append((0x06, 0, 0, 0x00050001))  # SECCOMP_RET_ERRNO|EPERM
    instructions.append((0x06, 0, 0, 0x7FFF0000))      # SECCOMP_RET_ALLOW
    array = (_SockFilter * len(instructions))(*[_SockFilter(*item) for item in instructions])
    program = _SockFprog(len(instructions), array)
    pointer = ctypes.cast(ctypes.byref(program), ctypes.c_void_p).value
    if libc.prctl(22, 2, pointer, 0, 0) != 0:  # PR_SET_SECCOMP, SECCOMP_MODE_FILTER
        raise OSError(ctypes.get_errno(), "cannot install seccomp execution guard")

def main():
    marker = sys.argv[1]
    config = json.loads(base64.b64decode(sys.argv[2]).decode("utf-8"))
    tests = config["tests"]
    limit = int(config["limit"])
    real_stdout = sys.stdout
    real_stderr = sys.stderr
    result_fd = os.dup(1)
    capture = _BoundedCapture()
    manual_errors = []
    result = None
    try:
        scratch = tempfile.mkdtemp(prefix="project-sandbox-run-", dir="/tmp")
        os.environ["HOME"] = scratch
        os.environ["TMPDIR"] = scratch
        os.environ["TEMP"] = scratch
        os.environ["TMP"] = scratch
        tempfile.tempdir = scratch
        os.chdir(scratch)
        sys.dont_write_bytecode = True
        _apply_execution_guard()
        # libffi (loaded by ctypes for the guard) may leave its image fd open.
        for entry in os.listdir("/proc/self/fd"):
            if entry.isdigit() and int(entry) > 3:
                try:
                    os.close(int(entry))
                except OSError:
                    pass
        sys.path.insert(0, "/work")
        sys.stdout = capture
        sys.stderr = capture
        loader = unittest.TestLoader()
        suite = unittest.TestSuite()
        for name in tests:
            try:
                loaded = loader.loadTestsFromName(name)
                count = loaded.countTestCases()
                if count == 0:
                    manual_errors.append(
                        "ERROR: 测试模块 %s 未发现任何测试用例（空测试不可通过）" % name
                    )
                else:
                    suite.addTests(loaded)
            except BaseException:
                manual_errors.append(
                    "ERROR: 加载测试模块 %s 时发生异常\n%s"
                    % (name, traceback.format_exc(limit=12))
                )
        try:
            runner = unittest.TextTestRunner(stream=capture, verbosity=1)
            result = runner.run(suite)
        except BaseException:
            manual_errors.append(
                "ERROR: 执行 unittest 套件时发生异常\n%s" % traceback.format_exc(limit=12)
            )
        if result is None:
            result = unittest.TestResult()
        ran = int(result.testsRun)
        failures = len(result.failures) + len(getattr(result, "unexpectedSuccesses", []))
        errors = len(result.errors) + len(manual_errors)
        skipped = len(result.skipped)
        if ran == 0 and errors == 0:
            errors = 1
            manual_errors.append("ERROR: 测试套件为空（空测试不可通过）")
        if capture.truncated and (
            result.failures
            or result.errors
            or getattr(result, "unexpectedSuccesses", [])
        ):
            raw = _rebuild_failure_output(result, ran, skipped)
        else:
            raw = capture.getvalue()
        if manual_errors:
            raw += "\n" + "\n".join(manual_errors)
        ok = bool(result.wasSuccessful()) and ran > 0 and failures == 0 and errors == 0
        report = {
            "ok": ok,
            "ran": ran,
            "failures": failures,
            "errors": errors,
            "skipped": skipped,
            "output": _limit_output(raw, limit),
        }
    except BaseException:
        report = {
            "ok": False,
            "ran": 0,
            "failures": 0,
            "errors": 1,
            "skipped": 0,
            "output": _limit_output(
                "隔离测试运行器异常：\n" + traceback.format_exc(limit=12), limit
            ),
        }
    finally:
        sys.stdout = real_stdout
        sys.stderr = real_stderr
    payload = json.dumps(report, ensure_ascii=True, separators=(",", ":")) + "\n"
    os.write(result_fd, ("\n" + marker + payload).encode("ascii"))
    os.close(result_fd)

main()
'''


def _execute(tests, files, timeout, limit):
    _probe_runtime()
    root, snapshot = _materialize_snapshot(files)
    try:
        marker = "__PROJECT_SANDBOX_RESULT_%s__" % secrets.token_hex(16)
        config = json.dumps({"tests": tests, "limit": limit}, separators=(",", ":")).encode("utf-8")
        config_b64 = base64.b64encode(config).decode("ascii")
        argv = _bwrap_prefix() + [
            "--ro-bind", snapshot, "/work",
            "--remount-ro", "/",
            _PYTHON, "-B", "-I", "-c", _INNER_RUNNER, marker, config_b64,
        ]
        rc, captured, timed_out = _run_bwrap(argv, timeout, _make_limits(timeout))
        text = captured.decode("utf-8", "replace")
        if timed_out:
            return _failure_result(
                "测试执行超时（上限 %g 秒），已终止沙箱及其子进程。" % timeout,
                text,
                limit,
            )
        report = _extract_report(text, marker)
        if report is not None:
            validated = _validate_report(report, limit)
            if validated is None:
                raise _InfrastructureError("隔离测试运行器返回了无效结果")
            return validated
        if text.lstrip().startswith("bwrap:"):
            raise _InfrastructureError(
                "bubblewrap 沙箱启动失败：" + _limit_output(text, 600)
            )
        return _failure_result(
            "测试进程未返回结果（退出码 %s）；可能因崩溃、os._exit、资源限制或输出异常。" % rc,
            text,
            limit,
        )
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _project_sandbox_entry(request_b64):
    try:
        tests, files, timeout, limit = _decode_request(request_b64)
        report = _execute(tests, files, timeout, limit)
        payload = report
    except _InfrastructureError as exc:
        payload = {"__project_sandbox_error__": str(exc)}
    except BaseException as exc:
        payload = {
            "__project_sandbox_error__": "隔离后端内部错误：%s: %s"
            % (type(exc).__name__, str(exc))
        }
    sys.stdout.write(json.dumps(payload, ensure_ascii=True, separators=(",", ":")) + "\n")
    sys.stdout.flush()
