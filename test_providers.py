"""Exercise the provider protocols without invoking any CLI or account."""
import contextlib
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import providers as p


PROMPT = 'quotes " • @marker.txt $example\n  second line  '
TOOL = {"path": "/fake/bin/example", "node": None}
ALLOWED = {"ordinaryUsageAllowed": True, "rateLimits": {
    "primary": {"usedPercent": 95}, "spendControlReached": False}}


class Process:
    def __init__(self, messages):
        self.stdin = StringIO()
        self.stdout = StringIO("".join(json.dumps(x) + "\n" for x in messages))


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

    def test_astra(self):
        for isolated in (False, True):
            replies = [{}, {"account": {"type": "chatgpt"}}, ALLOWED,
                       {"isolatedDynamicTools": isolated, "instructionSources": [],
                        "model": p.MODELS["astra"], "modelProvider": "openai", "thread": {"id": "t"}}, {}]
            process = Process([dict(id=i, result=r) for i, r in enumerate(replies, 1)] + [
                {"method": "item/completed", "params": {"item": {"type": "agentMessage", "text": "ok"}}},
                {"method": "turn/completed", "params": {"turn": {"status": "completed"}}}])
            with patch.object(p, "managed", return_value=contextlib.nullcontext(process)) as launch:
                ctx = p.preflight("astra", TOOL, "xhigh", self.cwd)
                if isolated:
                    with ctx as ask:
                        self.assertEqual(ask(PROMPT), "ok")
                else:
                    with self.assertRaisesRegex(RuntimeError, "confirm isolated"):
                        with ctx:
                            self.fail("missing isolation accepted")
            self.assertIn('model_provider="openai"', launch.call_args.args[0])
            messages = [json.loads(s) for s in process.stdin.getvalue().splitlines()]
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
                    self.assertEqual(proc.stdin.getvalue(), "")
                elif mode == "blocked":
                    with ctx as ask:
                        (cwd / "blocked").touch()
                        with self.assertRaisesRegex(RuntimeError, "blocked"):
                            ask(PROMPT)
                else:
                    with ctx as ask:
                        self.assertEqual(ask(PROMPT), "ok")

    def test_validation(self):
        with self.assertRaises(RuntimeError):
            p.validate_request("neon", "xhigh", PROMPT)
        for prefix in ("/", "!"):
            with self.assertRaises(RuntimeError):
                p.validate_request("opus", None, prefix + "command")
            p.validate_request("astra", None, prefix + "command")
        self.assertLessEqual(set(p.environment(TOOL)), {"HOME", "USER", "PATH", "TMPDIR"})


if __name__ == "__main__":
    unittest.main()
