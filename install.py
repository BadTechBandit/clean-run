"""Offline, per-user installation and integrity checks for Clean Run."""
import argparse
import fnmatch
import hashlib
import json
import os
import re
import shlex
import stat
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent
HOME = Path.home().resolve()
APP = HOME / ".local/share/clean-run"
BIN_NAME = "clean-run.cmd" if sys.platform == "win32" else "clean-run"
BIN = HOME / ".local/bin" / BIN_NAME
MANIFEST = APP / "manifest.json"
PAYLOAD = ("clean", "install.py", "providers.py", "neon.md", "neon.sb", "SKILL.md", "LICENSE")
SKILLS = {"codex": ".agents/skills", "claude": ".claude/skills", "agy": ".gemini/config/skills"}
CALLER_MARKERS = {
    "codex": (".agents", ".codex"),
    "claude": (".claude",),
    "agy": (".gemini",),
}


def configure_stdio():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", newline="\n", errors="replace")


def digest(content):
    return hashlib.sha256(content).hexdigest()


def check_path(path):
    if not path.resolve().is_relative_to(HOME) or path.is_symlink():
        raise RuntimeError(f"Refusing redirected destination: {path}")


def skill_file(folder):
    return HOME / folder / "clean-run/SKILL.md"


def _win_batch_quote(value):
    text = str(value)
    if any(ch in text for ch in ('"', "\r", "\n", "\0")):
        raise RuntimeError(f"Unsafe path for Windows launcher: {text}")
    return '"' + text.replace("%", "%%") + '"'


def format_command(path):
    if sys.platform == "win32":
        text = str(path)
        if any(ch in text for ch in ('"', "\r", "\n", "\0")):
            raise RuntimeError(f"Unsafe launcher path: {text}")
        return f'"{text}"' if any(c.isspace() or c in "'&|<>^%()" for c in text) else text
    return shlex.quote(str(path))


def launcher_bytes(python_exe=None, script_path=None):
    exe = str(python_exe or sys.executable)
    script = str(script_path or (APP / "clean"))
    if sys.platform == "win32":
        return (
            "@echo off\r\n"
            "setlocal DisableDelayedExpansion\r\n"
            "set PYTHONUTF8=1\r\n"
            # End the batch context before Python can remove the running launcher.
            f"(goto) 2>nul & {_win_batch_quote(exe)} -IB {_win_batch_quote(script)} %*\r\n"
        ).encode("utf-8")
    command = shlex.join([exe, "-IB", script])
    return f'#!/bin/sh\nexec {command} "$@"\n'.encode("utf-8")


def load_manifest():
    check_path(APP)
    check_path(MANIFEST)
    if not MANIFEST.exists():
        return None
    data = json.loads(MANIFEST.read_bytes())
    allowed = {APP / name for name in (*PAYLOAD, "release.json")}
    allowed.update(skill_file(folder) for folder in SKILLS.values())
    allowed.add(BIN)
    if not isinstance(data, dict) or not isinstance(data.get("files"), dict):
        raise RuntimeError("Invalid Clean Run manifest.")
    if not {str(BIN), *(str(APP / name) for name in PAYLOAD)} <= data["files"].keys():
        raise RuntimeError("Incomplete Clean Run manifest.")
    for name in data["files"]:
        path = Path(name)
        if path not in allowed or path.parent.resolve() != path.parent:
            raise RuntimeError(f"Unexpected path in manifest: {path}")
    return data


def unchanged(path, expected):
    return (not path.is_symlink() and path.is_file() and
            digest(path.read_bytes()) == expected and
            (path != BIN or sys.platform == "win32" or os.access(path, os.X_OK)))


def verify(data):
    for name, expected in data["files"].items():
        if not unchanged(Path(name), expected):
            raise RuntimeError(f"Missing or edited file. Preserve your changes before reinstalling: {name}")


def doctor(data=None):
    if data is None:
        data = load_manifest()
        if not data:
            raise RuntimeError("No Clean Run installation found. Run install.py first.")
        verify(data)
    print(f"Clean Run {data['tag']} ({data['commit']}) - installed files verified")
    print(f"Command: {BIN}")
    for name in data["files"]:
        if Path(name).name == "SKILL.md" and Path(name).parent != APP:
            print(f"Skill file: {name}")
    print("Check discovery in a fresh agent session. Live account access untested.")
    return data


def prune(dirs):
    for folder in sorted(dirs, key=lambda p: len(p.parts), reverse=True):
        try:
            folder.rmdir()
        except OSError:
            pass  # Preserve nonempty or otherwise protected directories.


def uninstall():
    data = load_manifest()
    if not data:
        print("Clean Run is not installed.")
        return
    allowed = set()
    for name in data["files"]:
        allowed.update(p for p in Path(name).parents if HOME in p.parents)
    for name, expected in data["files"].items():
        path = Path(name)
        if unchanged(path, expected):
            path.unlink()
        elif path.exists() or path.is_symlink():
            print(f"Preserved modified entry: {path}")
    MANIFEST.unlink()
    prune(allowed.intersection(map(Path, data.get("dirs", []))))
    print("Removed unchanged Clean Run files.")


def release():
    source = ROOT / "release.json"
    if not source.exists():
        return {"tag": "checkout", "commit": "unpublished"}
    data = json.loads(source.read_bytes())
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9.-]+)?", data["tag"]) or not re.fullmatch(
            r"[0-9a-f]{40}", data["commit"]):
        raise RuntimeError("Invalid release tag or commit.")
    return {"tag": data["tag"], "commit": data["commit"]}


def agy_uses_shared():
    config = HOME / ".gemini/config/skills.json"
    if not config.is_file():
        return False
    settings = json.loads(config.read_bytes())
    if not isinstance(settings, dict):
        raise RuntimeError(f"Unrecognized skill configuration: {config}")
    for entry in settings.get("entries", []):
        if not isinstance(entry, dict):
            continue
        path = entry.get("path", "")
        if path and Path(path).expanduser().resolve() == (HOME / SKILLS["codex"]).resolve():
            if not any(fnmatch.fnmatch("clean-run", item) for item in entry.get("exclude", [])):
                return True
    return False


def detect_callers(tools):
    """Separate caller host skill registration from supported target CLIs."""
    return [
        host for host, markers in CALLER_MARKERS.items()
        if host in tools or any((HOME / marker).is_dir() for marker in markers)
    ]


def package(tools):
    files = {APP / name: (ROOT / name).read_bytes() for name in PAYLOAD}
    if (ROOT / "release.json").exists():
        files[APP / "release.json"] = (ROOT / "release.json").read_bytes()
    files[BIN] = launcher_bytes()
    skill = files[APP / "SKILL.md"].decode("utf-8").replace("__CLEAN_RUN__", format_command(BIN))
    roots = set()
    for host in detect_callers(tools):
        folder = SKILLS["codex"] if host == "agy" and agy_uses_shared() else SKILLS[host]
        path = skill_file(folder)
        root = path.parent.parent.resolve()
        if root in {HOME / candidate for candidate in SKILLS.values()}:
            path = root / "clean-run/SKILL.md"
        if root in roots:
            continue
        roots.add(root)
        files[path] = skill.encode("utf-8")
    return files


def prepare(tools):
    previous = load_manifest()
    if previous:
        verify(previous)
    elif APP.exists():
        raise RuntimeError(f"Existing installation directory has no manifest: {APP}")
    owned = set(map(Path, previous["files"])) if previous else set()
    files = package(tools)
    dirs = set()
    for path in [*files, MANIFEST]:
        check_path(path)
        if path.parent.resolve() != path.parent:
            raise RuntimeError(f"Skill or install directory is redirected: {path.parent}")
        if path not in owned and path != MANIFEST and path.exists():
            raise RuntimeError(f"Existing file is not owned by Clean Run: {path}")
        if path.name == "SKILL.md" and path not in owned and path.parent.exists():
            raise RuntimeError(f"Existing skill directory: {path.parent}")
        parent = path.parent
        while not parent.exists():
            dirs.add(parent)
            parent = parent.parent
        if not parent.is_dir() or not os.access(parent, os.W_OK | os.X_OK):
            raise RuntimeError(f"Need write access to {parent}")
    data = release()
    data["tools"] = tools
    data["files"] = {str(path): digest(body) for path, body in files.items()}
    data["dirs"] = sorted(set(map(str, dirs)) | set((previous or {}).get("dirs", [])))
    files[MANIFEST] = (json.dumps(data, indent=2, sort_keys=True) + "\n").encode("utf-8")
    return files, owned - files.keys(), dirs


def replace(path, content, mode):
    fd, raw = tempfile.mkstemp(dir=path.parent)
    tmp = Path(raw)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(content)
            out.flush()
            if hasattr(os, "fchmod"):
                os.fchmod(out.fileno(), mode)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def apply(files, obsolete, dirs):
    backups = {}
    created = []
    try:
        for path in sorted(dirs, key=lambda p: len(p.parts)):
            path.mkdir(mode=0o700)
            created.append(path)
        for path in [*obsolete, *files]:
            old = (path.read_bytes(), stat.S_IMODE(path.stat().st_mode)) if path.exists() else None
            if old and old[0] == files.get(path):
                continue
            if path in obsolete:
                path.unlink()
            else:
                replace(path, files[path], 0o700 if path == BIN else 0o600)
            backups[path] = old
        data = load_manifest()
        verify(data)
    except BaseException:
        for path, old in reversed(backups.items()):
            if old is None:
                path.unlink(missing_ok=True)
            else:
                replace(path, *old)
        prune(created)
        raise
    prune({path.parent for path in obsolete}.intersection(map(Path, data["dirs"])))
    return data


def main():
    configure_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Check only, without installing")
    args = parser.parse_args()
    if sys.version_info < (3, 11):
        raise RuntimeError("Run this installer with Python 3.11 or newer.")
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        raise RuntimeError("Run as the current user without sudo.")
    sys.path.insert(0, str(ROOT))
    import providers
    info = providers.platform_info()
    if not info["supported"]:
        raise RuntimeError(f"Unsupported platform: {info['label']}.")
    tools = providers.discover()
    print(f"Platform: {info['label']} ({'tested' if info['verified'] else 'untested'})")
    print(f"Python: {sys.executable}")
    for name, tool in tools.items():
        if name == "agy" and not info["neon_supported"]:
            status = "unsupported on this OS"
        elif tool["supported"]:
            status = "tested" if info["verified"] else "tested CLI, untested platform"
        else:
            status = "unsupported"
        print(f"{name}: {tool['version']} ({status}) {tool['path']}")
    if not any(t["supported"] for t in tools.values()):
        raise RuntimeError("A supported provider CLI is required. Check the compatibility list.")
    files, obsolete, dirs = prepare(tools)
    if args.check:
        print(f"Ready to install under {APP}")
        return
    data = apply(files, obsolete, dirs)
    doctor(data)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError, KeyError, TypeError) as exc:
        sys.exit(f"Clean Run installation stopped: {exc}")
