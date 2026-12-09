# DST Mod Studio — Skill Routing Catalog

Load only the **1–2 skills** directly required by the current task. Read `references/` and `assets/` on demand.

| Skill Directory | Domain Focus | Covers Topics | Primary Engine(s) |
| :--- | :--- | :--- | :--- |
| `skills/dst-source-graph` | Vanilla Source Graph & API Diff | `scripts.zip` read-only indexing, call-chain tracing, cross-version update impact | `dst_graph.py`, `dst_snapshot.py` |
| `skills/dst-mod-architecture` | Mod Scaffolding, Runtime & Release | `modinfo`/`modmain`, Lua 5.1/`GLOBAL`/`__STRICT`, PostInit hooking, mod compat, Workshop release | `dst_lint.py` |
| `skills/dst-entity-systems` | Prefabs, Components & Persistence | Prefab construction, `pristine()`, Component/Replica pairing, events/tasks lifecycle, save/load migration | `dst_graph.py`, `dst_lint.py` |
| `skills/dst-networking-shards` | Multiplayer Sync & Cave Shards | `net_*` variables, Replica sync, Client/Server/Shard RPCs, cave portals & shard migration | `dst_graph.py`, `dst_lint.py` |
| `skills/dst-behavior-combat` | Actions, SG, Brain & Combat | `Action`/`ComponentAction`, StateGraph & client prediction, Behaviour Tree Brain, weapons/projectiles, bosses | `dst_graph.py`, `dst_lint.py` |
| `skills/dst-gameplay-survival` | Core Gameplay Systems | Inventory/containers, crafting/recipes, cooking, building/placers, buffs, followers/mounts, farming, weather, ocean/boats | `dst_graph.py` |
| `skills/dst-character-design` | Playable Characters & Cosmetics | Character authoring, skilltrees, mod-owned visual variants/symbol overrides (compliant), localization & speech | `dst_graph.py`, `dst_asset_audit.py` |
| `skills/dst-world-ui` | WorldGen, Maps & UI/Frontend | TaskSet/Task/Room, static layouts/setpieces/retrofitting, tiles/minimap, widgets, HUD/screens, client-only frontend | `dst_graph.py` |
| `skills/dst-assets-vfx` | Art, SCML, Textures, FX & Shaders | Anim/Build/Atlas pipeline, character PNG parts, SCML animation audit, texture style, FX/VFX, audio/camera, shaders | `dst_asset_audit.py` |
| `skills/dst-qa-verification` | Static Lint, Headless Server & Review | Lua 5.1 & sync linting, headless dedicated server regression, first-error log diagnosis, profiling, refactoring review | `dst_lint.py`, `dst_test_runner.py` |
