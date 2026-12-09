# DST Mod Studio — Claude Code Entrypoint

Read `AGENTS.md` for global operating rules and `SKILL-CATALOG.md` to route tasks to the minimal required skill under `skills/<skill>/SKILL.md`.

Quick commands (run from this repo root or via installed path):
- Locate local DST installation: `python scripts/dst_locator.py --json`
- Build/query vanilla SQLite+FTS5 source graph: `python scripts/dst_graph.py build --json`
- Static Lua + multiplayer sync lint: `python scripts/dst_lint.py <MOD_DIR> --json`
- Asset / SCML / Atlas audit: `python scripts/dst_asset_audit.py <MOD_DIR> --json`
- Headless Dedicated Server regression test: `python scripts/dst_test_runner.py <MOD_DIR> --json`
- Cross-version vanilla API snapshot & diff: `python scripts/dst_snapshot.py capture --out snapshot.json`
