"""Create a reproducible package from a committed version of the public tree."""
import gzip
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bootstrap import ARCHIVE, FILES, TAG


def raw_package(metadata, read):
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for name in sorted(FILES):
            if name == "release.json":
                body = json.dumps(metadata, sort_keys=True).encode()
            else:
                body = read(name)
            entry = tarfile.TarInfo(name)
            entry.size = len(body)
            tar.addfile(entry, io.BytesIO(body))
    return gzip.compress(raw.getvalue(), mtime=0)


def build(tag, revision, directory):
    if not TAG.fullmatch(tag):
        raise ValueError("Invalid release tag")
    commit = subprocess.check_output(["git", "rev-parse", "--verify", "--end-of-options",
                                      revision + "^{commit}"], text=True).strip()
    package = raw_package({"tag": tag, "commit": commit},
                          lambda name: subprocess.check_output(["git", "show", f"{commit}:{name}"]))
    directory.mkdir(mode=0o700, exist_ok=False)
    (directory / ARCHIVE).write_bytes(package)
    (directory / "SHA256SUMS").write_text(f"{hashlib.sha256(package).hexdigest()}  {ARCHIVE}\n")
    print(tag, commit, directory)


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit("Usage: build_release.py TAG REVISION NEW_DIRECTORY")
    build(sys.argv[1], sys.argv[2], Path(sys.argv[3]))
