#!/usr/bin/env python3
"""Fetch and verify an official Clean Run release using only the standard library."""
import argparse
import gzip
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
from urllib.request import Request, urlopen

REPO = "BadTechBandit/clean-run"
API = f"https://api.github.com/repos/{REPO}"
ARCHIVE = "clean-run.tar.gz"
FILES = {"clean", "install.py", "providers.py", "neon.md", "neon.sb",
         "SKILL.md", "LICENSE", "release.json"}
LIMIT = 2 * 1024 * 1024
TAG = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9.-]+)?")


def fetch(url):
    request = Request(url, headers={"User-Agent": "clean-run-bootstrap"})
    with urlopen(request, timeout=30) as response:
        if not response.url.startswith("https://"):
            raise ValueError("HTTPS is required")
        body = response.read(LIMIT + 1)
    if len(body) > LIMIT:
        raise ValueError("Release response exceeds size limit")
    return body


def resolve(pin):
    if pin is not None and not TAG.fullmatch(pin):
        raise ValueError("Expected a release tag such as v1.0.0")
    route = "latest" if pin is None else f"tags/{pin}"
    release = json.loads(fetch(f"{API}/releases/{route}"))
    tag = release["tag_name"]
    if (release["draft"] or not TAG.fullmatch(tag)
            or (pin is None and (release["prerelease"] or "-" in tag))
            or (pin is not None and tag != pin)):
        raise ValueError("No matching published release")
    ref = json.loads(fetch(f"{API}/git/ref/tags/{tag}"))["object"]
    if ref["type"] == "tag" and re.fullmatch("[0-9a-f]{40}", ref["sha"]):
        ref = json.loads(fetch(f"{API}/git/tags/{ref['sha']}"))["object"]
    if ref["type"] != "commit" or not re.fullmatch("[0-9a-f]{40}", ref["sha"]):
        raise ValueError("Release tag does not identify a commit")
    return tag, ref["sha"]


def download(tag, commit):
    base = f"https://github.com/{REPO}/releases/download/{tag}/"
    checksums = fetch(base + "SHA256SUMS").decode("ascii").splitlines()
    expected = [line.split()[0] for line in checksums
                if re.fullmatch(r"[0-9a-f]{64} [ *]" + re.escape(ARCHIVE), line)]
    if len(expected) != 1:
        raise ValueError("Missing or ambiguous release checksum")
    data = fetch(base + ARCHIVE)
    if hashlib.sha256(data).hexdigest() != expected[0]:
        raise ValueError("Release checksum mismatch")

    # Bound decompression, then copy only named regular files. Ignore archive modes.
    with gzip.GzipFile(fileobj=io.BytesIO(data)) as compressed:
        raw = compressed.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("Unpacked release exceeds size limit")
    files = {}
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
        for entry in archive:
            if (entry.name not in FILES or entry.name in files or not entry.isfile()
                    or entry.issparse() or not 0 < entry.size <= LIMIT):
                raise ValueError("Unexpected archive entry")
            files[entry.name] = archive.extractfile(entry).read()
    if files.keys() != FILES:
        raise ValueError("Incomplete release")
    metadata = json.loads(files["release.json"])
    if metadata["tag"] != tag or metadata["commit"] != commit:
        raise ValueError("Release identity mismatch")
    return files


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", help="pin an exact release tag, e.g. v1.0.0")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--stage", type=Path, help="only unpack into a new directory for review")
    mode.add_argument("--check", action="store_true", help="only run installer preflight")
    args = parser.parse_args(argv)
    if sys.version_info < (3, 11):
        parser.error("Use Python 3.11 or newer")
    tag, commit = resolve(args.tag)
    files = download(tag, commit)
    print(f"Verified {tag} at {commit}", flush=True)
    with tempfile.TemporaryDirectory(prefix="clean-run-") as work:
        stage = args.stage or Path(work)
        if args.stage:
            stage.mkdir(mode=0o700)
        for name, payload in files.items():
            with (stage / name).open("xb") as f:
                f.write(payload)
        if args.stage:
            print(f"Ready for review in {stage}")
            return
        cmd = [sys.executable, "-I", "install.py"]
        subprocess.run([*cmd, "--check"], cwd=stage, check=True)
        if args.check:
            return
        subprocess.run(cmd, cwd=stage, check=True)
    # Test the installed copy after staging is gone, without requiring a shell.
    installed = Path.home() / ".local/share/clean-run/clean"
    with tempfile.TemporaryDirectory(prefix="clean-doctor-") as work:
        subprocess.run([sys.executable, "-IB", str(installed), "doctor"], cwd=work, check=True)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        sys.exit(error.returncode)
    except (ValueError, KeyError, TypeError, OSError, EOFError, tarfile.TarError) as error:
        sys.exit(f"Clean Run setup stopped: {error}")
