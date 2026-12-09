# DST Mod Studio — Universal AI Agent Entrypoint

Use the unified CLI from the repository root: `python dst.py <create|lint|doctor|radar|test|pack|studio|bench> [options]`.

Self-contained, zero-dependency Python toolchain, playbooks, and 10 domain skills for **Don't Starve Together (DST)** mod development; works with any LLM, including small models.

## Weak-Model Fast Routing (Target <= 1500 tokens on turn 1)
1. **Pick 1 Playbook** from `SKILL-CATALOG.md`; open only that `playbooks/0X-*.md` file.
2. **Generate, don't freehand**: use `python dst.py create --spec <spec.json> --out <MOD_DIR>`. For crashes, use `python dst.py doctor --mod-dir <MOD_DIR> --json`.
3. **Edit slots only**: modify `TODO_EDIT_HERE` slots; check `WEAK_MODEL_GUARDRAILS.md` before writing Lua APIs.
4. **Verify and report honestly**: run `python dst.py lint <MOD_DIR> --strict --json` (maximum 3 fix rounds). Use `python dst.py test <MOD_DIR> --smoke --json` when a local Dedicated Server exists. Report `PASS`, `FAIL`, or `UNKNOWN` only from real execution.

## Core Operating Rules
1. **Vanilla is read-only and source-verified**: never modify the game install or `scripts.zip`. Verify APIs, components, and prefabs via `scripts/dst_graph.py`; locate files with `scripts/dst_locator.py` and track updates with `scripts/dst_snapshot.py`.
2. **Separate client and server code**: shared initialization -> `SetPristine()` -> `if not TheWorld.ismastersim then return inst end` -> server components. Keep recipes, container layouts, and `AddReplicableComponent` on both sides.
3. **Load skills on demand**: read only 1–2 `skills/<skill>/SKILL.md` files; consult `references/` only when an API contract is unclear. Never bulk-load skills.
4. **Compliance boundary**: create original mod-owned content and use legitimate Mod API extensions only. Never forge official skin entitlements, tamper with restricted vanilla skin builds, or bypass ownership checks.
