"""Installer checks using a disposable HOME and no provider login."""
import importlib.util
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


class InstallTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = base / "User's Space"
        self.home.mkdir()
        self.root = base / "checkout"
        self.root.mkdir()
        self.enterContext(patch.dict(os.environ, HOME=str(self.home), PATH="/usr/bin:/bin"))
        shutil.copyfile(SOURCE, self.root / "install.py")
        spec = importlib.util.spec_from_file_location("fixture", self.root / "install.py")
        self.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mod)
        for name in self.mod.PAYLOAD:
            if name != "install.py":
                (self.root / name).write_text("fixture")
        (self.root / "SKILL.md").write_text("Run __CLEAN_RUN__")
        (self.root / "clean").write_text("import sys;print(sys.argv[1])")
        self.tools = {"codex": {"supported": True, "version": "1", "path": "/mock", "node": None}}
        (self.root / "providers.py").write_text(f"def discover(): return {self.tools!r}")
        self.skill = self.home / ".agents/skills/clean-run/SKILL.md"

    def install(self):
        self.mod.apply(*self.mod.prepare(self.tools))

    def test_roundtrip(self):
        command = [sys.executable, "-IB", str(self.root / "install.py")]
        subprocess.run(command + ["--check"], check=True, capture_output=True)
        self.assertEqual(list(self.home.iterdir()), [])
        subprocess.run(command, check=True, capture_output=True)
        initial = self.mod.MANIFEST.read_bytes()
        self.install()
        self.assertEqual(initial, self.mod.MANIFEST.read_bytes())
        self.assertIn("clean-run", self.skill.read_text())
        self.assertFalse((self.home / ".claude").exists())
        shutil.rmtree(self.root)
        result = subprocess.check_output([self.mod.BIN, "a b"], cwd=self.home, text=True)
        self.assertEqual(result, "a b\n")
        self.mod.uninstall()
        self.assertEqual(list(self.home.iterdir()), [])

    def test_foreign_app(self):
        self.mod.APP.mkdir(parents=True)
        sentinel = self.mod.APP / "another-program"
        sentinel.write_text("existing")
        with self.assertRaises(RuntimeError):
            self.install()
        self.assertEqual(list(self.mod.APP.iterdir()), [sentinel])
        self.assertFalse(self.mod.BIN.exists())

    def test_release_candidate(self):
        (self.root / "release.json").write_text(json.dumps({"tag": "v1.0.0-rc.1", "commit": "a"*40}))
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
        self.mod.uninstall()
        self.assertEqual(self.skill.read_text(), "mine")
        self.assertFalse(self.mod.BIN.exists())

    def test_update_rollback(self):
        self.install()
        original = self.mod.load_manifest()
        (self.root / "clean").write_text("new")
        (self.root / "release.json").write_text(json.dumps({"tag": "v1.0.1", "commit": "a"*40}))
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
        self.assertEqual(self.mod.doctor()["tag"], "v1.0.1")

    def test_dedupe(self):
        self.tools.update(claude=self.tools["codex"], agy=self.tools["codex"])
        (self.home / ".claude").mkdir()
        (self.home / ".claude/skills").symlink_to(self.home / ".agents/skills")
        config = self.home / ".gemini/config/skills.json"
        config.parent.mkdir(parents=True)
        config.write_text('{"entries":[{"path":"~/.agents/skills"}]}')
        self.install()
        self.assertTrue(self.skill.exists())
        self.assertFalse((config.parent / "skills").exists())
        config.write_text('{"entries":[{"path":"~/.agents/skills","exclude":["clean-run"]}]}')
        self.install()
        self.assertTrue((config.parent / "skills/clean-run/SKILL.md").exists())

    def test_reject_link_outside_home(self):
        (self.home / ".local").symlink_to(self.root)
        with self.assertRaises(RuntimeError):
            self.install()
        self.assertFalse((self.root / "share").exists())


if __name__ == "__main__":
    unittest.main()
