# Clean Run

**Get a model’s opinion using only the context you choose.**

A new chat can still inherit your project instructions, saved memory and personal rules. Clean Run starts a fresh session without that local context. On the tested Codex and Claude Code versions, it excludes chat history, files, skills and tools.

Your usual agent may already know who owns a request and when it becomes overdue. A fresh model can spot those missing details.

> Use Clean Run with Opus. Send only the question and the sentence below.
>
> What would you need to know before you could build this?
>
> “Notify the owner when a request is overdue.”

## Install

Give your agent this line in T3 Code or a supported CLI.

> Install Clean Run from https://github.com/BadTechBandit/clean-run on this machine and check the installation.

Version 1.0 requires an Apple silicon Mac and Python 3.11+. Use an existing subscription with one of these exact CLI versions. Some Codex installations also require Node.

| CLI | Model options |
| --- | --- |
| Codex 0.180.0 | `astra` |
| Claude Code 2.1.358 | `opus`, `sonnet`, `haiku` |
| Antigravity 1.6.7 | `neon --experimental-neon` |

Use `all` to ask Astra and Opus independently. For exact control, send text directly from your terminal.

```sh
printf '%s' 'What is unclear about “Notify the owner when a request is overdue”?' | "$HOME/.local/bin/clean-run" all
```

## Limits

Your agent chooses what it forwards and sees the answer. Providers can add system instructions and retain records. Plan limits and extra usage charges may apply.

**Neon is experimental.** Tool descriptions may remain visible. We could not inspect the full request to Google. [Test results](VERIFICATION.md) · [Releases](https://github.com/BadTechBandit/clean-run/releases) · [MIT license](LICENSE)

<details>
<summary>Install instructions for agents</summary>

Use normal permissions. Never use sudo, edit profiles or send a live prompt during installation. Stop on any error.

1. Set `PYTHON` to the absolute path of Python 3.11 or newer. Check Homebrew and Python.org locations if necessary.
2. Create a private temporary directory. Set `work` to its path. Download [bootstrap.py](https://raw.githubusercontent.com/BadTechBandit/clean-run/main/bootstrap.py) there. Inspect it before execution.
3. Run `"$PYTHON" -I "$work/bootstrap.py" --stage "$work/package"`. For a specific release, use its bootstrap and add `--tag vX.Y.Z`.
4. Review the staged files. Run `"$PYTHON" -I "$work/package/install.py" --check`.
5. Run `"$PYTHON" -I "$work/package/install.py"`.
6. Remove only your temporary directory. Run `"$HOME/.local/bin/clean-run" doctor` from another directory.
7. Report the version, detected CLIs, skill paths and any reload needed. Doctor checks the installation offline.

Repeat to update. To uninstall, run `"$HOME/.local/bin/clean-run" uninstall`. Clean Run preserves edited files.

</details>
