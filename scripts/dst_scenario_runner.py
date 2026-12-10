#!/usr/bin/env python3
"""Run a mod's custom gameplay scenario inside an isolated headless DST server (stdlib only).

The target mod is never modified: the scenario Lua (default ``tests/server_scenario.lua``)
is embedded into a temporary probe mod that provides a small ``SCENARIO`` helper table and
waits for ``TheWorld`` to be ready. Cluster staging, process-tree cleanup, Lua-error
extraction and log discovery are reused from ``dst_test_runner``; failures are handed to
``dst_doctor`` for diagnosis.

Log protocol (printed by the probe):
    [DST_SMOKE_PREFAB] ok|fail <name>
    [DST_SMOKE_PASS] / [DST_SMOKE_FAIL] <detail>
    [DST_SCENARIO_STEP] PASS|FAIL <name> <detail>
    [DST_SCENARIO_PASS]
    [DST_SCENARIO_FAIL] <first_error>

CLI: ``python scripts/dst_scenario_runner.py <MOD_DIR> [--scenario <file.lua>]
[--with-smoke] [--game-home <dir>] [--timeout 60] [--dry-run] [--json]``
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
_SMOKE_PREFAB_RE = re.compile(r"\[DST_SMOKE_PREFAB\]\s+(ok|fail)\s+(\S+)(?:[ \t]+(.*))?$")
_SMOKE_FAIL_RE = re.compile(r"\[DST_SMOKE_FAIL\][ \t]*(.*)$")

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

local function finish(scenario_enabled)
    if scenario_enabled and step_count == 0 and not failed then
        record_failure("scenario", "no SCENARIO.step() was executed")
    end
    G.TheWorld:DoTaskInTime(0.3, function()
        if scenario_enabled then
            if failed then
                print("[DST_SCENARIO_FAIL] " .. oneline(first_error))
            else
                print("[DST_SCENARIO_PASS]")
            end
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
        finish(__DST_SCENARIO_ENABLED__)
    end)
end)
"""


# ---------------------------------------------------------------------------
# Probe generation
# ---------------------------------------------------------------------------


def _discover_mod_prefabs(mod_dir: Path) -> list[str]:
    """Discover mod-owned prefab ids using the headless smoke runner conventions."""
    found: list[str] = []
    files_with_explicit: set[str] = set()

    def add(value: Any) -> None:
        if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_]+", value) and value not in found:
            found.append(value)

    prefab_root = mod_dir / "scripts" / "prefabs"
    if prefab_root.is_dir():
        for path in sorted(prefab_root.glob("*.lua")):
            if path.stem.endswith("_pack_items"):
                continue
            try:
                lua = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            explicit = re.findall(r"\bPrefab\s*\(\s*['\"]([A-Za-z0-9_]+)['\"]", lua)
            if explicit:
                files_with_explicit.add(path.stem)
                for value in explicit:
                    add(value)

    metadata: list[str] = []
    for filename in ("modinfo.lua", "modmain.lua"):
        try:
            metadata.append((mod_dir / filename).read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
    prefab_files = re.search(r"PrefabFiles\s*=\s*\{([^}]*)\}", "\n".join(metadata), re.DOTALL)
    if prefab_files:
        for filename in re.findall(r"['\"]([^'\"]+)['\"]", prefab_files.group(1)):
            if (
                re.fullmatch(r"[A-Za-z0-9_]+", filename)
                and not filename.endswith("_pack_items")
                and filename not in files_with_explicit
            ):
                add(filename)

    content_pack = mod_dir / "content_pack.json"
    try:
        content_data = json.loads(content_pack.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        content_data = {}
    items = content_data.get("items", []) if isinstance(content_data, dict) else []
    if isinstance(items, list):
        for item in items:
            if isinstance(item, dict):
                add(item.get("id"))
    scripts_dir = mod_dir / "scripts"
    if scripts_dir.is_dir():
        for defs_path in sorted(scripts_dir.glob("*_defs.lua")):
            try:
                defs_lua = defs_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            block = re.search(r'(?m)^    items = \{(.*?)\r?\n    \},', defs_lua, re.S)
            for item_id in re.findall(r'\bid\s*=\s*["\']([A-Za-z0-9_]+)["\']', block.group(1) if block else ""):
                add(item_id)
    return found


def _lua_string(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def _smoke_lua(prefabs: Sequence[str]) -> str:
    prefab_values = ", ".join(_lua_string(name) for name in prefabs)
    return (
        "local function __dst_run_smoke()\n"
        "    local __dst_smoke_failed = false\n"
        f"    local __dst_smoke_prefabs = {{{prefab_values}}}\n"
        "    for __dst_i = 1, #__dst_smoke_prefabs do\n"
        "        local __dst_name = __dst_smoke_prefabs[__dst_i]\n"
        "        local __dst_spawn_ok, __dst_ent = GLOBAL.pcall(GLOBAL.SpawnPrefab, __dst_name)\n"
        "        local __dst_valid_ok, __dst_valid = GLOBAL.pcall(function()\n"
        "            return __dst_ent ~= nil and __dst_ent.IsValid ~= nil and __dst_ent:IsValid()\n"
        "        end)\n"
        "        local __dst_remove_call_ok, __dst_remove_result = GLOBAL.pcall(function()\n"
        "            if __dst_ent == nil then return true end\n"
        "            if __dst_ent.Remove == nil then return false end\n"
        "            __dst_ent:Remove()\n"
        "            return true\n"
        "        end)\n"
        "        local __dst_remove_ok = __dst_remove_call_ok and __dst_remove_result\n"
        "        if __dst_spawn_ok and __dst_ent ~= nil and __dst_valid_ok and __dst_valid and __dst_remove_ok then\n"
        "            GLOBAL.print(\"[DST_SMOKE_PREFAB] ok \" .. __dst_name)\n"
        "        else\n"
        "            __dst_smoke_failed = true\n"
        "            GLOBAL.print(\"[DST_SMOKE_PREFAB] fail \" .. __dst_name)\n"
        "        end\n"
        "    end\n"
        "    if __dst_smoke_failed then\n"
        "        GLOBAL.print(\"[DST_SMOKE_FAIL] prefab spawn verification failed\")\n"
        "    else\n"
        "        GLOBAL.print(\"[DST_SMOKE_PASS]\")\n"
        "    end\n"
        "end\n"
        "__dst_run_smoke()\n"
    )


def build_probe_lua(
    scenario_text: str | None,
    *,
    with_smoke: bool = False,
    smoke_prefabs: Sequence[str] = (),
) -> str:
    """Return a probe that optionally smoke-tests prefabs before running a scenario."""
    body = scenario_text[1:] if scenario_text and scenario_text.startswith("\ufeff") else (scenario_text or "")
    if body and not body.endswith("\n"):
        body += "\n"
    smoke = _smoke_lua(smoke_prefabs) if with_smoke else ""
    scenario_enabled = "true" if scenario_text is not None else "false"
    epilogue = _PROBE_EPILOGUE.replace("__DST_SCENARIO_ENABLED__", scenario_enabled)
    return _PROBE_PRELUDE + _PROBE_BODY_OPEN + smoke + body + epilogue


def create_scenario_probe_mod(
    tmp_root: Path,
    scenario_text: str | None,
    *,
    with_smoke: bool = False,
    smoke_prefabs: Sequence[str] = (),
) -> Path:
    probe_dir = tmp_root / "dst_qa_scenario_probe_mod"
    probe_dir.mkdir(parents=True, exist_ok=True)
    (probe_dir / "modinfo.lua").write_text(_PROBE_MODINFO, encoding="utf-8")
    (probe_dir / "modmain.lua").write_text(
        build_probe_lua(scenario_text, with_smoke=with_smoke, smoke_prefabs=smoke_prefabs), encoding="utf-8"
    )
    return probe_dir


# ---------------------------------------------------------------------------
# Log parsing
# ---------------------------------------------------------------------------


def parse_scenario_log(
    log_text: str,
    *,
    scenario_enabled: bool = True,
    expected_smoke_prefabs: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Parse scenario and merged smoke markers; duplicate server/stdout lines collapse."""
    steps: list[dict[str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    smoke_prefabs: dict[str, dict[str, str]] = {}
    passed_marker = False
    fail_marker: str | None = None
    smoke_pass_marker = False
    smoke_fail_marker: str | None = None
    for line in log_text.splitlines():
        m = _STEP_RE.search(line.rstrip())
        if m:
            item = {"name": m.group(2), "status": m.group(1), "detail": (m.group(3) or "").strip()}
            key = (item["name"], item["status"], item["detail"])
            if key not in seen:
                seen.add(key)
                steps.append(item)
        prefab_match = _SMOKE_PREFAB_RE.search(line.rstrip())
        if prefab_match:
            name = prefab_match.group(2)
            status = prefab_match.group(1)
            previous = smoke_prefabs.get(name)
            if previous is None or status == "fail":
                smoke_prefabs[name] = {
                    "name": name,
                    "status": status,
                    "detail": (prefab_match.group(3) or "").strip(),
                }
        if "[DST_SCENARIO_PASS]" in line:
            passed_marker = True
        fm = _FAIL_RE.search(line)
        if fm and fail_marker is None:
            fail_marker = fm.group(1).strip() or "scenario failed"
        if "[DST_SMOKE_PASS]" in line:
            smoke_pass_marker = True
        smoke_fm = _SMOKE_FAIL_RE.search(line)
        if smoke_fm and smoke_fail_marker is None:
            smoke_fail_marker = smoke_fm.group(1).strip() or "smoke failed"

    first_failed = next((s for s in steps if s["status"] == "FAIL"), None)
    first_error = fail_marker
    if first_error is None and first_failed is not None:
        first_error = f"{first_failed['name']}: {first_failed['detail']}".rstrip(": ")
    passed = passed_marker and fail_marker is None and first_failed is None and bool(steps)
    smoke_items = list(smoke_prefabs.values())
    smoke_failed = [item for item in smoke_items if item["status"] == "fail"]
    expected_prefabs = list(dict.fromkeys(expected_smoke_prefabs)) if expected_smoke_prefabs is not None else None
    smoke_missing = [name for name in expected_prefabs or [] if name not in smoke_prefabs]
    smoke_no_targets = smoke_pass_marker and expected_prefabs is not None and not expected_prefabs
    smoke_passed = (
        smoke_pass_marker and smoke_fail_marker is None and not smoke_failed
        and bool(smoke_items) and not smoke_missing
    )
    return {
        "passed": passed,
        "steps": steps,
        "steps_passed": sum(step["status"] == "PASS" for step in steps),
        "steps_failed": sum(step["status"] == "FAIL" for step in steps),
        "scenario_enabled": scenario_enabled,
        "pass_marker": passed_marker,
        "fail_marker": fail_marker,
        "failed_step": first_failed["name"] if first_failed else None,
        "first_error": first_error,
        "smoke_prefabs": smoke_items,
        "smoke_expected_prefabs": expected_prefabs,
        "smoke_prefabs_missing": smoke_missing,
        "smoke_prefabs_ok": sum(item["status"] == "ok" for item in smoke_items),
        "smoke_prefabs_failed": len(smoke_failed),
        "smoke_no_targets": smoke_no_targets,
        "smoke_passed": smoke_passed,
        "smoke_pass_marker": smoke_pass_marker,
        "smoke_fail_marker": smoke_fail_marker,
    }


def evaluate_status(
    report: dict[str, Any], *, lua_error: bool, timed_out: bool, with_smoke: bool = False
) -> str:
    if with_smoke and (
        report.get("smoke_prefabs_failed", 0)
        or report.get("smoke_fail_marker") is not None
        or not report.get("smoke_pass_marker", False)
    ):
        return "FAIL"
    if report["fail_marker"] is not None or report["failed_step"] is not None or lua_error:
        return "FAIL"
    if with_smoke and (
        report.get("smoke_no_targets", False)
        or report.get("smoke_prefabs_missing")
        or not report.get("smoke_passed", False)
    ):
        return "UNKNOWN"
    if report.get("scenario_enabled", True):
        if report["passed"] and not timed_out:
            return "PASS"
    elif with_smoke and report.get("smoke_passed", False) and not timed_out:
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


def _run_telemetry(
    with_smoke: bool, *, launched: bool = False, report: dict[str, Any] | None = None, started: float | None = None
) -> dict[str, Any]:
    smoke_evidence = bool(
        report
        and (
            report.get("smoke_pass_marker")
            or report.get("smoke_fail_marker") is not None
            or report.get("smoke_prefabs")
        )
    )
    smoke_executed: bool | None
    if not with_smoke or not launched:
        smoke_executed = False
    else:
        smoke_executed = True if smoke_evidence else None
    smoke = {
        "enabled": bool(with_smoke),
        "executed": smoke_executed,
        "prefabs_ok": report.get("smoke_prefabs_ok", 0) if with_smoke and report else 0,
        "prefabs_failed": report.get("smoke_prefabs_failed", 0) if with_smoke and report else 0,
        "prefabs": report.get("smoke_prefabs", []) if with_smoke and report else [],
        "no_targets": (
            report.get("smoke_no_targets")
            if with_smoke and report and report.get("smoke_pass_marker") else None
        ),
        "passed": report.get("smoke_passed") if with_smoke and smoke_evidence and report else None,
    }
    return {
        "processes": {"headless_server": 1 if launched else 0, "steam_client": 0},
        "merged_smoke": bool(with_smoke),
        "smoke": smoke,
        "wall_time_ms": int((time.monotonic() - started) * 1000) if started is not None else 0,
    }


def run_scenario(
    mod_dir: str | Path,
    scenario_path: str | Path | None = None,
    *,
    game_home: str | Path | None = None,
    timeout: float = 60.0,
    dry_run: bool = False,
    with_smoke: bool = False,
) -> dict[str, Any]:
    started = time.monotonic()
    target_mod = Path(mod_dir).resolve()
    if not target_mod.is_dir():
        return {"ok": False, "status": "FAIL", "dry_run": dry_run,
                "error": f"Mod directory does not exist: {target_mod}", **_run_telemetry(with_smoke, started=started)}
    if not (target_mod / "modinfo.lua").is_file():
        return {"ok": False, "status": "FAIL", "dry_run": dry_run,
                "error": f"modinfo.lua not found in mod directory: {target_mod}", **_run_telemetry(with_smoke, started=started)}

    if scenario_path:
        scenario: Path | None = Path(scenario_path)
        if not scenario.is_absolute():
            scenario = scenario.resolve()
    elif with_smoke:
        scenario = None
    else:
        scenario = target_mod / DEFAULT_SCENARIO_RELPATH
    if scenario is not None and not scenario.is_file():
        return {"ok": False, "status": "FAIL", "dry_run": dry_run, "scenario_path": str(scenario),
                "error": f"Scenario file not found: {scenario}", **_run_telemetry(with_smoke, started=started)}
    scenario_text = scenario.read_text(encoding="utf-8", errors="replace") if scenario is not None else None
    smoke_prefabs = _discover_mod_prefabs(target_mod) if with_smoke else []

    server_bin, resolved_home, method = dst_test_runner.discover_dedicated_server(game_home=game_home)

    with tempfile.TemporaryDirectory(prefix="dst_qa_scenario_") as tmp_str:
        leased_ports: list[int] = []
        tmp_root = Path(tmp_str)
        probe_dir = create_scenario_probe_mod(
            tmp_root, scenario_text, with_smoke=with_smoke, smoke_prefabs=smoke_prefabs
        )
        wrapped = (probe_dir / "modmain.lua").read_text(encoding="utf-8")

        if dry_run:
            checker = dst_lint.LuaSyntaxChecker()
            wrapped_check = _syntax_check(checker, wrapped, "scenario_probe/modmain.lua")
            body_check = _syntax_check(checker, scenario_text, scenario.name) if scenario_text is not None else None
            ok = wrapped_check["ok"] and (body_check is None or body_check["ok"])
            offset = wrapped.split(SCENARIO_ENTRY_LINE_MARK, 1)[0].count("\n") + 1
            return {
                "ok": ok,
                "status": "DRY_RUN",
                "dry_run": True,
                "mod_dir": str(target_mod),
                "scenario_path": str(scenario) if scenario is not None else None,
                "wrapped_lua_lines": wrapped.count("\n") + (0 if wrapped.endswith("\n") else 1),
                "scenario_line_offset": offset,
                "syntax_ok": ok,
                "syntax_backend": wrapped_check["backend"],
                "syntax_error": None if ok else (body_check if body_check and not body_check["ok"] else wrapped_check),
                "server_binary": str(server_bin) if server_bin else None,
                "game_home": str(resolved_home) if resolved_home else None,
                "discovery_method": method,
                **_run_telemetry(with_smoke, started=started),
            }

        if server_bin is None or resolved_home is None:
            return {
                "ok": False,
                "status": "UNKNOWN",
                "dry_run": False,
                "mod_dir": str(target_mod),
                "scenario_path": str(scenario) if scenario is not None else None,
                "server_binary": None,
                "game_home": str(resolved_home) if resolved_home else None,
                "discovery_method": method,
                "error": "DST dedicated server binary not found. Pass --game-home or set DST_GAME_HOME.",
                **_run_telemetry(with_smoke, started=started),
            }

        staged_paths: list[Path | None] = []
        proc: subprocess.Popen[str] | None = None
        try:
            mod_name, staged_target = dst_test_runner._stage_mod_into_game_mods(target_mod, resolved_home, force=True)
            staged_paths.append(staged_target)
            probe_name, staged_probe = dst_test_runner._stage_mod_into_game_mods(probe_dir, resolved_home, force=True)
            staged_paths.append(staged_probe)
            cluster = dst_test_runner.prepare_isolated_cluster(tmp_root, mod_name, pause_when_empty=False, udp_lease_sink=leased_ports)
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
                    if scenario_text is not None and ("[DST_SCENARIO_PASS]" in log or "[DST_SCENARIO_FAIL]" in log):
                        break
                    if scenario_text is None and with_smoke and (
                        "[DST_SMOKE_PASS]" in log or "[DST_SMOKE_FAIL]" in log
                    ):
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
            report = parse_scenario_log(
                final_log,
                scenario_enabled=scenario_text is not None,
                expected_smoke_prefabs=smoke_prefabs if with_smoke else None,
            )
            status = evaluate_status(
                report, lua_error=first_error is not None, timed_out=timed_out, with_smoke=with_smoke
            )
            result: dict[str, Any] = {
                "ok": status == "PASS",
                "status": status,
                "dry_run": False,
                "mod_dir": str(target_mod),
                "scenario_path": str(scenario) if scenario is not None else None,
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
                **_run_telemetry(with_smoke, launched=True, report=report, started=started),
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
                dst_test_runner.release_udp_ports(leased_ports)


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
    parser.add_argument("--scenario", help=f"Scenario Lua file (default <MOD_DIR>/{DEFAULT_SCENARIO_RELPATH}; optional with --with-smoke)")
    parser.add_argument("--with-smoke", action="store_true", help="Smoke-test discovered prefabs before the optional scenario")
    parser.add_argument("--game-home", dest="game_home", help="Explicit DST game root or server binary path")
    parser.add_argument("--timeout", type=float, default=60.0, help="Max wait seconds (default: 60)")
    parser.add_argument("--dry-run", action="store_true", help="Generate and syntax-check the probe only")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    result = run_scenario(
        args.mod_dir, args.scenario, game_home=args.game_home, timeout=args.timeout,
        dry_run=args.dry_run, with_smoke=args.with_smoke,
    )
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(_format_human_report(result))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
