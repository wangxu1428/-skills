#!/usr/bin/env python3
"""Zero-process static fuse and tiered transaction verification gate for DST Mod Studio."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time
from typing import Any, Sequence

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import dst_asset_audit
import dst_autofix
import dst_client_live
import dst_cross_audit
import dst_envelope
import dst_lint
import dst_scenario_runner
import dst_spec_compiler

PROFILES = ("fast", "static", "server", "client_live")


def _extract_issues(report: dict[str, Any]) -> list[dict[str, Any]]:
    rows = report.get("issues", report.get("findings", []))
    out: list[dict[str, Any]] = []
    for row in rows:
        if isinstance(row, dict):
            out.append({
                "code": str(row.get("code", "AUDIT_ISSUE")),
                "severity": str(row.get("severity", "error")),
                "file": str(row.get("file", "")),
                "line": int(row.get("line", 1) or 1),
                "message": str(row.get("message", "audit issue"))[:200],
            })
    return out


def _finalize(
    tool: str, status: str, code: str, summary: str, mod_dir: Path,
    *, run_store: dst_envelope.RunStore | None, run_id: str,
    findings: list[dict[str, Any]], artifacts: dict[str, Any],
    raw_log_bytes: int, headless_boots: int, client_boots: int,
    static_ms: int, server_ms: int, client_ms: int, started: float,
    applied_codes: list[str], cache_hit: bool = False,
) -> dict[str, Any]:
    total_ms = int((time.monotonic() - started) * 1000)
    revision = dst_envelope.compute_workspace_revision(mod_dir) if mod_dir.is_dir() else None
    metrics = {
        "raw_log_bytes": int(raw_log_bytes),
        "envelope_bytes": 0,
        "compression_ratio": 0.0,
        "headless_server_boots": int(headless_boots),
        "gui_client_boots": int(client_boots),
        "wall_time_ms": {
            "static_ms": int(static_ms), "server_ms": int(server_ms),
            "client_live_ms": int(client_ms), "total_ms": total_ms,
        },
        "autofix_applied_codes": sorted(set(applied_codes)),
    }
    env = dst_envelope.make_envelope(
        tool=tool, status=status, code=code, summary=summary, workspace=mod_dir,
        revision=revision, run_id=run_id, cache_hit=cache_hit,
        applied_fixes=metrics["autofix_applied_codes"], findings=findings,
        max_findings=10, artifacts=artifacts, metrics=metrics,
    )
    env_bytes = len(json.dumps(env, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    env["metrics"]["envelope_bytes"] = env_bytes
    env["metrics"]["compression_ratio"] = round(raw_log_bytes / max(1, env_bytes), 2) if raw_log_bytes else 0.0
    if run_store is not None:
        run_store.save_envelope(run_id, env)
        run_store.save_telemetry(run_id, env["metrics"])
    return env


def run_verify_gate(
    mod_dir: str | Path, *, verify_profile: str = "static", game_home: str | Path | None = None,
    scenario_path: str | Path | None = None, run_autofix: bool = True,
    timeout: float = 90.0, skip_server: bool = False, runs_root: str | Path | None = None,
    tool_name: str = "dst_verify_gate",
) -> dict[str, Any]:
    started = time.monotonic()
    root = Path(mod_dir).expanduser().resolve()
    store = dst_envelope.RunStore(root, runs_root=runs_root) if root.is_dir() else None
    run_id = store.create_run_id() if store else "gate_missing"
    if verify_profile not in PROFILES:
        return _finalize(
            tool_name, "FAIL", "INVALID_PROFILE", f"Unknown verify_profile: {verify_profile}", root,
            run_store=store, run_id=run_id,
            findings=[{"code": "INVALID_PROFILE", "severity": "error", "file": "", "line": 1, "message": f"Choose one of {PROFILES}"}],
            artifacts={}, raw_log_bytes=0, headless_boots=0, client_boots=0,
            static_ms=0, server_ms=0, client_ms=0, started=started, applied_codes=[],
        )
    if not root.is_dir():
        return _finalize(
            tool_name, "FAIL", "ENV_MISSING", "Mod directory does not exist.", root,
            run_store=None, run_id=run_id,
            findings=[{"code": "ENV_MISSING", "severity": "error", "file": str(root), "line": 1, "message": "mod_dir not found"}],
            artifacts={}, raw_log_bytes=0, headless_boots=0, client_boots=0,
            static_ms=0, server_ms=0, client_ms=0, started=started, applied_codes=[],
        )

    t_static = time.monotonic()
    applied: list[str] = []
    if run_autofix:
        af = dst_autofix.run_autofix(root, rules=("AF01_UTF8_BOM_STRIP", "AF02_DETERMINISTIC_FORMAT_CLEAN", "AF03_REBUILD_GENERATED_MANIFEST"))
        applied = list(af.get("metrics", {}).get("autofix_applied_codes", []))
    lint_rep = dst_lint.lint_target(root, strict=True, game_home=game_home)
    cross_rep = dst_cross_audit.audit_mod(root)
    asset_rep = dst_asset_audit.audit_mod_assets(root)
    static_ms = int((time.monotonic() - t_static) * 1000)

    raw_bytes = sum(len(json.dumps(r, ensure_ascii=False, default=str).encode("utf-8")) for r in (lint_rep, cross_rep, asset_rep))
    findings = _extract_issues(lint_rep) + _extract_issues(cross_rep) + _extract_issues(asset_rep)
    artifacts: dict[str, Any] = {
        "static_counts": {
            "lint": lint_rep.get("counts", {}),
            "cross_audit": cross_rep.get("counts", {}),
            "asset_audit": asset_rep.get("counts", {}),
        }
    }
    if store is not None:
        artifacts["evidence_static"] = Path(store.save_evidence(run_id, "static_gate", {"lint": lint_rep, "cross_audit": cross_rep, "asset_audit": asset_rep})).name

    static_failed = any(
        bool(r.get("error") or r.get("counts", {}).get("error", 0)) for r in (lint_rep, cross_rep, asset_rep)
    )
    if static_failed:
        return _finalize(
            tool_name, "FAIL", "STATIC_FUSE_TRIPPED", "Static gate failed; fused before launching any game process.",
            root, run_store=store, run_id=run_id, findings=findings, artifacts=artifacts,
            raw_log_bytes=raw_bytes, headless_boots=0, client_boots=0,
            static_ms=static_ms, server_ms=0, client_ms=0, started=started, applied_codes=applied,
        )
    if verify_profile in ("fast", "static"):
        return _finalize(
            tool_name, "PASS", "STATIC_PASS", "All static, cross-file, and asset gates passed (0 server boots).",
            root, run_store=store, run_id=run_id, findings=findings, artifacts=artifacts,
            raw_log_bytes=raw_bytes, headless_boots=0, client_boots=0,
            static_ms=static_ms, server_ms=0, client_ms=0, started=started, applied_codes=applied,
        )

    headless_boots, client_boots, server_ms, client_ms = 0, 0, 0, 0
    if verify_profile == "server" or (verify_profile == "client_live" and not skip_server):
        scen_file = Path(scenario_path) if scenario_path else (root / "tests" / "server_scenario.lua")
        scen_arg = scen_file if scen_file.is_file() else None
        t_srv = time.monotonic()
        srv = dst_scenario_runner.run_scenario(root, scen_arg, game_home=game_home, timeout=timeout, with_smoke=True)
        server_ms = int((time.monotonic() - t_srv) * 1000)
        headless_boots += int(srv.get("processes", {}).get("headless_server", 0))
        raw_bytes += len(json.dumps(srv, ensure_ascii=False, default=str).encode("utf-8"))
        if store is not None:
            artifacts["evidence_server"] = Path(store.save_evidence(run_id, "server_gate", srv)).name
        artifacts["server"] = {"status": srv.get("status"), "ok": bool(srv.get("ok")), "smoke": srv.get("smoke", {})}
        if not srv.get("ok"):
            err = srv.get("first_lua_error") or {}
            findings.append({
                "code": "SERVER_SCENARIO_FAIL" if srv.get("status") == "FAIL" else "SERVER_UNKNOWN",
                "severity": "error" if srv.get("status") == "FAIL" else "warning",
                "file": str(err.get("file", "")), "line": int(err.get("line", 1) or 1),
                "message": str(err.get("headline") or srv.get("error") or f"Server scenario status: {srv.get('status')}")[:200],
            })
            return _finalize(
                tool_name, str(srv.get("status", "FAIL")), "SERVER_GATE_FAILED",
                f"Merged server smoke+scenario ended with {srv.get('status')}.",
                root, run_store=store, run_id=run_id, findings=findings, artifacts=artifacts,
                raw_log_bytes=raw_bytes, headless_boots=headless_boots, client_boots=client_boots,
                static_ms=static_ms, server_ms=server_ms, client_ms=0, started=started, applied_codes=applied,
            )

    if verify_profile == "client_live":
        t_cli = time.monotonic()
        cli = dst_client_live.run_client_live(root, game_home=game_home)
        client_ms = int((time.monotonic() - t_cli) * 1000)
        procs = cli.get("processes", {}) if isinstance(cli, dict) else {}
        headless_boots += int(procs.get("headless_server", 0))
        client_boots += int(procs.get("steam_client", 0))
        raw_bytes += len(json.dumps(cli, ensure_ascii=False, default=str).encode("utf-8"))
        if store is not None:
            artifacts["evidence_client_live"] = Path(store.save_evidence(run_id, "client_live_gate", cli)).name
        artifacts["client_live"] = {"status": cli.get("status"), "ok": bool(cli.get("ok"))}
        if not cli.get("ok"):
            findings.append({
                "code": "CLIENT_LIVE_FAIL" if cli.get("status") == "FAIL" else "CLIENT_LIVE_UNKNOWN",
                "severity": "error" if cli.get("status") == "FAIL" else "warning",
                "file": "", "line": 1, "message": str(cli.get("error") or cli.get("reason") or cli.get("status"))[:200],
            })
            return _finalize(
                tool_name, str(cli.get("status", "UNKNOWN")), "CLIENT_LIVE_GATE_FAILED",
                f"Client live gate ended with {cli.get('status')}.",
                root, run_store=store, run_id=run_id, findings=findings, artifacts=artifacts,
                raw_log_bytes=raw_bytes, headless_boots=headless_boots, client_boots=client_boots,
                static_ms=static_ms, server_ms=server_ms, client_ms=client_ms, started=started, applied_codes=applied,
            )

    return _finalize(
        tool_name, "PASS", "VERIFY_GATE_PASS", f"Verification profile '{verify_profile}' passed.",
        root, run_store=store, run_id=run_id, findings=findings, artifacts=artifacts,
        raw_log_bytes=raw_bytes, headless_boots=headless_boots, client_boots=client_boots,
        static_ms=static_ms, server_ms=server_ms, client_ms=client_ms, started=started, applied_codes=applied,
    )


def run_transact(
    spec_or_path: str | Path | dict[str, Any], out_dir: str | Path, *,
    verify_profile: str = "static", base_revision: str | None = None, op_id: str | None = None,
    game_home: str | Path | None = None, scenario_path: str | Path | None = None,
    run_autofix: bool = True, timeout: float = 90.0, skip_server: bool = False,
    dry_run: bool = False, runs_root: str | Path | None = None,
) -> dict[str, Any]:
    out = Path(out_dir).expanduser().resolve()
    store = dst_envelope.RunStore(out, runs_root=runs_root) if (op_id or runs_root) else None
    if op_id and store is not None:
        cur_rev = dst_envelope.compute_workspace_revision(out) if out.is_dir() else "sha256:empty"
        state, existing = store.claim_or_replay_idempotency(op_id, cur_rev, base_revision=base_revision)
        if state == "REPLAY" and isinstance(existing, dict):
            replayed = dict(existing)
            replayed["cache_hit"] = True
            return replayed
        if state == "REVISION_MISMATCH":
            return dst_envelope.make_envelope(
                tool="dst_transact", status="FAIL", code="REVISION_MISMATCH",
                summary="Workspace revision does not match base_revision.",
                workspace=out, revision=cur_rev,
                findings=[{"code": "REVISION_MISMATCH", "severity": "error", "file": str(out), "line": 1, "message": "base_revision mismatch"}],
                metrics={"headless_server_boots": 0, "gui_client_boots": 0},
            )

    compiled = dst_spec_compiler.compile_spec(
        spec_or_path, out, base_revision=base_revision, op_id=op_id,
        game_home=game_home, run_autofix=run_autofix, dry_run=dry_run,
    )
    if compiled.get("status") == "FAIL" or dry_run or verify_profile in ("fast", "static"):
        if op_id and store is not None:
            store.record_idempotency(op_id, compiled)
        return compiled

    gated = run_verify_gate(
        out, verify_profile=verify_profile, game_home=game_home, scenario_path=scenario_path,
        run_autofix=False, timeout=timeout, skip_server=skip_server, runs_root=runs_root,
        tool_name="dst_transact",
    )
    gated["metrics"]["wall_time_ms"]["static_ms"] += int(compiled.get("metrics", {}).get("wall_time_ms", {}).get("static_ms", 0))
    if compiled.get("status") == "NEEDS_REVIEW" and gated.get("status") == "PASS":
        gated["status"] = "NEEDS_REVIEW"
        gated["code"] = "ESCAPE_MODULE_REVIEW"
    if op_id and store is not None:
        store.record_idempotency(op_id, gated)
    return gated


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DST Mod Studio transaction & tiered verification gate")
    sub = parser.add_subparsers(dest="mode", required=True)
    p_tr = sub.add_parser("transact", help="Compile spec with static fuse and run tiered verification")
    p_tr.add_argument("spec", help="Path to spec JSON/YAML")
    p_tr.add_argument("--out", required=True, help="Target mod directory")
    p_tr.add_argument("--verify-profile", choices=PROFILES, default="static")
    p_tr.add_argument("--base-revision", default=None)
    p_tr.add_argument("--op-id", default=None)
    p_tr.add_argument("--game-home", default=None)
    p_tr.add_argument("--scenario", default=None)
    p_tr.add_argument("--timeout", type=float, default=90.0)
    p_tr.add_argument("--skip-server", action="store_true")
    p_tr.add_argument("--no-autofix", action="store_true")
    p_tr.add_argument("--dry-run", action="store_true")
    p_tr.add_argument("--json", action="store_true")

    p_vg = sub.add_parser("verify-gate", help="Run zero-process static fuse and tiered verification on an existing mod")
    p_vg.add_argument("mod_dir", help="Target mod directory")
    p_vg.add_argument("--verify-profile", choices=PROFILES, default="static")
    p_vg.add_argument("--game-home", default=None)
    p_vg.add_argument("--scenario", default=None)
    p_vg.add_argument("--timeout", type=float, default=90.0)
    p_vg.add_argument("--skip-server", action="store_true")
    p_vg.add_argument("--no-autofix", action="store_true")
    p_vg.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)
    if args.mode == "transact":
        res = run_transact(
            args.spec, args.out, verify_profile=args.verify_profile, base_revision=args.base_revision,
            op_id=args.op_id, game_home=args.game_home, scenario_path=args.scenario,
            run_autofix=not args.no_autofix, timeout=args.timeout, skip_server=args.skip_server,
            dry_run=args.dry_run,
        )
    else:
        res = run_verify_gate(
            args.mod_dir, verify_profile=args.verify_profile, game_home=args.game_home,
            scenario_path=args.scenario, run_autofix=not args.no_autofix,
            timeout=args.timeout, skip_server=args.skip_server,
        )
    print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else f"{res['status']} [{res['code']}]: {res['summary']}")
    return 0 if res.get("status") in ("PASS", "NEEDS_REVIEW") else 1


if __name__ == "__main__":
    raise SystemExit(main())
