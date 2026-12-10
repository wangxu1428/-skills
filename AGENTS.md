# DST Mod Studio — Universal AI Agent Entrypoint

Use the unified 24-command CLI from the repository root:
`python dst.py <create|bricks|add|plan|scan-needs|pack-content|cross-audit|scenario|atlas|scml|client-live|graph|assets|tex|native|lint|client-test|doctor|radar|test|pack|publish|studio|bench> [options]`

Self-contained, zero-dependency Python toolchain, **10 templates**, **25 composable capability bricks**, bulk content-pack compiler, cross-file contract auditor, multi-icon atlas/.scml asset generators, playbooks, and 10 domain skills for **Don't Starve Together (DST)** mod development; works with any LLM, including small models.

## Weak-Model Fast Routing (Target <= 1500 tokens on turn 1)
1. **Plan & compose, don't freehand**: run `python dst.py plan "<idea>" --json` to pick a template and bricks, then `python dst.py create --template <tpl> --mod-id <id> --out <MOD_DIR> --lint` and `python dst.py add <MOD_DIR> <brick_id>... --json`. Or pick 1 Playbook from `SKILL-CATALOG.md` (`playbooks/0X-*.md`).
2. **Edit slots only**: modify `TODO_EDIT_HERE` slots; check `WEAK_MODEL_GUARDRAILS.md` before writing Lua APIs. For crashes, run `python dst.py doctor --mod-dir <MOD_DIR> --json`.
3. **Verify and report honestly**: run `python dst.py lint <MOD_DIR> --strict --json` (max 3 fix rounds) + `python dst.py assets <MOD_DIR> --json`. Run `python dst.py client-test <MOD_DIR> --json` for pure-client mods, `python dst.py test <MOD_DIR> --smoke --json` when a local Dedicated Server exists, and `python dst.py publish <MOD_DIR> --dry-run --json` before Workshop release. Report `PASS`, `FAIL`, or `UNKNOWN` only from real execution.
4. **Visual client acceptance**: use `python dst.py client-live <MOD_DIR> --dry-run --json` to inspect preflight and isolation plan; a live run launches Steam and the DST graphical client.

## Core Operating Rules
1. **Vanilla is read-only and source-verified**: never modify the game install or `scripts.zip`. Verify APIs, components, and prefabs via `python dst.py graph search "<symbol>" --json`; locate files with `scripts/dst_locator.py` and track updates with `scripts/dst_snapshot.py`.
2. **Separate client and server code**: shared initialization -> `SetPristine()` -> `if not TheWorld.ismastersim then return inst end` -> server components. Keep recipes, container layouts, and `AddReplicableComponent` on both sides.
3. **Load skills on demand**: read only 1–2 `skills/<skill>/SKILL.md` files; consult `references/` only when an API contract is unclear. Never bulk-load skills.
4. **Compliance & safety boundary**: create original mod-owned content and use legitimate Mod API extensions only. Never forge official skin entitlements, tamper with restricted vanilla skin builds, or bypass ownership checks. Never run live `publish --confirm-publish` or modify game `bin64/` files without explicit user confirmation.
