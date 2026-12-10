# DST Mod Studio — Wave 1.5 Real Local Baseline Report

- **Generated At**: `2026-12-10T20:06:37+08:00`
- **Baseline Anchor**: `v4.2.0` (`commit 57751df`) + Wave 1 / Wave 1.5 workspace hardening
- **Machine-Readable Artifact**: `runs/wave1_5_baseline.json`
- **Telemetry Archive**: `runs/wave1_5_telemetry/run_*/telemetry.json`
- **Policy**: Measured local runtime numbers and unmeasured LLM metrics are strictly separated. Zero token counts are estimated or fabricated.

---

## 1. Static & Asset Failure Envelope Compression (`MEASURED`)

Three synthetic failure fixtures were executed against `dst_lint.py --strict`, `dst_cross_audit.py --strict`, and `dst_asset_audit.py`, comparing the combined raw JSON diagnostic payload bytes against the truncated canonical `dst_envelope` (`max_findings=10`, evidence offloaded to `RunStore.save_evidence`).

| Fixture ID | Failure Category | Findings (Returned / Total) | Raw Log Bytes | Envelope Bytes | Compression Ratio | Wall Time (ms) | Run ID |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | :--- |
| `fixture_1_global_mastersim` | Strict `GLOBAL` + `ismastersim` + semantic review errors | 10 / 25 | 11,893 | 5,308 | **2.24x** | 343 | `run_20261210_200444_a8f304` |
| `fixture_2_cross_audit` | Unregistered prefabs & missing recipe/atlas references | 10 / 17 | 7,818 | 4,311 | **1.81x** | 327 | `run_20261210_200444_2f461f` |
| `fixture_3_asset_atlas` | Missing assets, broken atlas XML, malformed SCML | 10 / 24 | 10,003 | 3,356 | **2.98x** | 312 | `run_20261210_200445_bf9276` |
| **Aggregate (3 fixtures)** | **Combined Static / Cross / Asset Gate** | **30 / 66** | **29,714** | **12,975** | **2.29x** | **982** | — |

---

## 2. Local Headless Dedicated Server: Split vs Merged (`MEASURED`)

- **Server Binary**: `D:\steam\steamapps\common\Don't Starve Together\bin64\dontstarve_dedicated_server_nullrenderer_x64.exe` (discovered via `dst_locator`)
- **Benchmark Mod**: `C:\Users\Administrator\.gemini\antigravity\scratch\studio-pro-overhaul` (17 prefabs, custom crafting station, container, Buff HUD, `tests/server_scenario.lua`)
- **Post-Run Residue Check**: `leftover_temp_mods = []` (0 `__dst_qa_*` folders in game `mods/`)

| Execution Path | `headless_server_boots` | `gui_client_boots` | Outcome | Wall Time (ms) | Raw Report Bytes | Envelope Bytes | Compression Ratio |
| :--- | ---: | ---: | :--- | ---: | ---: | ---: | ---: |
| **Old Split Path** (`dst_test_runner --smoke` + `dst_scenario_runner` without smoke) | **2** | 0 | `smoke`: `FAIL` (29,968 ms) + `scenario`: `PASS` (39,014 ms) | **68,982** (68.98 s) | 11,907 | — | — |
| **New Merged Path** (`dst_scenario_runner --with-smoke`) | **1** | 0 | `PASS` (`smoke_prefabs_ok = 17`, scenario `PASS`) | **42,875** (42.88 s) | 7,576 | 726 | **10.44x** |
| **Delta (Merged vs Split)** | **-1 boot (-50.0%)** | 0 | Single-boot dual-phase probe verified | **-26,107 ms (-37.85%)** | — | — | — |

> **Verified Root Cause of Old Standalone `--smoke` Discrepancy (Step 0 Audit)**: Re-running `python scripts/dst_test_runner.py studio-pro-overhaul --smoke --timeout 90 --json` confirmed the exact failure was `SpawnPrefab returned no valid entity: astral_overhaul_pack_items` (`elapsed_sec = 28.38`, `timed_out = false`). `scripts/prefabs/astral_overhaul_pack_items.lua` is a multi-prefab bundle file returning 14 individual prefabs rather than a prefab literally named `astral_overhaul_pack_items`. Legacy `dst_test_runner._discover_mod_prefabs` naively spawned raw `PrefabFiles` filename stems, whereas `dst_scenario_runner._discover_mod_prefabs` resolves real prefab IDs from `content_pack.json` and `Prefab(...)` declarations and verified all 17/17 prefabs (`PASS`, 0 Lua errors, 0 residue). No real bug was missed by `--with-smoke`.

---

## 3. Multi-Turn LLM Token Baseline (`PENDING_LLM_EVAL`)

| Benchmark Slot | Status | Measured Input/Output Tokens | Measured Turns | Notes |
| :--- | :--- | :--- | :--- | :--- |
| End-to-end 15-Item + Crafting Station + Container + Networked Buff HUD Mod | **`PENDING_LLM_EVAL`** | `null` (not measured) | `null` (not measured) | Strictly deferred until Wave 2 completion so v4.2/Wave 1.5 and Wave 2 are evaluated on the identical fixed spec below under live API metering. |

---

## Appendix A: Fixed Benchmark Specification (`dst-studio-15item-station-container-buffhud-v1`)

All future Wave 2 vs Wave 1.5 end-to-end LLM efficiency evaluations MUST run against this exact fixed prompt and acceptance rubric without modifying constraints:

1. **Mod Scope (Mandatory Deliverables)**:
   - **15 original items**: 12 craftable items/consumables/equipment + 3 progression/material items, each with distinct `STRINGS.NAMES`, `STRINGS.RECIPE_DESC`, `STRINGS.CHARACTERS.GENERIC.DESCRIBE`, and valid custom inventory icon atlas (`images/*.xml` + `*.tex` registered with `GLOBAL.resolvefilepath`).
   - **1 custom Crafting Station**: deployable structure (`MakePlacer` + `prototyper` + `workable`) unlocking a dedicated custom tech tier / station filter.
   - **1 custom Container / Equip Box**: `container` widget (`containers.params`) with server-side persistence (`OnSave` / `OnLoad`) and valid DST animation bank/build (no missing `anim/backpack.zip` crash).
   - **1 Networked Buff + Client HUD Widget**: server `debuffable` buff synchronized via `net_ushortint` / `net_float` replica netvars to a non-overlapping client `PlayerHud` badge showing live countdown text.
   - **1 Custom Server Scenario Script (`tests/server_scenario.lua`)**: spawns all custom prefabs, tests station prototyping, container put/take, and buff apply/sync/expire assertions.

2. **Mandatory Automated Pass Gates (All Must Pass)**:
   - `dst.py lint --strict` -> `0` errors
   - `dst.py cross-audit --strict` -> `0` errors
   - `dst.py assets` -> `0` errors
   - `dst.py scenario --with-smoke` -> `PASS` (1 headless server boot, 0 Lua errors, all prefabs spawned + scenario pass marker)
   - `dst.py client-live` -> `PASS` (0 white boxes, 0 missing anims, 0 HUD overlap verified on GPU screenshot)

3. **Required Telemetry Fields for Same-Problem Comparison**:
   - `total_input_tokens`, `total_cached_input_tokens`, `total_output_tokens`, `total_turns`
   - `raw_log_bytes`, `envelope_bytes`, `compression_ratio`
   - `headless_server_boots`, `gui_client_boots`
   - `wall_time_ms` (`static_ms`, `server_ms`, `client_live_ms`, `total_ms`)
   - `autofix_applied_codes`
   - `zero_leftovers_verified` (`true` / `false`)
