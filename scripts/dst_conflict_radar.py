#!/usr/bin/env python3
"""Find likely cross-mod Lua registration and hook conflicts."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import sys
import time
from typing import Any

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))
import dst_lint  # noqa: E402
import dst_locator  # noqa: E402

SEVERITY_RANK = {"high": 0, "medium": 1, "low": 2}
PRIORITY = {"high": "P1", "medium": "P2", "low": "P3"}
HOOKS = ("AddComponentPostInit", "AddPrefabPostInit", "AddClassPostConstruct", "AddStategraphPostInit", "AddBrainPostInit")
SAFE_GLOBALS = set(dst_lint.KNOWN_SAFE_GLOBALS)


def _line(text: str, n: int) -> str:
    lines = text.splitlines()
    return lines[n - 1].strip()[:180] if 1 <= n <= len(lines) else ""


def _lua_files(mod: Path) -> list[Path]:
    root = mod.resolve()
    out: list[Path] = []
    for p in sorted(mod.rglob("*.lua")):
        if p.is_symlink():
            continue
        rel = p.relative_to(mod)
        if any(x.startswith((".", "__dst_qa_")) for x in rel.parts):
            continue
        try:
            resolved = p.resolve()
        except OSError:
            continue
        if root not in resolved.parents and resolved != root:
            continue
        out.append(p)
    return out


def _modinfo(mod: Path) -> tuple[str, dict[str, Any]]:
    path = mod / "modinfo.lua"
    text = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
    clean = dst_lint.strip_comments_preserve_lines(text)
    raw_lines = text.splitlines()
    clean_lines = clean.splitlines()

    def _unescape(raw: str) -> str:
        return re.sub(r"\\(.)", lambda m: {"n": "\n", "r": "\r", "t": "\t"}.get(m.group(1), m.group(1)), raw)

    def _extract_name(default: str) -> str:
        top_level: str | None = None
        fallback: str | None = None
        for clean_line, raw_line in zip(clean_lines, raw_lines):
            if not re.match(r"^\s*name\s*=", clean_line):
                continue
            is_top = bool(re.match(r"^name\s*=", clean_line))
            rhs = raw_line.split("=", 1)[1].strip() if "=" in raw_line else ""
            lit = re.match(r"^(['\"])((?:\\.|(?!\1).)*)\1", rhs)
            parsed: str | None = None
            if lit:
                parsed = _unescape(lit.group(2))
            else:
                tern = re.search(
                    r"\band\s+(['\"])((?:\\.|(?!\1).)*)\1\s+or\s+(['\"])((?:\\.|(?!\3).)*)\3",
                    rhs,
                )
                if tern:
                    parsed = _unescape(tern.group(2))
            if parsed is not None:
                if is_top:
                    top_level = parsed
                else:
                    fallback = parsed
        if top_level is not None:
            return top_level
        if fallback is not None:
            return fallback
        return default

    def value(key: str, default: Any) -> Any:
        matches = list(re.finditer(r"(?m)^" + re.escape(key) + r"\s*=\s*(true|false|['\"]([^'\"]*)['\"])", clean))
        if not matches:
            matches = list(re.finditer(r"\b" + re.escape(key) + r"\s*=\s*(true|false|['\"]([^'\"]*)['\"])", clean))
        if not matches:
            return default
        m = matches[-1]
        val = m.group(1)
        if val in {"true", "false"}:
            return val == "true"
        raw_matches = list(re.finditer(r"\b" + re.escape(key) + r"\s*=\s*['\"]([^'\"]*)['\"]", text))
        return raw_matches[-1].group(1) if raw_matches else default

    return _extract_name(mod.name), {
        "client_only_mod": value("client_only_mod", False),
        "all_clients_require_mod": value("all_clients_require_mod", True),
        "server_only_mod": value("server_only_mod", False),
    }


def _location(meta: dict[str, Any], rel: str, n: int, original: str) -> dict[str, Any]:
    return {"mod_name": meta["name"], "file": rel.replace("\\", "/"), "line": n, "snippet": _line(original, n)}


def _source_line(clean: str, original: str, pos: int) -> str:
    index = clean.count("\n", 0, pos)
    lines = original.splitlines()
    return lines[index] if index < len(lines) else ""

def _callback_end(text: str, start_line: int) -> int:
    toks, _ = dst_lint.tokenize_lua(text)
    depth, started, waiting_do = 0, False, False
    for tok in toks:
        if tok.line < start_line: continue
        if tok.kind != "ident": continue
        if tok.value == "function": depth += 1; started = True
        elif started and tok.value == "if": depth += 1
        elif started and tok.value in {"for", "while"}: depth += 1; waiting_do = True
        elif started and tok.value == "do":
            if waiting_do: waiting_do = False
            else: depth += 1
        elif started and tok.value == "repeat": depth += 1
        elif started and tok.value in {"end", "until"}:
            depth -= 1
            if depth <= 0: return tok.line
    return min(start_line + 60, len(text.splitlines()))


def scan_mods(
    mod_paths: list[Path],
    *,
    timeout_ms: int | None = None,
    max_files: int = 512,
    max_bytes: int = 32 * 1024 * 1024,
) -> dict[str, Any]:
    t0 = time.monotonic()
    deadline = (t0 + timeout_ms / 1000.0) if (timeout_ms is not None and timeout_ms > 0) else None
    complete = True
    truncation_reason: str | None = None
    files_scanned = 0
    bytes_scanned = 0
    mods: list[dict[str, Any]] = []
    sources: dict[str, tuple[Path, dict[str, Any]]] = {}
    for path in mod_paths:
        if not (path / "modinfo.lua").is_file(): continue
        name, flags = _modinfo(path)
        meta = {"id": path.name, "name": name, "priority": "P2", **flags}
        mods.append(meta); sources[path.name] = (path, meta)
    found: list[dict[str, Any]] = []
    def add(category: str, target: str, locations: list[dict[str, Any]], severity: str, advice: str) -> None:
        names = sorted({x["mod_name"] for x in locations})
        if names:
            found.append({"id": f"{category}:{target}:{len(found)+1}", "category": category, "severity": severity, "target": target,
                          "mods_involved": names, "locations": locations, "recommended_priority": PRIORITY[severity], "zh_advice": advice})

    regs: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    hooks: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    globals_: dict[str, list[dict[str, Any]]] = defaultdict(list)
    keys: dict[str, list[dict[str, Any]]] = defaultdict(list)
    contradictions: list[tuple[str, dict[str, Any]]] = []
    hook_write_re = re.compile(
        r"\b(?P<recv>target|self|inst)\.(?P<meth>[A-Za-z_]\w*)\s*=\s*function\s*\("
        r"|\bfunction\s+(?P<recv2>target|self|inst)[:.](?P<meth2>[A-Za-z_]\w*)\s*\("
    )
    for mid, (root, meta) in sources.items():
        if deadline is not None and time.monotonic() > deadline:
            complete = False
            truncation_reason = "timeout"
            break
        files = _lua_files(root)
        prefab_regs: list[tuple[str, dict[str, Any]]] = []
        file_cache: dict[Path, tuple[str, str]] = {}
        for file in files:
            if deadline is not None and time.monotonic() > deadline:
                complete = False
                truncation_reason = "timeout"
                break
            if files_scanned >= max_files:
                complete = False
                truncation_reason = "max_files_exceeded"
                break
            try:
                fsize = file.stat().st_size
            except OSError:
                continue
            if bytes_scanned + fsize > max_bytes:
                complete = False
                truncation_reason = "max_bytes_exceeded"
                break
            files_scanned += 1
            bytes_scanned += fsize
            original = file.read_text(encoding="utf-8", errors="replace")
            clean = dst_lint.strip_comments_preserve_lines(original)
            file_cache[file] = (original, clean)
            rel = file.relative_to(root).as_posix()
            def loc(pos: int) -> dict[str, Any]: return _location(meta, rel, clean.count("\n", 0, pos) + 1, original)
            if file.name != "modinfo.lua":
                for m in re.finditer(r"\bPrefab\s*\(", clean):
                    raw = re.search(r"\bPrefab\s*\(\s*['\"]([^'\"]+)['\"]", _source_line(clean, original, m.start()))
                    if raw: prefab_regs.append((raw.group(1), loc(m.start())))
                for m in re.finditer(r"\bPrefabFiles\s*=\s*\{", clean):
                    line_index = clean.count("\n", 0, m.start())
                    raw_tail = "\n".join(original.splitlines()[line_index:])
                    raw_table = re.search(r"\bPrefabFiles\s*=\s*\{([^}]*)\}", raw_tail, re.S)
                    if raw_table:
                        for pf in re.finditer(r"['\"]([^'\"]+)['\"]", raw_table.group(1)):
                            line = line_index + raw_tail.count("\n", 0, raw_table.start(1) + pf.start()) + 1
                            prefab_regs.append((pf.group(1), _location(meta, rel, line, original)))
                rpc_call = re.compile(r"\b(AddModRPCHandler|AddClientModRPCHandler|AddShardModRPCHandler)\s*\(")
                for m in rpc_call.finditer(clean):
                    raw = re.search(r"\b\w+\s*\(\s*['\"]([^'\"]+)['\"]\s*,\s*['\"]([^'\"]+)['\"]", _source_line(clean, original, m.start()))
                    if raw: regs[("rpc", raw.group(1) + ":" + raw.group(2))].append(loc(m.start()))
                for m in re.finditer(r"\bAddAction\s*\(", clean):
                    raw = re.search(r"\bAddAction\s*\(\s*['\"]([^'\"]+)['\"]", _source_line(clean, original, m.start()))
                    if raw: regs[("action", raw.group(1))].append(loc(m.start()))
                for m in re.finditer(r"\bTheInput\s*:\s*AddKey(?:Down|Up)?Handler\s*\(", clean):
                    raw = re.search(r"\bTheInput\s*:\s*AddKey(?:Down|Up)?Handler\s*\(\s*([^,\s\)]+)", _source_line(clean, original, m.start()))
                    if raw:
                        token = raw.group(1).strip()
                        if re.fullmatch(r"KEY_[A-Z0-9_]+", token):
                            keys[token].append(loc(m.start()))
                        elif len(token) >= 2 and token[0] in "'\"" and token[-1] == token[0]:
                            keys[f"literal:{token[1:-1]}"].append(loc(m.start()))
                for m in re.finditer(r"\bGLOBAL\.([A-Za-z_]\w*)\s*=(?!=)", clean):
                    if m.group(1) not in SAFE_GLOBALS: globals_[m.group(1)].append(loc(m.start()))
                for hook in HOOKS:
                    for hm in re.finditer(r"\b" + hook + r"\s*\(", clean):
                        sl = clean.count("\n", 0, hm.start()) + 1
                        block = "\n".join(clean.splitlines()[sl-1:_callback_end(clean, sl)])
                        for a in hook_write_re.finditer(block):
                            recv = a.group("recv") or a.group("recv2")
                            meth = a.group("meth") or a.group("meth2")
                            pre = block[:a.start()]; tail = block[a.start():]
                            saved_aliases = re.findall(
                                r"\blocal\s+([A-Za-z_]\w*)\s*=\s*" + re.escape(recv) + r"\." + re.escape(meth) + r"\b",
                                pre,
                            )
                            is_safe = any(re.search(r"\b" + re.escape(alias) + r"\s*\(", tail) for alias in saved_aliases)
                            if not is_safe:
                                hooks[(recv + "." + meth, mid)].append(_location(meta, rel, sl + block.count("\n", 0, a.start()), original))
        mi = root / "modinfo.lua"
        mi_orig = mi.read_text(encoding="utf-8", errors="replace")
        mi_clean = dst_lint.strip_comments_preserve_lines(mi_orig)
        for m in re.finditer(r"\bPrefabFiles\s*=\s*\{", mi_clean):
            line_index = mi_clean.count("\n", 0, m.start())
            raw_tail = "\n".join(mi_orig.splitlines()[line_index:])
            raw_table = re.search(r"\bPrefabFiles\s*=\s*\{([^}]*)\}", raw_tail, re.S)
            if not raw_table: continue
            for pf in re.finditer(r"['\"]([^'\"]+)['\"]", raw_table.group(1)):
                line = line_index + raw_tail.count("\n", 0, raw_table.start(1) + pf.start()) + 1
                prefab_regs.append((pf.group(1), _location(meta, "modinfo.lua", line, mi_orig)))
        for pf, location in prefab_regs: regs[("prefab", pf)].append(location)
        if meta["client_only_mod"] and meta["all_clients_require_mod"]:
            contradictions.append(("client_only_mod+all_clients_require_mod", _location(meta, "modinfo.lua", 1, mi_orig)))
        if meta["client_only_mod"] and meta["server_only_mod"]:
            contradictions.append(("client_only_mod+server_only_mod", _location(meta, "modinfo.lua", 1, mi_orig)))
        if meta["server_only_mod"] and meta["all_clients_require_mod"]:
            contradictions.append(("server_only_mod+all_clients_require_mod", _location(meta, "modinfo.lua", 1, mi_orig)))
        if meta["client_only_mod"]:
            patterns = (r"\bAddRecipe2\s*\(", r"\bAddModRPCHandler\s*\(", r"TheWorld\.ismastersim", r"\bAddComponentPostInit\s*\(")
            for file in files:
                raw, clean = file_cache.get(file) or (file.read_text(encoding="utf-8", errors="replace"), "")
                if not clean:
                    clean = dst_lint.strip_comments_preserve_lines(raw)
                hit = next((re.search(p, clean) for p in patterns if re.search(p, clean)), None)
                if hit:
                    contradictions.append(("client_only_mod", _location(meta, file.relative_to(root).as_posix(), clean.count("\n", 0, hit.start())+1, raw))); break
        if not meta["all_clients_require_mod"]:
            m = re.search(r"\bPrefabFiles\s*=\s*\{", mi_clean)
            if m: contradictions.append(("all_clients_require_mod", _location(meta, "modinfo.lua", mi_clean.count("\n", 0, m.start())+1, mi_orig)))
            for file in files:
                raw, clean = file_cache.get(file) or (file.read_text(encoding="utf-8", errors="replace"), "")
                if not clean:
                    clean = dst_lint.strip_comments_preserve_lines(raw)
                m = re.search(r"\b(?:AddRecipe2|AddModCharacter)\s*\(", clean)
                if m:
                    contradictions.append(("all_clients_require_mod", _location(meta, file.relative_to(root).as_posix(), clean.count("\n", 0, m.start())+1, raw))); break
    for (kind, target), locs in regs.items():
        if len({x["mod_name"] for x in locs}) > 1: add("duplicate_prefab" if kind == "prefab" else "duplicate_rpc", target, locs, "high", "多个模组注册了相同名称；请改用唯一前缀并检查依赖。")
    for (target, mid), locs in hooks.items(): add("destructive_hook_overwrite", target, locs, "high", "覆盖前请保存原函数并在包装函数中调用它。")
    emitted_hook_collisions: set[str] = set()
    for (target, mid), locs in hooks.items():
        if target in emitted_hook_collisions: continue
        peers = [ls for (t, other), ls in hooks.items() if t == target and other != mid]
        if peers:
            emitted_hook_collisions.add(target)
            add("destructive_hook_overwrite", target, locs + [x for ls in peers for x in ls], "high", "多个模组覆盖同一钩子；保存并调用原函数，避免相互覆盖。")
    for name, locs in globals_.items(): add("global_pollution", name, locs, "medium", "避免写入全局命名空间；使用带模组前缀的局部或命名空间变量。")
    for key, locs in keys.items():
        if len({x["mod_name"] for x in locs}) > 1: add("keybind_collision", key, locs, "medium", "为按键绑定提供配置项或避免与其他模组使用相同按键。")
    for flag, location in contradictions: add("modinfo_side_contradiction", flag, [location], "high", "检查 modinfo.lua 的客户端/服务器声明与 Lua API 用法是否一致。")
    for c in found:
        for m in mods:
            if m["name"] in c["mods_involved"] and SEVERITY_RANK[c["severity"]] < SEVERITY_RANK.get(m["priority"], 1): m["priority"] = c["recommended_priority"]
    count = Counter(c["severity"] for c in found)
    pairs: Counter[tuple[str, str]] = Counter()
    for c in found:
        ids = sorted(next((m["id"] for m in mods if m["name"] == n), n) for n in set(c["mods_involved"]))
        for i, a in enumerate(ids):
            for b in ids[i+1:]: pairs[(a,b)] += 1
    elapsed_ms = int((time.monotonic() - t0) * 1000)
    return {
        "ok": True,
        "complete": complete,
        "truncation_reason": truncation_reason,
        "elapsed_ms": elapsed_ms,
        "scanned_mods": mods,
        "summary": {"total_conflicts": len(found), "high": count["high"], "medium": count["medium"], "low": count["low"], "by_category": dict(Counter(c["category"] for c in found))},
        "conflict_matrix": [{"mods": [a,b], "conflicts": n} for (a,b),n in sorted(pairs.items())],
        "conflicts": found,
    }


def _discover(args: argparse.Namespace) -> list[Path]:
    if args.mods: candidates = [Path(p).expanduser() for p in args.mods]
    else:
        root = Path(args.mods_root).expanduser() if args.mods_root else None
        if root is None:
            home = dst_locator.locate_game_home(args.game_home)
            root = home / "mods" if home else None
        candidates = [p for p in sorted(root.iterdir()) if p.is_dir() and not p.name.startswith((".", "__dst_qa_"))] if root and root.is_dir() else []
    return [p for p in candidates if p.is_dir() and (p / "modinfo.lua").is_file()]


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mods", nargs="+"); parser.add_argument("--mods-root"); parser.add_argument("--game-home")
    parser.add_argument("--json", action="store_true"); parser.add_argument("--severity", choices=("all", "high", "medium", "low"), default="all")
    parser.add_argument("--timeout-ms", type=int, default=None, help="Optional soft scan time budget in milliseconds")
    args = parser.parse_args(argv); result = scan_mods(_discover(args), timeout_ms=args.timeout_ms)
    if args.severity != "all":
        result["conflicts"] = [c for c in result["conflicts"] if c["severity"] == args.severity]
        counts = Counter(c["severity"] for c in result["conflicts"])
        result["summary"] = {"total_conflicts": len(result["conflicts"]), "high": counts["high"], "medium": counts["medium"], "low": counts["low"], "by_category": dict(Counter(c["category"] for c in result["conflicts"]))}
    if args.json: print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"Conflict Radar: {len(result['scanned_mods'])} mods, {result['summary']['total_conflicts']} conflicts")
        for c in result["conflicts"]:
            print(f"[{c['severity'].upper()}] {c['category']} {c['target']} ({', '.join(c['mods_involved'])})")
            for loc in c["locations"]: print(f"  {loc['file']}:{loc['line']} {loc['snippet']}")
            print(f"  建议优先级: {c['recommended_priority']} — {c['zh_advice']}")
    return 0

if __name__ == "__main__": raise SystemExit(main())
