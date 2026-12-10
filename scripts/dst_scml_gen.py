#!/usr/bin/env python3
"""Generate audit-clean Spriter ``.scml`` skeletons from static PNG art (stdlib only).

Presets: ``ground_item``, ``swap_weapon``, ``structure_static``.
All keyframe times are multiples of 33ms (DST's 30fps cadence). Optional
``compile_scml`` drives Klei's ``scml.exe`` when it is genuinely installed and
otherwise reports ``UNKNOWN`` instead of faking success.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Sequence
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dst_asset_audit as audit  # noqa: E402
import dst_locator  # noqa: E402

FRAME_MS = 33
NAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_-]{0,63}$")

# Animation key: (time_ms, x, y, scale_x, scale_y, angle)
Key = tuple[int, float, float, float, float, float]
Anim = tuple[str, int, bool, list[Key]]

PRESETS: dict[str, dict[str, Any]] = {
    "ground_item": {
        "pivot": (0.5, 0.1),
        "symbol": None,  # folder named after the build
        "anims": [
            ("idle", FRAME_MS * 30, True, [
                (0, 0.0, 0.0, 1.0, 1.0, 0.0),
                (FRAME_MS * 10, 0.0, 1.0, 0.99, 1.03, 0.0),
                (FRAME_MS * 20, 0.0, 0.0, 1.0, 1.0, 0.0),
            ]),
        ],
    },
    "swap_weapon": {
        "pivot": (0.5, 0.5),
        "symbol": "swap_object",  # OverrideSymbol("swap_object", build, "swap_object")
        "anims": [
            ("idle", FRAME_MS, False, [(0, 0.0, 0.0, 1.0, 1.0, 0.0)]),
        ],
    },
    "structure_static": {
        "pivot": (0.5, 0.05),
        "symbol": None,
        "anims": [
            ("idle", FRAME_MS, True, [(0, 0.0, 0.0, 1.0, 1.0, 0.0)]),
            ("hit", FRAME_MS * 8, False, [
                (0, 0.0, 0.0, 1.0, 1.0, 0.0),
                (FRAME_MS * 2, 0.0, 0.0, 1.03, 0.95, 0.0),
                (FRAME_MS * 5, 0.0, 0.0, 0.99, 1.02, 0.0),
            ]),
            ("burnt", FRAME_MS, False, [(0, 0.0, 0.0, 1.0, 1.0, 0.0)]),
        ],
    },
}


def _num(value: float) -> str:
    return f"{value:.6g}"


def inspect_png(path: Path) -> dict[str, Any]:
    """Validate PNG signature + IHDR; returns dimensions and an alpha flag."""
    if not path.is_file():
        raise ValueError(f"input PNG does not exist: {path}")
    try:
        info = audit.parse_png_info(path)
    except (OSError, ValueError) as exc:
        raise ValueError(f"{path.name}: {exc}") from exc
    return {"width": info.width, "height": info.height, "color": info.color_name, "has_alpha": info.has_alpha}


def build_scml_xml(name: str, preset: str, width: int, height: int, folder: str, file_rel: str) -> bytes:
    spec = PRESETS[preset]
    pivot_x, pivot_y = spec["pivot"]
    root = ET.Element("spriter_data", {
        "scml_version": "1.0", "generator": "BrashMonkey Spriter", "generator_version": "b7",
    })
    folder_el = ET.SubElement(root, "folder", {"id": "0", "name": folder})
    ET.SubElement(folder_el, "file", {
        "id": "0", "name": file_rel, "width": str(width), "height": str(height),
        "pivot_x": _num(pivot_x), "pivot_y": _num(pivot_y),
    })
    entity = ET.SubElement(root, "entity", {"id": "0", "name": name})
    for anim_id, (anim_name, length, looping, keys) in enumerate(spec["anims"]):
        anim = ET.SubElement(entity, "animation", {
            "id": str(anim_id), "name": anim_name, "length": str(length),
            "looping": "true" if looping else "false", "interval": str(FRAME_MS),
        })
        mainline = ET.SubElement(anim, "mainline")
        for key_id, key in enumerate(keys):
            mkey = ET.SubElement(mainline, "key", {"id": str(key_id), "time": str(key[0])})
            ET.SubElement(mkey, "object_ref", {"id": "0", "timeline": "0", "key": str(key_id), "z_index": "0"})
        timeline = ET.SubElement(anim, "timeline", {"id": "0", "name": name})
        for key_id, (time_ms, x, y, sx, sy, angle) in enumerate(keys):
            tkey = ET.SubElement(timeline, "key", {"id": str(key_id), "time": str(time_ms), "spin": "0"})
            ET.SubElement(tkey, "object", {
                "folder": "0", "file": "0", "x": _num(x), "y": _num(y), "angle": _num(angle),
                "scale_x": _num(sx), "scale_y": _num(sy),
            })
    ET.indent(root, space="  ")
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="utf-8") + b"\n"


def generate_scml(input_png: str | Path, *, name: str, preset: str, out_dir: str | Path) -> dict[str, Any]:
    if preset not in PRESETS:
        raise ValueError(f"unknown preset '{preset}' (choose from {', '.join(sorted(PRESETS))})")
    if not NAME_RE.match(name):
        raise ValueError("name must be ASCII letters, digits, underscore or hyphen (max 64 chars)")
    src = Path(input_png)
    png = inspect_png(src)
    folder = PRESETS[preset]["symbol"] or name
    file_rel = f"{folder}/{name}.png"
    out = Path(out_dir)
    dest_png = out / folder / f"{name}.png"
    dest_png.parent.mkdir(parents=True, exist_ok=True)
    if src.resolve() != dest_png.resolve():
        shutil.copyfile(src, dest_png)
    scml_path = out / f"{name}.scml"
    scml_path.write_bytes(build_scml_xml(name, preset, png["width"], png["height"], folder, file_rel))
    warnings = [] if png["has_alpha"] else [f"PNG is {png['color']} without alpha; RGBA recommended for DST art"]
    return {
        "ok": True,
        "name": name,
        "preset": preset,
        "scml": str(scml_path),
        "png": str(dest_png),
        "folder": folder,
        "width": png["width"],
        "height": png["height"],
        "animations": [a[0] for a in PRESETS[preset]["anims"]],
        "warnings": warnings,
    }


def find_scml_compiler(explicit: str | Path | None = None) -> Path | None:
    """Locate Klei's ``scml.exe`` from explicit, Steam, Mod Tools, or PATH locations."""
    if explicit:
        p = Path(explicit)
        return p if p.is_file() else None

    roots: list[Path] = []
    env_dir = os.environ.get("DST_MOD_TOOLS_DIR")
    if env_dir:
        roots.append(Path(env_dir))

    # The DST installation is normally a sibling of Don't Starve Mod Tools in
    # Steam's common directory. Use the locator so custom Steam libraries work.
    game_home = dst_locator.locate_game_home()
    if game_home is not None:
        for ancestor in (Path(game_home), *Path(game_home).parents):
            if ancestor.name.casefold() == "common":
                roots.append(ancestor / "Don't Starve Mod Tools")
                break

    for var in ("ProgramFiles(x86)", "ProgramFiles"):
        base = os.environ.get(var)
        if base:
            roots.append(Path(base) / "Steam" / "steamapps" / "common" / "Don't Starve Mod Tools")

    # Common manually chosen Steam locations on Windows installations.
    for drive in "CDE":
        for steam_root in (
            Path(f"{drive}:/Program Files (x86)/Steam"),
            Path(f"{drive}:/Program Files/Steam"),
            Path(f"{drive}:/Steam"),
            Path(f"{drive}:/SteamLibrary"),
        ):
            roots.append(steam_root / "steamapps" / "common" / "Don't Starve Mod Tools")

    roots.append(Path.home() / ".steam" / "steam" / "steamapps" / "common" / "Don't Starve Mod Tools")
    for root in roots:
        for rel in ("scml.exe", "mod_tools/scml.exe", "buildtools/windows/bin/scml.exe"):
            cand = root / rel
            if cand.is_file():
                return cand

    path_candidate = shutil.which("scml.exe") or shutil.which("scml")
    return Path(path_candidate) if path_candidate else None


def discover_scml_exe(explicit: str | Path | None = None) -> Path | None:
    """Backward-compatible name for :func:`find_scml_compiler`."""
    return find_scml_compiler(explicit)


def compile_scml(scml_path: str | Path, *, scml_exe: str | Path | None = None, out_anim_dir: str | Path | None = None) -> dict[str, Any]:
    """Compile with Klei's scml.exe. Never reports success unless the tool really ran and produced output."""
    exe = discover_scml_exe(scml_exe)
    if exe is None:
        return {"compiled": False, "status": "UNKNOWN", "reason": "Don't Starve Mod Tools scml.exe not found"}
    scml = Path(scml_path)
    out_dir = Path(out_anim_dir) if out_anim_dir else scml.parent / "anim"
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        proc = subprocess.run([str(exe), str(scml), str(out_dir)], capture_output=True, text=True, timeout=180, errors="replace")
    except (OSError, subprocess.SubprocessError) as exc:
        return {"compiled": False, "status": "FAIL", "reason": f"scml.exe could not run: {exc}", "scml_exe": str(exe)}
    outputs = sorted(p.name for p in out_dir.rglob("*") if p.is_file())
    result: dict[str, Any] = {"scml_exe": str(exe), "returncode": proc.returncode, "out_anim_dir": str(out_dir), "outputs": outputs,
                              "stdout": proc.stdout[-2000:], "stderr": proc.stderr[-2000:]}
    if proc.returncode != 0:
        return {**result, "compiled": False, "status": "FAIL", "reason": f"scml.exe exited with code {proc.returncode}"}
    if not outputs:
        return {**result, "compiled": False, "status": "UNKNOWN", "reason": "scml.exe exited 0 but produced no output files"}
    return {**result, "compiled": True, "status": "PASS"}


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(description="Generate a Spriter .scml skeleton from a PNG")
    parser.add_argument("input_png", type=Path)
    parser.add_argument("--name", required=True)
    parser.add_argument("--preset", required=True, choices=sorted(PRESETS))
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--compile", action="store_true", help="run scml.exe if available")
    parser.add_argument("--scml-exe", default=None)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = generate_scml(args.input_png, name=args.name, preset=args.preset, out_dir=args.out_dir)
    except (OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False) if args.json else f"error: {exc}", file=sys.stderr)
        return 2
    if args.compile:
        result["compile"] = compile_scml(result["scml"], scml_exe=args.scml_exe)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"Created {result['scml']} ({result['preset']}: {', '.join(result['animations'])})")
        for w in result["warnings"]:
            print(f"warning: {w}")
        if "compile" in result:
            c = result["compile"]
            print(f"compile: {c['status']}" + (f" - {c['reason']}" if c.get("reason") else ""))
    return 0 if result.get("compile", {}).get("status") != "FAIL" else 1


if __name__ == "__main__":
    raise SystemExit(main())
