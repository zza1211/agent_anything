import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from director import project_sandbox as sandbox


_RESULT_KEYS = {"ok", "ran", "failures", "errors", "skipped", "output"}


class ProjectSandboxUnitTests(unittest.TestCase):
    def snapshot(self, files=None):
        holder = tempfile.TemporaryDirectory(prefix="psbx-test-")
        self.addCleanup(holder.cleanup)
        folder = Path(holder.name) / "snapshot"
        folder.mkdir()
        for name, content in (files or {}).items():
            (folder / name).write_text(content, encoding="utf-8")
        return folder

    def test_empty_test_list_does_not_pass(self):
        folder = self.snapshot({"test_ok.py": "import unittest\n"})
        result = sandbox.run_suite(folder, [])
        self.assertEqual(set(result), _RESULT_KEYS)
        self.assertIs(result["ok"], False)
        self.assertEqual(
            (result["ran"], result["failures"], result["errors"], result["skipped"]),
            (0, 0, 1, 0),
        )
        self.assertIn("空测试", result["output"])
        json.dumps(result, ensure_ascii=False)

    def test_snapshot_rejects_extra_entries_links_and_non_directories(self):
        folder = self.snapshot({"test_ok.py": "import unittest\n"})
        (folder / "notes.txt").write_text("not a python module", encoding="ascii")
        with self.assertRaisesRegex(ValueError, "只允许.*\\.py"):
            sandbox.run_suite(folder, ["test_ok"])
        (folder / "notes.txt").unlink()

        (folder / "package").mkdir()
        with self.assertRaisesRegex(ValueError, "只允许.*\\.py"):
            sandbox.run_suite(folder, ["test_ok"])
        (folder / "package").rmdir()

        # A NTFS hard link is accepted by Windows without extra privileges.
        outside = folder.parent / "outside.py"
        outside.write_text("secret = 'do-not-send'\n", encoding="utf-8")
        hard = folder / "test_hard.py"
        try:
            os.link(outside, hard)
        except OSError:
            pass
        else:
            with self.assertRaisesRegex(ValueError, "硬链接"):
                sandbox.run_suite(folder, ["test_ok"])
            hard.unlink()

        # Prefer a real symlink; on Windows without Developer Mode, a directory
        # junction is still a real reparse point and exercises the same guard.
        linked_dir = folder.parent / "linked_target"
        linked_dir.mkdir()
        link = folder / "test_linked.py"
        created = False
        try:
            os.symlink(linked_dir, link, target_is_directory=True)
            created = True
        except (OSError, NotImplementedError):
            if os.name == "nt":
                made = subprocess.run(
                    ["cmd", "/c", "mklink", "/J", str(link), str(linked_dir)],
                    capture_output=True,
                    timeout=5,
                    check=False,
                )
                created = made.returncode == 0 and os.path.lexists(link)
        if created:
            try:
                with self.assertRaisesRegex(ValueError, "符号链接|重解析点"):
                    sandbox.run_suite(folder, ["test_ok"])
            finally:
                if os.path.lexists(link):
                    os.rmdir(link)

        # A linked snapshot root is rejected as well.
        real = folder.parent / "real_snapshot"
        real.mkdir()
        root_link = folder.parent / "root_link"
        try:
            os.symlink(real, root_link, target_is_directory=True)
            root_created = True
        except (OSError, NotImplementedError):
            root_created = False
            if os.name == "nt":
                made = subprocess.run(
                    ["cmd", "/c", "mklink", "/J", str(root_link), str(real)],
                    capture_output=True,
                    timeout=5,
                    check=False,
                )
                root_created = made.returncode == 0 and os.path.lexists(root_link)
        if root_created:
            try:
                with self.assertRaisesRegex(ValueError, "符号链接|重解析点"):
                    sandbox.run_suite(root_link, [])
            finally:
                if os.path.lexists(root_link):
                    os.rmdir(root_link)

        not_dir = folder.parent / "not_dir"
        not_dir.write_text("plain file", encoding="ascii")
        with self.assertRaisesRegex(ValueError, "单目录|目录不存在"):
            sandbox.run_suite(not_dir, [])
        with self.assertRaisesRegex(ValueError, "目录不存在|不可访问"):
            sandbox.run_suite(folder.parent / "missing", [])

    def test_tests_argument_rejects_paths_and_invalid_types(self):
        folder = self.snapshot()
        bad_values = [
            "test_ok",
            ["test_ok.py"],
            ["../escape"],
            ["pkg/test_ok"],
            ["test-ok"],
            [""],
            [123],
            ["test_ok", "test_ok"],
        ]
        for value in bad_values:
            with self.subTest(value=value):
                with self.assertRaises(ValueError) as caught:
                    sandbox.run_suite(folder, value)
                self.assertRegex(str(caught.exception), r"[\u4e00-\u9fff]")

    def test_unavailable_backend_raises_chinese_value_error(self):
        folder = self.snapshot({"test_ok.py": "import unittest\n"})
        with mock.patch.object(
            sandbox, "_backend_command", side_effect=sandbox._BackendError("模拟后端不可用")
        ):
            with self.assertRaises(ValueError) as caught:
                sandbox.run_suite(folder, ["test_ok"])
        message = str(caught.exception)
        self.assertIn("测试隔离基础设施不可用", message)
        self.assertIn("模拟后端不可用", message)
        self.assertRegex(message, r"[\u4e00-\u9fff]")

    def test_output_normalization_timing_and_bounds(self):
        text = "noise\n" + "x" * 5000 + "\nRan 2 tests in 0.123s\n\nFAILED (failures=1)"
        output = sandbox._finalize_output(text)
        self.assertLessEqual(len(output), sandbox.MAX_OUTPUT_CHARS)
        self.assertNotIn(" in 0.123s", output)
        self.assertIn("Ran 2 tests", output)
        self.assertTrue(output.endswith("FAILED (failures=1)"))


def _find_marker_pids(marker):
    """Find marker-bearing Linux command lines without exposing a host path."""
    if os.name == "nt":
        wsl = shutil.which("wsl.exe")
        if wsl is None:
            system_root = os.environ.get("SystemRoot", r"C:\Windows")
            candidate = os.path.join(system_root, "System32", "wsl.exe")
            if os.path.isfile(candidate):
                wsl = candidate
        if not wsl:
            raise AssertionError("wsl.exe unavailable for cleanup verification")
        script = "\n".join(
            [
                "import json, os",
                "needle = %r" % marker,
                "found = []",
                "for name in os.listdir('/proc'):",
                "    if not name.isdigit(): continue",
                "    try:",
                "        raw = open('/proc/' + name + '/cmdline', 'rb').read()",
                "    except OSError:",
                "        continue",
                "    if needle.encode() in raw:",
                "        found.append(int(name))",
                "print(json.dumps(found))",
            ]
        )
        env = {
            "SystemRoot": os.environ.get("SystemRoot", r"C:\Windows"),
            "WINDIR": os.environ.get("WINDIR", r"C:\Windows"),
            "PATH": os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32"),
        }
        done = subprocess.run(
            [wsl, "-d", "Ubuntu", "--", "/usr/bin/python3", "-B", "-I", "-"],
            input=script.encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            timeout=10,
            check=False,
        )
        if done.returncode != 0:
            raise AssertionError(
                "could not inspect WSL processes: %s"
                % done.stderr.decode("utf-8", "replace")[-500:]
            )
        lines = done.stdout.decode("utf-8", "replace").strip().splitlines()
        return json.loads(lines[-1])
    found = []
    needle = marker.encode("utf-8")
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            raw = Path("/proc/%s/cmdline" % name).read_bytes()
        except OSError:
            continue
        if needle in raw:
            found.append(int(name))
    return found


@unittest.skipUnless(
    os.name == "nt" or sys.platform.startswith("linux"),
    "real isolation smoke needs Windows WSL Ubuntu or native Linux bubblewrap",
)
class ProjectSandboxIsolationTests(unittest.TestCase):
    def snapshot(self, files):
        holder = tempfile.TemporaryDirectory(prefix="psbx-real-")
        self.addCleanup(holder.cleanup)
        folder = Path(holder.name) / "snapshot"
        folder.mkdir()
        for name, content in files.items():
            (folder / name).write_text(content, encoding="utf-8")
        return folder

    def assertTimingStripped(self, output):
        self.assertIsNone(re.search(r"Ran \d+ tests? in [0-9.]+s", output), output)

    def wait_marker_gone(self, marker, timeout=2.0):
        deadline = time.monotonic() + timeout
        while True:
            pids = _find_marker_pids(marker)
            if not pids:
                return
            if time.monotonic() >= deadline:
                self.fail("sandbox child leaked: %r" % (pids,))
            time.sleep(0.1)

    def test_real_pass_failure_counts_and_snapshot_stays_untouched(self):
        folder = self.snapshot(
            {
                "test_math.py": (
                    "import unittest\n\n"
                    "class MathTests(unittest.TestCase):\n"
                    "    def test_add(self):\n"
                    "        self.assertEqual(1 + 1, 2)\n"
                ),
                "test_regression.py": (
                    "import unittest\n\n"
                    "class RegressionTests(unittest.TestCase):\n"
                    "    def test_failure(self):\n"
                    "        print('untrusted-noise-' * 2000)\n"
                    "        self.assertEqual(2 + 2, 5)\n"
                ),
            }
        )
        before = {path.name: path.read_bytes() for path in folder.iterdir()}

        passed = sandbox.run_suite(folder, ["test_math"])
        self.assertEqual(set(passed), _RESULT_KEYS)
        self.assertIs(passed["ok"], True)
        self.assertEqual(
            (passed["ran"], passed["failures"], passed["errors"], passed["skipped"]),
            (1, 0, 0, 0),
        )
        self.assertTrue(all(type(passed[key]) is int for key in ("ran", "failures", "errors", "skipped")))
        self.assertIn("OK", passed["output"])
        self.assertIn("Ran 1 test", passed["output"])
        self.assertNotIn(" in ", passed["output"])
        self.assertTimingStripped(passed["output"])
        self.assertEqual(json.loads(json.dumps(passed)), passed)

        failed = sandbox.run_suite(folder, ["test_regression"])
        self.assertIs(failed["ok"], False)
        self.assertEqual(
            (failed["ran"], failed["failures"], failed["errors"], failed["skipped"]),
            (1, 1, 0, 0),
        )
        self.assertIn("FAIL: test_failure", failed["output"])
        self.assertIn("AssertionError: 4 != 5", failed["output"])
        self.assertTimingStripped(failed["output"])
        self.assertEqual(json.loads(json.dumps(failed)), failed)

        combined = sandbox.run_suite(folder, ["test_math", "test_regression"])
        self.assertIs(combined["ok"], False)
        self.assertEqual(
            (combined["ran"], combined["failures"], combined["errors"], combined["skipped"]),
            (2, 1, 0, 0),
        )
        self.assertTimingStripped(combined["output"])

        after = {path.name: path.read_bytes() for path in folder.iterdir()}
        self.assertEqual(before, after)
        self.assertEqual(set(after), {"test_math.py", "test_regression.py"})

    def test_real_empty_skip_and_import_errors_do_not_pass(self):
        folder = self.snapshot(
            {
                "test_empty.py": "VALUE = 1\n",
                "test_skip.py": (
                    "import unittest\n\n"
                    "class SkipTests(unittest.TestCase):\n"
                    "    @unittest.skip('later')\n"
                    "    def test_skipped(self):\n"
                    "        pass\n"
                    "    def test_pass(self):\n"
                    "        self.assertTrue(True)\n"
                ),
                "test_import_error.py": "raise RuntimeError('import-boom')\n",
                "test_syntax_error.py": "def broken(:\n    pass\n",
            }
        )

        empty = sandbox.run_suite(folder, ["test_empty"])
        self.assertIs(empty["ok"], False)
        self.assertEqual(
            (empty["ran"], empty["failures"], empty["errors"], empty["skipped"]),
            (0, 0, 1, 0),
        )
        self.assertIn("未发现任何测试用例", empty["output"])

        skipped = sandbox.run_suite(folder, ["test_skip"])
        self.assertIs(skipped["ok"], True)
        self.assertEqual(
            (skipped["ran"], skipped["failures"], skipped["errors"], skipped["skipped"]),
            (2, 0, 0, 1),
        )
        self.assertIn("OK (skipped=1)", skipped["output"])
        self.assertTimingStripped(skipped["output"])

        import_error = sandbox.run_suite(folder, ["test_import_error"])
        self.assertIs(import_error["ok"], False)
        self.assertEqual(import_error["ran"], 0)
        self.assertEqual(import_error["errors"], 1)
        self.assertIn("RuntimeError: import-boom", import_error["output"])

        syntax_error = sandbox.run_suite(folder, ["test_syntax_error"])
        self.assertIs(syntax_error["ok"], False)
        self.assertEqual(syntax_error["ran"], 0)
        self.assertEqual(syntax_error["errors"], 1)
        self.assertIn("SyntaxError", syntax_error["output"])

        missing = sandbox.run_suite(folder, ["test_missing_module"])
        self.assertIs(missing["ok"], False)
        self.assertGreaterEqual(missing["errors"], 1)
        self.assertIn("ModuleNotFoundError", missing["output"])

    def test_real_isolation_boundaries_and_no_host_handles(self):
        code = r'''
import os
import pathlib
import socket
import subprocess
import sys
import tempfile
import unittest

class BoundaryTests(unittest.TestCase):
    def test_boundary(self):
        self.assertEqual((os.getuid(), os.getgid()), (65534, 65534))
        self.assertEqual(set(os.environ), {"PATH", "HOME", "LANG", "LC_ALL", "PWD", "TMPDIR", "TMP", "TEMP"})
        self.assertEqual(os.environ["PATH"], "/usr/bin:/bin")
        self.assertFalse(any("WSL" in key or "TOKEN" in key or "SECRET" in key for key in os.environ))
        self.assertEqual(sorted(os.listdir("/")), ["bin", "dev", "lib", "lib64", "proc", "tmp", "usr", "work"])
        self.assertFalse(os.access("/", os.W_OK))
        for path in ("/home", "/root", "/mnt/c", "/etc/passwd", "/run/WSL", "/proc/sys/fs/binfmt_misc/WSLInterop"):
            self.assertFalse(os.path.lexists(path), path)

        fds = {}
        for entry in os.listdir("/proc/self/fd"):
            try:
                fds[entry] = os.readlink("/proc/self/fd/" + entry)
            except OSError:
                pass
        self.assertEqual(fds.get("0"), "/dev/null")
        self.assertLessEqual(len(fds), 5)
        self.assertTrue(all(target.startswith("pipe:[") for fd, target in fds.items() if fd != "0"), fds)

        pids = [int(entry) for entry in os.listdir("/proc") if entry.isdigit()]
        self.assertTrue(pids)
        self.assertLess(max(pids), 10)
        self.assertLessEqual(len(pids), 3)

        with self.assertRaises(OSError):
            pathlib.Path("/work/test_isolation.py").write_text("changed", encoding="utf-8")

        # Temporary executable files cannot leave the read-only runtime tree,
        # and anonymous executable fds are denied, so MZ binaries cannot reach
        # WSL's binfmt_misc interop handler.
        pe = pathlib.Path("/tmp/probe.exe")
        pe.write_bytes(b"MZ" + b"\\0" * 128)
        pe.chmod(0o755)
        with self.assertRaises(PermissionError):
            subprocess.run([str(pe)], capture_output=True, timeout=1)
        with self.assertRaises(PermissionError):
            os.memfd_create("probe")

        with tempfile.NamedTemporaryFile(delete=False) as temporary:
            temporary.write(b"temporary-ok")
            temporary_path = pathlib.Path(temporary.name)
        self.assertTrue(str(temporary_path).startswith("/tmp/project-sandbox-run-"))
        self.assertEqual(temporary_path.read_bytes(), b"temporary-ok")
        temporary_path.unlink()

        sock = socket.socket()
        sock.settimeout(0.5)
        try:
            with self.assertRaises(OSError):
                sock.connect(("1.1.1.1", 80))
        finally:
            sock.close()

        child = subprocess.run(
            [sys.executable, "-B", "-I", "-c", "import os; print(os.getuid())"],
            capture_output=True,
            text=True,
            timeout=1,
        )
        self.assertEqual(child.returncode, 0)
        self.assertEqual(child.stdout.strip(), "65534")
'''
        folder = self.snapshot({"test_isolation.py": code})
        result = sandbox.run_suite(folder, ["test_isolation"])
        self.assertIs(result["ok"], True, result["output"])
        self.assertEqual(
            (result["ran"], result["failures"], result["errors"], result["skipped"]),
            (1, 0, 0, 0),
        )
        self.assertTimingStripped(result["output"])

    def test_real_output_cap_keeps_failure_evidence(self):
        code = r'''
import unittest

class HugeOutputTests(unittest.TestCase):
    def test_huge_failure(self):
        print("NOISE_BEFORE_FAILURE_" + "x" * 100000)
        raise AssertionError("KEY_BEGIN-" + "Z" * 100000 + "-KEY_END")
'''
        folder = self.snapshot({"test_huge.py": code})
        result = sandbox.run_suite(folder, ["test_huge"])
        output = result["output"]
        self.assertIs(result["ok"], False)
        self.assertEqual(
            (result["ran"], result["failures"], result["errors"], result["skipped"]),
            (1, 1, 0, 0),
        )
        self.assertEqual(len(output), sandbox.MAX_OUTPUT_CHARS)
        self.assertIn("FAIL: test_huge", output)
        self.assertIn("AssertionError", output)
        self.assertIn("KEY_BEGIN", output)
        self.assertIn("KEY_END", output)
        self.assertIn("Ran 1 test", output)
        self.assertIn("FAILED (failures=1)", output)
        self.assertNotIn("NOISE_BEFORE_FAILURE_", output)
        self.assertIn("输出已截断", output)
        self.assertTimingStripped(output)

    def test_real_timeout_kills_descendant_and_background_child(self):
        marker = "PSBX_CHILD_MARKER_7f3a_TIMEOUT"
        hang_code = (
            "import subprocess, sys, time, unittest\n\n"
            "class HangTests(unittest.TestCase):\n"
            "    def test_hang(self):\n"
            "        subprocess.Popen([sys.executable, '-B', '-I', '-c', "
            "'import time; time.sleep(60) # " + marker + "'])\n"
            "        print('before-timeout', flush=True)\n"
            "        time.sleep(60)\n"
        )
        folder = self.snapshot({"test_hang.py": hang_code})
        started = time.monotonic()
        with mock.patch.object(sandbox, "SUITE_TIMEOUT_SECONDS", 0.8):
            result = sandbox.run_suite(folder, ["test_hang"])
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 5.0)
        self.assertIs(result["ok"], False)
        self.assertGreaterEqual(result["errors"], 1)
        self.assertIn("测试执行超时", result["output"])
        self.assertLessEqual(len(result["output"]), sandbox.MAX_OUTPUT_CHARS)
        self.wait_marker_gone(marker)

        background_marker = "PSBX_CHILD_MARKER_91b_BACKGROUND"
        background_code = (
            "import subprocess, sys, unittest\n\n"
            "class BackgroundTests(unittest.TestCase):\n"
            "    def test_background(self):\n"
            "        subprocess.Popen([sys.executable, '-B', '-I', '-c', "
            "'import time; time.sleep(60) # " + background_marker + "'])\n"
            "        self.assertTrue(True)\n"
        )
        folder2 = self.snapshot({"test_background.py": background_code})
        started = time.monotonic()
        passed = sandbox.run_suite(folder2, ["test_background"])
        self.assertLess(time.monotonic() - started, 4.0)
        self.assertIs(passed["ok"], True, passed["output"])
        self.wait_marker_gone(background_marker)


if __name__ == "__main__":
    unittest.main()
