# DST Mod Studio — Universal AI Agent Entrypoint

Self-contained, zero-dependency Python toolchain, fill-in-the-blank playbooks, and 10 domain skills for **Don't Starve Together (DST)** mod development (works with any LLM, including 7B/small/free models).

## Weak-Model Fast Routing (Target <= 1500 tokens on turn 1)
1. **Pick 1 Playbook** from `SKILL-CATALOG.md` -> open only that single `playbooks/0X-*.md` file.
2. **Generate, Don't Freehand**: Run `python scripts/dst_scaffold.py --spec <spec.json> --out <MOD_DIR> --json` (or `python scripts/dst_wizard.py` for interactive setup). For crashes, run `python scripts/dst_doctor.py --mod-dir <MOD_DIR> --json`.
3. **Edit Slots Only**: Modify only `TODO_EDIT_HERE` slots; check `WEAK_MODEL_GUARDRAILS.md` before writing any Lua API.
4. **Verify & Report Honestly**: Run `python scripts/dst_lint.py <MOD_DIR> --strict --json` (max 3 fix rounds). Add `dst_asset_audit.py` for art/SCML and `dst_test_runner.py` when a local Dedicated Server exists. Report `PASS` / `FAIL` / `UNKNOWN` strictly by real execution.

## Core Operating Rules
1. **Vanilla Read-Only, Source-Verified**: Never modify the game install or `scripts.zip`. Verify APIs/components/prefabs via `scripts/dst_graph.py` (locate paths via `scripts/dst_locator.py`; track game updates via `scripts/dst_snapshot.py`).
2. **Strict Side Separation**: Separate shared init -> `SetPristine()` -> `if not TheWorld.ismastersim then return inst end` -> server components. Keep recipes, container layouts, and `AddReplicableComponent` on both sides.
3. **On-Demand Skill Loading**: Read only 1–2 `skills/<skill>/SKILL.md` files (and `references/` only when an API contract is still unclear). Never bulk-load all skills.
4. **Compliance Boundary**: Build only original mod-owned content and legitimate Mod API extensions. Never forge official skin entitlements, tamper with restricted vanilla skin builds, or bypass ownership checks.
