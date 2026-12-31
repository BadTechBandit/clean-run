# Clean Run

**Get a model’s opinion using only the context you choose.**

A new chat can still inherit your project instructions, saved memory and personal rules. Clean Run starts a fresh session without that local context. On the tested Codex and Claude Code versions, it excludes chat history, files, skills and tools.

A model that knows your project can miss gaps in a short specification. Try this example.

> Use Clean Run with Opus. Send only the question and the sentence below.
>
> What would you need to know before you could build this?
>
> “Notify the owner when a request is overdue.”

## Install

Give your agent this line in T3 Code or a supported CLI.

> Install Clean Run from https://github.com/BadTechBandit/clean-run on this machine and check the installation.

For an upgrade, ask your agent to update from the same link. You need Python 3.11+ and a subscription. Some Codex installations require Node.

**Platforms.** Use Codex or Claude Code on macOS, Linux or Windows. Intel Mac, Linux and Windows support is experimental. We tested live model sessions on Apple silicon only.

Clean Run checks for these exact CLI versions.

| CLI | Model options |
| --- | --- |
| Codex 0.180.0 | `astra` |
| Claude Code 2.1.358 | `opus`, `sonnet`, `haiku` |
| Antigravity 1.6.7 (macOS only) | `neon --experimental-neon` |

Use `all` for independent answers from Astra and Opus. Try this on macOS or Linux.

```sh
printf '%s' 'What is unclear about “Notify the owner when a request is overdue”?' | "$HOME/.local/bin/clean-run" all
```

## Limits

Your agent chooses what it forwards and sees the answer. Providers can add system instructions and retain records. Plan limits and extra usage charges may apply.

**Neon is experimental.** Tool descriptions may remain visible. We could not inspect the full request to Google. [Test results](VERIFICATION.md) · [Releases](https://github.com/BadTechBandit/clean-run/releases) · [MIT license](LICENSE)

<details>
<summary>Install instructions for agents</summary>

Use normal permissions. Never use sudo, edit profiles or send a live prompt during installation. Stop on any error.

1. Find Python 3.11 or newer. Try `python3` on macOS or Linux and `py -3` on Windows.
2. Download [bootstrap.py](https://raw.githubusercontent.com/BadTechBandit/clean-run/main/bootstrap.py) into a private temporary directory. Inspect it.
3. In that directory, run `python3 -I bootstrap.py --stage package`. On Windows, replace `python3` with `py -3` throughout. For a specific release, use its bootstrap and add `--tag vX.Y.Z`.
4. Review the verified files. Run `python3 -I package/install.py --check`.
5. Run `python3 -I package/install.py`. Remove only your staging directory.
6. From another directory, run the installed command with `doctor`. Report the version, skill locations and any reload needed.

The installer prints the full command path. Doctor tests the installation offline. Use `uninstall` to remove unchanged files. Clean Run preserves edited files.

</details>
