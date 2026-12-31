"""Full installation from a simulated GitHub release into a new home."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bootstrap
import build_release


def _make_fake_claude(binary):
    if sys.platform == "win32":
        node_bin = shutil.which("node")
        if not node_bin:
            return None, None
        js = binary / "node_modules" / "@anthropic-ai" / "claude-code" / "cli.js"
        js.parent.mkdir(parents=True)
        js.write_text(
            "const fs=require('fs');\n"
            "const argv=process.argv.slice(2);\n"
            "if(argv.includes('--version')){console.log('2.1.358 (Claude Code)');}\n"
            "else if(argv.includes('auth')){\n"
            "  console.log(JSON.stringify({loggedIn:true,authMethod:'claude.ai',apiProvider:'firstParty',subscriptionType:'max'}));\n"
            "}else{\n"
            "  const model=argv[argv.indexOf('--model')+1];\n"
            "  const data=fs.readFileSync(0,'utf8');\n"
            "  console.log(JSON.stringify({type:'system',subtype:'init',tools:[],skills:[],mcp_servers:[],apiKeySource:'none',model}));\n"
            "  console.log(JSON.stringify({type:'result',result:data,modelUsage:{[model]:{}},is_error:false}));\n"
            "}\n",
            encoding="utf-8",
        )
        fake = binary / "claude.cmd"
        fake.write_text(
            '@ECHO off\r\n"%_prog%" "%dp0%\\node_modules\\@anthropic-ai\\claude-code\\cli.js" %*\r\n',
            encoding="utf-8",
        )
        return fake, str(Path(node_bin).parent)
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
    data=os.fdopen(3,'rb').read().decode('utf-8')
    print(json.dumps(dict(type='system',subtype='init',tools=[],skills=[],mcp_servers=[],apiKeySource='none',model=model)))
    print(json.dumps(dict(type='result',result=data,modelUsage={{model:{{}}}},is_error=False)))
END
""", encoding="utf-8")
    fake.chmod(0o700)
    return fake, None


class FullInstall(unittest.TestCase):
    def test_install_invoke_remove(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder).resolve()
            work = base / "work"
            work.mkdir()
            home = base / "Clean's test"
            binary = home / ".local/bin"
            binary.mkdir(parents=True)
            fake, node_dir = _make_fake_claude(binary)
            if fake is None:
                self.skipTest("node required for Windows end-to-end fake CLI test")
            manifest = dict(tag="v1.1.0", commit="a" * 40)
            raw = build_release.raw_package(manifest, lambda name: Path(__file__).with_name(name).read_bytes())
            tag = json.dumps(dict(tag_name=manifest["tag"], draft=False, prerelease=False))
            commit = json.dumps({"object": {"type": "commit", "sha": manifest["commit"]}})
            checksum = f"{hashlib.sha256(raw).hexdigest()}  clean-run.tar.gz".encode()
            if sys.platform == "win32":
                appdata = base / "appdata"
                local = base / "local"
                (local / "Temp").mkdir(parents=True)
                appdata.mkdir()
                sysroot = os.environ.get("SYSTEMROOT", r"C:\Windows")
                env_patch = dict(
                    HOME=str(home), USERPROFILE=str(home),
                    APPDATA=str(appdata), LOCALAPPDATA=str(local),
                    PATH=os.pathsep.join([node_dir, str(Path(sysroot) / "System32"), sysroot]),
                )
            else:
                env_patch = dict(HOME=str(home), PATH="/usr/bin:/bin")
            with patch.dict(os.environ, env_patch), \
                    patch.object(bootstrap, "fetch", side_effect=[tag, commit, checksum, raw]):
                bootstrap.main([])
                cli = binary / ("clean-run.cmd" if sys.platform == "win32" else "clean-run")
                skill = home / ".claude/skills/clean-run/SKILL.md"
                self.assertNotIn("__CLEAN_RUN__", skill.read_text(encoding="utf-8"))
                # Verify real fake home was not polluted with .codex scratch during probe/install.
                self.assertFalse((home / ".codex").exists())
                text = 'literal $HOME @file.txt "quoted"\n  test Δ\r\nthird'
                run_cmd = f'cmd /d /c ""{cli}" opus"' if sys.platform == "win32" else [str(cli), "opus"]
                answer = subprocess.run(run_cmd, input=text.encode("utf-8"),
                                        capture_output=True, cwd=work, check=True)
                self.assertEqual(answer.stdout.decode("utf-8"), text + "\n")
                uninstall_cmd = f'cmd /d /c ""{cli}" uninstall"' if sys.platform == "win32" else [str(cli), "uninstall"]
                invalid = uninstall_cmd.replace('uninstall"', 'uninstall extra"') if sys.platform == "win32" else [*uninstall_cmd, "extra"]
                self.assertEqual(subprocess.run(invalid, capture_output=True).returncode, 2)
                removed = subprocess.run(uninstall_cmd, capture_output=True)
                self.assertEqual((removed.returncode, removed.stderr), (0, b""))
                self.assertFalse(skill.exists())
                self.assertFalse(cli.exists())
                self.assertTrue(fake.exists())


if __name__ == "__main__":
    unittest.main()
