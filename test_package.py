"""Full installation from a simulated GitHub release into a new home."""
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bootstrap
import build_release


@unittest.skipUnless(sys.platform == "darwin" and platform.machine() == "arm64", "Apple silicon only")
class FullInstall(unittest.TestCase):
    def test_install_invoke_remove(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder).resolve() / "Clean's test"
            binary = home / ".local/bin"
            binary.mkdir(parents=True)
            fake = binary / "claude"
            fake.write_text(f"""#!/bin/sh
exec '{sys.executable}' -IB - "$@" 3<&0 <<'END'
import json,sys,os
if '--version' in sys.argv:
    print('2.1.358 (Claude Code)')
elif 'auth' in sys.argv:
    print(json.dumps(dict(loggedIn=True,authMethod='claude.ai',apiProvider='firstParty',subscriptionType='max')))
else:
    model=sys.argv[sys.argv.index('--model')+1]
    print(json.dumps(dict(type='system',subtype='init',tools=[],skills=[],mcp_servers=[],apiKeySource='none',model=model)))
    print(json.dumps(dict(type='result',result=os.fdopen(3).read(),modelUsage={{model:{{}}}},is_error=False)))
END
""")
            fake.chmod(0o700)
            manifest = dict(tag="v1.0.0", commit="a"*40)
            raw = build_release.raw_package(manifest, lambda name: Path(__file__).with_name(name).read_bytes())
            tag = json.dumps(dict(tag_name=manifest["tag"], draft=False, prerelease=False))
            commit = json.dumps({"object": {"type": "commit", "sha": manifest["commit"]}})
            checksum = f"{hashlib.sha256(raw).hexdigest()}  clean-run.tar.gz".encode()
            with patch.dict(os.environ, HOME=str(home), PATH="/usr/bin:/bin"), \
                    patch.object(bootstrap, "fetch", side_effect=[tag, commit, checksum, raw]):
                bootstrap.main([])
                cli = binary / "clean-run"
                skill = home / ".claude/skills/clean-run/SKILL.md"
                self.assertNotIn("__CLEAN_RUN__", skill.read_text())
                text = 'literal $HOME @file.txt "quoted"\n  test Δ'
                answer = subprocess.run([cli, "opus"], input=text, text=True, capture_output=True,
                                        cwd=folder, check=True)
                self.assertEqual(answer.stdout, text + "\n")
                subprocess.run([cli, "uninstall"], check=True)
                self.assertFalse(skill.exists())
                self.assertFalse(cli.exists())
                self.assertTrue(fake.exists())
