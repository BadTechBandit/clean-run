# Verification

Run `python3 -IB -m unittest discover -v` with Python 3.11 or newer. The tests use temporary homes and mock provider protocols. They require no subscription or model calls.

## v1.1 compatibility

One package contains the installer, provider adapters and skill. A caller can start a local command even if its own model is unavailable as a target. The installer checks the exact target CLI versions. The experimental Neon target requires the macOS sandbox.

- [Portability checks](https://github.com/BadTechBandit/clean-run/actions/workflows/portability.yml) exercise the offline suite on standard runners. An offline pass cannot establish live authentication or prove what reaches a provider.
- The upgrade check starts with the public v1.0.0 archive in a temporary home. An injected write failure tests restoration of the old files and modes. A second attempt tests upgrade, repeat install, offline diagnostics and removal. The test compares existing rules, memory, settings and project files before and after.
- The request inspections below apply to the tested Apple silicon setup. Treat Intel macOS, Linux and Windows as experimental until independent checks confirm their live behavior.

## Evidence for v1.0

- **Real launcher.** Synthetic prompts returned the expected markers from Astra, Opus, Sonnet, Haiku and experimental Neon. A grouped run finished with all three answers. These are behavior checks. An answer alone cannot prove what a server received.
- **Codex 0.180.0.** A local mock endpoint received a single exact user input, no tool definitions, no instructions and none of eight hidden markers. The isolated request test simulated an affirmative quota check. Both incomplete mock quota responses stopped before dispatch. The live subscription check separately returned permission.
- **Claude Code 2.1.358.** Under simulated authentication, a local endpoint received the exact input, two standard system blocks, zero tools and none of nine hidden markers from all three models. An ordinary Haiku control included seven hidden markers and 12 tools.
- **Antigravity 1.6.7.** A macOS sandbox check blocked 25 synthetic customization paths and allowed the control file. This is a limited set of paths. The launcher can observe the local CLI input but cannot inspect the complete request to Google.
- **Installation.** Tested temporary home folders, repeat installs, rollback, skill collisions, minimal PATH, discovery by Codex and removal. Test host permissions separately. We have not certified every combination of caller, target, account and sandbox.

## Before supporting another CLI version

1. Check the session controls and fail closed on unexpected configuration. Use a disposable home with fake credentials and a loopback endpoint. Keep personal settings and real credentials out of fixtures.
2. Put distinct markers in instructions, memory, project files, skills and the prompt. Confirm a normal session includes hidden markers. Inspect the isolated request itself for exact user text, other instructions, tools and service tier. Check both positive and negative controls.
3. Confirm that missing quota information, rejected authentication, blocked tools and failed isolation never produce a successful answer. Run an authorized, harmless subscription check separately.
4. Test installation and a fresh caller in a disposable environment. Verify skill discovery and that only designated text reaches the target. Record versions and limitations before adding them to the compatibility list.

For maintainers, `python3 -IB build_release.py v1.1.0 HEAD /path/to/new-directory` packages only the runtime files in the selected commit. Publish the archive and checksum with the matching tag.
