"""Offline tests of the same dispatch and lifecycle used by the CLI."""
from contextlib import contextmanager
import os
from pathlib import Path
import runpy
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
cli = runpy.run_path(str(ROOT / "clean"))
p = cli["p"]
PROMPT = 'Literal "$HOME" @file.txt • $(echo test)\n  second line  '


class CleanRun(unittest.TestCase):
    def test_sets(self):
        select = cli["select"]
        self.assertEqual(select("all", False), ["astra", "opus"])
        self.assertEqual(select("all", True), ["astra", "neon", "opus"])
        self.assertEqual(select("claude", False), ["opus"])
        with self.assertRaises(RuntimeError):
            select("neon", False)

    def test_independent(self):
        sent = []
        folders = []

        @contextmanager
        def session(name, cwd):
            self.assertFalse(list(cwd.iterdir()))
            folders.append(cwd)
            if name == "bad":
                raise RuntimeError("invalid")
            yield lambda text: sent.append(text) or name

        with self.assertRaises(RuntimeError):
            list(cli["dispatch"](["astra", "bad"], PROMPT, session))
        self.assertFalse(sent)
        names = ["astra", "neon", "opus"]
        self.assertEqual(list(cli["dispatch"](names, PROMPT, session)), list(zip(names, names)))
        self.assertEqual(sent, [PROMPT] * 3)
        self.assertEqual(len(set(folders)), 5)
        self.assertFalse(any(f.exists() for f in folders))

    def test_closed_child_group_on_macos(self):
        with tempfile.TemporaryDirectory() as cwd, patch.object(os, "killpg", side_effect=PermissionError):
            with p.managed([sys.executable, "-I", "-c", "pass"], cwd, {}) as proc:
                self.assertEqual(proc.wait(timeout=5), 0)

    def test_timeout(self):
        with tempfile.TemporaryDirectory() as cwd:
            with self.assertRaises(subprocess.TimeoutExpired):
                p.run([sys.executable, "-I", "-c", "import time; time.sleep(30)"], cwd, {}, timeout=.1)

    def test_environment(self):
        with patch.dict(os.environ, OPENAI_API_KEY="hidden", ANTHROPIC_API_KEY="hidden", OTHER="hidden"):
            env = p.environment({"path": "/fake/bin/codex", "node": "/node/bin/node"})
        self.assertLessEqual(set(env), {"HOME", "USER", "TMPDIR", "PATH"})
        self.assertNotIn("hidden", env.values())
        self.assertTrue(env["PATH"].startswith("/node/bin:/fake/bin:"))

    def test_discovery_with_spaces(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp).resolve() / "Only Node"
            folder.mkdir()
            for name, script in [("node", "#!/bin/sh\necho codex-cli 0.180.0"),
                                 ("codex", "#!/usr/bin/env node\n")]:
                (folder / name).write_text(script)
                (folder / name).chmod(0o700)
            with patch.object(p, "_search_dirs", return_value=[folder]):
                tool = p.discover()["codex"]
                p.checked("codex", tool)
                (folder / "node").write_text("#!/bin/sh\necho codex-cli 99.9.9")
                with self.assertRaises(RuntimeError):
                    p.checked("codex", tool)


if __name__ == "__main__":
    unittest.main()
