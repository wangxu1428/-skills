"""Apply only deterministic, semantics-preserving workspace cleanups."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import sys
from typing import Any, Iterable, Sequence

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import dst_envelope

AUTOFIX_RULES: list[dict[str, str]] = [
    {"id": "AF01_UTF8_BOM_STRIP", "name": "Strip UTF-8 BOM", "description": "Remove UTF-8 BOMs from Lua, JSON, and XML files."},
    {"id": "AF02_DETERMINISTIC_FORMAT_CLEAN", "name": "Clean deterministic formatting", "description": "Strip trailing spaces and normalize the final newline."},
    {"id": "AF03_REBUILD_GENERATED_MANIFEST", "name": "Rebuild generated manifest", "description": "Rebuild stale outputs from a valid content_pack.json declaration."},
]
_TEXT_SUFFIXES = {".lua", ".json", ".xml"}
_KNOWN_TECH = (
    "NONE", "SCIENCE_ONE", "SCIENCE_TWO", "MAGIC_TWO", "MAGIC_THREE", "LOST", "ANCIENT_TWO",
    "ANCIENT_FOUR", "CELESTIAL_ONE", "CELESTIAL_THREE", "CARTOGRAPHY_TWO", "SEAFARING_ONE",
    "SEAFARING_TWO", "FISHING_ONE", "TURFCRAFTING_ONE", "TURFCRAFTING_TWO", "SPIDERCRAFT_ONE",
    "BOOKCRAFT_ONE", "CARPENTRY_TWO", "LUNARFORGING_TWO", "SHADOWFORGING_TWO",
)


def _skip_part(part: str) -> bool:
    return part in {".dst_studio_runs", ".git", "__pycache__", "node_modules"} or part.startswith(".tmp")


class _Workspace:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.overlay: dict[Path, bytes] = {}

    def files(self, suffixes: Iterable[str] | None = None) -> list[Path]:
        wanted = {suffix.lower() for suffix in suffixes} if suffixes is not None else None
        result: list[Path] = []
        for current, dirs, names in os.walk(self.root):
            dirs[:] = sorted(name for name in dirs if not _skip_part(name))
            for name in sorted(names):
                path = Path(current) / name
                if wanted is None or path.suffix.lower() in wanted:
                    result.append(path)
        return sorted(result, key=lambda path: path.relative_to(self.root).as_posix())

    def read_bytes(self, path: Path) -> bytes:
        return self.overlay[path] if path in self.overlay else path.read_bytes()

    def read_text(self, path: Path) -> str | None:
        try:
            return self.read_bytes(path).decode("utf-8")
        except (OSError, UnicodeDecodeError):
            return None

    def set_bytes(self, path: Path, content: bytes) -> bool:
        try:
            old = self.read_bytes(path)
        except OSError:
            old = None
        if old == content:
            return False
        self.overlay[path] = content
        return True

    def commit(self) -> None:
        for path, content in sorted(self.overlay.items(), key=lambda item: item[0].as_posix()):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        self.overlay.clear()

    def discard(self) -> None:
        self.overlay.clear()

    def relative(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()


def _record(tree: _Workspace, rule: str, path: Path, detail: str, applied: list[dict[str, str]]) -> None:
    applied.append({"rule": rule, "file": tree.relative(path), "detail": detail})


def _apply_bom_strip(tree: _Workspace, applied: list[dict[str, str]]) -> bool:
    changed = False
    for path in tree.files(_TEXT_SUFFIXES):
        raw = tree.read_bytes(path)
        if raw.startswith(b"\xef\xbb\xbf") and tree.set_bytes(path, raw[3:]):
            changed = True
            _record(tree, "AF01_UTF8_BOM_STRIP", path, "removed UTF-8 BOM", applied)
    return changed


def _lua_string_spans(text: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    i, n = 0, len(text)
    while i < n:
        if text.startswith("--", i):
            comment = re.match(r"--\[(=*)\[", text[i:])
            if comment:
                close = "]" + comment.group(1) + "]"
                end = text.find(close, i + comment.end())
                i = n if end < 0 else end + len(close)
            else:
                end = text.find("\n", i + 2)
                i = n if end < 0 else end + 1
        elif text[i] in "'\"":
            start, quote = i, text[i]
            i += 1
            while i < n:
                if text[i] == "\\":
                    i += 2
                elif text[i] == quote:
                    i += 1
                    break
                else:
                    i += 1
            spans.append((start, min(i, n)))
        elif text[i] == "[" and (opening := re.match(r"\[(=*)\[", text[i:])):
            close = "]" + opening.group(1) + "]"
            end = text.find(close, i + opening.end())
            end = n if end < 0 else end + len(close)
            spans.append((i, end))
            i = end
        else:
            i += 1
    return spans


def _apply_format_clean(tree: _Workspace, applied: list[dict[str, str]]) -> bool:
    changed = False
    for path in tree.files(_TEXT_SUFFIXES):
        text = tree.read_text(path)
        if text is None or not text:
            continue
        normalized = text.replace("\r\n", "\n").replace("\r", "\n")
        spans = _lua_string_spans(normalized) if path.suffix.lower() == ".lua" else []
        lines = []
        offset = 0
        for line in normalized.split("\n"):
            original_length = len(line)
            trim_at = len(line.rstrip(" \t"))
            if not any(start < offset + original_length and end > offset + trim_at for start, end in spans):
                line = line[:trim_at]
            lines.append(line)
            offset += original_length + 1
        cleaned = "\n".join(lines).rstrip("\n") + "\n"
        if tree.set_bytes(path, cleaned.encode("utf-8")):
            changed = True
            _record(tree, "AF02_DETERMINISTIC_FORMAT_CLEAN", path, "trimmed trailing whitespace and normalized final newline", applied)
    return changed


def _apply_manifest_rebuild(root: Path, tree: _Workspace, applied: list[dict[str, str]], dry_run: bool) -> bool:
    pack_path = root / "content_pack.json"
    if not pack_path.is_file():
        return False
    try:
        import dst_content_pack
        pack = json.loads(tree.read_bytes(pack_path).decode("utf-8-sig"))
        errors, _warnings = dst_content_pack.validate_pack(pack)
        if errors:
            return False
        planned = dst_content_pack.plan_files(pack, root, force=False)
        stale = []
        for output_path, output_text in planned:
            try:
                current = tree.read_bytes(output_path)
            except OSError:
                current = None
            if current != output_text.replace("\r\n", "\n").encode("utf-8"):
                stale.append(output_path)
    except (ImportError, OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return False
    if not stale:
        return False
    if dry_run:
        for output_path in stale:
            _record(tree, "AF03_REBUILD_GENERATED_MANIFEST", output_path, "would rebuild missing or stale generated output", applied)
        return True
    try:
        report = dst_content_pack.build_pack(pack, root, force=False)
    except Exception:
        return False
    for row in report.get("files", []):
        if row.get("status") in {"created", "updated"}:
            _record(tree, "AF03_REBUILD_GENERATED_MANIFEST", root / row["path"], str(row.get("status")), applied)
    return any(row.get("status") in {"created", "updated"} for row in report.get("files", []))


def _mask_lua(text: str) -> str:
    out = list(text)
    i, n = 0, len(text)

    def blank(start: int, end: int) -> None:
        for index in range(start, end):
            if out[index] not in "\r\n":
                out[index] = " "

    while i < n:
        if text.startswith("--", i):
            match = re.match(r"--\[(=*)\[", text[i:])
            close = "]" + match.group(1) + "]" if match else "\n"
            end = text.find(close, i + (match.end() if match else 2))
            end = n if end < 0 else end + (len(close) if match else 0)
            blank(i, end)
            i = end
        elif text[i] in "'\"":
            quote, start = text[i], i
            i += 1
            while i < n:
                if text[i] == "\\":
                    i += 2
                elif text[i] == quote:
                    i += 1
                    break
                else:
                    i += 1
            blank(start, min(i, n))
        elif text[i] == "[" and (match := re.match(r"\[(=*)\[", text[i:])):
            close = "]" + match.group(1) + "]"
            end = text.find(close, i + match.end())
            end = n if end < 0 else end + len(close)
            blank(i, end)
            i = end
        else:
            i += 1
    return "".join(out)


def _has_lua_match(text: str, pattern: str, flags: int = 0) -> bool:
    code = _mask_lua(text)
    return any(code[match.start():match.end()].strip() for match in re.finditer(pattern, text, flags))


def _edit_distance_one(left: str, right: str) -> bool:
    if abs(len(left) - len(right)) > 1:
        return False
    if len(left) == len(right):
        return sum(a != b for a, b in zip(left, right)) == 1
    shorter, longer = (left, right) if len(left) < len(right) else (right, left)
    i = j = skips = 0
    while i < len(shorter) and j < len(longer):
        if shorter[i] == longer[j]:
            i += 1
            j += 1
        else:
            skips += 1
            j += 1
            if skips > 1:
                return False
    return True


def _review_finding(code: str, file: str, message: str, suggestions: Sequence[str], line: int = 1) -> dict[str, Any]:
    return {"code": code, "severity": "warning", "file": file, "line": line,
            "message": message, "safe_fix_candidates": list(suggestions[:3])}


def _semantic_reviews(root: Path) -> list[dict[str, Any]]:
    reviews: list[dict[str, Any]] = []
    for path in sorted(root.rglob("*.lua")):
        if any(_skip_part(part) for part in path.relative_to(root).parts):
            continue
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError):
            continue
        code = _mask_lua(text)
        rel = path.relative_to(root).as_posix()
        if _has_lua_match(text, r"\bRegisterInventoryItemAtlas\s*\(") and "GLOBAL.resolvefilepath" not in code and re.search(r"[\"']images/[^\"']+\.xml[\"']", text):
            reviews.append(_review_finding("AUTO_REVIEW_ATLAS_RESOLVEFILEPATH", rel,
                "Inventory atlas path may need runtime resolution.", ["Verify the declared atlas path against the mod asset layout.", "Check whether the DST environment requires GLOBAL.resolvefilepath for this path."]))
        if rel == "modmain.lua":
            lines = text.splitlines()
            recipe = next((i for i, line in enumerate(lines) if _has_lua_match(line, r"\b(?:AddRecipe2|AddRecipe)\s*\(|modimport\s*\(\s*[\"'][^\"']*recipe", re.I)), None)
            if recipe is not None:
                for index, line in enumerate(lines[recipe + 1:], recipe + 1):
                    if _has_lua_match(line, r"modimport\s*\(\s*[\"'][^\"']*atlas", re.I):
                        reviews.append(_review_finding("AUTO_REVIEW_ATLAS_IMPORT_ORDER", rel,
                            "Atlas import appears after recipe setup.", ["Verify the atlas import runs before recipe registration.", "Check the import order against the recipes that reference the atlas."], index + 1))
                        break
            for match in re.finditer(r"Asset\s*\(\s*[\"'](ATLAS|IMAGE)[\"']\s*,\s*[\"']([^\"']+\.(?:xml|tex))[\"']\s*\)", text, re.I):
                if not code[match.start():match.end()].strip():
                    continue
                kind, asset = match.group(1).upper(), match.group(2).replace("\\", "/")
                partner_kind = "IMAGE" if kind == "ATLAS" else "ATLAS"
                partner = str(Path(asset).with_suffix(".tex" if kind == "ATLAS" else ".xml")).replace("\\", "/")
                declared = _has_lua_match(text, rf"Asset\s*\(\s*[\"']{partner_kind}[\"']\s*,\s*[\"']{re.escape(partner)}[\"']\s*\)", re.I)
                if (root / partner).is_file() and not declared:
                    reviews.append(_review_finding("AUTO_REVIEW_ASSET_PAIR", rel,
                        f"An existing paired asset declaration may be missing for {asset}.", [f"Verify whether {partner_kind} asset {partner} belongs in the Assets list.", "Check the atlas and image pairing before changing the manifest."]))
                    break
        if rel.startswith("scripts/prefabs/") and all(_has_lua_match(text, pattern) for pattern in (
            r"\bSetBank\s*\(\s*[\"']backpack[\"']\s*\)",
            r"\bSetBuild\s*\(\s*[\"']backpack[\"']\s*\)",
            r"\bAsset\s*\(\s*[\"']ANIM[\"']\s*,\s*[\"']anim/backpack\.zip[\"']\s*\)",
        )):
            reviews.append(_review_finding("AUTO_REVIEW_BACKPACK_ANIMATION", rel,
                "Backpack animation names may require a DST-specific pairing.", ["Verify the intended bank, build, and animation archive against the target prefab.", "Check vanilla animation names before changing these identifiers."]))
        for match in re.finditer(r"\bTECH\.([A-Z][A-Z0-9_]*)\b", code):
            typo = match.group(1)
            candidates = [known for known in _KNOWN_TECH if _edit_distance_one(typo, known)]
            if typo not in _KNOWN_TECH and candidates:
                reviews.append(_review_finding("AUTO_REVIEW_TECH_IDENTIFIER", rel,
                    f"TECH.{typo} resembles a known identifier and needs confirmation.",
                    [f"Review whether TECH.{typo} should be TECH.{candidate}." for candidate in candidates[:3]],
                    text.count("\n", 0, match.start()) + 1))
    return reviews


def _safe_candidates(item: dict[str, Any]) -> list[str]:
    code = str(item.get("code", "")).upper()
    candidates = dst_envelope.build_candidates(item)
    if candidates:
        return candidates[:3]
    if code.startswith("MODINFO_"):
        return ["Set modinfo fields to the intended DST API and compatibility values.", "Check the mod metadata against the target DST release."]
    if "PRISTINE" in code or "MASTERSIM" in code:
        return ["Review the shared setup and SetPristine boundary.", "Keep server-only components after the master simulation guard."]
    if "PREFAB" in code:
        return ["Verify the prefab name and its scripts/prefabs file path.", "Update PrefabFiles only after confirming the intended prefab set."]
    if "ATLAS" in code or "ASSET" in code or "TEXTURE" in code:
        return ["Check the referenced asset path and case.", "Verify that the XML atlas and image TEX file belong together."]
    if "TECH" in code:
        return ["Verify the TECH identifier against the target DST version."]
    if code.startswith("CONTENT_PACK_"):
        return ["Correct the content_pack.json declaration and validate it again.", "Resolve any generated-file ownership conflict before rebuilding outputs."]
    return []


def _collect_findings(root: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    import dst_lint
    import dst_cross_audit
    import dst_content_pack

    lint = dst_lint.lint_target(root)
    audit = dst_cross_audit.audit_mod(root)
    content_pack: dict[str, Any] = {"present": False, "errors": []}
    pack_path = root / "content_pack.json"
    if pack_path.is_file():
        content_pack["present"] = True
        try:
            pack = json.loads(pack_path.read_text(encoding="utf-8-sig"))
            pack_errors, _warnings = dst_content_pack.validate_pack(pack)
            if not pack_errors:
                try:
                    dst_content_pack.plan_files(pack, root, force=False)
                except dst_content_pack.PackError as exc:
                    content_pack["output_errors"] = exc.errors
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            pack_errors = [{"code": "JSON_INVALID", "path": "$", "message": str(exc)}]
        content_pack["errors"] = pack_errors
    issues: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()
    for item in [*lint.get("issues", []), *audit.get("issues", [])]:
        if item.get("severity") != "error" and item.get("code") != "CROSS_PREFAB_FILE_UNREGISTERED":
            continue
        normalized = dict(item)
        key = (normalized.get("code"), normalized.get("file"), normalized.get("line"), normalized.get("message"))
        if key not in seen:
            issues.append(normalized)
            seen.add(key)
    for item in [*content_pack["errors"], *content_pack.get("output_errors", [])]:
        normalized = {"code": "CONTENT_PACK_" + str(item.get("code", "INVALID")).upper(),
                      "severity": "error", "file": str(item.get("path", "content_pack.json")), "line": 1,
                      "message": str(item.get("message", "content pack output needs review"))}
        key = (normalized["code"], normalized["file"], normalized["line"], normalized["message"])
        if key not in seen:
            issues.append(normalized)
            seen.add(key)
    semantic = _semantic_reviews(root)
    for item in issues:
        item["safe_fix_candidates"] = _safe_candidates(item)
    for item in semantic:
        key = (item.get("code"), item.get("file"), item.get("line"), item.get("message"))
        if key not in seen:
            issues.append(item)
            seen.add(key)
    return issues, {"lint": lint, "audit": audit, "content_pack": content_pack}


def run_autofix(
    mod_dir: str | Path, *, dry_run: bool = False, max_iters: int = 2, rules: Sequence[str] | None = None,
) -> dict[str, Any]:
    root = Path(mod_dir).expanduser().resolve()
    if not root.is_dir():
        finding = {"code": "ENV_MISSING", "severity": "error", "file": str(root), "message": "mod directory does not exist"}
        return dst_envelope.make_envelope(tool="dst_autofix", status="FAIL", code="ENV_MISSING",
            summary="Mod directory does not exist.", workspace=root, findings=[finding])
    allowed = {item["id"] for item in AUTOFIX_RULES}
    selected = list(rules) if rules is not None else [item["id"] for item in AUTOFIX_RULES]
    unknown = sorted(set(selected) - allowed)
    if unknown:
        finding = {"code": "AUTOFIX_UNKNOWN_RULE", "severity": "error", "file": "",
                   "message": "Unknown rule id(s): " + ", ".join(unknown)}
        return dst_envelope.make_envelope(tool="dst_autofix", status="FAIL", code="AUTOFIX_UNKNOWN_RULE",
            summary="Unknown autofix rule selection.", workspace=root, findings=[finding])
    tree, applied = _Workspace(root), []
    try:
        for rule_id in selected:
            if rule_id == "AF01_UTF8_BOM_STRIP":
                _apply_bom_strip(tree, applied)
            elif rule_id == "AF02_DETERMINISTIC_FORMAT_CLEAN":
                _apply_format_clean(tree, applied)
        if not dry_run:
            tree.commit()
        if "AF03_REBUILD_GENERATED_MANIFEST" in selected:
            _apply_manifest_rebuild(root, tree, applied, dry_run)
        tree.discard()
        findings, raw = _collect_findings(root)
    except Exception as exc:
        tree.discard()
        findings = [{"code": "AUTOFIX_EXECUTION_ERROR", "severity": "error", "file": "",
                     "message": f"Autofix or verification failed: {type(exc).__name__}: {exc}"}]
        raw = {}
    status = "NEEDS_REVIEW" if findings else "PASS"
    unsafe = any(item.get("severity") == "error" and not item.get("safe_fix_candidates") for item in findings)
    code = "STATIC_FAIL" if unsafe else ("NEEDS_REVIEW" if findings else ("AUTOFIX_APPLIED" if applied else "AUTOFIX_CLEAN"))
    summary = f"Autofix completed with {len(applied)} change(s) and {len(findings)} review finding(s)."
    applied_codes = sorted({item["rule"] for item in applied}) if not dry_run else []
    return dst_envelope.make_envelope(
        tool="dst_autofix", status=status, code=code, summary=summary, workspace=root,
        revision=dst_envelope.compute_workspace_revision(root), applied_fixes=applied, findings=findings,
        artifacts={"lint": raw.get("lint", {}), "audit": raw.get("audit", {}), "content_pack": raw.get("content_pack", {})},
        metrics={"iterations": 1, "fix_count": len(applied),
                 "dry_run": bool(dry_run), "autofix_applied_codes": applied_codes},
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Apply mechanical deterministic repairs to a DST mod.")
    parser.add_argument("mod_dir", help="Path to the DST mod directory")
    parser.add_argument("--dry-run", action="store_true", help="Report proposed repairs without writing files")
    parser.add_argument("--max-iters", type=int, default=2)
    parser.add_argument("--rules", nargs="+", help="Limit execution to listed AF rule IDs")
    parser.add_argument("--json", action="store_true", help="Print the canonical JSON envelope")
    args = parser.parse_args(argv)
    result = run_autofix(args.mod_dir, dry_run=args.dry_run, max_iters=args.max_iters, rules=args.rules)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"{result['status']}: {result['summary']}")
        for finding in result["findings"]:
            print(f"  [{finding.get('code')}] {finding.get('file')}:{finding.get('line', 1)} {finding.get('message')}")
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
