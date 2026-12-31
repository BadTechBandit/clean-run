"""Exercise the provider protocols without invoking any CLI or account."""
import contextlib
from io import BytesIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import providers as p


PROMPT = 'quotes " • @marker.txt $example\n  second line  \r\nthird'
TOOL = {"path": "/fake/bin/example", "node": None}
ALLOWED = {"ordinaryUsageAllowed": True, "rateLimits": {
    "primary": {"usedPercent": 95}, "spendControlReached": False}}


class Process:
    def __init__(self, messages):
        self.stdin = BytesIO()
        self.stdout = BytesIO("".join(json.dumps(x) + "\n" for x in messages).encode("utf-8"))


class ProviderTest(unittest.TestCase):
    def setUp(self):
        self.cwd = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_quota_requires_explicit_signals(self):
        p.check_quota(ALLOWED)
        for allowed in (False, None, "true"):
            with self.assertRaises(RuntimeError):
                p.check_quota(dict(ALLOWED, ordinaryUsageAllowed=allowed))
        for changes in ({"primary": {}}, {"secondary": {"usedPercent": 100}},
                        {"rateLimitReachedType": "rate_limit_reached"},
                        {"spendControlReached": True}, {"spendControlReached": None}):
            with self.assertRaises(RuntimeError):
                p.check_quota(dict(ALLOWED, rateLimits=ALLOWED["rateLimits"] | changes))
        with self.assertRaises(RuntimeError):
            p.check_quota(dict(ALLOWED, rateLimitsByLimitId={"codex": None}))

    def test_astra(self):
        shim_tool = {"path": "/fake/bin/codex.cmd", "node": "/fake/node.exe", "script": "/fake/bin/codex.js"}
        for isolated, tool in ((False, TOOL), (True, shim_tool)):
            replies = [{}, {"account": {"type": "chatgpt"}}, ALLOWED,
                       {"isolatedDynamicTools": isolated, "instructionSources": [],
                        "model": p.MODELS["astra"], "modelProvider": "openai", "thread": {"id": "t"}}, {}]
            process = Process([dict(id=i, result=r) for i, r in enumerate(replies, 1)] + [
                {"method": "item/completed", "params": {"item": {"type": "agentMessage", "text": "ok"}}},
                {"method": "turn/completed", "params": {"turn": {"status": "completed"}}}])
            with patch.object(p, "managed", return_value=contextlib.nullcontext(process)) as launch:
                ctx = p.preflight("astra", tool, "xhigh", self.cwd)
                if isolated:
                    with ctx as ask:
                        self.assertEqual(ask(PROMPT), "ok")
                else:
                    with self.assertRaisesRegex(RuntimeError, "confirm isolated"):
                        with ctx:
                            self.fail("missing isolation accepted")
            cmd = launch.call_args.args[0]
            self.assertIn('model_provider="openai"', cmd)
            if isolated:
                self.assertEqual(cmd[:2], ["/fake/node.exe", "/fake/bin/codex.js"])
            messages = [json.loads(s) for s in process.stdin.getvalue().decode("utf-8").splitlines()]
            params = messages[4]["params"]
            self.assertEqual((params["environments"], params["dynamicTools"]), ([], []))
            self.assertTrue(params["isolatedDynamicTools"] and params["ephemeral"])
            if isolated:
                turn = messages[5]["params"]
                self.assertEqual(turn["input"], [{"type": "text", "text": PROMPT}])
                self.assertEqual(turn["effort"], "xhigh")
                self.assertEqual(turn["serviceTierForTurn"], "default")
            else:
                self.assertEqual(len(messages), 5)

    def test_claude(self):
        for target in ("opus", "sonnet", "haiku"):
            model = p.MODELS[target]
            auth = dict(loggedIn=True, authMethod="claude.ai", apiProvider="firstParty", subscriptionType="max")
            init = dict(type="system", subtype="init", apiKeySource="none", tools=[], mcp_servers=[],
                        skills=[], model=model)
            result = dict(type="result", is_error=False, result="ok", modelUsage={model: {}})
            with patch.object(p, "run", side_effect=[json.dumps(auth), json.dumps(init) + "\n" + json.dumps(result)]) as run:
                with p.preflight(target, TOOL, None, self.cwd) as ask:
                    self.assertEqual(ask(PROMPT), "ok")
                args, _, env, data = run.call_args.args
                self.assertEqual(data, PROMPT)
                self.assertIn("--safe-mode", args)
                self.assertEqual(env["CLAUDE_CODE_DISABLE_FILE_MENTIONS"], "1")
            with patch.object(p, "run", return_value=json.dumps(dict(auth, authMethod="api_key"))) as run:
                with self.assertRaises(RuntimeError):
                    with p.preflight(target, TOOL, None, self.cwd):
                        self.fail("API authentication accepted")
                self.assertEqual(run.call_count, 1)
            with patch.object(p, "run", side_effect=[json.dumps(auth), json.dumps(dict(init, tools=["Read"]))]):
                with p.preflight(target, TOOL, None, self.cwd) as ask:
                    with self.assertRaises(RuntimeError):
                        ask(PROMPT)

    def test_neon(self):
        with patch.object(p.sys, "platform", "darwin"), patch.dict(os.environ, HOME=str(self.cwd)):
            for mode in ("quota", "agent", "blocked", "ok"):
                cwd = self.cwd / mode
                group = {"description": "Gemini Neon", "buckets": [{"remaining_fraction": int(mode != "quota")}]}
                quota = {"command": {"data": {"groups": [group]}}}
                init = {"model": p.MODELS["neon"], "permission_mode": "strict",
                        "agent": "wrong" if mode == "agent" else "clean-neon"}
                proc = Process([{"init": init}, {"event": "result", "result": {"status": "SUCCESS", "response": "ok"}}])
                with patch.object(p, "managed", return_value=contextlib.nullcontext(proc)), \
                        patch.object(p, "run", return_value=json.dumps(quota)):
                    ctx = p.preflight("neon", TOOL, None, cwd)
                    if mode in ("agent", "quota"):
                        with self.assertRaises(RuntimeError):
                            with ctx:
                                self.fail("Neon preflight accepted a mismatch")
                        self.assertEqual(proc.stdin.getvalue(), b"")
                    elif mode == "blocked":
                        with ctx as ask:
                            (cwd / "blocked").touch()
                            with self.assertRaisesRegex(RuntimeError, "blocked"):
                                ask(PROMPT)
                    else:
                        with ctx as ask:
                            self.assertEqual(ask(PROMPT), "ok")

    def test_neon_rejected_off_macos(self):
        for plat in ("linux", "win32"):
            with patch.object(p.sys, "platform", plat):
                with self.assertRaisesRegex(RuntimeError, "macOS"):
                    p.validate_request("neon", None, PROMPT)
                with self.assertRaisesRegex(RuntimeError, "macOS"):
                    p.checked("agy", {"path": "/fake/agy", "version": "1.6.7", "node": None})
                with self.assertRaisesRegex(RuntimeError, "macOS"):
                    with p.preflight("neon", TOOL, None, self.cwd):
                        self.fail("Neon accepted off macOS")

    def test_windows_cmd_shim_resolution(self):
        base = self.cwd.resolve()
        js = base / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"
        js.parent.mkdir(parents=True)
        js.write_text("console.log('ok')\n")
        good = base / "codex.cmd"
        good.write_text('@ECHO off\r\n"%_prog%" "%dp0%\\node_modules\\@openai\\codex\\bin\\codex.js" %*\r\n')
        self.assertEqual(p._resolve_cmd_shim(good), js.resolve())

        tilde = base / "claude.cmd"
        tilde.write_text('@ECHO off\r\nnode "%~dp0\\node_modules\\@openai\\codex\\bin\\codex.js" %*\r\n')
        self.assertEqual(p._resolve_cmd_shim(tilde), js.resolve())
        notrail = base / "claude2.cmd"
        notrail.write_text('@ECHO off\r\nnode "%~dp0node_modules\\@openai\\codex\\bin\\codex.js" %*\r\n')
        self.assertEqual(p._resolve_cmd_shim(notrail), js.resolve())

        # Reject path traversal, shell metacharacters, and arbitrary batch wrappers.
        outside = self.cwd.parent / "escape.js"
        for name, body in (
            ("trav.cmd", '"%dp0%\\..\\escape.js"'),
            ("inject.cmd", '"%dp0%\\a&calc.js"'),
            ("custom.cmd", "@echo off\r\nwhoami\r\n"),
        ):
            bad = base / name
            bad.write_text(body)
            self.assertIsNone(p._resolve_cmd_shim(bad))

        node = base / "node.exe"
        node.write_bytes(b"MZ")
        with patch.object(p.sys, "platform", "win32"), \
                patch.object(p, "_search_dirs", return_value=[base]), \
                patch.object(p, "_version", return_value="0.180.0"):
            found = p.discover()
            self.assertEqual(found["codex"]["script"], str(js.resolve()))
            self.assertEqual(found["codex"]["node"], str(node))
            self.assertTrue(found["codex"]["supported"])
            p.checked("codex", found["codex"])
            with self.assertRaisesRegex(RuntimeError, "batch wrapper"):
                p.checked("codex", {"path": str(good), "node": None, "version": "0.180.0"})
        self.assertFalse(outside.exists())

    def test_platform_info_and_temp_root(self):
        with patch.object(p.sys, "platform", "darwin"), patch.object(p.platform, "machine", return_value="arm64"):
            info = p.platform_info()
            self.assertTrue(info["supported"] and info["verified"] and info["neon_supported"])
            self.assertEqual(p.temp_root(), Path("/private/tmp"))
        with patch.object(p.sys, "platform", "darwin"), patch.object(p.platform, "machine", return_value="x86_64"):
            info = p.platform_info()
            self.assertTrue(info["supported"] and not info["verified"] and info["neon_supported"])
        with patch.object(p.sys, "platform", "linux"), patch.object(p.platform, "machine", return_value="x86_64"):
            info = p.platform_info()
            self.assertTrue(info["supported"] and not info["verified"] and not info["neon_supported"])
        with patch.object(p.sys, "platform", "freebsd"):
            self.assertFalse(p.platform_info()["supported"])

        local = self.cwd / "local"
        win_tmp = local / "Temp"
        win_tmp.mkdir(parents=True)
        project = self.cwd / "project"
        project.mkdir()
        with patch.object(p.sys, "platform", "win32"), \
                patch.dict(os.environ, LOCALAPPDATA=str(local)), \
                patch.object(Path, "cwd", return_value=project):
            self.assertEqual(p.temp_root(), win_tmp.resolve())
        with patch.object(p.sys, "platform", "win32"), \
                patch.dict(os.environ, LOCALAPPDATA=str(local)), \
                patch.object(Path, "cwd", return_value=local):
            with self.assertRaisesRegex(RuntimeError, "inside current project"):
                p.temp_root()

    def test_validation(self):
        with patch.object(p.sys, "platform", "darwin"):
            with self.assertRaises(RuntimeError):
                p.validate_request("neon", "xhigh", PROMPT)
        for prefix in ("/", "!"):
            with self.assertRaises(RuntimeError):
                p.validate_request("opus", None, prefix + "command")
            p.validate_request("astra", None, prefix + "command")
        with patch.object(p.sys, "platform", "darwin"):
            self.assertLessEqual(set(p.environment(TOOL)), {"HOME", "USER", "PATH", "TMPDIR"})


if __name__ == "__main__":
    unittest.main()
