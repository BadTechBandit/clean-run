"""Installer checks using a disposable HOME and no provider login."""
from contextlib import redirect_stdout
import importlib.util
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().with_name("install.py")
REAL_PROVIDERS = Path(__file__).resolve().with_name("providers.py")


class InstallTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = base / "User's Space"
        self.home.mkdir()
        self.root = base / "checkout"
        self.root.mkdir()
        env_patch = {"HOME": str(self.home), "USERPROFILE": str(self.home)}
        if sys.platform == "win32":
            appdata = base / "appdata"
            local = base / "localappdata"
            appdata.mkdir()
            local.mkdir()
            env_patch.update(APPDATA=str(appdata), LOCALAPPDATA=str(local))
        else:
            env_patch["PATH"] = "/usr/bin:/bin"
        self.enterContext(patch.dict(os.environ, env_patch))
        shutil.copyfile(SOURCE, self.root / "install.py")
        spec = importlib.util.spec_from_file_location("fixture", self.root / "install.py")
        self.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mod)
        for name in self.mod.PAYLOAD:
            if name != "install.py":
                (self.root / name).write_text("fixture", encoding="utf-8")
        (self.root / "SKILL.md").write_text("Run __CLEAN_RUN__", encoding="utf-8")
        (self.root / "clean").write_text("import sys;print(sys.argv[1])", encoding="utf-8")
        self.tools = {"codex": {"supported": True, "version": "1", "path": "/mock", "node": None}}
        self.write_mock_providers(self.tools)
        self.skill = self.home / ".agents/skills/clean-run/SKILL.md"

    def write_mock_providers(self, tools, info=None):
        info = info or {
            "system": sys.platform, "arch": "arm64", "label": "Test OS",
            "supported": True, "verified": True, "neon_supported": sys.platform == "darwin",
        }
        (self.root / "providers.py").write_text(
            f"def discover(): return {tools!r}\n"
            f"def platform_info(): return {info!r}\n",
            encoding="utf-8",
        )

    def install(self):
        return self.mod.apply(*self.mod.prepare(self.tools))

    def test_roundtrip(self):
        command = [sys.executable, "-IB", str(self.root / "install.py")]
        subprocess.run(command + ["--check"], check=True, capture_output=True)
        self.assertEqual(list(self.home.iterdir()), [])
        subprocess.run(command, check=True, capture_output=True)
        initial = self.mod.MANIFEST.read_bytes()
        self.install()
        self.assertEqual(initial, self.mod.MANIFEST.read_bytes())
        self.assertIn("clean-run", self.skill.read_text(encoding="utf-8"))
        self.assertFalse((self.home / ".claude").exists())
        shutil.rmtree(self.root)
        if sys.platform == "win32":
            result = subprocess.check_output(f'cmd /d /c ""{self.mod.BIN}" "a b""', cwd=self.home, text=True)
        else:
            result = subprocess.check_output([str(self.mod.BIN), "a b"], cwd=self.home, text=True)
        self.assertEqual(result, "a b\n")
        self.mod.uninstall()
        self.assertEqual(list(self.home.iterdir()), [])

    def test_caller_target_separation(self):
        # Claude is the only supported target, agy is unsupported on this OS, and ~/.agents exists.
        self.tools = {
            "claude": {"supported": True, "version": "2.1.358", "path": "/mock/claude", "node": None},
            "agy": {"supported": False, "version": "1.6.7", "path": "/mock/agy", "node": None},
        }
        (self.home / ".agents").mkdir()
        self.install()
        self.assertTrue((self.home / ".agents/skills/clean-run/SKILL.md").is_file())
        self.assertTrue((self.home / ".claude/skills/clean-run/SKILL.md").is_file())
        self.assertTrue((self.home / ".gemini/config/skills/clean-run/SKILL.md").is_file())

    def test_v1_upgrade_and_rollback(self):
        (self.root / "release.json").write_text(json.dumps({"tag": "v1.0.0", "commit": "a" * 40}))
        self.install()
        v1 = self.mod.load_manifest()
        self.assertEqual(v1["tag"], "v1.0.0")
        (self.root / "clean").write_text("import sys;print('v1.1', sys.argv[1])", encoding="utf-8")
        (self.root / "release.json").write_text(json.dumps({"tag": "v1.1.0", "commit": "b" * 40}))
        replace = self.mod.replace

        def fail(path, content, mode):
            if path == self.mod.MANIFEST:
                raise OSError("injected failure")
            replace(path, content, mode)

        with patch.object(self.mod, "replace", side_effect=fail), self.assertRaises(OSError):
            self.install()
        self.assertEqual(self.mod.load_manifest(), v1)
        self.mod.verify(v1)
        data = self.install()
        self.assertEqual(data["tag"], "v1.1.0")
        self.assertEqual(self.mod.doctor()["tag"], "v1.1.0")

    def test_untested_platform_labels_and_neon_only_rejection(self):
        for plat, label in (("linux", "Linux x86_64"), ("win32", "Windows AMD64"), ("darwin", "macOS x86_64")):
            neon_ok = plat == "darwin"
            info = {"system": plat, "arch": "x86_64", "label": label,
                    "supported": True, "verified": False, "neon_supported": neon_ok}
            tools = {
                "claude": {"supported": True, "version": "2.1.358", "path": "/mock/claude", "node": None},
                "agy": {"supported": neon_ok, "version": "1.6.7", "path": "/mock/agy", "node": None},
            }
            self.write_mock_providers(tools, info)
            res = subprocess.run([sys.executable, "-IB", str(self.root / "install.py"), "--check"],
                                 check=True, capture_output=True, text=True)
            self.assertIn(f"Platform: {label} (untested)", res.stdout)
            self.assertIn("tested CLI, untested platform", res.stdout)
            if not neon_ok:
                self.assertIn("agy: 1.6.7 (unsupported on this OS)", res.stdout)
        # On Linux/Windows, agy alone must fail installation.
        self.write_mock_providers(
            {"agy": {"supported": False, "version": "1.6.7", "path": "/mock/agy", "node": None}},
            {"system": "linux", "arch": "x86_64", "label": "Linux x86_64",
             "supported": True, "verified": False, "neon_supported": False},
        )
        res = subprocess.run([sys.executable, "-IB", str(self.root / "install.py"), "--check"],
                             capture_output=True, text=True)
        self.assertNotEqual(res.returncode, 0)

    def test_windows_launcher_and_command_quoting(self):
        with patch.object(self.mod.sys, "platform", "win32"):
            raw = self.mod.launcher_bytes(r"C:\Program Files\Python311\python.exe",
                                          r"C:\Fixtures\100% Clean's\.local\share\clean-run\clean")
            text = raw.decode("utf-8")
            self.assertTrue(text.startswith("@echo off\r\n"))
            self.assertIn("set PYTHONUTF8=1\r\n", text)
            self.assertIn('"C:\\Fixtures\\100%% Clean\'s\\.local\\share\\clean-run\\clean" %*\r\n', text)
            self.assertEqual(self.mod.format_command(r"C:\Fixtures\Clean's test\.local\bin\clean-run.cmd"),
                             r'"C:\Fixtures\Clean' + "'" + r's test\.local\bin\clean-run.cmd"')
            with self.assertRaises(RuntimeError):
                self.mod.launcher_bytes(r'C:\bad"path\python.exe', r"C:\clean")
            with self.assertRaises(RuntimeError):
                self.mod.format_command("C:\\bad\npath\\clean-run.cmd")

    def test_foreign_app(self):
        self.mod.APP.mkdir(parents=True)
        sentinel = self.mod.APP / "another-program"
        sentinel.write_text("existing")
        with self.assertRaises(RuntimeError):
            self.install()
        self.assertEqual(list(self.mod.APP.iterdir()), [sentinel])
        self.assertFalse(self.mod.BIN.exists())

    def test_release_candidate(self):
        (self.root / "release.json").write_text(json.dumps({"tag": "v1.0.0-rc.1", "commit": "a" * 40}))
        self.install()
        self.assertEqual(self.mod.load_manifest()["tag"], "v1.0.0-rc.1")

    def test_foreign_skill(self):
        self.skill.parent.mkdir(parents=True)
        self.skill.write_text("foreign")
        with self.assertRaises(RuntimeError):
            self.install()
        self.assertEqual(self.skill.read_text(), "foreign")
        self.assertFalse(self.mod.APP.exists())

    def test_preserve_user_edits(self):
        self.install()
        self.skill.write_text("mine")
        with self.assertRaises(RuntimeError):
            self.install()
        buf = StringIO()
        with redirect_stdout(buf):
            self.mod.uninstall()
        self.assertEqual(self.skill.read_text(), "mine")
        self.assertFalse(self.mod.BIN.exists())

    def test_update_rollback(self):
        self.install()
        original = self.mod.load_manifest()
        (self.root / "clean").write_text("new")
        (self.root / "release.json").write_text(json.dumps({"tag": "v1.0.1", "commit": "a" * 40}))
        replace = self.mod.replace

        def fail(path, content, mode):
            if path == self.mod.MANIFEST:
                raise OSError("injected failure")
            replace(path, content, mode)

        with patch.object(self.mod, "replace", side_effect=fail), self.assertRaises(OSError):
            self.install()
        self.assertEqual(self.mod.load_manifest(), original)
        self.mod.verify(original)
        self.assertFalse((self.mod.APP / "release.json").exists())
        self.install()
        buf = StringIO()
        with redirect_stdout(buf):
            self.assertEqual(self.mod.doctor()["tag"], "v1.0.1")
        self.assertIn("Skill file:", buf.getvalue())

    def test_dedupe(self):
        self.tools.update(claude=self.tools["codex"], agy=self.tools["codex"])
        linked = False
        if sys.platform != "win32":
            (self.home / ".claude").mkdir()
            (self.home / ".claude/skills").symlink_to(self.home / ".agents/skills")
            linked = True
        else:
            try:
                (self.home / ".claude").mkdir()
                (self.home / ".claude/skills").symlink_to(self.home / ".agents/skills", target_is_directory=True)
                linked = True
            except OSError:
                (self.home / ".claude").rmdir()
        config = self.home / ".gemini/config/skills.json"
        config.parent.mkdir(parents=True)
        config.write_text('{"entries":[{"path":"~/.agents/skills"}]}')
        self.install()
        self.assertTrue(self.skill.exists())
        self.assertFalse((config.parent / "skills").exists())
        if linked:
            self.assertTrue((self.home / ".claude/skills").is_symlink())
        config.write_text('{"entries":[{"path":"~/.agents/skills","exclude":["clean-run"]}]}')
        self.install()
        self.assertTrue((config.parent / "skills/clean-run/SKILL.md").exists())

    def test_reject_link_outside_home(self):
        try:
            (self.home / ".local").symlink_to(self.root, target_is_directory=True)
        except OSError:
            self.skipTest("directory symlinks unavailable on this Windows host")
        with self.assertRaises(RuntimeError):
            self.install()
        self.assertFalse((self.root / "share").exists())


if __name__ == "__main__":
    unittest.main()
