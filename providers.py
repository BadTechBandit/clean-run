"""Runtime discovery and bounded, subscription-only provider sessions."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import platform
import re
import shlex
import signal
import subprocess as sp
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parent
VERSIONS = {"codex": {"0.180.0"}, "claude": {"2.1.358"}, "agy": {"1.6.7"}}
TARGETS = {"astra": "codex", "opus": "claude", "sonnet": "claude", "haiku": "claude", "neon": "agy"}
MODELS = {
    "astra": "gpt-6.3-astra",
    "opus": "claude-opus-5-6",
    "sonnet": "claude-sonnet-5-6",
    "haiku": "claude-haiku-5-5",
    "neon": "gemini-4-neon-high",
}
EFFORTS = {key: {"low", "medium", "high", "xhigh"} for key in ("astra", "opus", "sonnet")}
EFFORTS.update(haiku=set(), neon={"high"})

WIN_EXTS = (".exe", ".cmd", ".bat")
_NPM_SHIM_RE = re.compile(r'"(?:%dp0%\\|%~dp0\\?)([^"%&|<>^;\r\n]+\.(?:js|cjs|mjs))"', re.IGNORECASE)
_DEADLINE = None


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def platform_info():
    system = sys.platform
    arch = platform.machine() or "unknown"
    names = {"darwin": "macOS", "linux": "Linux", "win32": "Windows"}
    return {
        "system": system,
        "arch": arch,
        "label": f"{names.get(system, system)} {arch}",
        "supported": system in names,
        "verified": system == "darwin" and arch == "arm64",
        "neon_supported": system == "darwin",
    }


def set_deadline(seconds=600):
    global _DEADLINE
    _DEADLINE = time.monotonic() + seconds if seconds is not None else None


def _timeout(limit):
    if _DEADLINE is None:
        return limit
    left = _DEADLINE - time.monotonic()
    if left <= 0:
        raise TimeoutError("Overall execution timeout reached.")
    return min(limit, left)


def temp_root():
    if sys.platform == "darwin":
        return Path("/private/tmp")
    if sys.platform != "win32" and Path("/tmp").is_dir():
        return Path("/tmp").resolve()
    local = os.environ.get("LOCALAPPDATA") if sys.platform == "win32" else None
    candidate = Path(local) / "Temp" if local else Path(tempfile.gettempdir())
    root = (candidate if candidate.is_dir() else Path(tempfile.gettempdir())).resolve()
    cwd = Path.cwd().resolve()
    home = Path.home().resolve()
    if cwd != home and cwd != cwd.parent and root.is_relative_to(cwd):
        raise RuntimeError(f"Refusing temporary directory inside current project: {root}")
    return root


def fresh_dir(prefix="clean-run-"):
    return tempfile.TemporaryDirectory(prefix=prefix, dir=str(temp_root()))


def minimal_python_env():
    return environment({})


def environment(tool):
    if sys.platform == "win32":
        keys = ("USERPROFILE", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA",
                "SYSTEMROOT", "COMSPEC", "TEMP", "TMP", "PATHEXT", "USERNAME")
        env = {k: os.environ[k] for k in keys if k in os.environ}
        sysroot = Path(os.environ.get("SYSTEMROOT", r"C:\Windows"))
        base = [str(sysroot / "System32"), str(sysroot)]
    else:
        keys = ("HOME", "TMPDIR", "USER")
        if sys.platform == "linux":
            keys += ("DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR")
        env = {k: os.environ[k] for k in keys if k in os.environ}
        base = ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]
    dirs = [str(Path(tool[k]).parent) for k in ("node", "path") if tool.get(k)]
    env["PATH"] = os.pathsep.join(dict.fromkeys(dirs + base))
    return env


def _probe_env(tool, home, tmp):
    """Keep version checks away from the caller's home, keyring and project."""
    home.mkdir()
    tmp.mkdir()
    env = environment(tool)
    for key in ("DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "HOMEDRIVE", "HOMEPATH"):
        env.pop(key, None)
    env.update(HOME=str(home), USERPROFILE=str(home), CODEX_HOME=str(home / ".codex"),
               TMPDIR=str(tmp), TEMP=str(tmp), TMP=str(tmp), DISABLE_AUTOUPDATER="1",
               AGY_CLI_DISABLE_AUTO_UPDATE="1", CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1")
    if sys.platform == "win32":
        for key, folder in (("APPDATA", "Roaming"), ("LOCALAPPDATA", "Local")):
            (home / folder).mkdir()
            env[key] = str(home / folder)
    return env


def _terminate(proc):
    if os.name == "nt":
        if proc.poll() is None:
            try:
                taskkill = os.path.join(os.environ.get("SYSTEMROOT", r"C:\Windows"), "System32", "taskkill.exe")
                sp.run([taskkill, "/F", "/T", "/PID", str(proc.pid)],
                       stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=5)
            except (OSError, sp.TimeoutExpired):
                pass
            if proc.poll() is None:
                try:
                    proc.kill()
                except OSError:
                    pass
        return
    # A sandboxed group leader may already be a zombie on macOS; still reap grandchildren.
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


@contextmanager
def managed(args, cwd, env, timeout=None):
    extra = {"creationflags": sp.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    proc = sp.Popen(args, cwd=cwd, env=env, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.DEVNULL, **extra)
    timed_out = threading.Event()
    timer = None
    if timeout is not None:
        def expire():
            timed_out.set()
            _terminate(proc)

        timer = threading.Timer(timeout, expire)
        timer.daemon = True
        timer.start()
    try:
        yield proc
    finally:
        if timer is not None:
            timer.cancel()
            timer.join()
        if not timed_out.is_set():
            _terminate(proc)
        try:
            proc.wait(timeout=3)
        except sp.TimeoutExpired:
            pass
        for stream in (proc.stdin, proc.stdout):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass
        if timed_out.is_set():
            raise sp.TimeoutExpired(args, timeout)


def run(args, cwd, env, prompt="", timeout=300):
    limit = _timeout(timeout)
    data = prompt.encode("utf-8")
    with managed(args, cwd, env) as proc:
        output, _ = proc.communicate(data, timeout=limit)
        require(proc.returncode == 0,
                f"{Path(args[0]).name} failed (exit {proc.returncode}). Check version, login and permissions.")
        return output.decode("utf-8")


def tool_cmd(tool):
    if tool.get("script"):
        return [tool["node"], tool["script"]]
    return [tool["path"]]


def _resolve_cmd_shim(path):
    """Extract the JS entry point from an npm .cmd shim so we never execute cmd.exe."""
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if len(raw) > 8192:
        return None
    matches = _NPM_SHIM_RE.findall(raw.decode("utf-8", errors="ignore"))
    if not matches:
        return None
    base = path.parent.resolve()
    for rel in matches:
        parts = Path(*rel.replace("\\", "/").split("/"))
        if parts.is_absolute() or ".." in parts.parts:
            continue
        target = (base / parts).resolve()
        if target.is_relative_to(base) and target.is_file():
            return target
    return None


def _version(tool):
    # Version checks must not inherit project instructions, start a session, or write to real HOME.
    with fresh_dir("clean-ver-") as root:
        base = Path(root)
        cwd = base / "cwd"
        cwd.mkdir()
        env = _probe_env(tool, base / "home", base / "tmp")
        output = run(tool_cmd(tool) + ["--version"], cwd, env, timeout=10)
    match = re.fullmatch(r"(?:(?:codex-cli|agy) )?(\d+\.\d+\.\d+)(?: \(Claude Code\))?", output.strip())
    return match[1] if match else "unknown"


def _search_dirs():
    home = Path.home()
    candidates = [Path(p) for p in os.get_exec_path() if Path(p).is_absolute()]
    if sys.platform == "win32":
        candidates += [home / ".local/bin", home / ".volta/bin", home / "scoop/shims"]
        if appdata := os.environ.get("APPDATA"):
            candidates.append(Path(appdata) / "npm")
        if local := os.environ.get("LOCALAPPDATA"):
            base = Path(local)
            candidates += [base / "Programs", base / "Microsoft/WinGet/Links"]
            candidates.extend(sorted(base.glob("fnm_multishells/*"), reverse=True))
        if nvm_home := os.environ.get("NVM_HOME"):
            candidates.extend(sorted(Path(nvm_home).glob("v*"), reverse=True))
    else:
        candidates += [home / ".local/bin", Path("/opt/homebrew/bin"), Path("/usr/local/bin"),
                       home / ".volta/bin", home / ".local/share/mise/shims", home / ".asdf/shims",
                       home / ".npm-global/bin", home / ".bun/bin"]
        if sys.platform == "linux":
            candidates += [Path("/home/linuxbrew/.linuxbrew/bin"), Path("/usr/bin")]
        for pattern in (".nvm/versions/node/*/bin", ".local/share/fnm/node-versions/*/installation/bin",
                        "Library/Application Support/fnm/node-versions/*/installation/bin"):
            candidates.extend(sorted(home.glob(pattern), reverse=True))
    cwd = Path.cwd().resolve()
    home_real = home.resolve()
    tmp_real = (Path("/private/tmp") if sys.platform == "darwin"
                else (Path("/tmp").resolve() if sys.platform != "win32" and Path("/tmp").is_dir() else None))
    # Never execute a CLI from the calling project or a world-writable temp directory.
    for folder in dict.fromkeys(candidates):
        if not folder.is_dir():
            continue
        real = folder.resolve()
        if real == cwd or (cwd != home_real and cwd != cwd.parent and real.is_relative_to(cwd)):
            continue
        if tmp_real is not None and real.is_relative_to(tmp_real) and not real.is_relative_to(home_real):
            continue
        if os.name != "nt" and folder.stat().st_mode & 0o002:
            continue
        yield folder


def executable(path):
    if not (path.is_absolute() and path.is_file()):
        return False
    if sys.platform == "win32":
        return path.suffix.lower() in WIN_EXTS
    return os.access(path, os.X_OK)


def _inspect_executable(exe, folder, dirs):
    tool = {"path": str(exe), "node": None}
    if sys.platform == "win32":
        if exe.suffix.lower() == ".exe":
            return tool, None
        script = _resolve_cmd_shim(exe)
        if not script:
            return tool, "unsupported .cmd shim"
        tool["script"] = str(script)
    else:
        with exe.open("rb") as f:
            first = f.readline(256)
        if not first.startswith(b"#!") or b"node" not in first:
            return tool, None
    node = "node.exe" if sys.platform == "win32" else "node"
    tool["node"] = next((str(p / node) for p in [folder, *dirs] if executable(p / node)), None)
    return tool, None if tool["node"] else "missing Node"


def discover(names=None):
    """Prefer a verified CLI, reporting the first incompatible one if needed."""
    tools = {}
    dirs = list(_search_dirs())
    extensions = WIN_EXTS if sys.platform == "win32" else ("",)
    for name in (names or VERSIONS):
        candidates = (folder / (name + suffix) for folder in dirs for suffix in extensions)
        for exe in candidates:
            if not executable(exe):
                continue
            tool, problem = _inspect_executable(exe, exe.parent, dirs)
            try:
                version = problem or _version(tool)
            except (OSError, RuntimeError, sp.TimeoutExpired):
                version = "unavailable"
            supported = version in VERSIONS[name] and (name != "agy" or sys.platform == "darwin")
            if supported or name not in tools:
                tools[name] = dict(tool, version=version, supported=supported)
            if supported:
                break
    return tools


def checked(name, tool):
    info = platform_info()
    require(info["supported"], f"Unsupported platform: {info['label']}.")
    require(name != "agy" or info["neon_supported"], "Experimental Neon is only supported on macOS.")
    require(name in VERSIONS and tool and tool.get("version") in VERSIONS[name],
            f"Missing or untested {name}. Tested: {', '.join(sorted(VERSIONS[name]))}.")
    path = Path(tool["path"])
    valid_name = (path.stem.lower() == name and path.suffix.lower() in WIN_EXTS
                  if sys.platform == "win32" else path.name == name)
    require(valid_name and executable(path), f"Cannot find {name}. Reinstall Clean Run.")
    if tool.get("script"):
        script = Path(tool["script"])
        require(bool(tool.get("node")) and executable(Path(tool["node"])), "Node moved. Reinstall Clean Run.")
        require(script.is_absolute() and script.is_file()
                and script.resolve().is_relative_to(path.resolve().parent),
                f"Shim target moved for {name}. Reinstall Clean Run.")
    elif sys.platform == "win32" and path.suffix.lower() in (".cmd", ".bat"):
        raise RuntimeError(f"Unsupported Windows batch wrapper for {name}.")
    elif tool.get("node"):
        require(executable(Path(tool["node"])), "Node moved. Reinstall Clean Run.")
    require(_version(tool) == tool["version"], f"{name} changed. Check compatibility and reinstall.")


# All providers finish local checks before any member of a group receives text.


def validate_request(target, effort, prompt):
    require(target != "neon" or platform_info()["neon_supported"],
            "Experimental Neon is only supported on macOS.")
    require(effort is None or effort in EFFORTS[target], f"Unsupported effort for {target}")
    if target in ("opus", "sonnet", "haiku"):
        require(not prompt.lstrip().startswith(("/", "!")),
                "Claude reserves initial / and ! for commands. Start with a sentence.")


def send(proc, data):
    line = json.dumps(data, ensure_ascii=False) + "\n"
    proc.stdin.write(line.encode("utf-8"))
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
    checks = [usage]
    if "codex" in buckets:
        require(isinstance(buckets["codex"], dict), "ChatGPT quota unavailable or blocked")
        checks.append(buckets["codex"])
    for limits in checks:
        require(limits.get("primary") and limits.get("rateLimitReachedType") is None
                and limits.get("spendControlReached") is False,
                "ChatGPT quota unavailable or blocked")
        for window in (limits["primary"], limits.get("secondary")):
            if window is not None:
                used = window.get("usedPercent")
                require(type(used) in (int, float) and 0 <= used < 100, "ChatGPT quota unavailable")


@contextmanager
def _astra(tool, effort, cwd):
    args = tool_cmd(tool) + ["app-server", "--forced-login-method", "chatgpt"]
    for override in CODEX_SETTINGS:
        args += ["-c", override]
    with managed(args, cwd, environment(tool), timeout=_timeout(300)) as proc:
        def rpc(number, method, params):
            send(proc, dict(jsonrpc="2.0", id=number, method=method, params=params))
            for raw in proc.stdout:
                msg = json.loads(raw)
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
            for raw in proc.stdout:
                msg = json.loads(raw)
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
    base = tool_cmd(tool) + ["--safe-mode", "--setting-sources", ""]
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
    require(platform_info()["neon_supported"], "Experimental Neon is only supported on macOS.")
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
            *tool_cmd(tool), "--no-server", "--settings", json.dumps(settings)]
    quota = json.loads(run(args + ["usage", "--json"], cwd, env))
    buckets = [b for g in quota["command"]["data"]["groups"] if "Gemini Neon" in g["description"]
               for b in g["buckets"]]
    require(buckets and all(b["remaining_fraction"] > 0 for b in buckets), "No available Neon plan quota")
    args += ["--agent", "clean-neon", "--model", MODELS["neon"], "--disable-slash-commands",
             "--input-format", "stream-json", "--output-format", "stream-json"]
    with managed(args, cwd, env, timeout=_timeout(300)) as proc:
        raw_init = proc.stdout.readline()
        require(raw_init, "Neon disconnected before init")
        init = json.loads(raw_init).get("init", {})
        require(init.get("model") == MODELS["neon"] and init.get("agent") == "clean-neon"
                and init.get("permission_mode") == "strict", "Neon did not load the isolated agent")

        def ask(prompt):
            send(proc, {"event": "user", "message": {"content": prompt}})
            proc.stdin.close()
            for raw in proc.stdout:
                event = json.loads(raw)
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
