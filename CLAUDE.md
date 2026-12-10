# DST Mod Studio — Claude Code Entrypoint

Unified 24-command CLI (run from the repository root):
`python dst.py <create|bricks|add|plan|scan-needs|pack-content|cross-audit|scenario|atlas|scml|client-live|graph|assets|tex|native|lint|client-test|doctor|radar|test|pack|publish|studio|bench> [options]`

Read `AGENTS.md` for global operating rules and `SKILL-CATALOG.md` to route work to the smallest relevant playbook or `skills/<skill>/SKILL.md`.

Examples:
- Plan template & capability bricks: `python dst.py plan "<idea>" --json`
- Create from a template or spec: `python dst.py create --template client_hud --mod-id <id> --out <MOD_DIR> --lint`
- Compose capability bricks: `python dst.py add <MOD_DIR> hotkey_guard draggable_persist --json`
- Verify vanilla APIs (read-only): `python dst.py graph search "<symbol>" --json`
- Strict static & asset checks: `python dst.py lint <MOD_DIR> --strict --json` & `python dst.py assets <MOD_DIR> --json`
- Pure-client Lua 5.1 behavior test: `python dst.py client-test <MOD_DIR> --locale zh --json`
- Live Steam-client acceptance preflight: `python dst.py client-live <MOD_DIR> --dry-run --json` (a live run opens Steam and DST)
- Isolated dedicated-server smoke probes: `python dst.py test <MOD_DIR> --smoke --json`
- Multi-mod conflict radar & crash doctor: `python dst.py radar --mods <M1> <M2> --json` & `python dst.py doctor --json`
- Stage & dry-run Steam Workshop upload: `python dst.py publish <MOD_DIR> --dry-run --json`
- Optional native x64 PE64 inspect/build/verify: `python dst.py native doctor --json`
- Local Web Studio & offline benchmark: `python dst.py studio` & `python dst.py bench --mock --markdown`

Core rules: keep vanilla files read-only; verify APIs against the local source graph; preserve client/server separation; edit generated `TODO_EDIT_HERE` slots; create only original content using legitimate Mod APIs; never trigger live Workshop uploads or touch game binaries without explicit user approval. Report `PASS`, `FAIL`, or `UNKNOWN` strictly from actual execution.
