import copy
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from minianalytics import codex


VALID = {"findings": [{"kind": "action", "claim": "Wrote a file", "evidence": [
    {"event_id": "e1", "start": 0, "end": 5, "quote": "wrote"}]}], "unknowns": []}


class CodexTests(unittest.TestCase):
    def test_shape_and_schema(self):
        self.assertEqual(codex.validate_result(VALID), VALID)
        invalid = copy.deepcopy(VALID)
        invalid["findings"][0]["evidence"][0]["start"] = False
        with self.assertRaises(ValueError):
            codex.validate_result(invalid)
        with self.assertRaises(ValueError):
            codex.validate_result({"findings": [], "unknowns": [], "extra": 1})

        def walk(value):
            if isinstance(value, dict):
                if value.get("type") == "object":
                    self.assertIs(value.get("additionalProperties"), False)
                    self.assertEqual(set(value["required"]), set(value["properties"]))
                for child in value.values():
                    walk(child)
            elif isinstance(value, list):
                for child in value:
                    walk(child)
        walk(codex.SCHEMA)

    def make_fake(self, folder, body):
        executable = folder / "codex"
        executable.write_text(
            "#!/usr/bin/env python3\nimport sys\n"
            "if sys.argv[1:] == ['--version']:\n"
            "    print('codex-cli test')\n    raise SystemExit(0)\n" + body,
            encoding="utf-8",
        )
        executable.chmod(0o755)
        return patch.dict(os.environ, {"PATH": str(folder) + os.pathsep + os.environ["PATH"]})

    def test_subprocess_artifacts_stdin_and_isolation(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            script = '''import json, os, pathlib, sys
args = sys.argv
out = pathlib.Path(args[args.index('-o') + 1])
assert list(pathlib.Path.cwd().iterdir()) == []
assert sys.stdin.read() == 'investigate this window'
assert args[-1] == '-'
assert '--ignore-user-config' in args
assert '--ignore-rules' not in args
assert args[args.index('--sandbox') + 1] == 'read-only'
assert 'shell_tool' in args and 'apps' in args
assert 'web_search="disabled"' in args
assert args[args.index('--model') + 1] == 'test-model'
out.write_text(json.dumps({"findings": [], "unknowns": ["missing history"]}))
print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 20, "output_tokens": 3}}))
print('diagnostic', file=sys.stderr)
'''
            with self.make_fake(root, script):
                output = root / "output"
                result = codex.run("investigate this window", output, model="test-model")
                self.assertEqual(result["unknowns"], ["missing history"])
                self.assertTrue(all((output / name).exists() for name in codex.ARTIFACTS))
                self.assertEqual(codex.usage(output / "events.jsonl"), {"input_tokens": 20, "output_tokens": 3})
                self.assertIn("diagnostic", (output / "stderr.txt").read_text())
                self.assertEqual(json.loads((output / "run.json").read_text())["returncode"], 0)
                self.assertEqual(json.loads((output / "run.json").read_text())["codex_version"], "codex-cli test")
                with self.assertRaises(FileExistsError):
                    codex.run("second attempt", output)

    def test_nonzero_and_invalid_or_missing_output(self):
        cases = [
            ("raise SystemExit(7)\n", RuntimeError),
            ("pass\n", ValueError),
            ("import pathlib, sys\npathlib.Path(sys.argv[sys.argv.index('-o') + 1]).write_text('oops')\n", ValueError),
        ]
        for script, exception in cases:
            with self.subTest(script=script), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                with self.make_fake(root, script), self.assertRaises(exception):
                    codex.run("test", root / "output")
                self.assertTrue((root / "output" / "run.json").exists())

    def test_timeout_kills_process_group_and_preserves_metadata(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "output"
            with patch.object(codex.shutil, "which", return_value="codex"), \
                    patch.object(codex.subprocess, "run", return_value=subprocess.CompletedProcess(
                        ["codex", "--version"], 0, stdout="codex-cli test\n")), \
                    patch.object(codex.subprocess, "Popen") as popen, \
                    patch.object(codex.os, "killpg") as killpg:
                process = popen.return_value
                process.pid = 123
                process.returncode = -9
                process.communicate.side_effect = [subprocess.TimeoutExpired("codex", 1), (None, None)]
                with self.assertRaises(TimeoutError):
                    codex.run("test", output, timeout=1)
                killpg.assert_called_once_with(123, codex.signal.SIGKILL)
                self.assertTrue(popen.call_args.kwargs["start_new_session"])
                self.assertEqual(process.communicate.call_count, 2)
                metadata = json.loads((output / "run.json").read_text())
                self.assertTrue(metadata["timed_out"])
                self.assertEqual(metadata["returncode"], -9)

    def test_usage_tolerates_diagnostics_and_does_not_invent_zero(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "events.jsonl"
            path.write_text('diagnostic\nnull\n{"type":"turn.completed","usage":null}\n')
            self.assertEqual(codex.usage(path), {})

    def test_timeout_stops_a_real_descendant(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            marker = root / "descendant-survived"
            child = f"import pathlib, time; time.sleep(0.8); pathlib.Path({str(marker)!r}).touch()"
            script = ("import subprocess, sys, time\n"
                      f"subprocess.Popen([sys.executable, '-c', {child!r}])\n"
                      "print('child launched', flush=True)\n"
                      "time.sleep(30)\n")
            with self.make_fake(root, script), self.assertRaises(TimeoutError):
                codex.run("test", root / "output", timeout=0.4)
            self.assertIn("child launched", (root / "output" / "events.jsonl").read_text())
            time.sleep(0.8)
            self.assertFalse(marker.exists())


if __name__ == "__main__":
    unittest.main()
