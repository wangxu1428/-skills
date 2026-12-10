#!/usr/bin/env python3
"""Unified command line entry point for DST Mod Studio."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
COMMANDS = {
    "create": ("scripts/dst_scaffold.py", "Create a mod from a spec or template"),
    "bricks": ("scripts/dst_composer.py", "List composable DST capability bricks"),
    "add": ("scripts/dst_composer.py", "Add composable capability bricks into a mod"),
    "plan": ("scripts/dst_composer.py", "Recommend bricks and template from a plain-language idea"),
    "scan-needs": ("scripts/dst_composer.py", "Count vanilla API usage across mods to spot missing bricks"),
    "graph": ("scripts/dst_graph.py", "Query vanilla DST source code in scripts.zip"),
    "assets": ("scripts/dst_asset_audit.py", "Audit mod textures, XML atlases, and SCML files"),
    "tex": ("scripts/dst_tex_packer.py", "Convert PNG images into DST TEX and XML atlases"),
    "native": ("scripts/dst_native.py", "Read-only PE64 inspect, build, and verify native x64 DLLs"),
    "lint": ("scripts/dst_lint.py", "Check mod Lua and multiplayer rules"),
    "client-test": ("scripts/dst_client_harness.py", "Run Lua 5.1 bare-sandbox & HUD behavior tests for client mods"),
    "doctor": ("scripts/dst_doctor.py", "Diagnose DST crash logs"),
    "radar": ("scripts/dst_conflict_radar.py", "Find conflicts across installed mods"),
    "test": ("scripts/dst_test_runner.py", "Run isolated server checks and smoke probes"),
    "pack": ("scripts/dst_packager.py", "Package a mod as a shareable ZIP"),
    "publish": ("scripts/dst_workshop_publish.py", "Pre-flight check, stage, and publish to Steam Workshop"),
    "studio": ("scripts/dst_studio_web.py", "Open the local visual Mod Studio"),
    "bench": ("tests/bench_guardrails.py", "Compare generation guardrails offline or by profile"),
    "pack-content": ("scripts/dst_content_pack.py", "Generate bulk prefabs, recipes, and strings from content_pack.json"),
    "cross-audit": ("scripts/dst_cross_audit.py", "Audit cross-file Event/RPC/Prefab/Asset/STRINGS contracts & mod graph"),
    "scenario": ("scripts/dst_scenario_runner.py", "Run custom gameplay verification scenarios on headless Dedicated Server"),
    "atlas": ("scripts/dst_atlas_builder.py", "Pack multiple PNG icons into one KTEX/XML atlas and Lua registration"),
    "scml": ("scripts/dst_scml_gen.py", "Generate audit-clean Spriter .scml skeletons from static PNG art"),
    "client-live": ("scripts/dst_client_live.py", "Run isolated live Steam-client visual acceptance for a mod"),
    "compile-spec": ("scripts/dst_spec_compiler.py", "Compile a JSON/YAML mod spec in staging with strict static fuse"),
    "transact": ("scripts/dst_transact.py", "Compile spec, apply mechanical autofix, and run tiered verification"),
    "verify-gate": ("scripts/dst_transact.py", "Run zero-process static fuse and tiered verification on an existing mod"),
}

COMMAND_PREFIXES = {
    "bricks": ["list"],
    "add": ["add"],
    "plan": ["plan"],
    "scan-needs": ["scan-needs"],
    "transact": ["transact"],
    "verify-gate": ["verify-gate"],
}


def _help() -> str:
    lines = ["DST Mod Studio — one command for mod creation, bricks, checks, and publishing", "", "Usage: python dst.py <command> [options]", "", "Commands:"]
    lines.extend(f"  {name:<12} {description}" for name, (_, description) in COMMANDS.items())
    lines.extend(["", "Use 'python dst.py <command> --help' for that tool's options."])
    return "\n".join(lines)


def _option_value(args: list[str], names: tuple[str, ...]) -> str | None:
    for index, arg in enumerate(args):
        for name in names:
            if arg == name and index + 1 < len(args):
                return args[index + 1]
            if arg.startswith(name + "="):
                return arg.split("=", 1)[1]
    return None


def _create_output(args: list[str]) -> Path | None:
    explicit = _option_value(args, ("--out", "--output"))
    if explicit:
        return Path(explicit)
    mod_id = _option_value(args, ("--mod-id",))
    spec_file = _option_value(args, ("--spec", "--spec-json"))
    if spec_file:
        try:
            with Path(spec_file).expanduser().open(encoding="utf-8") as stream:
                spec = json.load(stream)
            mod_id = mod_id or spec.get("mod_id")
        except (OSError, ValueError, AttributeError):
            return None
    return Path.cwd() / "build" / mod_id if mod_id else None


def _run_script(script: Path, args: list[str]) -> int:
    try:
        if not script.is_file():
            raise FileNotFoundError(f"Command script not found: {script}")
        return subprocess.run([sys.executable, str(script), *args], cwd=Path.cwd()).returncode
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(json.dumps({"ok": False, "status": "UNKNOWN", "code": "CLI_DEPENDENCY_UNAVAILABLE",
                          "error": str(exc), "hint": "Check the command script and required local files."}, ensure_ascii=False))
        return 2


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print(_help())
        return 0
    command, forwarded = args[0], args[1:]
    if command not in COMMANDS:
        print(_help(), file=sys.stderr)
        print(f"\nUnknown command: {command}", file=sys.stderr)
        return 2

    smoke_after_create = command == "create" and "--smoke" in forwarded
    if smoke_after_create:
        forwarded = [arg for arg in forwarded if arg != "--smoke"]
        if "--lint" not in forwarded:
            forwarded.append("--lint")
        output_dir = _create_output(forwarded)
        if output_dir is None:
            print("create --smoke needs --out/--output or a spec with mod_id", file=sys.stderr)
            return 2

    script = ROOT / COMMANDS[command][0]
    prefix = COMMAND_PREFIXES.get(command, [])
    returncode = _run_script(script, [*prefix, *forwarded])
    if returncode or not smoke_after_create:
        return returncode

    smoke_script = ROOT / COMMANDS["test"][0]
    return _run_script(smoke_script, [str(output_dir), "--smoke"])


if __name__ == "__main__":
    raise SystemExit(main())
