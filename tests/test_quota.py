"""以独立进程检查公开命令行行为，仅使用虚构数据。"""

import io
import json
from pathlib import Path
import runpy
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
NOW = "2030-01-01T04:00:00Z"
DEMO = (ROOT / "examples/demo.json").read_bytes()
SAMPLE = {"source": "codex", "observed_at": NOW,
          "five_hour": {"used_percent": 0.01, "resets_at": "2030-01-01T13:00:00+08:00"}}


def invoke(data=DEMO, *args):
    if not isinstance(data, bytes):
        data = json.dumps({"schema": 1, "records": [data]}).encode()
    return subprocess.run([sys.executable, "-I", "-S", "-B", "-X", "utf8",
                           str(ROOT / "scripts/quota.py"), "--now", NOW, *args],
                          input=data, capture_output=True, timeout=10, check=False)


class QuotaTests(unittest.TestCase):
    def report(self, data=DEMO, *args, code=10):
        result = invoke(data, "--json", *args)
        self.assertEqual(result.returncode, code, result.stderr)
        self.assertEqual(result.stderr, b"")
        self.assertTrue(result.stdout.endswith(b"\n"))
        return json.loads(result.stdout)

    def invalid(self, data, *args):
        result = invoke(data, *args)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, b"")
        self.assertNotIn(b"PRIVATE_MARKER", result.stderr)
        self.assertNotIn(b"Traceback", result.stderr)
        self.assertTrue(result.stderr)

    def test_demo(self):
        result = self.report()
        self.assertEqual(result["five_hour_counts"], {"due": 1, "soon": 1, "unknown": 1, "later": 0})
        self.assertEqual(result["attention_count"], 3)
        first, second, third = result["records"]
        self.assertEqual(first["five_hour"]["remaining_percent"], 12.5)
        self.assertEqual(first["weekly"]["remaining_percent"], 75)
        self.assertEqual(first["five_hour"]["resets_at"], "2030-01-01T12:30:00+08:00")
        self.assertEqual(first["five_hour"]["seconds_left"], 1800)
        self.assertEqual(second["five_hour"]["seconds_left"], 0)
        self.assertIsNone(third["five_hour"]["seconds_left"])
        self.assertIsNone(third["weekly"]["remaining_percent"])

    def test_text(self):
        result = invoke()
        self.assertEqual(result.returncode, 10)
        self.assertIn("采集时剩余 12.5%", result.stdout.decode())
        self.assertIn("请重新核对", result.stdout.decode())
        self.assertIn("预计刷新时间", result.stdout.decode())

    def test_exact_options(self):
        for option in ("--ver", "--no", "--war", "--js", "--hel"):
            with self.subTest(option=option):
                self.invalid(b"invalid", option)
        result = invoke(b"invalid", "--version")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), b"0.1.0-rc.2")

    def test_input_size_boundary(self):
        exact = DEMO.ljust(65536)
        self.report(exact)
        self.invalid(exact + b"\n")

    def test_closed_stdout(self):
        args = [sys.executable, "-I", "-S", "-B", "-X", "utf8",
                str(ROOT / "scripts/quota.py"), "--now", NOW, "--json"]
        with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as process:
            process.stdout.close()
            process.stdin.write(DEMO)
            process.stdin.close()
            self.assertEqual(process.wait(timeout=10), 3)
            self.assertEqual(process.stderr.read().decode().splitlines(), ["无法完整写入结果。"])

    def test_output_failures_and_short_writes(self):
        main = runpy.run_path(str(ROOT / "scripts/quota.py"))["main"]
        for failure in ("write", "flush", None):
            with self.subTest(failure=failure):
                output = io.BytesIO()
                stream = Mock()
                stream.write.side_effect = (
                    [output.write(b"{"), OSError("PRIVATE_MARKER")] if failure == "write"
                    else lambda data: output.write(data[:17])
                )
                if failure == "flush":
                    stream.flush.side_effect = OSError("PRIVATE_MARKER")
                fake_sys = SimpleNamespace(
                    stdin=SimpleNamespace(buffer=io.BytesIO(DEMO), isatty=lambda: False),
                    stdout=SimpleNamespace(buffer=SimpleNamespace(raw=stream)),
                    stderr=io.StringIO(),
                )
                with patch.dict(main.__globals__, sys=fake_sys), patch.object(
                    sys, "argv", ["quota.py", "--now", NOW, "--json"]
                ):
                    self.assertEqual(main(), 3 if failure else 10)
                if failure:
                    self.assertEqual(fake_sys.stderr.getvalue(), "无法完整写入结果。\n")
                else:
                    self.assertEqual(fake_sys.stderr.getvalue(), "")
                    stream.flush.assert_called_once()
                if failure == "write":
                    self.assertEqual(output.getvalue(), b"{")
                    stream.flush.assert_not_called()
                else:
                    self.assertEqual(json.loads(output.getvalue())["attention_count"], 3)

    def test_thresholds(self):
        row = self.report(SAMPLE, code=0)["records"][0]
        self.assertEqual(row["five_hour"]["remaining_percent"], 99.99)
        self.assertEqual(row["five_hour"]["state"], "later")
        self.assertEqual(self.report(SAMPLE, "--warn-minutes", "60")["records"][0]["five_hour"]["state"], "soon")
        self.assertEqual(self.report(DEMO, "--warn-minutes", "0")["five_hour_counts"]["soon"], 0)

    def test_elapsed_does_not_restore(self):
        row = self.report({"five_hour": {"remaining_percent": 0, "resets_at": 0}})["records"][0]
        self.assertEqual(row["five_hour"]["remaining_percent"], 0)
        self.assertEqual(row["five_hour"]["state"], "due")
        self.assertEqual(row["five_hour"]["resets_at"], "1970-01-01T08:00:00+08:00")

    def test_unknown(self):
        for row in ({}, {"five_hour": None}, {"five_hour": {"remaining_percent": None}}):
            with self.subTest(row=row):
                out = self.report(row)["records"][0]
                self.assertEqual(out["freshness"], "unknown")
                self.assertEqual(out["five_hour"]["state"], "unknown")
                self.assertIsNone(out["five_hour"]["remaining_percent"])

    def test_freshness_boundary(self):
        old = self.report(dict(SAMPLE, observed_at="2030-01-01T03:00:00Z"))
        self.assertEqual(old["records"][0]["freshness"], "stale")
        self.report(dict(SAMPLE, observed_at="2030-01-01T03:00:01Z"), code=0)

    def test_independent_alerts(self):
        for change in ({"weekly": {"remaining_percent": 0}}, {"weekly": {"resets_at": NOW}},
                       {"five_hour": {"resets_at": 1893474000}},
                       {"five_hour": {"resets_at": 1893474000, "used_percent": 100}}):
            with self.subTest(change=change):
                self.assertTrue(self.report({**SAMPLE, **change})["records"][0]["attention"])

    def test_reject_invalid_numbers(self):
        for value in (-1, 100.01, 0.001, False, "10%", float("nan"), float("inf")):
            with self.subTest(value=value):
                self.invalid({"five_hour": {"used_percent": value}})
        self.invalid({"weekly": {"used_percent": 0, "remaining_percent": 100}})

    def test_reject_invalid_times_and_windows(self):
        for value in (True, 1.5, "2030-01-01T04:00:00", "2030-01-01T04:00:00-00:00",
                      "2030-01-01T04:00:00+00:99", 1893472200000, "2030-01-01T09:00:01Z"):
            with self.subTest(value=value):
                self.invalid({"five_hour": {"resets_at": value}})
        self.invalid({"observed_at": "2030-01-01T04:00:01Z"})
        self.invalid({"five_hour": {"window_minutes": 10080}})
        self.invalid({"weekly": {"window_minutes": 300}})

    def test_reject_malformed(self):
        for raw in (b"", b"\xff", b"[]", b" " * 65537, b"[" * 2000, b'{"schema":true,"records":[{}]}',
                    b'{"schema":1,"records":[]}', b'{"schema":1,"records":[{"source":"other","source":"other"}]}',
                    json.dumps({"schema": 1, "records": [{}] * 33}).encode()):
            with self.subTest(size=len(raw)):
                self.invalid(raw)
        self.report(b"\xef\xbb\xbf" + DEMO)

    def test_no_leaks_or_partial_results(self):
        for item in ({"source": "PRIVATE_MARKER"}, {"PRIVATE_MARKER": True},
                     {"weekly": {"label": "PRIVATE_MARKER"}}, {"observed_at": "PRIVATE_MARKER"},
                     b'{"schema":1,"records":[{},{"name":"PRIVATE_MARKER"}]}'):
            self.invalid(item)
        self.invalid(DEMO, "--PRIVATE_MARKER")
        self.invalid(DEMO, "--now", "PRIVATE_MARKER")
        self.invalid(DEMO, "--warn-minutes", "301")
        self.invalid(DEMO, "--warn-minutes", "-1")


if __name__ == "__main__":
    unittest.main()
