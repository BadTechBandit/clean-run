# Clean Run

**Ask a fresh model for a second opinion without bringing your whole thread along.**

Give your agent this one line to install it.

> Install Clean Run from https://github.com/BadTechBandit/clean-run on this machine and verify it.

[Install instructions for agents](#install-instructions-for-agents) · [What gets sent](#what-gets-sent) · [Releases](https://github.com/BadTechBandit/clean-run/releases) · [MIT](LICENSE)

## Why use it?

After two hours of planning, your coding agent knows which idea you prefer. Sometimes you want a reviewer who hasn't heard the pitch.

Ask your usual agent:

> Get independent opinions from Astra and Opus using Clean Run. Send only the paragraph below. Show me both answers.
>
> We plan to require a credit card before a 14-day trial. Our product takes three days to set up. What's the strongest argument against this plan, and what would you measure first?

Each model gets the same paragraph in a fresh process. Neither gets the other answer. Your current agent brings the results back into the conversation.

## Compatibility

Version 1.0 targets **Apple silicon Macs**, Python 3.11 or newer and at least one supported CLI signed in with a subscription. You can use one provider on its own. Clean Run adds a local command and a skill for detected hosts. T3 Code uses its active harness on the machine running your thread. Standalone agents that can execute a local command and write to stdin can use the same launcher.

| Target CLI | Tested version | Choose | Default effort |
| --- | --- | --- | --- |
| Codex | 0.180.0 | `astra` (GPT-6.3 Astra) | High |
| Claude Code | 2.1.358 | `opus` or `claude` (Opus 5.6), `sonnet` (5.6), `haiku` (5.5) | CLI default |
| Antigravity | 1.6.7 | `neon --experimental-neon` (Gemini 4 Neon) | High |

Version checks are deliberately strict. A CLI update can change what enters the prompt. Clean Run stops on an untested target version. Check for a newer release before retrying. Some Codex installations also need Node. Host permissions and model availability still apply. Skill discovery can differ across apps and versions.

## Install instructions for agents

Run these steps for the current user on the machine that will run Clean. Use the host's normal permission prompts. No sudo, new accounts, dependency installs, shell profile changes or edits to global instructions.

1. Find Python 3.11+ by checking actual interpreter versions. Include `/opt/homebrew/bin`, `/usr/local/bin` and `/Library/Frameworks/Python.framework/Versions/*/bin` even if the GUI uses a minimal PATH. Set `PYTHON` to its absolute path. If missing, explain the prerequisite and stop.
2. Download [bootstrap.py](https://raw.githubusercontent.com/BadTechBandit/clean-run/main/bootstrap.py) into a new private temporary directory and inspect it. Use the commands below with `$work` set to that directory. For an explicit release URL, use that tag's bootstrap and add `--tag vX.Y.Z` to the staging command. Never pipe downloads to a shell.

```sh
"$PYTHON" -I "$work/bootstrap.py" --stage "$work/package"
```

3. Review the staged installer and runtime. Staging checks the latest stable release, tag, source commit, file list and SHA-256 checksum. Stop on any mismatch. Do not substitute the main branch. The checksum detects corruption, not a compromised publisher.
4. Run each command only if the preceding step succeeded.

```sh
"$PYTHON" -I "$work/package/install.py" --check
"$PYTHON" -I "$work/package/install.py"
```

5. Remove only your temporary staging directory. From an unrelated directory run `"$HOME/.local/bin/clean-run" doctor`. Report the version, detected CLIs and skill paths. Check discovery in a fresh session if the host permits. Report any reload or permission needed. Doctor uses an offline echo test. Never send a live prompt during installation.

**Update** by repeating the same instruction. **Uninstall** with `"$HOME/.local/bin/clean-run" uninstall`. Edited files are preserved. The package lives in `~/.local/share/clean-run`. The installer places the skill under the detected host's user skill root, typically `~/.agents/skills`, `~/.claude/skills` or `~/.gemini/config/skills`. No T3 patch or MCP server is needed.

## Terminal

```sh
printf '%s' 'Find the weakest assumption in this plan…' | "$HOME/.local/bin/clean-run" opus
pbpaste | "$HOME/.local/bin/clean-run" all
```

Check your clipboard first. Use stdin for private or multiline input. A positional prompt can appear in shell history. Claude rejects initial slash and exclamation commands in this launcher.

- `all` runs Astra and Opus independently, in sequence. Add `--experimental-neon` to include Neon between them. All requested sessions must pass preflight. A later failure stops the run and identifies any partial results.
- `--effort low|medium|high|xhigh` is available for Astra, Opus and Sonnet. Neon accepts high only. Omit the flag for Haiku.
- A single answer goes to stdout. Status and warnings go to stderr. Multiple answers have model headings.

## What gets sent

Clean Run passes the text it receives to a new session in an empty directory. It excludes automatic project instructions, caller history and tools on the tested Codex and Claude paths. File references stay literal. Include any evidence you want the reviewer to see in the prompt itself.

**The caller chooses the text.** Your agent can see the request and response and could paraphrase the prompt. For precise control, use stdin directly. Clean Run keeps no prompt log. The providers can still add instructions, receive account and device metadata, retain records and enforce workspace policies. This is context isolation, not anonymous access.

- **Codex** must confirm subscription usage and isolated mode before dispatch. Missing or conflicting permission signals stop the run.
- **Claude Code** uses safe mode. Session metadata checks happen after submission. Remaining quota cannot be checked here. Paid extra usage may apply if enabled on your account.
- **Neon is experimental.** Antigravity can expose tool descriptions and keep local session data. A sandbox hides selected settings, and a hook blocks tool attempts. Google's full request contents remain unverified.

Clean Run does not switch providers or fall back to an API key. Requests consume your existing plan limits. For the test procedure and evidence limits, see [Verification](VERIFICATION.md).
