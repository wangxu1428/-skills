#!/usr/bin/env python3
"""Safe, stdlib-only Steam Workshop publisher for Don't Starve Together mods."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
from typing import Any, Sequence

APP_ID = "322330"
MAX_PREVIEW_BYTES = 1_048_576
VISIBILITY = {"public": "0", "friends": "1", "hidden": "2", "unlisted": "3"}
EXCLUDED_DIRS = {".git", "__pycache__", "tests", "native", "dist"}
EXCLUDED_NAMES = {
    ".env",
    "dst_scaffold_manifest.json",
    "dst_bricks_manifest.json",
    "README_GENERATED.md",
    "publishedfileid.txt",
    "preview.jpg",
    "preview.png",
    "workshop.vdf",
}
EXCLUDED_SUFFIXES = {".bak", ".key", ".pem", ".log", ".pyc", ".pdb", ".lib", ".obj", ".exp", ".ilk", ".dll"}


def _regex_lua_info(source: str) -> dict[str, Any]:
    """Conservative fallback for direct literal top-level modinfo assignments."""
    result: dict[str, Any] = {}
    for key in ("name", "description", "author", "version", "icon_atlas", "icon"):
        match = re.search(r"(?m)^\s*" + re.escape(key) + r"\s*=\s*(['\"])((?:\\.|(?!\1).)*)\1", source)
        if match:
            result[key] = re.sub(r"\\(.)", lambda escaped: {"n": "\n", "r": "\r", "t": "\t"}.get(escaped.group(1), escaped.group(1)), match.group(2))
    match = re.search(r"(?m)^\s*api_version\s*=\s*(\d+)\b", source)
    if match:
        result["api_version"] = int(match.group(1))
    match = re.search(r"(?m)^\s*dst_compatible\s*=\s*(true|false)\b", source)
    if match:
        result["dst_compatible"] = match.group(1) == "true"
    return result


def _lua_info(mod_dir: Path) -> tuple[dict[str, Any], str | None]:
    info_path = mod_dir / "modinfo.lua"
    if not info_path.is_file():
        return {}, "modinfo.lua is missing"
    source = info_path.read_text(encoding="utf-8-sig", errors="replace")
    try:
        from lupa.lua51 import LuaRuntime  # type: ignore[import-not-found]
    except ImportError:
        return _regex_lua_info(source), None
    try:
        lua = LuaRuntime(unpack_returned_tuples=True)
        runner = """local src, loc = ...
            local fn, err = loadstring(src, '@modinfo.lua')
            if not fn then return nil, err end
            local env = { locale = loc }
            setfenv(fn, env)
            local ok, runerr = pcall(fn)
            if not ok then return nil, runerr end
            return env
        """
        result = lua.execute(runner, source, "en")
        if result is None:
            return _regex_lua_info(source), "modinfo.lua failed in bare Lua sandbox"
        output: dict[str, Any] = {}
        for key in ("name", "description", "author", "version", "api_version", "dst_compatible", "icon_atlas", "icon"):
            value = result[key]
            if value is not None:
                output[key] = value
        return output, None
    except Exception as exc:
        return _regex_lua_info(source), f"Lua execution failed; literal fallback used: {exc}"


def _safe_mod_path(mod_dir: Path, raw: str) -> Path | None:
    candidate = (mod_dir / raw.replace("\\", "/")).resolve()
    try:
        candidate.relative_to(mod_dir.resolve())
    except ValueError:
        return None
    return candidate


def _check_preview(path: Path) -> list[str]:
    if not path.is_file():
        return [f"Preview image is missing: {path}"]
    issues: list[str] = []
    size = path.stat().st_size
    if size >= MAX_PREVIEW_BYTES:
        issues.append(f"Preview image must be smaller than 1,048,576 bytes (got {size})")
    with path.open("rb") as stream:
        header = stream.read(8)
    if not (header.startswith(b"\xff\xd8\xff") or header == b"\x89PNG\r\n\x1a\n"):
        issues.append("Preview must have a valid JPEG or PNG header")
    return issues


def _make_placeholder_png(path: Path) -> Path:
    """Create a valid small neutral PNG without image dependencies."""
    width = height = 128
    raw = b"".join(b"\x00" + bytes((42, 72, 96, 255)) * width for _ in range(height))
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    payload = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
               + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return path


def _junk_items(mod_dir: Path) -> list[str]:
    found = []
    for path in mod_dir.rglob("*"):
        rel = path.relative_to(mod_dir)
        if any(part in EXCLUDED_DIRS for part in rel.parts) or path.name in EXCLUDED_NAMES or path.name.startswith("preview.auto") or path.suffix.lower() in EXCLUDED_SUFFIXES:
            found.append(rel.as_posix())
    return found


def _run_audit(script: Path, args: list[str], mod_dir: Path) -> tuple[bool, str]:
    try:
        completed = subprocess.run(
            [sys.executable, str(script), *args, str(mod_dir)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"Could not run {script.name}: {exc}"
    output = (completed.stdout + "\n" + completed.stderr).strip()
    return completed.returncode == 0, output or f"{script.name} exited {completed.returncode}"


def preflight_check(mod_dir: str | Path, *, preview: str | Path | None = None, skip_lint: bool = False,
                    skip_assets: bool = False, auto_preview: bool = False) -> dict[str, Any]:
    mod = Path(mod_dir).expanduser().resolve()
    result: dict[str, Any] = {"ok": False, "mod_dir": str(mod), "errors": [], "warnings": [], "info": []}
    errors: list[str] = result["errors"]
    if not mod.is_dir():
        errors.append(f"Mod directory does not exist: {mod}")
        return result
    values, parse_error = _lua_info(mod)
    if parse_error:
        errors.append(parse_error)
    for key in ("name", "description", "author", "version", "api_version", "dst_compatible", "icon_atlas", "icon"):
        if key not in values or values[key] in (None, ""):
            errors.append(f"modinfo.lua is missing required field: {key}")
    if values.get("api_version") != 10:
        errors.append("modinfo.lua api_version must equal 10")
    if values.get("dst_compatible") is not True:
        errors.append("modinfo.lua dst_compatible must be true")
    for key in ("icon_atlas", "icon"):
        if values.get(key):
            icon_path = _safe_mod_path(mod, str(values[key]))
            if icon_path is None or not icon_path.is_file():
                errors.append(f"{key} file does not exist within mod_dir: {values[key]}")
    preview_path = Path(preview).expanduser().resolve() if preview else mod / "preview.jpg"
    if auto_preview:
        if not preview_path.exists():
            icon_candidates = (mod / "modicon.png", mod / "images" / "modicon.png")
            preview_path = next((candidate for candidate in icon_candidates if candidate.is_file()), mod / "preview.png")
            if not preview_path.exists():
                _make_placeholder_png(preview_path)
            result["info"].append(f"Using/generated preview image: {preview_path}")
        if _check_preview(preview_path):
            preview_path = mod / "preview.auto.png"
            suffix = 1
            while preview_path.exists():
                preview_path = mod / f"preview.auto-{suffix}.png"
                suffix += 1
            _make_placeholder_png(preview_path)
            result["info"].append(f"Using/generated preview image: {preview_path}")
    errors.extend(_check_preview(preview_path))
    result["preview"] = str(preview_path.resolve())
    result["excluded_junk"] = _junk_items(mod)
    script_dir = Path(__file__).resolve().parent
    if not skip_lint:
        ok, output = _run_audit(script_dir / "dst_lint.py", ["--strict"], mod)
        if not ok:
            errors.append("Strict lint failed: " + output)
    else:
        result["warnings"].append("Strict lint explicitly skipped")
    if not skip_assets:
        ok, output = _run_audit(script_dir / "dst_asset_audit.py", [], mod)
        if not ok:
            errors.append("Asset audit failed: " + output)
    else:
        result["warnings"].append("Asset audit explicitly skipped")
    result["modinfo"] = values
    result["ok"] = not errors
    return result


def _vdf_quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r") + '"'


def _runtime_files(mod_dir: Path, staging: Path) -> list[str]:
    copied: list[str] = []
    for source in sorted(mod_dir.rglob("*")):
        rel = source.relative_to(mod_dir)
        if any(part in EXCLUDED_DIRS for part in rel.parts) or source.name in EXCLUDED_NAMES or source.name.startswith("preview.auto") or source.suffix.lower() in EXCLUDED_SUFFIXES:
            continue
        target = staging / rel
        if source.is_symlink():
            resolved = source.resolve()
            try:
                resolved.relative_to(mod_dir.resolve())
            except ValueError as exc:
                raise ValueError(f"Symlink escapes mod_dir: {rel}") from exc
            if resolved.is_dir():
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(resolved, target)
            copied.append(rel.as_posix())
        elif source.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            copied.append(rel.as_posix())
    return copied


def prepare_publish_bundle(mod_dir: str | Path, *, preview: str | Path | None = None, title: str | None = None,
                           description: str | None = None, changenote: str = "", visibility: str = "hidden",
                           published_id: str | None = None, staging_parent: str | Path | None = None,
                           auto_preview: bool = False, skip_lint: bool = False, skip_assets: bool = False) -> dict[str, Any]:
    mod = Path(mod_dir).expanduser().resolve()
    check = preflight_check(mod, preview=preview, skip_lint=skip_lint, skip_assets=skip_assets, auto_preview=auto_preview)
    if not check["ok"]:
        raise ValueError("Pre-flight failed: " + "; ".join(check["errors"]))
    if visibility not in VISIBILITY:
        raise ValueError(f"Unsupported visibility: {visibility}")
    item_id = published_id
    if item_id is None:
        id_file = mod / "publishedfileid.txt"
        item_id = id_file.read_text(encoding="utf-8").strip() if id_file.is_file() else "0"
    if not re.fullmatch(r"\d+", item_id):
        raise ValueError("publishedfileid must contain digits only")
    parent = Path(staging_parent).expanduser().resolve() if staging_parent else None
    if parent is not None:
        parent.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="dst-workshop-", dir=str(parent) if parent else None)).resolve()
    content = root / "content"
    content.mkdir()
    try:
        copied = _runtime_files(mod, content)
        preview_path = Path(check["preview"]).resolve()
        vdf = root / "workshop.vdf"
        entries = [("appid", APP_ID), ("publishedfileid", item_id), ("contentfolder", str(content)),
                   ("previewfile", str(preview_path)), ("visibility", VISIBILITY[visibility]),
                   ("title", title if title is not None else str(check["modinfo"].get("name", ""))),
                   ("description", description if description is not None else str(check["modinfo"].get("description", ""))),
                   ("changenote", changenote)]
        vdf.write_text('"workshopitem"\n{\n' + "".join(f"\t{_vdf_quote(k)}\t{_vdf_quote(v)}\n" for k, v in entries) + "}\n", encoding="utf-8")
        return {"staging_dir": str(root), "content_dir": str(content), "vdf": str(vdf), "preview": str(preview_path),
                "publishedfileid": item_id, "files": copied, "visibility": visibility}
    except Exception:
        shutil.rmtree(root, ignore_errors=True)
        raise


def discover_steamcmd(explicit: str | None = None) -> str | None:
    for candidate in (explicit, os.environ.get("STEAMCMD_PATH"), shutil.which("steamcmd"), shutil.which("steamcmd.exe"),
                      r"C:\steamcmd\steamcmd.exe", r"C:\Program Files (x86)\SteamCMD\steamcmd.exe",
                      r"C:\Program Files (x86)\Steam\steamapps\common\Don't Starve Mod Tools\steamcmd.exe",
                      r"C:\Program Files (x86)\Steam\steamapps\common\Don't Starve Mod Tools\tools\steamcmd.exe"):
        if candidate and Path(candidate).is_file():
            return str(Path(candidate).resolve())
    return None


def publish(mod_dir: str | Path, *, dry_run: bool = True, confirm_publish: bool = False, steam_user: str | None = None,
            steamcmd: str | None = None, **options: Any) -> dict[str, Any]:
    if not dry_run and (not confirm_publish or not steam_user):
        raise ValueError("Live publishing requires --confirm-publish and --steam-user")
    check = preflight_check(mod_dir, preview=options.get("preview"), auto_preview=options.get("auto_preview", False),
                            skip_lint=options.get("skip_lint", False), skip_assets=options.get("skip_assets", False))
    if not check["ok"]:
        return {"ok": False, "preflight": check}
    bundle_options = {k: v for k, v in options.items() if k in {
        "preview", "title", "description", "changenote", "visibility", "published_id", "staging_parent", "auto_preview"}}
    bundle_options.update(skip_lint=True, skip_assets=True)
    bundle = prepare_publish_bundle(mod_dir, **bundle_options)
    exe = discover_steamcmd(steamcmd)
    if not exe and not dry_run:
        shutil.rmtree(bundle["staging_dir"], ignore_errors=True)
        return {"ok": False, "error": "steamcmd not found; set --steamcmd or STEAMCMD_PATH", "preflight": check}
    # Keep a usable VDF/content bundle after dry-run so the printed command can be run as-is.
    command = [exe or "steamcmd", "+login", steam_user or "<steam-user>", "+workshop_build_item", bundle["vdf"], "+quit"]
    if dry_run:
        return {"ok": True, "dry_run": True, "command": command, "preflight": check, **bundle}
    completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    output = completed.stdout + "\n" + completed.stderr
    match = re.search(r"published\s*file\s*id\s*[=:]?\s*(\d+)", output, re.I)
    if completed.returncode == 0 and match:
        item_id = match.group(1)
        (Path(mod_dir) / "publishedfileid.txt").write_text(item_id + "\n", encoding="utf-8")
        ok = True
    else:
        item_id, ok = None, False
    if not options.get("keep_staging"):
        shutil.rmtree(bundle["staging_dir"], ignore_errors=True)
    return {"ok": ok, "dry_run": False, "returncode": completed.returncode, "publishedfileid": item_id,
            "output": output, "command": command, "preflight": check, **bundle}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mod_dir", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", default=True)
    mode.add_argument("--confirm-publish", action="store_true")
    parser.add_argument("--steam-user")
    parser.add_argument("--steamcmd")
    parser.add_argument("--preview", type=Path)
    parser.add_argument("--auto-preview", action="store_true")
    parser.add_argument("--visibility", choices=VISIBILITY, default="hidden")
    parser.add_argument("--changenote", default="")
    parser.add_argument("--published-id")
    parser.add_argument("--skip-lint", action="store_true")
    parser.add_argument("--skip-assets", action="store_true")
    parser.add_argument("--keep-staging", nargs="?", const=".")
    parser.add_argument("--json", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
    args = _parser().parse_args(argv)
    keep = args.keep_staging is not None
    try:
        result = publish(args.mod_dir, dry_run=not args.confirm_publish, confirm_publish=args.confirm_publish,
                         steam_user=args.steam_user, steamcmd=args.steamcmd, preview=args.preview, auto_preview=args.auto_preview,
                         visibility=args.visibility, changenote=args.changenote, published_id=args.published_id,
                         skip_lint=args.skip_lint, skip_assets=args.skip_assets, keep_staging=keep,
                         staging_parent=Path(args.keep_staging) if args.keep_staging and args.keep_staging != "." else None)
    except (ValueError, OSError) as exc:
        result = {"ok": False, "error": str(exc)}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
