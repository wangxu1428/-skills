#!/usr/bin/env python3
"""Analyze and safely add Chinese translations to a user-owned DST mod.

Uses only the Python standard library and writes only within the selected mod
(directory output paths supplied to extract-i18n are explicit user choices).
"""
from __future__ import annotations

import argparse
import ast
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from typing import Any, Sequence

EXIT_OK = 0
EXIT_ERROR = 2
I18N_FILE = Path("scripts/dst_studio_i18n_zh.lua")
IMPORT_LINE = 'modimport("scripts/dst_studio_i18n_zh.lua")'
BLOCK_START = "-- DST_MOD_STUDIO_I18N_BEGIN"
BLOCK_END = "-- DST_MOD_STUDIO_I18N_END"

KEY_RE = re.compile(
    r"\bSTRINGS\.(?P<key>(?:NAMES\.[A-Za-z_][\w]*|RECIPE_DESC\.[A-Za-z_][\w]*|"
    r"CHARACTERS\.[A-Za-z_][\w]*\.DESCRIBE\.[A-Za-z_][\w]*))\s*=\s*"
    r"(?P<value>\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|\[\[(?:.|\n)*?\]\])"
)
TUNABLE_RE = re.compile(
    r"\b(?P<name>[A-Za-z_][A-Za-z0-9_]*(?:damage|uses|hunger|health|sanity|speed|stacksize)"
    r"[A-Za-z0-9_]*|(?:damage|uses|hunger|health|sanity|speed|stacksize)[A-Za-z0-9_]*)\b"
    r"\s*(?:=|\(|,|:)\s*(?P<value>-?\d+(?:\.\d+)?)\b", re.IGNORECASE
)


def _mod_root(value: str | Path) -> Path:
    root = Path(value).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError(f"Mod path is not a directory: {root}")
    return root


def _lua_files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*.lua") if p.is_file())


def _lua_string(token: str) -> str:
    if token.startswith("[["):
        return token[2:-2]
    try:
        return ast.literal_eval(token)
    except (SyntaxError, ValueError):
        return token[1:-1]


def _relative(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _extract_entries(root: Path) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for path in _lua_files(root):
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        for match in KEY_RE.finditer(text):
            line_start = text.rfind("\n", 0, match.start()) + 1
            if text[line_start:match.start()].lstrip().startswith("--"):
                continue
            line = text.count("\n", 0, match.start()) + 1
            entries.append({"key": match.group("key"), "en": _lua_string(match.group("value")),
                            "zh": "", "source": {"file": _relative(path, root), "line": line}})
    return entries


def _matching_brace(text: str, open_index: int) -> int:
    depth = 0
    quote = ""
    escaped = False
    for index in range(open_index, len(text)):
        char = text[index]
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = ""
            continue
        if char in ("'", '\"'):
            quote = char
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return index
    return -1


def _top_level_entries(body: str) -> list[str]:
    found: list[str] = []
    depth = 0
    quote = ""
    escaped = False
    start = -1
    for index, char in enumerate(body):
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = ""
            continue
        if char in ("'", '\"'):
            quote = char
        elif char == "{":
            if depth == 0:
                start = index
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0 and start >= 0:
                found.append(body[start + 1:index])
                start = -1
    return found


def inspect_mod(mod_dir: str | Path) -> dict[str, Any]:
    root = _mod_root(mod_dir)
    info_path = root / "modinfo.lua"
    info_text = info_path.read_text(encoding="utf-8-sig", errors="replace") if info_path.is_file() else ""
    summary: dict[str, str] = {}
    for key in ("name", "description", "author", "version", "api_version", "dst_compatible",
                "all_clients_require_mod", "client_only_mod"):
        found = re.search(r"(?m)^\s*" + re.escape(key) + r"\s*=\s*([^\r\n]+)", info_text)
        if found:
            summary[key] = found.group(1).strip().rstrip(",")
    options: list[dict[str, Any]] = []
    config = re.search(r"configuration_options\s*=\s*\{", info_text)
    if config:
        open_index = info_text.find("{", config.start())
        close_index = _matching_brace(info_text, open_index)
        if close_index >= 0:
            for entry_body in _top_level_entries(info_text[open_index + 1:close_index]):
                item: dict[str, Any] = {}
                for key, value in re.findall(r"(name|label|hover|default|options)\s*=\s*(\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|[^,\s}]+)", entry_body):
                    item[key] = _lua_string(value) if value.startswith(("'", '\"')) else value
                if item:
                    options.append(item)
    lua_files = _lua_files(root)
    prefabs = sorted({_relative(p, root)[len("prefabs/"):-4] for p in lua_files
                      if _relative(p, root).startswith("prefabs/")})
    components = sorted({_relative(p, root)[len("components/"):-4] for p in lua_files
                         if _relative(p, root).startswith("components/")})
    tunables: list[dict[str, Any]] = []
    for path in lua_files:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        for line_no, line in enumerate(text.splitlines(), 1):
            code = line.split("--", 1)[0]
            for match in TUNABLE_RE.finditer(code):
                tunables.append({"name": match.group("name"), "value": float(match.group("value")),
                                 "file": _relative(path, root), "line": line_no})
    entries = _extract_entries(root)
    untranslated = [entry for entry in entries if re.search(r"[A-Za-z]{2,}", entry["en"])]
    return {"mod_dir": str(root), "modinfo": summary, "configuration_options": options,
            "prefabs": prefabs, "components": components, "tunable_constants": tunables,
            "untranslated_strings": {"count": len(untranslated), "entries": untranslated}}


def _atomic_write(path: Path, data: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, path)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def extract_i18n(mod_dir: str | Path, out: str | Path) -> list[dict[str, Any]]:
    root = _mod_root(mod_dir)
    entries = _extract_entries(root)
    output = Path(out).expanduser().resolve()
    _atomic_write(output, json.dumps(entries, ensure_ascii=False, indent=2) + "\n")
    return entries


def _lua_quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\r", "\\r").replace("\n", "\\n") + '"'


def _translation_lua(translations: list[dict[str, Any]]) -> str:
    lines = ["-- Generated by DST Mod Studio. Edit the translation JSON and reapply.", ""]
    for item in translations:
        key = item["key"]
        if not isinstance(key, str) or not re.fullmatch(
            r"(?:NAMES\.[A-Za-z_][\w]*|RECIPE_DESC\.[A-Za-z_][\w]*|CHARACTERS\.[A-Za-z_][\w]*\.DESCRIBE\.[A-Za-z_][\w]*)", key
        ):
            raise ValueError(f"Invalid translation key: {key!r}")
        zh = item.get("zh")
        if not isinstance(zh, str) or not zh.strip():
            continue
        lines.append(f"STRINGS.{key} = {_lua_quote(zh)}")
    return "\n".join(lines) + "\n"


def apply_i18n(mod_dir: str | Path, input_path: str | Path, *, dry_run: bool = False) -> dict[str, Any]:
    root = _mod_root(mod_dir)
    source = Path(input_path).expanduser().resolve(strict=True)
    data = json.loads(source.read_text(encoding="utf-8-sig"))
    if not isinstance(data, list) or any(not isinstance(item, dict) for item in data):
        raise ValueError("Translation input must be a JSON array of objects")
    lua = _translation_lua(data)
    main_path = root / "modmain.lua"
    if not main_path.is_file():
        raise ValueError(f"modmain.lua not found in Mod directory: {root}")
    original = main_path.read_text(encoding="utf-8-sig")
    block_re = re.compile(r"(?ms)^" + re.escape(BLOCK_START) + r"\s*\n.*?^" + re.escape(BLOCK_END) + r"\s*(?:\n|$)")
    body = block_re.sub("", original).rstrip()
    if not re.search(r"(?m)^\s*" + re.escape(IMPORT_LINE) + r"\s*(?:--.*)?$", body):
        addition = f"{BLOCK_START}\n{IMPORT_LINE}\n{BLOCK_END}"
        updated = (body + "\n\n" if body else "") + addition + "\n"
    else:
        updated = body + "\n"
    if not dry_run:
        generated = root / I18N_FILE
        if not generated.resolve().is_relative_to(root):
            raise ValueError("Generated translation path escapes Mod directory")
        backup = main_path.with_suffix(main_path.suffix + ".bak")
        if not backup.exists():
            _atomic_write(backup, original)
        _atomic_write(generated, lua)
        _atomic_write(main_path, updated)
    return {"dry_run": dry_run, "translations": sum(1 for item in data if isinstance(item.get("zh"), str) and item["zh"].strip()),
            "generated_file": str(root / I18N_FILE), "modmain_updated": not dry_run}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Analyze and add Chinese translations to a local DST Mod.")
    sub = parser.add_subparsers(dest="command", required=True)
    inspect = sub.add_parser("inspect", help="Summarize a Mod")
    inspect.add_argument("mod_dir")
    inspect.add_argument("--json", action="store_true")
    extract = sub.add_parser("extract-i18n", help="Export translation JSON template")
    extract.add_argument("mod_dir")
    extract.add_argument("--out", required=True)
    apply = sub.add_parser("apply-i18n", help="Apply translated JSON to a Mod")
    apply.add_argument("mod_dir")
    apply.add_argument("--in", dest="input_path", required=True)
    apply.add_argument("--dry-run", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
    args = _parser().parse_args(argv)
    try:
        if args.command == "inspect":
            result = inspect_mod(args.mod_dir)
            print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else _format_inspect(result))
        elif args.command == "extract-i18n":
            entries = extract_i18n(args.mod_dir, args.out)
            print(f"已导出 {len(entries)} 条词条：{Path(args.out)}")
        else:
            print(json.dumps(apply_i18n(args.mod_dir, args.input_path, dry_run=args.dry_run), ensure_ascii=False, indent=2))
        return EXIT_OK
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return EXIT_ERROR


def _format_inspect(result: dict[str, Any]) -> str:
    return "\n".join([f"Mod: {result['mod_dir']}", f"modinfo: {json.dumps(result['modinfo'], ensure_ascii=False)}",
                       f"configuration_options: {len(result['configuration_options'])}",
                       f"Prefabs: {', '.join(result['prefabs']) or '(none)'}",
                       f"Components: {', '.join(result['components']) or '(none)'}",
                       f"Tunable constants: {len(result['tunable_constants'])}",
                       f"Untranslated STRINGS entries: {result['untranslated_strings']['count']}"])


if __name__ == "__main__":
    raise SystemExit(main())
