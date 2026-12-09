#!/usr/bin/env python3
"""Create a clean, shareable ZIP archive for a DST mod."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import sys
import tempfile
from typing import Any
import zipfile


_EXCLUDED_DIRS = {"__pycache__", ".git", "studio_backups", ".dsh-backups", "studio_output"}
_EXCLUDED_NAMES = {".DS_Store", "Thumbs.db", ".env", "llm_profiles.json", "cluster_token.txt", "slot_line_map.json", ".dst_slot_line_map.json"}
_EXCLUDED_SUFFIXES = {".bak", ".tmp", ".pyc", ".log"}
_LUA_ASSIGNMENT_RE = re.compile(r"^(name|version|author|all_clients_require_mod|client_only_mod)\s*=\s*(.*?)\s*$", re.M)


def _parse_lua_scalar(raw: str) -> Any:
    raw = raw.split("--", 1)[0].strip()
    if raw == "true":
        return True
    if raw == "false":
        return False
    strings = re.findall(r'''(["'])(.*?)(?<!\\)\1''', raw)
    if strings:
        value = strings[0][1]
        return re.sub(r"\\([\\\"'nrt])", lambda m: {"n": "\n", "r": "\r", "t": "\t"}.get(m.group(1), m.group(1)), value)
    return None


def _read_modinfo(modinfo: Path) -> dict[str, Any]:
    text = modinfo.read_text(encoding="utf-8-sig", errors="replace")
    fields: dict[str, Any] = {}
    for match in _LUA_ASSIGNMENT_RE.finditer(text):
        key, raw = match.groups()
        parsed = _parse_lua_scalar(raw)
        if parsed is not None or key not in fields:
            fields[key] = parsed
    fields.setdefault("name", None)
    fields.setdefault("version", None)
    fields.setdefault("author", None)
    fields.setdefault("all_clients_require_mod", None)
    fields.setdefault("client_only_mod", None)
    return fields


def _safe_folder_name(name: str) -> str:
    safe = re.sub(r"[^\w.-]+", "_", name, flags=re.UNICODE).strip("._-")
    return safe or "dst_mod"


def _is_excluded(path: Path, relative: Path) -> bool:
    parts = relative.parts
    if path.name in _EXCLUDED_DIRS or path.name.startswith("__dst_qa_"):
        return True
    if any(part in _EXCLUDED_DIRS or part.startswith("__dst_qa_") for part in parts[:-1]):
        return True
    if path.name in _EXCLUDED_NAMES:
        return True
    return path.suffix.lower() in _EXCLUDED_SUFFIXES


def _collect_files(root: Path) -> tuple[list[tuple[Path, str]], list[str]]:
    files: list[tuple[Path, str]] = []
    excluded: list[str] = []
    root_resolved = root.resolve()
    for current, dirs, names in os.walk(root, followlinks=False):
        current_path = Path(current)
        rel_current = current_path.relative_to(root)
        kept_dirs: list[str] = []
        for dirname in dirs:
            candidate = current_path / dirname
            relative = rel_current / dirname
            if candidate.is_symlink():
                resolved = candidate.resolve(strict=True)
                if not resolved.is_relative_to(root_resolved):
                    raise ValueError(f"Symbolic link escapes mod directory: {relative.as_posix()}")
                # Avoid silently traversing aliases and possible cycles.
                excluded.append(relative.as_posix() + "/")
                continue
            if _is_excluded(candidate, relative):
                excluded.append(relative.as_posix() + "/")
                continue
            kept_dirs.append(dirname)
        dirs[:] = kept_dirs
        for filename in names:
            candidate = current_path / filename
            relative = rel_current / filename
            if candidate.is_symlink():
                resolved = candidate.resolve(strict=True)
                if not resolved.is_relative_to(root_resolved):
                    raise ValueError(f"Symbolic link escapes mod directory: {relative.as_posix()}")
                if not resolved.is_file():
                    excluded.append(relative.as_posix())
                    continue
                candidate = resolved
            if _is_excluded(root / relative, relative):
                excluded.append(relative.as_posix())
                continue
            if not candidate.is_file():
                continue
            archive_rel = PurePosixPath(*relative.parts).as_posix()
            if archive_rel.startswith("/") or ".." in PurePosixPath(archive_rel).parts:
                raise ValueError(f"Unsafe archive path: {archive_rel}")
            files.append((candidate, archive_rel))
    return sorted(files, key=lambda item: item[1].casefold()), sorted(excluded)


def _format_test_result(result: dict[str, Any] | None) -> str:
    if not result:
        return "未提供专服实测结果。"
    status = result.get("status", "UNKNOWN")
    marker = result.get("ready_marker") or "无"
    elapsed = result.get("elapsed_sec")
    text = f"专服实测：{status}；就绪标记：{marker}；耗时：{elapsed if elapsed is not None else '未知'} 秒。"
    err = result.get("first_lua_error")
    if err:
        text += f" 首个 Lua 错误：{err.get('headline', '未知错误')}。"
    return text


def _build_guide(
    info: dict[str, Any], lint_result: dict[str, Any] | None, server_test_result: dict[str, Any] | None
) -> str:
    lint_line = "未运行 Lint。"
    if lint_result:
        counts = lint_result.get("counts", {})
        lint_line = (
            f"Lint：{'通过' if lint_result.get('ok') else '未通过'}；"
            f"错误 {counts.get('error', 0)}，警告 {counts.get('warning', 0)}，提示 {counts.get('info', 0)}。"
        )
    if info.get("all_clients_require_mod"):
        multiplayer = "本 Mod 要求所有玩家安装并启用。"
    elif info.get("client_only_mod"):
        multiplayer = "这是客户端 Mod；请按服务器规则确认是否允许客户端单独启用。"
    else:
        multiplayer = "联机时请让房主与加入者按 Mod 配置要求安装；如游戏提示缺少 Mod，请所有玩家安装并启用。"
    return "\n".join(
        [
            "DST Mod 安装与分享说明",
            "=" * 28,
            f"Mod 名称：{info.get('name') or '未填写'}",
            f"版本：{info.get('version') or '未填写'}",
            f"作者：{info.get('author') or '未填写'}",
            "",
            "安装步骤：",
            "1. 将本压缩包解压到 Don't Starve Together 的 mods 文件夹中。",
            "2. 确认解压后得到一个 Mod 文件夹，且 modinfo.lua 位于该文件夹内。",
            "3. 启动游戏，在模组列表中找到本 Mod 并启用；需要时重启游戏或服务器。",
            "4. 分享时发送整个 ZIP 文件，并告知好友按上述步骤安装相同版本。",
            "",
            f"{multiplayer}",
            lint_line,
            _format_test_result(server_test_result),
            "",
            "如遇问题，请核对游戏版本、Mod 版本及模组列表中的错误提示。",
            "",
        ]
    )


def package_mod(
    mod_dir: str | Path,
    output_zip: str | Path | None = None,
    *,
    include_guide: bool = True,
    run_lint: bool = True,
    server_test_result: dict | None = None,
    game_home: str | Path | None = None,
) -> dict[str, Any]:
    """Validate and package a mod directory, returning archive and audit metadata."""
    root = Path(mod_dir).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"Mod directory does not exist: {mod_dir}")
    files, excluded = _collect_files(root)
    if not any(arc == "modinfo.lua" for _, arc in files):
        raise ValueError("modinfo.lua not found in mod directory")
    modinfo = root / "modinfo.lua"
    info = _read_modinfo(modinfo)
    folder_name = _safe_folder_name(root.name)
    if output_zip is None:
        zip_path = root.parent / f"{folder_name}.zip"
    else:
        zip_path = Path(output_zip).expanduser().absolute()
    if zip_path.resolve() == root or root in zip_path.resolve().parents:
        raise ValueError("Output ZIP must be outside the mod directory")
    zip_path.parent.mkdir(parents=True, exist_ok=True)

    lint_result: dict[str, Any] | None = None
    if run_lint:
        scripts_dir = Path(__file__).resolve().parent
        if str(scripts_dir) not in sys.path:
            sys.path.insert(0, str(scripts_dir))
        import dst_lint

        lint_result = dst_lint.lint_target(root, game_home=game_home, strict=True)

    guide_text = _build_guide(info, lint_result, server_test_result) if include_guide else ""
    guide_relpath = "安装与分享说明.txt"
    archive_files = files
    if include_guide:
        if any(relative == guide_relpath for _, relative in files):
            archive_files = [(source, relative) for source, relative in files if relative != guide_relpath]
            excluded.append(guide_relpath)
            excluded.sort()
    archived_paths = [PurePosixPath(folder_name, relative).as_posix() for _, relative in archive_files]
    if include_guide:
        archived_paths.append(PurePosixPath(folder_name, guide_relpath).as_posix())

    fd, temporary_name = tempfile.mkstemp(prefix=f".{zip_path.name}.", suffix=".tmp", dir=zip_path.parent)
    os.close(fd)
    temporary_zip = Path(temporary_name)
    try:
        with zipfile.ZipFile(temporary_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            for source, relative in archive_files:
                archive_name = PurePosixPath(folder_name, relative).as_posix()
                archive.writestr(archive_name, source.read_bytes())
            if include_guide:
                archive.writestr(PurePosixPath(folder_name, guide_relpath).as_posix(), guide_text.encode("utf-8"))
        os.replace(temporary_zip, zip_path)
    except Exception:
        temporary_zip.unlink(missing_ok=True)
        raise

    digest = hashlib.sha256()
    total_bytes = 0
    with zip_path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
            total_bytes += len(chunk)
    return {
        "ok": True,
        "zip_path": str(zip_path),
        "zip_name": zip_path.name,
        "mod_name": info.get("name") or folder_name,
        "folder_name": folder_name,
        "version": info.get("version"),
        "file_count": len(archived_paths),
        "files": archived_paths,
        "excluded_files": excluded,
        "total_bytes": total_bytes,
        "sha256": digest.hexdigest(),
        "lint_ok": lint_result.get("ok") if lint_result else None,
        "lint_counts": lint_result.get("counts") if lint_result else None,
        "guide_text": guide_text,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Package a DST mod as a clean shareable ZIP")
    parser.add_argument("mod_dir", help="Mod directory containing modinfo.lua")
    parser.add_argument("--out", help="Output ZIP path")
    parser.add_argument("--no-lint", action="store_true", help="Skip strict static lint")
    parser.add_argument("--json", action="store_true", help="Emit JSON result")
    args = parser.parse_args(argv)
    try:
        result = package_mod(args.mod_dir, args.out, run_lint=not args.no_lint)
    except (OSError, ValueError) as exc:
        result = {"ok": False, "error": str(exc)}
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(f"ZIP packaging failed: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"Created {result['zip_path']} ({result['file_count']} files, {result['total_bytes']} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
