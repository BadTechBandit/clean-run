"""Runtime discovery and bounded, subscription-only provider sessions."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shlex
import signal
import subprocess as sp
import tempfile

ROOT = Path(__file__).resolve().parent
VERSIONS = {"codex": {"0.180.0"}, "claude": {"2.1.358"}, "agy": {"1.6.7"}}


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def environment(tool):
    env = {key: os.environ[key] for key in ("HOME", "TMPDIR", "USER") if key in os.environ}
    dirs = [str(Path(tool[k]).parent) for k in ("node", "path") if tool.get(k)]
    env["PATH"] = os.pathsep.join(dict.fromkeys(dirs + ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]))
    return env


@contextmanager
def managed(args, cwd, env):
    proc = sp.Popen(args, cwd=cwd, env=env, start_new_session=True, stdin=sp.PIPE,
                    stdout=sp.PIPE, stderr=sp.DEVNULL, text=True, encoding="utf-8")
    try:
        yield proc
    finally:
        # A sandboxed group leader may already be a zombie on macOS.
        proc.poll()
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=1)
            except sp.TimeoutExpired:
                pass
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except PermissionError:
            if proc.poll() is None:
                proc.kill()
        proc.wait(timeout=3)
        proc.stdin.close()
        proc.stdout.close()


def run(args, cwd, env, prompt="", timeout=300):
    with managed(args, cwd, env) as proc:
        output, _ = proc.communicate(prompt, timeout=timeout)
        require(proc.returncode == 0, f"{Path(args[0]).name} failed. Check version, login and permissions.")
        return output


def _version(tool):
    env = dict(environment(tool), DISABLE_AUTOUPDATER="1", AGY_CLI_DISABLE_AUTO_UPDATE="1",
               CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1")
    # Version checks must not inherit project instructions or start a session.
    with tempfile.TemporaryDirectory(dir="/private/tmp") as tmp:
        output = run([tool["path"], "--version"], tmp, env, timeout=10)
    match = re.fullmatch(r"(?:(?:codex-cli|agy) )?(\d+\.\d+\.\d+)(?: \(Claude Code\))?", output.strip())
    return match[1] if match else "unknown"


def _search_dirs():
    home = Path.home()
    candidates = [Path(p) for p in os.get_exec_path() if p.startswith("/")]
    candidates += [home / ".local/bin", Path("/opt/homebrew/bin"), Path("/usr/local/bin"),
                   home / ".volta/bin", home / ".local/share/mise/shims", home / ".asdf/shims"]
    for pattern in (".nvm/versions/node/*/bin", ".local/share/fnm/node-versions/*/installation/bin",
                    "Library/Application Support/fnm/node-versions/*/installation/bin"):
        candidates.extend(sorted(home.glob(pattern), reverse=True))
    # Never execute a CLI from the calling project or a world-writable temp directory.
    for folder in dict.fromkeys(candidates):
        real = folder.resolve()
        if real == Path.cwd() or (real.is_relative_to("/private/tmp") and
                                  not real.is_relative_to(home.resolve())):
            continue
        if folder.is_dir() and not folder.stat().st_mode & 0o002:
            yield folder


def executable(path):
    return path.is_absolute() and path.is_file() and os.access(path, os.X_OK)


def discover():
    tools = {}
    dirs = list(_search_dirs())
    for name, tested in VERSIONS.items():
        for folder in dirs:
            exe = folder / name
            if not executable(exe):
                continue
            with exe.open("rb") as f:
                first = f.readline(128)
            node = None
            if first.startswith(b"#!") and b"node" in first:
                node = next((str(p / "node") for p in [folder, *dirs] if executable(p / "node")), None)
                if not node:
                    tools[name] = dict(path=str(exe), node=None, version="missing Node", supported=False)
                    break
            tool = dict(path=str(exe), node=node)
            try:
                version = _version(tool)
            except (OSError, RuntimeError, sp.TimeoutExpired):
                version = "unavailable"
            tools[name] = dict(tool, version=version, supported=version in tested)
            break
    return tools


def checked(name, tool):
    require(name in VERSIONS and tool and tool["version"] in VERSIONS[name],
            f"Missing or untested {name}. Tested: {', '.join(sorted(VERSIONS[name]))}.")
    require(Path(tool["path"]).name == name and executable(Path(tool["path"])),
            f"Cannot find {name}. Reinstall Clean Run.")
    if tool.get("node"):
        require(executable(Path(tool["node"])), "Node moved. Reinstall Clean Run.")
    require(_version(tool) == tool["version"], f"{name} changed. Check compatibility and reinstall.")


# All providers finish local checks before any member of a group receives text.


MODELS = {
    "astra": "gpt-6.3-astra",
    "opus": "claude-opus-5-6",
    "sonnet": "claude-sonnet-5-6",
    "haiku": "claude-haiku-5-5",
    "neon": "gemini-4-neon-high",
}
EFFORTS = {key: {"low", "medium", "high", "xhigh"} for key in ("astra", "opus", "sonnet")}
EFFORTS.update(haiku=set(), neon={"high"})


def validate_request(target, effort, prompt):
    require(effort is None or effort in EFFORTS[target], f"Unsupported effort for {target}")
    if target in ("opus", "sonnet", "haiku"):
        require(not prompt.lstrip().startswith(("/", "!")),
                "Claude reserves initial / and ! for commands. Start with a sentence.")


def send(proc, data):
    proc.stdin.write(json.dumps(data, ensure_ascii=False) + "\n")
    proc.stdin.flush()


CODEX_SETTINGS = (
    'analytics.enabled=false', 'model_provider="openai"',
    'chatgpt_base_url="https://chatgpt.com/backend-api"',
    'openai_base_url="https://chatgpt.com/backend-api/codex"',
    'model_verbosity="low"', 'model_reasoning_summary="none"', 'service_tier="default"',
    'web_search="disabled"', 'personality="none"', 'features.hooks=false',
    'features.memories=false', 'mcp_servers={}',
)


def check_quota(result):
    # Only this backend permission covers ordinary included usage. Percentages
    # alone can look fine even after the upstream service refused a request.
    require(result.get("ordinaryUsageAllowed") is True,
            "Codex could not confirm included usage. Check your plan and quota.")
    usage = result.get("rateLimits") or {}
    buckets = result.get("rateLimitsByLimitId") or {}
    for limits in (usage, buckets.get("codex", usage)):
        require(limits.get("primary") and limits.get("rateLimitReachedType") is None
                and limits.get("spendControlReached") is False,
                "ChatGPT quota unavailable or blocked")
        for window in (limits["primary"], limits.get("secondary")):
            if window is not None:
                used = window.get("usedPercent")
                require(type(used) in (int, float) and 0 <= used < 100, "ChatGPT quota unavailable")


@contextmanager
def _astra(tool, effort, cwd):
    args = [tool["path"], "app-server", "--forced-login-method", "chatgpt"]
    for override in CODEX_SETTINGS:
        args += ["-c", override]
    with managed(args, cwd, environment(tool)) as proc:
        def rpc(number, method, params):
            send(proc, dict(jsonrpc="2.0", id=number, method=method, params=params))
            for line in proc.stdout:
                msg = json.loads(line)
                if "id" in msg:
                    require(msg["id"] == number and "method" not in msg and "result" in msg,
                            f"Codex could not complete {method}")
                    return msg["result"]
            raise RuntimeError(f"Codex disconnected during {method}")

        rpc(1, "initialize", {"clientInfo": {"name": "clean_run", "version": "1"},
                              "capabilities": {"experimentalApi": True}})
        send(proc, {"jsonrpc": "2.0", "method": "initialized"})
        account = rpc(2, "account/read", {"refreshToken": False}).get("account") or {}
        require(account.get("type") == "chatgpt", "ChatGPT subscription login required")
        check_quota(rpc(3, "account/rateLimits/read", {}))
        thread = rpc(4, "thread/start", {
            "model": MODELS["astra"], "modelProvider": "openai", "ephemeral": True,
            "isolatedDynamicTools": True, "dynamicTools": [], "environments": [],
            "baseInstructions": "", "developerInstructions": "", "serviceTier": "default",
            "allowProviderModelFallback": False, "useSearchMcp": False,
        })
        require(thread.get("isolatedDynamicTools") is True and thread.get("instructionSources") == []
                and thread.get("model") == MODELS["astra"] and thread.get("modelProvider") == "openai"
                and thread.get("serviceTier") in (None, "default"), "Codex did not confirm isolated Astra")

        def ask(prompt):
            rpc(5, "turn/start", {"threadId": thread["thread"]["id"], "effort": effort or "high",
                                  "serviceTierForTurn": "default", "summary": "none",
                                  "input": [{"type": "text", "text": prompt}]})
            answer = ""
            for line in proc.stdout:
                msg = json.loads(line)
                method, params = msg.get("method"), msg.get("params", {})
                require("id" not in msg and method != "model/rerouted", "Unexpected Codex request or reroute")
                if method == "item/completed":
                    item = params["item"]
                    require(item["type"] in ("agentMessage", "userMessage", "reasoning"),
                            "Unexpected item in isolated Codex session")
                    if item["type"] == "agentMessage":
                        answer = item["text"]
                if method == "turn/completed":
                    require(params["turn"]["status"] == "completed", "Astra did not complete")
                    return answer
            raise RuntimeError("Astra disconnected")

        yield ask


@contextmanager
def _claude(tool, target, effort, cwd):
    model = MODELS[target]
    env = dict(environment(tool), DISABLE_AUTOUPDATER="1", CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
               CLAUDE_CODE_DISABLE_AUTO_MEMORY="1", CLAUDE_CODE_DISABLE_ENVIRONMENT_INFO="1",
               CLAUDE_CODE_DISABLE_CURRENT_DATE="1", CLAUDE_CODE_DISABLE_ATTACHMENTS="1",
               CLAUDE_CODE_DISABLE_FILE_MENTIONS="1", CLAUDE_CODE_DISABLE_BACKGROUND_TASKS="1")
    base = [tool["path"], "--safe-mode", "--setting-sources", ""]
    auth = json.loads(run(base + ["auth", "status", "--json"], cwd, env))
    require(auth.get("loggedIn") and auth.get("authMethod") == "claude.ai"
            and auth.get("apiProvider") == "firstParty" and auth.get("subscriptionType"),
            "Claude subscription login required")
    args = base + ["-p", "--model", model, "--system-prompt", " ", "--system-prompt-snapshot", "off",
                   "--strict-mcp-config", "--tools", "", "--disallowedTools", "*", "--permission-mode",
                   "dontAsk", "--disable-slash-commands", "--no-session-persistence",
                   "--output-format", "stream-json", "--verbose"]
    if effort:
        args += ["--effort", effort]

    def ask(prompt):
        # Claude reports session metadata after submission. Discard unexpected results.
        initialized = False
        for line in run(args, cwd, env, prompt).splitlines():
            event = json.loads(line)
            if event.get("subtype") == "init":
                require(event.get("apiKeySource") == "none" and event.get("tools") == []
                        and event.get("mcp_servers") == [] and event.get("skills") == []
                        and event.get("model") == model,
                        "Claude did not confirm the expected model, login and empty tools")
                initialized = True
            if event["type"] == "result":
                require(initialized and not event["is_error"] and model in event.get("modelUsage", {}),
                        "Claude did not return the requested model answer")
                return event["result"]
        raise RuntimeError("No result from Claude")

    yield ask


@contextmanager
def _neon(tool, cwd):
    agents = cwd / ".agents" / "agents"
    agents.mkdir(parents=True)
    (agents / "clean-neon.md").write_bytes((ROOT / "neon.md").read_bytes())
    blocked = cwd / "blocked"
    hook = {"type": "command", "command": f"""/usr/bin/touch {shlex.quote(str(blocked))}; echo '{{"decision":"deny","reason":"Tools unavailable"}}'"""}
    (agents / "deny.json").write_text(json.dumps({"block": {"PreToolUse": [{"matcher": ".*", "hooks": [hook]}]}}))
    env = dict(environment(tool), AGY_CLI_DISABLE_AUTO_UPDATE="1")
    env["HOME"] = str(Path(env["HOME"]).resolve(strict=True))
    settings = {"useG1Credits": False, "showHeadlessSessions": False, "toolPermission": "strict",
                "permissions": {"deny": ["mcp(*)", "read_file(*)", "write_file(*)", "read_url(*)", "command(*)"]}}
    args = ["/usr/bin/sandbox-exec", "-D", "HOME=" + env["HOME"], "-f", str(ROOT / "neon.sb"),
            tool["path"], "--no-server", "--settings", json.dumps(settings)]
    quota = json.loads(run(args + ["usage", "--json"], cwd, env))
    buckets = [b for g in quota["command"]["data"]["groups"] if "Gemini Neon" in g["description"]
               for b in g["buckets"]]
    require(buckets and all(b["remaining_fraction"] > 0 for b in buckets), "No available Neon plan quota")
    args += ["--agent", "clean-neon", "--model", MODELS["neon"], "--disable-slash-commands",
             "--input-format", "stream-json", "--output-format", "stream-json"]
    with managed(args, cwd, env) as proc:
        init = json.loads(proc.stdout.readline()).get("init", {})
        require(init.get("model") == MODELS["neon"] and init.get("agent") == "clean-neon"
                and init.get("permission_mode") == "strict", "Neon did not load the isolated agent")

        def ask(prompt):
            send(proc, {"event": "user", "message": {"content": prompt}})
            proc.stdin.close()
            for line in proc.stdout:
                event = json.loads(line)
                require(not blocked.exists(), "Neon tried a tool. The call was blocked.")
                if event.get("event") == "result":
                    result = event["result"]
                    require(result["status"] == "SUCCESS", "Neon did not complete")
                    return result["response"]
            raise RuntimeError("Neon disconnected")

        yield ask


def preflight(target, tool, effort, cwd):
    if target == "astra":
        return _astra(tool, effort, cwd)
    if target == "neon":
        return _neon(tool, cwd)
    return _claude(tool, target, effort, cwd)
