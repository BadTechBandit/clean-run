"""Offline tests of the same dispatch and lifecycle used by the CLI."""
from contextlib import contextmanager, redirect_stdout
from io import StringIO
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
cli = runpy.run_path(str(ROOT / "clean"))
p = cli["p"]
PROMPT = 'Literal "$HOME" @file.txt • $(echo test)\n  second line  \r\nthird'


class CleanRun(unittest.TestCase):
    def test_sets(self):
        select = cli["select"]
        with patch.object(p.sys, "platform", "darwin"):
            self.assertEqual(select("all", False), ["astra", "opus"])
            self.assertEqual(select("all", True), ["astra", "neon", "opus"])
            self.assertEqual(select("claude", False), ["opus"])
            self.assertEqual(select("neon", True), ["neon"])
            with self.assertRaises(RuntimeError):
                select("neon", False)
        for plat in ("linux", "win32"):
            with patch.object(p.sys, "platform", plat):
                self.assertEqual(select("all", False), ["astra", "opus"])
                with self.assertRaisesRegex(RuntimeError, "macOS"):
                    select("neon", True)
                with self.assertRaisesRegex(RuntimeError, "macOS"):
                    select("all", True)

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

    @unittest.skipIf(os.name == "nt", "POSIX process groups only")
    def test_closed_child_group_on_posix(self):
        with tempfile.TemporaryDirectory() as cwd, patch.object(os, "killpg", side_effect=PermissionError):
            with p.managed([sys.executable, "-I", "-c", "pass"], cwd, p.minimal_python_env()) as proc:
                self.assertEqual(proc.wait(timeout=5), 0)

    def test_windows_process_cleanup(self):
        class FakeProc:
            pid = 4321

            def __init__(self):
                self.killed = False

            def poll(self):
                return 1 if self.killed else None

            def kill(self):
                self.killed = True

        proc = FakeProc()
        with patch.object(p.os, "name", "nt"), patch.object(p.sp, "run") as run:
            p._terminate(proc)
        run.assert_called_once()
        self.assertTrue(run.call_args.args[0][0].endswith("taskkill.exe"))
        self.assertEqual(run.call_args.args[0][1:], ["/F", "/T", "/PID", "4321"])
        self.assertTrue(proc.killed)

    def test_timeout(self):
        with tempfile.TemporaryDirectory() as cwd:
            env = p.minimal_python_env()
            cmd = [sys.executable, "-I", "-c", "import time; time.sleep(30)"]
            with self.assertRaises(subprocess.TimeoutExpired):
                p.run(cmd, cwd, env, timeout=0.1)
            with self.assertRaises(subprocess.TimeoutExpired):
                with p.managed(cmd, cwd, env, timeout=0.1) as proc:
                    proc.stdout.read()

    def test_environment(self):
        secrets = dict(OPENAI_API_KEY="hidden", ANTHROPIC_API_KEY="hidden",
                       XDG_CONFIG_HOME="hidden", OTHER="hidden")
        with patch.dict(os.environ, secrets):
            with patch.object(p.sys, "platform", "darwin"):
                env = p.environment({"path": "/fake/bin/codex", "node": "/node/bin/node"})
                self.assertLessEqual(set(env), {"HOME", "USER", "TMPDIR", "PATH"})
                self.assertNotIn("hidden", env.values())
                self.assertTrue(env["PATH"].startswith(str(Path("/node/bin")) + os.pathsep + str(Path("/fake/bin"))))
            with patch.dict(os.environ, DBUS_SESSION_BUS_ADDRESS="unix:path=/run/bus", XDG_RUNTIME_DIR="/run/u"):
                with patch.object(p.sys, "platform", "linux"):
                    env = p.environment({"path": "/fake/bin/codex", "node": None})
                    self.assertIn("DBUS_SESSION_BUS_ADDRESS", env)
                    self.assertNotIn("XDG_CONFIG_HOME", env)
                    self.assertNotIn("hidden", env.values())
            with patch.dict(os.environ, USERPROFILE=r"C:\Fixtures\Test", SYSTEMROOT=r"C:\Windows",
                            APPDATA=r"C:\Fixtures\Test\AppData\Roaming"):
                with patch.object(p.sys, "platform", "win32"):
                    env = p.environment({"path": r"C:\tools\codex.exe", "node": None})
                    self.assertIn("USERPROFILE", env)
                    self.assertIn("SYSTEMROOT", env)
                    self.assertNotIn("hidden", env.values())

    def test_discovery_with_spaces_and_disposable_probe_home(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            fake_home = base / "Real Home"
            fake_home.mkdir()
            folder = base / "Only Node"
            folder.mkdir()
            stale = base / "Stale First"
            stale.mkdir()
            if sys.platform == "win32":
                node_bin = shutil.which("node")
                if not node_bin:
                    self.skipTest("node required for Windows shim discovery test")
                js = folder / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"
                js.parent.mkdir(parents=True)
                js.write_text(
                    "const fs=require('fs'),path=require('path');\n"
                    "const dir=path.join(process.env.HOME||process.env.USERPROFILE,'.codex','tmp');\n"
                    "fs.mkdirSync(dir,{recursive:true});\n"
                    "fs.writeFileSync(path.join(dir,'arg0-win'),'scratch');\n"
                    "console.log('codex-cli 0.180.0');\n",
                    encoding="utf-8",
                )
                (folder / "codex.cmd").write_text(
                    '@ECHO off\r\n"%_prog%" "%dp0%\\node_modules\\@openai\\codex\\bin\\codex.js" %*\r\n',
                    encoding="utf-8",
                )
                (stale / "codex.cmd").write_text("@ECHO off\r\necho arbitrary\r\n", encoding="utf-8")
                search_dirs = [stale, folder, Path(node_bin).parent]
                env_patch = dict(USERPROFILE=str(fake_home), HOME=str(fake_home))
            else:
                (stale / "codex").write_text("#!/bin/sh\necho codex-cli 0.0.1\n")
                (stale / "codex").chmod(0o700)
                node_script = (
                    "#!/bin/sh\n"
                    "mkdir -p \"$HOME/.codex/tmp\"\n"
                    "touch \"$HOME/.codex/tmp/arg0-macos\"\n"
                    "echo codex-cli 0.180.0\n"
                )
                for name, script in [("node", node_script), ("codex", "#!/usr/bin/env node\n")]:
                    (folder / name).write_text(script)
                    (folder / name).chmod(0o700)
                search_dirs = [stale, folder]
                env_patch = dict(HOME=str(fake_home))
            with patch.dict(os.environ, env_patch), patch.object(p, "_search_dirs", return_value=search_dirs):
                tool = p.discover()["codex"]
                self.assertTrue(tool["supported"])
                p.checked("codex", tool)
                # Real home must stay untouched by --version probes.
                self.assertEqual(list(fake_home.iterdir()), [])
                if sys.platform == "win32":
                    js.write_text("console.log('codex-cli 99.9.9');\n", encoding="utf-8")
                else:
                    (folder / "node").write_text("#!/bin/sh\necho codex-cli 99.9.9\n")
                with self.assertRaises(RuntimeError):
                    p.checked("codex", tool)

    def test_doctor_labels_untested_platform_and_neon_os_limit(self):
        fake_manifest = {
            "tools": {
                "codex": {"path": "/mock/codex", "node": None, "version": "0.180.0", "supported": True},
                "agy": {"path": "/mock/agy", "node": None, "version": "1.6.7", "supported": False},
            }
        }
        buf = StringIO()
        with patch.object(cli["install"], "doctor", return_value=fake_manifest), \
                patch.object(p, "platform_info", return_value={
                    "system": "linux", "arch": "x86_64", "label": "Linux x86_64",
                    "supported": True, "verified": False, "neon_supported": False}), \
                patch.object(p, "checked", return_value=None), \
                redirect_stdout(buf):
            cli["doctor"]()
        out = buf.getvalue()
        self.assertIn("Platform: Linux x86_64 (untested", out)
        self.assertIn("agy unsupported on this OS", out)
        self.assertIn("codex 0.180.0 runtime found (untested platform)", out)
        self.assertIn("Offline prompt check passed.", out)


if __name__ == "__main__":
    unittest.main()
