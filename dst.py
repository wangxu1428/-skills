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
    "lint": ("scripts/dst_lint.py", "Check mod Lua and multiplayer rules"),
    "doctor": ("scripts/dst_doctor.py", "Diagnose DST crash logs"),
    "radar": ("scripts/dst_conflict_radar.py", "Find conflicts across installed mods"),
    "test": ("scripts/dst_test_runner.py", "Run isolated server checks and smoke probes"),
    "pack": ("scripts/dst_packager.py", "Package a mod as a shareable ZIP"),
    "studio": ("scripts/dst_studio_web.py", "Open the local visual Mod Studio"),
    "bench": ("tests/bench_guardrails.py", "Compare generation guardrails offline or by profile"),
}


def _help() -> str:
    lines = ["DST Mod Studio — one command for mod creation, checks, and tools", "", "Usage: python dst.py <command> [options]", "", "Commands:"]
    lines.extend(f"  {name:<8} {description}" for name, (_, description) in COMMANDS.items())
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
    result = subprocess.run([sys.executable, str(script), *forwarded], cwd=Path.cwd())
    if result.returncode or not smoke_after_create:
        return result.returncode

    smoke_script = ROOT / COMMANDS["test"][0]
    return subprocess.run(
        [sys.executable, str(smoke_script), str(output_dir), "--smoke"], cwd=Path.cwd()
    ).returncode


if __name__ == "__main__":
    raise SystemExit(main())
