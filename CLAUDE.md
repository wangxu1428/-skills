# DST Mod Studio — Claude Code Entrypoint

Unified commands (run from the repository root): `python dst.py <create|lint|doctor|radar|test|pack|studio|bench> [options]`.

Read `AGENTS.md` for global operating rules and `SKILL-CATALOG.md` to route work to the smallest relevant skill under `skills/<skill>/SKILL.md`.

Examples:
- Create from a spec: `python dst.py create --spec <spec.json> --out <MOD_DIR>`
- Strict static checks: `python dst.py lint <MOD_DIR> --strict --json`
- Diagnose logs: `python dst.py doctor --json`
- Scan several mods: `python dst.py radar --mods <MOD_DIR_1> <MOD_DIR_2> --json`
- Run isolated dedicated-server smoke probes: `python dst.py test <MOD_DIR> --smoke --json`
- Package for sharing: `python dst.py pack <MOD_DIR> --json`
- Open local Web Studio: `python dst.py studio`
- Run offline benchmark: `python dst.py bench --mock --markdown`

Core rules: keep vanilla files read-only; verify APIs against the local source graph; preserve client/server separation; edit generated `TODO_EDIT_HERE` slots; create only original content using legitimate Mod APIs. Report `PASS`, `FAIL`, or `UNKNOWN` from actual execution.
