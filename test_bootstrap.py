"""Offline fixtures only. Neither GitHub nor the installer is invoked."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bootstrap as b


TAG = "v1.0.0"
SHA = "abcde" * 8


def package(names=b.FILES, link=None, commit=SHA):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name in names:
            body = json.dumps(dict(tag=TAG, commit=commit)).encode() if name == "release.json" else b"fixture"
            info = tarfile.TarInfo(name)
            info.size = len(body)
            if name == link:
                info.type, info.linkname = tarfile.SYMTYPE, "../elsewhere"
            tar.addfile(info, io.BytesIO(body))
    return buf.getvalue()


class Release(unittest.TestCase):
    def setUp(self):
        self.fetch = self.enterContext(patch.object(b, "fetch"))
        self.run = self.enterContext(patch.object(b.subprocess, "run"))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.release = dict(tag_name=TAG, draft=False, prerelease=False)
        self.ref = {"object": {"type": "commit", "sha": SHA}}

    def fixture(self, data, checksum=None):
        digest = checksum or hashlib.sha256(data).hexdigest()
        self.fetch.side_effect = [json.dumps(self.release), json.dumps(self.ref),
                                  f"{digest}  {b.ARCHIVE}\n".encode(), data]

    def test_bare_url_runs_doctor_after_teardown(self):
        self.fixture(package())
        calls = []

        def verify(cmd, cwd, check):
            self.assertTrue(check)
            self.assertTrue(Path(cwd).is_dir())
            if cmd[-1] == "doctor":
                self.assertEqual(Path(cmd[-2]), Path.home() / ".local/share/clean-run/clean")
                self.assertFalse(calls[0][1].exists())
            else:
                self.assertEqual({p.name for p in cwd.iterdir()}, b.FILES)
            calls.append((cmd[-1], cwd))

        self.run.side_effect = verify
        b.main([])
        self.assertEqual(self.fetch.call_args_list[0].args, (f"{b.API}/releases/latest",))
        self.assertEqual([call[0] for call in calls], ["--check", "install.py", "doctor"])

    def test_pinned_stage_never_executes_or_overwrites(self):
        with tempfile.TemporaryDirectory() as home:
            target = Path(home) / "review here"
            args = ["--tag", TAG, "--stage", str(target)]
            self.fixture(package())
            b.main(args)
            self.assertEqual(self.fetch.call_args_list[0].args, (f"{b.API}/releases/tags/{TAG}",))
            if sys.platform != "win32":
                self.assertEqual(target.stat().st_mode & 0o777, 0o700)
            self.assertEqual({p.name for p in target.iterdir()}, b.FILES)
            self.fixture(package())
            with self.assertRaises(FileExistsError):
                b.main(args)
        self.run.assert_not_called()

    def test_check_only(self):
        self.fixture(package())
        b.main(["--check"])
        self.run.assert_called_once()
        self.assertEqual(self.run.call_args.args[0][-1], "--check")

    def test_no_branch_fallback(self):
        self.fetch.side_effect = OSError("no release")
        with self.assertRaises(OSError):
            b.main([])
        self.fetch.assert_called_once()
        for flag in ("prerelease", "draft"):
            self.release[flag] = True
            self.fixture(package())
            with self.assertRaises(ValueError):
                b.main([])
            self.release[flag] = False
        self.run.assert_not_called()

    def test_bad_artifacts_stop_before_preflight(self):
        for data, checksum in [(package(), "f" * 64), (package(commit="0" * 40), None),
                               (package(link="clean"), None), (package(b.FILES | {"../x"}), None),
                               (package([*b.FILES, "clean"]), None), (package(b.FILES - {"clean"}), None)]:
            self.fixture(data, checksum)
            with self.assertRaises(ValueError):
                b.main([])
        self.run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
