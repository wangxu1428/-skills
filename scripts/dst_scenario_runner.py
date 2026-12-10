#!/usr/bin/env python3
"""Run a mod's custom gameplay scenario inside an isolated headless DST server (stdlib only).

The target mod is never modified: the scenario Lua (default ``tests/server_scenario.lua``)
is embedded into a temporary probe mod that provides a small ``SCENARIO`` helper table and
waits for ``TheWorld`` to be ready. Cluster staging, process-tree cleanup, Lua-error
extraction and log discovery are reused from ``dst_test_runner``; failures are handed to
``dst_doctor`` for diagnosis.

Log protocol (printed by the probe):
    [DST_SCENARIO_STEP] PASS|FAIL <name> <detail>
    [DST_SCENARIO_PASS]
    [DST_SCENARIO_FAIL] <first_error>

CLI: ``python scripts/dst_scenario_runner.py <MOD_DIR> [--scenario <file.lua>]
[--game-home <dir>] [--timeout 60] [--dry-run] [--json]``
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))

import dst_lint  # noqa: E402
import dst_test_runner  # noqa: E402

DEFAULT_SCENARIO_RELPATH = "tests/server_scenario.lua"
SCENARIO_ENTRY_LINE_MARK = "-- >>> scenario body begins on the next line"

_STEP_RE = re.compile(r"\[DST_SCENARIO_STEP\]\s+(PASS|FAIL)\s+(\S+)(?:[ \t]+(.*))?$")
_FAIL_RE = re.compile(r"\[DST_SCENARIO_FAIL\][ \t]*(.*)$")

_PROBE_MODINFO = (
    'name = "DST QA Scenario Probe"\n'
    'description = "Temporary isolated scenario probe"\n'
    'author = "DST QA"\nversion = "1.0.0"\napi_version = 10\n'
    "dst_compatible = true\nall_clients_require_mod = false\nclient_only_mod = false\n"
)

_PROBE_PRELUDE = r"""-- DST QA scenario probe (generated, temporary). Never edits the target mod.
local G = GLOBAL
local print = G.print
local assert, error, ipairs, pairs, next = G.assert, G.error, G.ipairs, G.pairs, G.next
local pcall, xpcall, select = G.pcall, G.xpcall, G.select
local rawget, rawset, rawequal = G.rawget, G.rawset, G.rawequal
local getmetatable, setmetatable = G.getmetatable, G.setmetatable
local tonumber, tostring, type, unpack = G.tonumber, G.tostring, G.type, G.unpack
local math, string, table, coroutine = G.math, G.string, G.table, G.coroutine

local SCENARIO = {}
local step_count = 0
local failed = false
local first_error = nil

local function oneline(value)
    local text = tostring(value)
    text = string.gsub(text, "[\r\n]+", " | ")
    return text
end

local function handler(err)
    return err
end

local function record_failure(name, detail)
    failed = true
    if first_error == nil then
        first_error = tostring(name) .. ": " .. oneline(detail)
    end
end

function SCENARIO.step(name, fn)
    local label = string.gsub(tostring(name), "%s+", "_")
    step_count = step_count + 1
    local ok, err = xpcall(fn, handler)
    if ok then
        print("[DST_SCENARIO_STEP] PASS " .. label)
    else
        record_failure(label, err)
        print("[DST_SCENARIO_STEP] FAIL " .. label .. " " .. oneline(err))
    end
    return ok
end

function SCENARIO.assert(cond, msg)
    if not cond then
        error(msg ~= nil and tostring(msg) or "assertion failed", 2)
    end
    return cond
end

function SCENARIO.assert_eq(actual, expected, msg)
    if actual ~= expected then
        local prefix = msg ~= nil and (tostring(msg) .. ": ") or ""
        error(prefix .. "expected " .. tostring(expected) .. ", got " .. tostring(actual), 2)
    end
end

function SCENARIO.spawn(prefab)
    local inst = G.SpawnPrefab(prefab)
    if inst == nil or inst.IsValid == nil or not inst:IsValid() then
        error("SpawnPrefab returned no valid entity: " .. tostring(prefab), 2)
    end
    return inst
end

function SCENARIO.save_reload(inst)
    if inst == nil or inst.GetSaveRecord == nil then
        error("save_reload needs an entity with GetSaveRecord()", 2)
    end
    local record, references = inst:GetSaveRecord()
    if record == nil then
        error("GetSaveRecord() returned nil for " .. tostring(inst.prefab), 2)
    end
    local spawn_record = rawget(G, "SpawnSaveRecord")
    if spawn_record == nil then
        error("SpawnSaveRecord is unavailable", 2)
    end
    local copy = spawn_record(record, references)
    if copy == nil or copy.IsValid == nil or not copy:IsValid() then
        error("SpawnSaveRecord returned no valid entity for " .. tostring(inst.prefab), 2)
    end
    return copy
end

local function shutdown_server()
    local shutdown = rawget(G, "c_shutdown")
    if shutdown ~= nil then
        pcall(shutdown, false)
    end
end

local function finish()
    if step_count == 0 and not failed then
        record_failure("scenario", "no SCENARIO.step() was executed")
    end
    G.TheWorld:DoTaskInTime(0.3, function()
        if failed then
            print("[DST_SCENARIO_FAIL] " .. oneline(first_error))
        else
            print("[DST_SCENARIO_PASS]")
        end
        shutdown_server()
    end)
end

"""

_PROBE_BODY_OPEN = "local function __dst_scenario_main()\n" + SCENARIO_ENTRY_LINE_MARK + "\n"

_PROBE_EPILOGUE = r"""
end

local scenario_started = false
AddSimPostInit(function()
    if scenario_started then return end
    scenario_started = true
    G.TheWorld:DoTaskInTime(1, function()
        local ok, err = xpcall(__dst_scenario_main, handler)
        if not ok then
            record_failure("scenario", err)
            print("[DST_SCENARIO_STEP] FAIL scenario " .. oneline(err))
        end
        finish()
    end)
end)
"""


# ---------------------------------------------------------------------------
# Probe generation
# ---------------------------------------------------------------------------


def build_probe_lua(scenario_text: str) -> str:
    """Return the full ``modmain.lua`` text that wraps ``scenario_text``."""
    body = scenario_text[1:] if scenario_text.startswith("\ufeff") else scenario_text
    if not body.endswith("\n"):
        body += "\n"
    return _PROBE_PRELUDE + _PROBE_BODY_OPEN + body + _PROBE_EPILOGUE


def create_scenario_probe_mod(tmp_root: Path, scenario_text: str) -> Path:
    probe_dir = tmp_root / "dst_qa_scenario_probe_mod"
    probe_dir.mkdir(parents=True, exist_ok=True)
    (probe_dir / "modinfo.lua").write_text(_PROBE_MODINFO, encoding="utf-8")
    (probe_dir / "modmain.lua").write_text(build_probe_lua(scenario_text), encoding="utf-8")
    return probe_dir


# ---------------------------------------------------------------------------
# Log parsing
# ---------------------------------------------------------------------------


def parse_scenario_log(log_text: str) -> dict[str, Any]:
    """Parse scenario markers. Identical lines (stdout + server_log duplicates) collapse."""
    steps: list[dict[str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    passed_marker = False
    fail_marker: str | None = None
    for line in log_text.splitlines():
        m = _STEP_RE.search(line.rstrip())
        if m:
            item = {"name": m.group(2), "status": m.group(1), "detail": (m.group(3) or "").strip()}
            key = (item["name"], item["status"], item["detail"])
            if key not in seen:
                seen.add(key)
                steps.append(item)
        if "[DST_SCENARIO_PASS]" in line:
            passed_marker = True
        fm = _FAIL_RE.search(line)
        if fm and fail_marker is None:
            fail_marker = fm.group(1).strip() or "scenario failed"
    first_failed = next((s for s in steps if s["status"] == "FAIL"), None)
    first_error = fail_marker
    if first_error is None and first_failed is not None:
        first_error = f"{first_failed['name']}: {first_failed['detail']}".rstrip(": ")
    passed = passed_marker and fail_marker is None and first_failed is None and bool(steps)
    return {
        "passed": passed,
        "steps": steps,
        "pass_marker": passed_marker,
        "fail_marker": fail_marker,
        "failed_step": first_failed["name"] if first_failed else None,
        "first_error": first_error,
    }


def evaluate_status(report: dict[str, Any], *, lua_error: bool, timed_out: bool) -> str:
    if report["fail_marker"] is not None or report["failed_step"] is not None or lua_error:
        return "FAIL"
    if report["passed"] and not timed_out:
        return "PASS"
    return "UNKNOWN"


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------


def _syntax_check(checker: Any, text: str, name: str) -> dict[str, Any]:
    res = checker.check(text, name)
    return {"ok": bool(res.ok), "backend": res.backend, "line": res.line, "error": res.error}


def _doctor_summary(log_text: str, mod_dir: Path) -> dict[str, Any] | None:
    try:
        import dst_doctor  # noqa: WPS433

        report = dst_doctor.analyze(inline_text=log_text, mod_dir=str(mod_dir))
    except Exception as exc:  # doctor must never mask the scenario verdict
        return {"status": "error", "error": str(exc)}
    diagnoses: list[Any] = []
    for analysis in report.get("analyses", []):
        diagnoses.extend(analysis.get("diagnoses", []))
    return {"status": report.get("status"), "diagnoses": diagnoses[:5]}


def _combined_log(stdout_lines: list[str], server_log: Path) -> str:
    parts = list(stdout_lines)
    if server_log.is_file():
        try:
            parts.append(server_log.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            pass
    return "\n".join(parts)


def run_scenario(
    mod_dir: str | Path,
    scenario_path: str | Path | None = None,
    *,
    game_home: str | Path | None = None,
    timeout: float = 60.0,
    dry_run: bool = False,
) -> dict[str, Any]:
    target_mod = Path(mod_dir).resolve()
    if not target_mod.is_dir():
        return {"ok": False, "status": "FAIL", "dry_run": dry_run,
                "error": f"Mod directory does not exist: {target_mod}"}
    if not (target_mod / "modinfo.lua").is_file():
        return {"ok": False, "status": "FAIL", "dry_run": dry_run,
                "error": f"modinfo.lua not found in mod directory: {target_mod}"}
    scenario = Path(scenario_path) if scenario_path else target_mod / DEFAULT_SCENARIO_RELPATH
    if not scenario.is_absolute() and scenario_path:
        scenario = scenario.resolve()
    if not scenario.is_file():
        return {"ok": False, "status": "FAIL", "dry_run": dry_run, "scenario_path": str(scenario),
                "error": f"Scenario file not found: {scenario}"}
    scenario_text = scenario.read_text(encoding="utf-8", errors="replace")

    server_bin, resolved_home, method = dst_test_runner.discover_dedicated_server(game_home=game_home)

    with tempfile.TemporaryDirectory(prefix="dst_qa_scenario_") as tmp_str:
        tmp_root = Path(tmp_str)
        probe_dir = create_scenario_probe_mod(tmp_root, scenario_text)
        wrapped = (probe_dir / "modmain.lua").read_text(encoding="utf-8")

        if dry_run:
            checker = dst_lint.LuaSyntaxChecker()
            wrapped_check = _syntax_check(checker, wrapped, "scenario_probe/modmain.lua")
            body_check = _syntax_check(checker, scenario_text, scenario.name)
            ok = wrapped_check["ok"] and body_check["ok"]
            offset = wrapped.split(SCENARIO_ENTRY_LINE_MARK, 1)[0].count("\n") + 1
            return {
                "ok": ok,
                "status": "DRY_RUN",
                "dry_run": True,
                "mod_dir": str(target_mod),
                "scenario_path": str(scenario),
                "wrapped_lua_lines": wrapped.count("\n") + (0 if wrapped.endswith("\n") else 1),
                "scenario_line_offset": offset,
                "syntax_ok": ok,
                "syntax_backend": wrapped_check["backend"],
                "syntax_error": None if ok else (body_check if not body_check["ok"] else wrapped_check),
                "server_binary": str(server_bin) if server_bin else None,
                "game_home": str(resolved_home) if resolved_home else None,
                "discovery_method": method,
            }

        if server_bin is None or resolved_home is None:
            return {
                "ok": False,
                "status": "UNKNOWN",
                "dry_run": False,
                "mod_dir": str(target_mod),
                "scenario_path": str(scenario),
                "server_binary": None,
                "game_home": str(resolved_home) if resolved_home else None,
                "discovery_method": method,
                "error": "DST dedicated server binary not found. Pass --game-home or set DST_GAME_HOME.",
            }

        staged_paths: list[Path | None] = []
        proc: subprocess.Popen[str] | None = None
        try:
            mod_name, staged_target = dst_test_runner._stage_mod_into_game_mods(target_mod, resolved_home, force=True)
            staged_paths.append(staged_target)
            probe_name, staged_probe = dst_test_runner._stage_mod_into_game_mods(probe_dir, resolved_home, force=True)
            staged_paths.append(staged_probe)
            cluster = dst_test_runner.prepare_isolated_cluster(tmp_root, mod_name, pause_when_empty=False)
            dst_test_runner._enable_mod_in_overrides(cluster["modoverrides"], probe_name)

            cmd = [
                str(server_bin), "-persistent_storage_root", str(cluster["persistent_storage_root"]),
                "-conf_dir", "DoNotStarveTogether", "-cluster", "DST_QA_Cluster",
                "-shard", "Master", "-offline", "-skip_update_server_mods",
            ]
            popen_kwargs: dict[str, Any] = {
                "cwd": str(server_bin.parent), "stdin": subprocess.DEVNULL, "stdout": subprocess.PIPE,
                "stderr": subprocess.STDOUT, "text": True, "encoding": "utf-8", "errors": "replace",
                "bufsize": 1,
            }
            if sys.platform.startswith("win"):
                popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
            else:
                popen_kwargs["start_new_session"] = True

            stdout_lines: list[str] = []
            proc = subprocess.Popen(cmd, **popen_kwargs)

            def _reader() -> None:
                if proc is None or proc.stdout is None:
                    return
                for line in proc.stdout:
                    stdout_lines.append(line)

            reader = threading.Thread(target=_reader, daemon=True)
            reader.start()

            start = time.monotonic()
            timed_out = False
            first_error = None
            server_log = cluster["server_log"]
            try:
                while True:
                    log = _combined_log(stdout_lines, server_log)
                    first_error = dst_test_runner.extract_first_lua_error(log)
                    if first_error is not None:
                        time.sleep(0.5)
                        first_error = dst_test_runner.extract_first_lua_error(_combined_log(stdout_lines, server_log))
                        break
                    if "[DST_SCENARIO_PASS]" in log or "[DST_SCENARIO_FAIL]" in log:
                        break
                    if proc.poll() is not None:
                        reader.join(timeout=2)
                        break
                    if time.monotonic() - start >= timeout:
                        timed_out = True
                        break
                    time.sleep(0.25)
            finally:
                dst_test_runner._terminate_process_tree(proc)
                reader.join(timeout=2)

            final_log = _combined_log(stdout_lines, server_log)
            if first_error is None:
                first_error = dst_test_runner.extract_first_lua_error(final_log)
            report = parse_scenario_log(final_log)
            status = evaluate_status(report, lua_error=first_error is not None, timed_out=timed_out)
            result: dict[str, Any] = {
                "ok": status == "PASS",
                "status": status,
                "dry_run": False,
                "mod_dir": str(target_mod),
                "scenario_path": str(scenario),
                "staged_mod_name": mod_name,
                "server_binary": str(server_bin),
                "game_home": str(resolved_home),
                "discovery_method": method,
                "elapsed_sec": round(time.monotonic() - start, 2),
                "timed_out": timed_out,
                "return_code": proc.returncode,
                "scenario_report": report,
                "first_lua_error": first_error.to_dict() if first_error else None,
                "log_tail": "\n".join(final_log.splitlines()[-40:]),
            }
            if status != "PASS":
                result["doctor"] = _doctor_summary(final_log, target_mod)
            return result
        finally:
            try:
                if proc is not None:
                    dst_test_runner._terminate_process_tree(proc)
            finally:
                for staged in reversed(staged_paths):
                    try:
                        dst_test_runner._cleanup_staged_mod(staged)
                    except Exception:
                        continue


def _format_human_report(result: dict[str, Any]) -> str:
    lines = [
        f"DST Scenario Runner: {result.get('status', 'UNKNOWN')} (dry_run={result.get('dry_run')})",
        f"Mod: {result.get('mod_dir', '-')}",
        f"Scenario: {result.get('scenario_path', '-')}",
    ]
    if result.get("error"):
        lines.append(f"Error: {result['error']}")
    if result.get("status") == "DRY_RUN":
        lines.append(f"Wrapped Lua lines: {result.get('wrapped_lua_lines')}  Syntax OK: {result.get('syntax_ok')}")
    report = result.get("scenario_report")
    if report:
        for step in report["steps"]:
            lines.append(f"  [{step['status']}] {step['name']} {step['detail']}".rstrip())
        if report.get("first_error"):
            lines.append(f"First error: {report['first_error']}")
    doctor = result.get("doctor")
    if doctor:
        lines.append(f"Doctor: {doctor.get('status')} ({len(doctor.get('diagnoses', []))} diagnoses)")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(description="DST isolated dedicated-server scenario runner")
    parser.add_argument("mod_dir", help="Path to DST mod directory containing modinfo.lua")
    parser.add_argument("--scenario", help=f"Scenario Lua file (default <MOD_DIR>/{DEFAULT_SCENARIO_RELPATH})")
    parser.add_argument("--game-home", dest="game_home", help="Explicit DST game root or server binary path")
    parser.add_argument("--timeout", type=float, default=60.0, help="Max wait seconds (default: 60)")
    parser.add_argument("--dry-run", action="store_true", help="Generate and syntax-check the probe only")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    result = run_scenario(
        args.mod_dir, args.scenario, game_home=args.game_home, timeout=args.timeout, dry_run=args.dry_run
    )
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(_format_human_report(result))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
