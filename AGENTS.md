# DST Mod Studio — Universal AI Agent Entrypoint

This repository provides a self-contained, zero-dependency Python toolchain and 10 domain skills for **Don't Starve Together (DST)** mod development, compatible with any AI coding workbench (Codex, Claude Code, Antigravity, Cursor, Windsurf, Cline, or general LLM chats).

## Core Operating Rules
1. **Vanilla Read-Only, Source-Verified**: Never modify the game's installation directory or `data/databundles/scripts.zip`. Always verify API contracts, component methods, replicas, RPCs, and event names via `scripts/dst_graph.py` before writing Lua code.
2. **Strict Side Separation**: Explicitly distinguish Master Server (`TheWorld.ismastersim`), Remote Client, Dedicated Server, Cave Shards, WorldGen, and Frontend environments.
3. **On-Demand Skill Loading**: Consult `SKILL-CATALOG.md` and read only the 1–2 relevant `skills/<skill>/SKILL.md` files (and their `references/` only when needed). Never bulk-load all skills.
4. **Evidence-Based Verification**: Before reporting a mod task complete, run `scripts/dst_lint.py` (syntax + declaration + multiplayer sync audit). Run `scripts/dst_asset_audit.py` for art/SCML changes, and `scripts/dst_test_runner.py` when a local DST Dedicated Server is available.
5. **Compliance Boundary**: Only build original mod-owned content and legitimate Mod API extensions. Never forge official skin entitlements, tamper with restricted vanilla skin builds, or bypass official server ownership checks.
