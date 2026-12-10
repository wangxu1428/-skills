# DST Mod Studio — Fast Routing & Skill Catalog

> **Weak-Model Budget Rule**: Pick **1 playbook** below first. Only open `WEAK_MODEL_GUARDRAILS.md` or **1–2** deep `skills/<name>/SKILL.md` files when an API contract is uncertain.

## 1. Quick Task -> Playbook -> Command Routing Tree

| Task / Goal | Playbook (Read First) | Primary Command | Deep Skill (On-Demand) |
|---|---|---|---|
| Tweak vanilla numbers / multipliers | `playbooks/01-tweak-numbers.md` | `python scripts/dst_scaffold.py --spec <spec.json> --template tweak --out <MOD_DIR> --json` | `skills/dst-gameplay-survival` |
| Create custom weapon | `playbooks/02-custom-weapon.md` | `python scripts/dst_scaffold.py --spec <spec.json> --template weapon --out <MOD_DIR> --json` | `skills/dst-behavior-combat` |
| Create crockpot food | `playbooks/03-custom-food.md` | `python scripts/dst_scaffold.py --spec <spec.json> --template food --out <MOD_DIR> --json` | `skills/dst-gameplay-survival` |
| Create chest / workstation structure | `playbooks/04-structure-container.md` | `python scripts/dst_scaffold.py --spec <spec.json> --template structure --out <MOD_DIR> --json` | `skills/dst-gameplay-survival` |
| Create armor / wearable equipment | `playbooks/05-armor-equipment.md` | `python scripts/dst_scaffold.py --spec <spec.json> --template armor --out <MOD_DIR> --json` | `skills/dst-gameplay-survival` |
| Create timed buff / skill | `playbooks/06-buff-skill.md` | `python scripts/dst_scaffold.py --spec <spec.json> --template buff --out <MOD_DIR> --json` | `skills/dst-gameplay-survival` |
| Create original playable character | `playbooks/07-original-character.md` | `python scripts/dst_scaffold.py --spec <spec.json> --template character --out <MOD_DIR> --json` | `skills/dst-character-design` |
| Diagnose & fix crash / log error | `playbooks/08-fix-crash-with-doctor.md` | `python scripts/dst_doctor.py --mod-dir <MOD_DIR> --json` | `skills/dst-qa-verification` |
| Compose modular capability bricks (25 bricks) | `WEAK_MODEL_GUARDRAILS.md` | `python dst.py plan "<idea>" --json` -> `python dst.py add <MOD_DIR> <brick_id>... --json` | `skills/dst-mod-architecture` |
| Build overhaul content pack (10+ items/recipes/buffs) | `WEAK_MODEL_GUARDRAILS.md` | `python dst.py pack-content build <pack.json> --out <MOD_DIR> --lint` | `skills/dst-gameplay-survival` |
| Cross-file Event/RPC/Prefab audit & server scenario | `WEAK_MODEL_GUARDRAILS.md` | `python dst.py cross-audit <MOD_DIR> --strict --json` -> `python dst.py scenario <MOD_DIR> --json` | `skills/dst-qa-verification` |
| Batch multi-icon Atlas & `.scml` animation skeletons | `WEAK_MODEL_GUARDRAILS.md` | `python dst.py atlas <DIR> --out-tex ... --out-xml ...` / `python dst.py scml <PNG> ...` | `skills/dst-assets-vfx` |
| Build pure-client HUD / hotkey / camera mod | `WEAK_MODEL_GUARDRAILS.md` | `python dst.py create --template client_hud --mod-id <id> --out <MOD_DIR>` -> `python dst.py client-test <MOD_DIR> --json` | `skills/dst-world-ui` |
| Pack icons, verify assets & Workshop dry-run | `WEAK_MODEL_GUARDRAILS.md` | `python dst.py tex pack <in.png> <out.tex>` -> `python dst.py publish <MOD_DIR> --dry-run --json` | `skills/dst-assets-vfx` |
| Multi-mod conflict scan / native x64 hybrid | `WEAK_MODEL_GUARDRAILS.md` | `python dst.py radar --json` / `python dst.py native doctor --json` | `skills/dst-qa-verification` |
| Zero-code interactive mod wizard | `WEAK_MODEL_GUARDRAILS.md` | `python scripts/dst_wizard.py` | `skills/dst-mod-architecture` |
| Check DST install / `scripts.zip` | `WEAK_MODEL_GUARDRAILS.md` | `python scripts/dst_locator.py --json` | `skills/dst-source-graph` |
| Verify vanilla API / prefab / component | `WEAK_MODEL_GUARDRAILS.md` | `python dst.py graph search "<symbol>" --json` | `skills/dst-source-graph` |
| Static lint / asset / server verification | `WEAK_MODEL_GUARDRAILS.md` | `python dst.py lint <MOD_DIR> --strict --json` | `skills/dst-qa-verification` |
| Cross-version game update API diff | `skills/dst-source-graph/SKILL.md` | `python scripts/dst_snapshot.py diff <old.json> <new.json> --mod-dir <MOD_DIR> --json` | `skills/dst-source-graph` |

## 2. Full Domain Skill Index (Load Only 1–2 On Demand)

| Skill Directory | Domain Focus | Primary Script(s) |
|---|---|---|
| `skills/dst-source-graph` | Read-only `scripts.zip` indexing, call-chain tracing, cross-version API diff | `dst_locator.py`, `dst_graph.py`, `dst_snapshot.py` |
| `skills/dst-mod-architecture` | `modinfo`/`modmain`, Lua 5.1/`GLOBAL`/`__STRICT`, PostInit hooks, Workshop release | `dst_scaffold.py`, `dst_wizard.py`, `dst_lint.py` |
| `skills/dst-entity-systems` | Prefab construction, `SetPristine()`, Component/Replica, lifecycle, save/load migration | `dst_graph.py`, `dst_lint.py` |
| `skills/dst-networking-shards` | `net_*` vars, Replica sync, Client/Server/Shard RPCs, cave shard migration | `dst_graph.py`, `dst_lint.py` |
| `skills/dst-behavior-combat` | `Action`/`ComponentAction`, StateGraph, Brain BT, weapons/projectiles, bosses | `dst_graph.py`, `dst_lint.py` |
| `skills/dst-gameplay-survival` | Inventory/containers, `AddRecipe2`, `AddCookerRecipe`, deploy/placers, buffs, farming, boats | `dst_scaffold.py`, `dst_graph.py` |
| `skills/dst-character-design` | Original characters, skilltrees, compliant mod-owned variants, localization/speech | `dst_scaffold.py`, `dst_graph.py`, `dst_asset_audit.py` |
| `skills/dst-world-ui` | WorldGen (TaskSet/Task/Room), static layouts, tiles/minimap, HUD/widgets, frontend | `dst_graph.py` |
| `skills/dst-assets-vfx` | Anim/Build/Atlas, character PNG parts, SCML audit, textures, FX/VFX, audio, shaders | `dst_asset_audit.py` |
| `skills/dst-qa-verification` | Lua 5.1 & sync lint, first-error log diagnosis, headless server regression, profiling | `dst_lint.py`, `dst_doctor.py`, `dst_test_runner.py` |
