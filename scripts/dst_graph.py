#!/usr/bin/env python3
"""Read-only SQLite + FTS5 symbol & relationship graph engine for DST ``scripts.zip``.

Never unpacks or modifies the game directory. Builds an indexed SQLite database
under ``default_cache_dir() / f"graph_{build}_{sha12}.sqlite"`` and reuses it
automatically when ``scripts.zip`` SHA-256 matches.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import time
import zipfile
from bisect import bisect_right
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from dst_locator import default_cache_dir, get_game_build, locate_game_home, locate_scripts_zip  # noqa: E402

SCHEMA_VERSION = "1"

# Lua comment & string tokenizer:
# - Group 1: long bracket string [=[ ... ]=]
# - Group 2: block comment --[=[ ... ]=]
_LUA_LEX_RE = re.compile(
    r"\[(=*)\[[\s\S]*?\]\1\]"
    r'|"(?:\\[\s\S]|[^"\\\n])*"'
    r"|'(?:\\[\s\S]|[^'\\\n])*'"
    r"|--\[(=*)\[[\s\S]*?\]\2\]"
    r"|--[^\n]*"
)

_CLASS_RE = re.compile(r"(?m)^(?:local\s+)?([A-Za-z_]\w*)\s*=\s*Class\s*\(")
_METHOD_FUNC_RE = re.compile(r"(?m)^[ \t]*function\s+([A-Za-z_]\w*)([:.])([A-Za-z_]\w*)\s*\(([^)]*)\)")
_METHOD_ASSIGN_RE = re.compile(r"(?m)^[ \t]*([A-Za-z_]\w*)\.([A-Za-z_]\w*)\s*=\s*function\s*\(([^)]*)\)")
_LOCAL_FUNC_RE = re.compile(r"(?m)^[ \t]*local\s+function\s+([A-Za-z_]\w*)\s*\(([^)]*)\)")
_GLOBAL_FUNC_RE = re.compile(r"(?m)^[ \t]*function\s+([A-Za-z_]\w*)\s*\(([^)]*)\)")

_SELF_FIELD_RE = re.compile(r"(?m)^[ \t]*self\.([A-Za-z_]\w*)\s*=")
_PROP_ENTRY_RE = re.compile(r"(?m)^[ \t]*([A-Za-z_]\w*)\s*=\s*[A-Za-z_]\w*\s*,?\s*$")

_NETVAR_ASSIGN_RE = re.compile(
    r"(?m)\b(?:self|inst)\.([A-Za-z_]\w*)\s*=\s*(net_[a-z0-9_]+)\s*\(([^)\n]*)\)"
)
_CLASSIFIED_ACCESS_RE = re.compile(
    r"\bself\.classified\.([A-Za-z_]\w*)\s*:\s*(?:value|set|set_local)\s*\("
)
_CLASSIFIED_SETVALUE_RE = re.compile(
    r"""\bself\.classified\s*:\s*SetValue\s*\(\s*(["'])([^"']+)\1"""
)
_QUOTED_STR_RE = re.compile(r"""(["'])([^"']+)\1""")

_PREFAB_DIRECT_RE = re.compile(r"""\bPrefab\s*\(\s*(["'])([^"']+)\1""")
_PLACER_RE = re.compile(r"""\bMakePlacer\s*\(\s*(["'])([^"']+)\1""")
_HELPER_DEF_RE = re.compile(r"(?m)^[ \t]*(?:local\s+)?function\s+([A-Za-z_]\w*)\s*\(\s*([A-Za-z_]\w*)")

_PUSH_EVENT_RE = re.compile(r"""([A-Za-z_][\w.:]*)\s*:\s*PushEvent\s*\(\s*(["'])([^"']+)\2""")
_LISTEN_EVENT_RE = re.compile(r"""([A-Za-z_][\w.:]*)\s*:\s*ListenForEvent\s*\(\s*(["'])([^"']+)\2""")
_SG_EVENT_HANDLER_RE = re.compile(r"""\bEventHandler\s*\(\s*(["'])([^"']+)\1""")

_SG_DEF_RE = re.compile(r"""\bStateGraph\s*\(\s*(["'])([^"']+)\1""")
_STATE_BLOCK_RE = re.compile(r"""\bState\s*\{\s*name\s*=\s*(["'])([^"']+)\1""")
_TAGS_BLOCK_RE = re.compile(r"\btags\s*=\s*\{([^}]*)\}")

_RPC_TABLE_RE = re.compile(r"(?m)^(?:local\s+)?(RPC_HANDLERS|CLIENT_RPC_HANDLERS|SHARD_RPC_HANDLERS)\s*=\s*\{")
_RPC_ENTRY_RE = re.compile(r"(?m)^[ \t]{2,8}([A-Za-z_]\w*)\s*=\s*function\s*\(([^)]*)\)")
_MOD_RPC_RE = re.compile(
    r"""\bAdd(Client|Shard)?ModRPCHandler\s*\(\s*(["'])([^"']+)\2\s*,\s*(["'])([^"']+)\4"""
)

_ACTIONS_START_RE = re.compile(r"(?m)^ACTIONS\s*=\s*\{")
_ACTION_ENTRY_RE = re.compile(r"(?m)^[ \t]*([A-Z0-9_]+)\s*=\s*Action\s*\(\s*(\{[^}]*\})?\s*\)")
_ADD_ACTION_RE = re.compile(r"""\bAddAction\s*\(\s*(["'])([^"']+)\1""")
_PRIORITY_RE = re.compile(r"\bpriority\s*=\s*([^\s,}]+)")
_DISTANCE_RE = re.compile(r"\bdistance\s*=\s*([^\s,}]+)")
_MOUNT_VALID_RE = re.compile(r"\bmount_valid\s*=\s*([^\s,}]+)")


def strip_lua_comments(text: str) -> str:
    """Strip Lua line and block comments while preserving exact line numbers."""

    def _replace(match: re.Match[str]) -> str:
        tok = match.group(0)
        if not tok.startswith("--"):
            return tok
        newlines = tok.count("\n")
        if newlines == 0:
            return " "
        return " " + ("\n" * newlines)

    return _LUA_LEX_RE.sub(_replace, text)


def _line_index(text: str) -> list[int]:
    return [i for i, ch in enumerate(text) if ch == "\n"]


def _line_of(nl_offsets: list[int], pos: int) -> int:
    return bisect_right(nl_offsets, pos) + 1


def _normalize_params(raw: str) -> str:
    return re.sub(r"\s+", " ", raw.strip())


def _categorize_path(path: str) -> str:
    norm = path.replace("\\", "/")
    if norm.startswith("scripts/components/") and norm.endswith("_replica.lua"):
        return "replica"
    if norm.startswith("scripts/components/"):
        return "component"
    if norm.startswith("scripts/prefabs/"):
        return "prefab"
    if norm.startswith("scripts/stategraphs/"):
        return "stategraph"
    if norm.startswith("scripts/brains/"):
        return "brain"
    if norm.startswith("scripts/behaviours/"):
        return "behaviour"
    if norm.startswith("scripts/widgets/"):
        return "widget"
    if norm.startswith("scripts/screens/"):
        return "screen"
    if norm.startswith("scripts/map/"):
        return "map"
    if norm.startswith("scripts/util/"):
        return "util"
    if norm.startswith("scripts/tools/"):
        return "tools"
    if norm.startswith("scripts/languages/"):
        return "language"
    return "core"


def _find_matching_brace(text: str, open_pos: int) -> int:
    depth = 0
    for idx in range(open_pos, len(text)):
        ch = text[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return idx
    return len(text) - 1


def _find_matching_paren(text: str, open_pos: int) -> int:
    depth = 0
    for idx in range(open_pos, len(text)):
        ch = text[idx]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return idx
    return len(text) - 1


def _extract_class_fields_and_props(
    clean_text: str,
    class_match: re.Match[str],
    nl_offsets: list[int],
    first_method_pos: int,
) -> tuple[list[tuple[str, int]], list[tuple[str, int]]]:
    """Extract constructor ``self.<field>`` assignments and property table keys."""
    open_paren = clean_text.find("(", class_match.start())
    if open_paren < 0:
        return [], []
    close_paren = _find_matching_paren(clean_text, open_paren)
    class_body = clean_text[open_paren : min(close_paren + 1, first_method_pos)]

    fields: list[tuple[str, int]] = []
    seen_fields: set[str] = set()
    # Restrict self.field capture to the constructor portion before property table
    ctor_end = len(class_body)
    end_marker = re.search(r"\n[ \t]*end\b", class_body)
    if end_marker:
        ctor_end = end_marker.start()
    for m in _SELF_FIELD_RE.finditer(class_body[:ctor_end]):
        fname = m.group(1)
        if fname not in seen_fields:
            seen_fields.add(fname)
            fields.append((fname, _line_of(nl_offsets, open_paren + m.start())))

    props: list[tuple[str, int]] = []
    seen_props: set[str] = set()
    # Check if Class(...) has a 3rd argument table `{ prop = handler, ... }`
    tail = class_body[ctor_end:]
    last_brace = tail.rfind("{")
    if last_brace >= 0:
        close_brace = _find_matching_brace(tail, last_brace)
        prop_block = tail[last_brace + 1 : close_brace]
        for m in _PROP_ENTRY_RE.finditer(prop_block):
            pname = m.group(1)
            if pname not in seen_props:
                seen_props.add(pname)
                abs_pos = open_paren + ctor_end + last_brace + 1 + m.start()
                props.append((pname, _line_of(nl_offsets, abs_pos)))

    return fields, props


@dataclass
class ExtractedFacts:
    symbols: list[tuple[str, str, str, str | None, str | None, str, int]] = field(default_factory=list)
    prefabs: list[tuple[str, str, str, int, str | None]] = field(default_factory=list)
    components: list[tuple[str, str | None, str, str, str | None, str, int]] = field(default_factory=list)
    replicas: list[tuple[str, str | None, str, str, str | None, str | None, str | None, str | None, str | None, str, int]] = field(default_factory=list)
    rpcs: list[tuple[str, str, str, str | None, str, int]] = field(default_factory=list)
    events: list[tuple[str, str, str, str | None, str, int]] = field(default_factory=list)
    stategraphs: list[tuple[str, str | None, str, str | None, str, int]] = field(default_factory=list)
    actions: list[tuple[str, str | None, str | None, str | None, str | None, str, int]] = field(default_factory=list)
    classified_netvars: dict[str, tuple[str, str | None]] = field(default_factory=dict)


def extract_lua_facts(path: str, raw_text: str, facts: ExtractedFacts) -> None:
    """Extract symbols and DST domain relationships from a single Lua file."""
    clean = strip_lua_comments(raw_text)
    nl_offsets = _line_index(clean)
    category = _categorize_path(path)
    stem = Path(path).stem

    # 1. Classes & methods & functions
    classes = list(_CLASS_RE.finditer(clean))
    class_names = {m.group(1) for m in classes}
    for cm in classes:
        cname = cm.group(1)
        facts.symbols.append((cname, cname, "class", None, None, path, _line_of(nl_offsets, cm.start())))

    method_matches = list(_METHOD_FUNC_RE.finditer(clean))
    method_assigns = list(_METHOD_ASSIGN_RE.finditer(clean))
    first_method_pos = len(clean)
    if method_matches:
        first_method_pos = min(first_method_pos, method_matches[0].start())
    if method_assigns:
        first_method_pos = min(first_method_pos, method_assigns[0].start())

    primary_class = classes[0].group(1) if classes else None
    comp_methods_seen: set[tuple[str, str]] = set()

    for mm in method_matches:
        owner, sep, mname, raw_params = mm.group(1), mm.group(2), mm.group(3), mm.group(4)
        params = _normalize_params(raw_params)
        line = _line_of(nl_offsets, mm.start())
        full_name = f"{owner}{sep}{mname}"
        facts.symbols.append((full_name, mname, "method", owner, params, path, line))
        if owner in class_names or owner == primary_class:
            if category == "component" and (mname, "method") not in comp_methods_seen:
                comp_methods_seen.add((mname, "method"))
                facts.components.append((stem, owner, mname, "method", params, path, line))
            elif category == "replica" and (mname, "method") not in comp_methods_seen:
                comp_methods_seen.add((mname, "method"))
                comp_name = stem[: -len("_replica")]
                facts.replicas.append((comp_name, owner, mname, "method", params, None, None, None, None, path, line))

    for ma in method_assigns:
        owner, mname, raw_params = ma.group(1), ma.group(2), ma.group(3)
        params = _normalize_params(raw_params)
        line = _line_of(nl_offsets, ma.start())
        full_name = f"{owner}.{mname}"
        facts.symbols.append((full_name, mname, "method", owner, params, path, line))
        if owner in class_names or owner == primary_class:
            if category == "component" and (mname, "method") not in comp_methods_seen:
                comp_methods_seen.add((mname, "method"))
                facts.components.append((stem, owner, mname, "method", params, path, line))
            elif category == "replica" and (mname, "method") not in comp_methods_seen:
                comp_methods_seen.add((mname, "method"))
                comp_name = stem[: -len("_replica")]
                facts.replicas.append((comp_name, owner, mname, "method", params, None, None, None, None, path, line))

    for lf in _LOCAL_FUNC_RE.finditer(clean):
        fname, params = lf.group(1), _normalize_params(lf.group(2))
        facts.symbols.append((fname, fname, "function", None, params, path, _line_of(nl_offsets, lf.start())))

    for gf in _GLOBAL_FUNC_RE.finditer(clean):
        fname, params = gf.group(1), _normalize_params(gf.group(2))
        facts.symbols.append((fname, fname, "function", None, params, path, _line_of(nl_offsets, gf.start())))

    # Component fields / properties
    if category == "component" and classes:
        fields, props = _extract_class_fields_and_props(clean, classes[0], nl_offsets, first_method_pos)
        for fname, fline in fields:
            facts.symbols.append((f"{classes[0].group(1)}.{fname}", fname, "field", classes[0].group(1), None, path, fline))
            facts.components.append((stem, classes[0].group(1), fname, "field", None, path, fline))
        for pname, pline in props:
            facts.components.append((stem, classes[0].group(1), pname, "property", None, path, pline))

    # 2. Replica netvars & classified netvars
    if category == "replica":
        comp_name = stem[: -len("_replica")]
        seen_netvars: set[str] = set()
        for nm in _NETVAR_ASSIGN_RE.finditer(clean):
            nv_name, nv_type, args_str = nm.group(1), nm.group(2), nm.group(3)
            line = _line_of(nl_offsets, nm.start())
            strs = [m.group(2) for m in _QUOTED_STR_RE.finditer(args_str)]
            event_name = strs[1] if len(strs) >= 2 else None
            seen_netvars.add(nv_name)
            facts.replicas.append(
                (comp_name, primary_class, nv_name, "netvar", None, nv_type, nv_name, event_name, "direct", path, line)
            )
        for cm in _CLASSIFIED_ACCESS_RE.finditer(clean):
            nv_name = cm.group(1)
            if nv_name not in seen_netvars:
                seen_netvars.add(nv_name)
                facts.replicas.append(
                    (
                        comp_name,
                        primary_class,
                        nv_name,
                        "netvar",
                        None,
                        None,
                        nv_name,
                        None,
                        "classified",
                        path,
                        _line_of(nl_offsets, cm.start()),
                    )
                )
        for sm in _CLASSIFIED_SETVALUE_RE.finditer(clean):
            nv_name = sm.group(2)
            if nv_name not in seen_netvars:
                seen_netvars.add(nv_name)
                facts.replicas.append(
                    (
                        comp_name,
                        primary_class,
                        nv_name,
                        "netvar",
                        None,
                        None,
                        nv_name,
                        None,
                        "classified",
                        path,
                        _line_of(nl_offsets, sm.start()),
                    )
                )

    if stem.endswith("_classified"):
        for nm in _NETVAR_ASSIGN_RE.finditer(clean):
            nv_name, nv_type, args_str = nm.group(1), nm.group(2), nm.group(3)
            strs = [m.group(2) for m in _QUOTED_STR_RE.finditer(args_str)]
            event_name = strs[1] if len(strs) >= 2 else None
            facts.classified_netvars.setdefault(nv_name, (nv_type, event_name))

    # 3. Prefabs
    seen_prefabs: set[tuple[str, int]] = set()
    for pm in _PREFAB_DIRECT_RE.finditer(clean):
        pname = pm.group(2)
        line = _line_of(nl_offsets, pm.start())
        if (pname, line) not in seen_prefabs:
            seen_prefabs.add((pname, line))
            facts.prefabs.append((pname, "prefab", path, line, None))
    for pl in _PLACER_RE.finditer(clean):
        pname = pl.group(2)
        line = _line_of(nl_offsets, pl.start())
        if (pname, line) not in seen_prefabs:
            seen_prefabs.add((pname, line))
            facts.prefabs.append((pname, "placer", path, line, None))

    if category == "prefab":
        # Detect helper factories in prefab files: `function MakeX(name, ...) ... Prefab(name, ...)`
        helper_names: list[str] = []
        for hm in _HELPER_DEF_RE.finditer(clean):
            fn_name, arg1 = hm.group(1), hm.group(2)
            if re.search(rf"\bPrefab\s*\(\s*{re.escape(arg1)}\b", clean[hm.start() : hm.start() + 4000]):
                helper_names.append(fn_name)
        if helper_names:
            helper_call_re = re.compile(
                rf"""\b(?:{"|".join(re.escape(h) for h in helper_names)})\s*\(\s*(["'])([^"']+)\1"""
            )
            for hcm in helper_call_re.finditer(clean):
                pname = hcm.group(2)
                line = _line_of(nl_offsets, hcm.start())
                if (pname, line) not in seen_prefabs:
                    seen_prefabs.add((pname, line))
                    facts.prefabs.append((pname, "prefab", path, line, None))

    # 4. Events (bidirectional push & listen)
    for em in _PUSH_EVENT_RE.finditer(clean):
        facts.events.append((em.group(3), "push", "PushEvent", em.group(1), path, _line_of(nl_offsets, em.start())))
    for em in _LISTEN_EVENT_RE.finditer(clean):
        facts.events.append(
            (em.group(3), "listen", "ListenForEvent", em.group(1), path, _line_of(nl_offsets, em.start()))
        )
    for em in _SG_EVENT_HANDLER_RE.finditer(clean):
        facts.events.append((em.group(2), "listen", "EventHandler", "stategraph", path, _line_of(nl_offsets, em.start())))

    # 5. StateGraphs & States
    sg_defs = list(_SG_DEF_RE.finditer(clean))
    default_sg_name = sg_defs[0].group(2) if sg_defs else (stem[2:] if stem.startswith("SG") else stem)
    for sgm in sg_defs:
        facts.stategraphs.append(
            (sgm.group(2), None, "graph", None, path, _line_of(nl_offsets, sgm.start()))
        )
    if category == "stategraph" or sg_defs:
        state_matches = list(_STATE_BLOCK_RE.finditer(clean))
        for idx, stm in enumerate(state_matches):
            state_name = stm.group(2)
            next_start = state_matches[idx + 1].start() if idx + 1 < len(state_matches) else len(clean)
            header_tail = clean[stm.end() : min(next_start, stm.end() + 260)]
            tags_val: str | None = None
            tm = _TAGS_BLOCK_RE.search(header_tail)
            if tm:
                tags = [q.group(2) for q in _QUOTED_STR_RE.finditer(tm.group(1))]
                if tags:
                    tags_val = ",".join(tags)
            facts.stategraphs.append(
                (default_sg_name, state_name, "state", tags_val, path, _line_of(nl_offsets, stm.start()))
            )

    # 6. RPCs
    rpc_ns_map = {
        "RPC_HANDLERS": ("RPC", "client_to_server"),
        "CLIENT_RPC_HANDLERS": ("CLIENT_RPC", "server_to_client"),
        "SHARD_RPC_HANDLERS": ("SHARD_RPC", "shard_to_shard"),
    }
    for tm in _RPC_TABLE_RE.finditer(clean):
        tbl_name = tm.group(1)
        ns, direction = rpc_ns_map[tbl_name]
        open_b = clean.find("{", tm.start())
        close_b = _find_matching_brace(clean, open_b)
        body = clean[open_b + 1 : close_b]
        for rm in _RPC_ENTRY_RE.finditer(body):
            rname = rm.group(1)
            params = _normalize_params(rm.group(2))
            line = _line_of(nl_offsets, open_b + 1 + rm.start())
            facts.rpcs.append((ns, rname, direction, params, path, line))

    for mr in _MOD_RPC_RE.finditer(clean):
        kind = mr.group(1) or ""
        ns = mr.group(3)
        rname = mr.group(5)
        direction = (
            "server_to_client" if kind == "Client" else ("shard_to_shard" if kind == "Shard" else "client_to_server")
        )
        facts.rpcs.append((ns, rname, direction, None, path, _line_of(nl_offsets, mr.start())))

    # 7. Actions
    seen_actions: set[str] = set()
    for am in _ACTIONS_START_RE.finditer(clean):
        open_b = clean.find("{", am.start())
        close_b = _find_matching_brace(clean, open_b)
        body = clean[open_b + 1 : close_b]
        for ent in _ACTION_ENTRY_RE.finditer(body):
            aname = ent.group(1)
            opts = ent.group(2) or ""
            if aname in seen_actions:
                continue
            seen_actions.add(aname)
            prio = _PRIORITY_RE.search(opts)
            dist = _DISTANCE_RE.search(opts)
            mnt = _MOUNT_VALID_RE.search(opts)
            line = _line_of(nl_offsets, open_b + 1 + ent.start())
            facts.actions.append(
                (
                    aname,
                    prio.group(1) if prio else None,
                    dist.group(1) if dist else None,
                    mnt.group(1) if mnt else None,
                    opts.strip() or None,
                    path,
                    line,
                )
            )
    for aa in _ADD_ACTION_RE.finditer(clean):
        aname = aa.group(2)
        if aname not in seen_actions:
            seen_actions.add(aname)
            facts.actions.append((aname, None, None, None, None, path, _line_of(nl_offsets, aa.start())))


def compute_file_sha256(path: Path) -> str:
    """Compute SHA-256 hex digest of a file efficiently."""
    if hasattr(hashlib, "file_digest"):
        with path.open("rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest()
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def _infer_build_from_zip(zip_path: Path, game_home: str | os.PathLike[str] | None) -> str:
    if game_home is not None:
        b = get_game_build(game_home)
        if b:
            return b
    parents = zip_path.resolve().parents
    if len(parents) >= 3 and parents[0].name == "databundles" and parents[1].name == "data":
        ver_file = parents[2] / "version.txt"
        if ver_file.is_file():
            try:
                val = ver_file.read_text(encoding="utf-8", errors="ignore").strip()
                if val:
                    return val.splitlines()[0].strip()
            except OSError:
                pass
    b = get_game_build(None) if game_home is None else None
    return b or "unknown"


def _sanitize_filename_token(token: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", token).strip("_")
    return cleaned or "unknown"


def _create_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE files (
            id INTEGER PRIMARY KEY,
            path TEXT UNIQUE NOT NULL,
            category TEXT NOT NULL,
            line_count INTEGER NOT NULL,
            sha256 TEXT NOT NULL,
            content TEXT NOT NULL
        );

        CREATE TABLE symbols (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            short_name TEXT NOT NULL,
            kind TEXT NOT NULL,
            owner TEXT,
            params TEXT,
            file TEXT NOT NULL,
            line INTEGER NOT NULL
        );
        CREATE INDEX idx_symbols_name ON symbols(name);
        CREATE INDEX idx_symbols_short ON symbols(short_name);
        CREATE INDEX idx_symbols_kind ON symbols(kind);

        CREATE TABLE prefabs (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            kind TEXT NOT NULL,
            file TEXT NOT NULL,
            line INTEGER NOT NULL,
            deps TEXT
        );
        CREATE INDEX idx_prefabs_name ON prefabs(name);

        CREATE TABLE components (
            id INTEGER PRIMARY KEY,
            component TEXT NOT NULL,
            class_name TEXT,
            member TEXT NOT NULL,
            kind TEXT NOT NULL,
            params TEXT,
            file TEXT NOT NULL,
            line INTEGER NOT NULL
        );
        CREATE INDEX idx_components_comp ON components(component);

        CREATE TABLE replicas (
            id INTEGER PRIMARY KEY,
            component TEXT NOT NULL,
            class_name TEXT,
            member TEXT NOT NULL,
            kind TEXT NOT NULL,
            params TEXT,
            netvar_type TEXT,
            netvar_name TEXT,
            event_name TEXT,
            source TEXT,
            file TEXT NOT NULL,
            line INTEGER NOT NULL
        );
        CREATE INDEX idx_replicas_comp ON replicas(component);

        CREATE TABLE rpcs (
            id INTEGER PRIMARY KEY,
            namespace TEXT NOT NULL,
            name TEXT NOT NULL,
            direction TEXT NOT NULL,
            params TEXT,
            file TEXT NOT NULL,
            line INTEGER NOT NULL
        );
        CREATE INDEX idx_rpcs_name ON rpcs(name);

        CREATE TABLE events (
            id INTEGER PRIMARY KEY,
            event TEXT NOT NULL,
            direction TEXT NOT NULL,
            via TEXT NOT NULL,
            target_expr TEXT,
            file TEXT NOT NULL,
            line INTEGER NOT NULL
        );
        CREATE INDEX idx_events_event ON events(event);

        CREATE TABLE stategraphs (
            id INTEGER PRIMARY KEY,
            sg_name TEXT NOT NULL,
            state_name TEXT,
            kind TEXT NOT NULL,
            tags TEXT,
            file TEXT NOT NULL,
            line INTEGER NOT NULL
        );
        CREATE INDEX idx_sg_name ON stategraphs(sg_name);

        CREATE TABLE actions (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            priority TEXT,
            distance TEXT,
            mount_valid TEXT,
            params TEXT,
            file TEXT NOT NULL,
            line INTEGER NOT NULL
        );
        CREATE INDEX idx_actions_name ON actions(name);

        CREATE VIRTUAL TABLE fts_code USING fts5(path, content);
        """
    )


def _is_db_fresh(db_path: Path, expected_sha256: str) -> bool:
    if not db_path.is_file():
        return False
    try:
        conn = sqlite3.connect(str(db_path))
        try:
            meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
            return (
                meta.get("schema_version") == SCHEMA_VERSION
                and meta.get("scripts_sha256") == expected_sha256
            )
        finally:
            conn.close()
    except sqlite3.Error:
        return False


def _read_counts(conn: sqlite3.Connection) -> dict[str, int]:
    tables = (
        "files",
        "symbols",
        "prefabs",
        "components",
        "replicas",
        "rpcs",
        "events",
        "stategraphs",
        "actions",
    )
    return {
        tbl: int(conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0])  # noqa: S608
        for tbl in tables
    }


def build_graph(
    zip_path: str | os.PathLike[str] | None = None,
    game_home: str | os.PathLike[str] | None = None,
    db_path: str | os.PathLike[str] | None = None,
    rebuild: bool = False,
) -> dict[str, Any]:
    """Build or incrementally reuse the SQLite + FTS5 graph for ``scripts.zip``."""
    t0 = time.perf_counter()
    resolved_zip = locate_scripts_zip(zip_path=zip_path, game_home=game_home)
    if resolved_zip is None:
        raise FileNotFoundError("Could not locate DST scripts.zip. Provide --zip or --game-home or set DST_GAME_HOME.")

    scripts_sha256 = compute_file_sha256(resolved_zip)
    build_id = _infer_build_from_zip(resolved_zip, game_home)
    target_db = (
        Path(db_path).expanduser().resolve()
        if db_path is not None
        else (default_cache_dir() / f"graph_{_sanitize_filename_token(build_id)}_{scripts_sha256[:12]}.sqlite")
    )

    if not rebuild and _is_db_fresh(target_db, scripts_sha256):
        conn = sqlite3.connect(str(target_db))
        try:
            counts = _read_counts(conn)
            meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
        finally:
            conn.close()
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "db_path": str(target_db),
            "scripts_zip": str(resolved_zip),
            "build": meta.get("build", build_id),
            "scripts_sha256": scripts_sha256,
            "reused": True,
            "elapsed_ms": elapsed_ms,
            "counts": counts,
        }

    target_db.parent.mkdir(parents=True, exist_ok=True)
    tmp_db = target_db.with_name(f".{target_db.name}.{os.getpid()}.tmp")
    if tmp_db.exists():
        tmp_db.unlink()

    facts = ExtractedFacts()
    file_rows: list[tuple[str, str, int, str, str]] = []
    fts_rows: list[tuple[str, str]] = []
    total_lines = 0

    with zipfile.ZipFile(resolved_zip, "r") as zf:
        lua_infos = sorted(
            (info for info in zf.infolist() if not info.is_dir() and info.filename.endswith(".lua")),
            key=lambda i: i.filename,
        )
        for info in lua_infos:
            raw_bytes = zf.read(info.filename)
            raw_text = raw_bytes.decode("utf-8", errors="replace")
            line_count = raw_text.count("\n") + (1 if raw_text and not raw_text.endswith("\n") else 0)
            total_lines += line_count
            file_sha = hashlib.sha256(raw_bytes).hexdigest()
            norm_path = info.filename.replace("\\", "/")
            cat = _categorize_path(norm_path)
            file_rows.append((norm_path, cat, line_count, file_sha, raw_text))
            fts_rows.append((norm_path, raw_text))
            extract_lua_facts(norm_path, raw_text, facts)

    # Enrich classified-sourced replica netvars with types declared in *_classified.lua
    if facts.classified_netvars:
        enriched_replicas = []
        for row in facts.replicas:
            comp_name, cls_name, member, kind, params, nv_type, nv_name, evt, source, fpath, line = row
            if kind == "netvar" and nv_type is None and nv_name in facts.classified_netvars:
                c_type, c_evt = facts.classified_netvars[nv_name]
                row = (comp_name, cls_name, member, kind, params, c_type, nv_name, evt or c_evt, source, fpath, line)
            enriched_replicas.append(row)
        facts.replicas = enriched_replicas

    conn = sqlite3.connect(str(tmp_db))
    try:
        conn.execute("PRAGMA journal_mode = OFF")
        conn.execute("PRAGMA synchronous = OFF")
        conn.execute("PRAGMA temp_store = MEMORY")
        _create_schema(conn)

        conn.executemany(
            "INSERT INTO files (path, category, line_count, sha256, content) VALUES (?, ?, ?, ?, ?)",
            file_rows,
        )
        conn.executemany("INSERT INTO fts_code (path, content) VALUES (?, ?)", fts_rows)
        conn.executemany(
            "INSERT INTO symbols (name, short_name, kind, owner, params, file, line) VALUES (?, ?, ?, ?, ?, ?, ?)",
            facts.symbols,
        )
        conn.executemany(
            "INSERT INTO prefabs (name, kind, file, line, deps) VALUES (?, ?, ?, ?, ?)",
            facts.prefabs,
        )
        conn.executemany(
            "INSERT INTO components (component, class_name, member, kind, params, file, line) VALUES (?, ?, ?, ?, ?, ?, ?)",
            facts.components,
        )
        conn.executemany(
            "INSERT INTO replicas (component, class_name, member, kind, params, netvar_type, netvar_name, event_name, source, file, line) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            facts.replicas,
        )
        conn.executemany(
            "INSERT INTO rpcs (namespace, name, direction, params, file, line) VALUES (?, ?, ?, ?, ?, ?)",
            facts.rpcs,
        )
        conn.executemany(
            "INSERT INTO events (event, direction, via, target_expr, file, line) VALUES (?, ?, ?, ?, ?, ?)",
            facts.events,
        )
        conn.executemany(
            "INSERT INTO stategraphs (sg_name, state_name, kind, tags, file, line) VALUES (?, ?, ?, ?, ?, ?)",
            facts.stategraphs,
        )
        conn.executemany(
            "INSERT INTO actions (name, priority, distance, mount_valid, params, file, line) VALUES (?, ?, ?, ?, ?, ?, ?)",
            facts.actions,
        )

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        meta_rows = [
            ("schema_version", SCHEMA_VERSION),
            ("build", build_id),
            ("scripts_zip", str(resolved_zip)),
            ("scripts_sha256", scripts_sha256),
            ("built_at", datetime.now(timezone.utc).isoformat()),
            ("total_lines", str(total_lines)),
            ("build_ms", str(elapsed_ms)),
        ]
        conn.executemany("INSERT INTO meta (key, value) VALUES (?, ?)", meta_rows)
        conn.commit()
        counts = _read_counts(conn)
    except Exception:
        conn.close()
        if tmp_db.exists():
            tmp_db.unlink()
        raise
    else:
        conn.close()

    os.replace(tmp_db, target_db)
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "db_path": str(target_db),
        "scripts_zip": str(resolved_zip),
        "build": build_id,
        "scripts_sha256": scripts_sha256,
        "reused": False,
        "elapsed_ms": elapsed_ms,
        "total_lines": total_lines,
        "counts": counts,
    }


def resolve_graph_db(
    db_path: str | os.PathLike[str] | None = None,
    zip_path: str | os.PathLike[str] | None = None,
    game_home: str | os.PathLike[str] | None = None,
    auto_build: bool = True,
) -> Path:
    """Resolve an existing graph SQLite DB, or build it automatically if needed."""
    if db_path is not None:
        p = Path(db_path).expanduser().resolve()
        if p.is_file():
            return p
        if auto_build:
            res = build_graph(zip_path=zip_path, game_home=game_home, db_path=p)
            return Path(res["db_path"])
        raise FileNotFoundError(f"Graph database not found: {p}")

    resolved_zip = locate_scripts_zip(zip_path=zip_path, game_home=game_home)
    if resolved_zip is not None:
        sha256 = compute_file_sha256(resolved_zip)
        build_id = _infer_build_from_zip(resolved_zip, game_home)
        candidate = default_cache_dir() / f"graph_{_sanitize_filename_token(build_id)}_{sha256[:12]}.sqlite"
        if _is_db_fresh(candidate, sha256):
            return candidate
        if auto_build:
            res = build_graph(zip_path=resolved_zip, game_home=game_home, db_path=candidate)
            return Path(res["db_path"])

    cache_dir = default_cache_dir()
    if cache_dir.is_dir():
        cached = sorted(cache_dir.glob("graph_*.sqlite"), key=lambda p: p.stat().st_mtime, reverse=True)
        if cached:
            return cached[0]

    raise FileNotFoundError("No graph database found and could not locate DST scripts.zip.")


def _connect_ro(db_path: Path):
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return closing(conn)


def query_info(db_path: Path) -> dict[str, Any]:
    with _connect_ro(db_path) as conn:
        meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
        counts = _read_counts(conn)
    return {"db_path": str(db_path), "meta": meta, "counts": counts}


def _build_fts_query(raw_query: str) -> str:
    q = raw_query.strip()
    if not q:
        return q
    # Preserve explicit FTS5 queries with quotes or boolean operators
    if any(op in q for op in ('"', " AND ", " OR ", " NOT ", " NEAR ", "*")):
        return q
    tokens = re.findall(r"[A-Za-z0-9_]+", q)
    if not tokens:
        return f'"{q.replace(chr(34), "")}"'
    if len(tokens) == 1 and tokens[0] == q:
        return tokens[0]
    return " ".join(f'"{t}"' for t in tokens)


def _normalize_glob_pattern(glob_pat: str | None) -> str | None:
    if not glob_pat:
        return None
    pat = glob_pat.strip().replace("\\", "/")
    if not pat:
        return None
    if not pat.startswith("*") and not pat.startswith("scripts/"):
        pat = f"*{pat}"
    return pat


def _first_matching_lines(content: str, query: str, max_hits: int = 3) -> list[dict[str, Any]]:
    terms = [t.lower() for t in re.findall(r"[A-Za-z0-9_]+", query) if len(t) >= 2]
    if not terms:
        terms = [query.lower()]
    hits: list[dict[str, Any]] = []
    for idx, line_text in enumerate(content.splitlines(), 1):
        low = line_text.lower()
        if any(t in low for t in terms):
            hits.append({"line": idx, "text": line_text.strip()[:200]})
            if len(hits) >= max_hits:
                break
    return hits


def query_search(
    db_path: Path,
    query: str,
    glob_pattern: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    fts_expr = _build_fts_query(query)
    glob_norm = _normalize_glob_pattern(glob_pattern)
    with _connect_ro(db_path) as conn:
        sql = (
            "SELECT fts_code.path AS path, bm25(fts_code) AS score, "
            "snippet(fts_code, 1, '[', ']', '...', 20) AS snippet, f.content AS content "
            "FROM fts_code JOIN files f ON f.path = fts_code.path "
            "WHERE fts_code MATCH ?"
        )
        params: list[Any] = [fts_expr]
        if glob_norm:
            sql += " AND fts_code.path GLOB ?"
            params.append(glob_norm)
        sql += " ORDER BY score LIMIT ?"
        params.append(limit)
        try:
            rows = conn.execute(sql, params).fetchall()
        except sqlite3.OperationalError:
            safe_expr = " ".join(f'"{t}"' for t in re.findall(r"[A-Za-z0-9_]+", query))
            if not safe_expr:
                return {"query": query, "fts_query": fts_expr, "glob": glob_norm, "count": 0, "results": []}
            params[0] = safe_expr
            rows = conn.execute(sql, params).fetchall()

    results = [
        {
            "file": r["path"],
            "score": round(float(r["score"]), 4),
            "snippet": r["snippet"],
            "matches": _first_matching_lines(r["content"], query),
        }
        for r in rows
    ]
    return {"query": query, "fts_query": fts_expr, "glob": glob_norm, "count": len(results), "results": results}


def query_symbol(db_path: Path, name: str, kind: str | None = None, limit: int = 50) -> dict[str, Any]:
    with _connect_ro(db_path) as conn:
        base = "SELECT name, short_name, kind, owner, params, file, line FROM symbols WHERE "
        params: list[Any] = []
        exact_cond = "(lower(name) = lower(?) OR lower(short_name) = lower(?))"
        params.extend([name, name])
        if kind:
            exact_cond += " AND lower(kind) = lower(?)"
            params.append(kind)
        rows = conn.execute(base + exact_cond + " ORDER BY file, line LIMIT ?", [*params, limit]).fetchall()
        match_mode = "exact"
        if not rows:
            match_mode = "fuzzy"
            like_pat = f"%{name}%"
            fuzzy_cond = "(lower(name) LIKE lower(?) OR lower(short_name) LIKE lower(?))"
            fparams: list[Any] = [like_pat, like_pat]
            if kind:
                fuzzy_cond += " AND lower(kind) = lower(?)"
                fparams.append(kind)
            rows = conn.execute(base + fuzzy_cond + " ORDER BY file, line LIMIT ?", [*fparams, limit]).fetchall()

    items = [dict(r) for r in rows]
    return {"query": name, "kind": kind, "match_mode": match_mode, "count": len(items), "symbols": items}


def _normalize_component_name(name: str) -> str:
    n = name.strip().replace("\\", "/")
    if "/" in n:
        n = n.rsplit("/", 1)[-1]
    if n.endswith(".lua"):
        n = n[:-4]
    if n.endswith("_replica"):
        n = n[: -len("_replica")]
    return n.lower()


def query_component(db_path: Path, name: str) -> dict[str, Any]:
    comp = _normalize_component_name(name)
    with _connect_ro(db_path) as conn:
        comp_rows = conn.execute(
            "SELECT component, class_name, member, kind, params, file, line FROM components "
            "WHERE lower(component) = ? ORDER BY line",
            (comp,),
        ).fetchall()
        rep_rows = conn.execute(
            "SELECT component, class_name, member, kind, params, netvar_type, netvar_name, event_name, source, file, line "
            "FROM replicas WHERE lower(component) = ? ORDER BY line",
            (comp,),
        ).fetchall()
        comp_file_row = conn.execute(
            "SELECT path FROM files WHERE lower(path) = ?", (f"scripts/components/{comp}.lua",)
        ).fetchone()
        rep_file_row = conn.execute(
            "SELECT path FROM files WHERE lower(path) = ?", (f"scripts/components/{comp}_replica.lua",)
        ).fetchone()

    methods = [dict(r) for r in comp_rows if r["kind"] == "method"]
    fields = [dict(r) for r in comp_rows if r["kind"] != "method"]
    replica_methods = [
        {"member": r["member"], "class_name": r["class_name"], "params": r["params"], "file": r["file"], "line": r["line"]}
        for r in rep_rows
        if r["kind"] == "method"
    ]
    netvars = [
        {
            "name": r["netvar_name"] or r["member"],
            "type": r["netvar_type"],
            "event": r["event_name"],
            "source": r["source"],
            "file": r["file"],
            "line": r["line"],
        }
        for r in rep_rows
        if r["kind"] == "netvar"
    ]

    return {
        "component": comp,
        "found": bool(comp_file_row or rep_file_row or comp_rows or rep_rows),
        "file": comp_file_row["path"] if comp_file_row else (methods[0]["file"] if methods else None),
        "replica_file": rep_file_row["path"] if rep_file_row else (replica_methods[0]["file"] if replica_methods else None),
        "methods": methods,
        "fields": fields,
        "replica_methods": replica_methods,
        "netvars": netvars,
    }


def query_event(db_path: Path, event_name: str, limit: int = 200) -> dict[str, Any]:
    with _connect_ro(db_path) as conn:
        push_rows = conn.execute(
            "SELECT event, direction, via, target_expr, file, line FROM events "
            "WHERE lower(event) = lower(?) AND direction = 'push' ORDER BY file, line LIMIT ?",
            (event_name, limit),
        ).fetchall()
        listen_rows = conn.execute(
            "SELECT event, direction, via, target_expr, file, line FROM events "
            "WHERE lower(event) = lower(?) AND direction = 'listen' ORDER BY file, line LIMIT ?",
            (event_name, limit),
        ).fetchall()
        push_total = int(
            conn.execute(
                "SELECT COUNT(*) FROM events WHERE lower(event) = lower(?) AND direction = 'push'",
                (event_name,),
            ).fetchone()[0]
        )
        listen_total = int(
            conn.execute(
                "SELECT COUNT(*) FROM events WHERE lower(event) = lower(?) AND direction = 'listen'",
                (event_name,),
            ).fetchone()[0]
        )

    return {
        "event": event_name,
        "push_count": push_total,
        "listen_count": listen_total,
        "pushers": [dict(r) for r in push_rows],
        "listeners": [dict(r) for r in listen_rows],
    }


_DEMOTED_METHODS = frozenset({"OnSave", "OnLoad", "OnRemoveFromEntity", "OnEntitySleep", "OnEntityWake", "GetDebugString", "LongUpdate", "TransferComponent"})
_HOT_METHOD_PREFIXES = ("Do", "Set", "Get", "Is", "Can", "Add", "Remove", "Has", "Start", "Stop")


def build_honest_locator_header(
    components: Sequence[str] = (),
    *,
    events: Sequence[str] = (),
    dynamic_refs: Sequence[str] = (),
    keywords: Sequence[str] = (),
    game_home: str | Path | None = None,
    db_path: str | Path | None = None,
    max_methods_per_component: int = 8,
) -> str:
    """Build a bounded Lua comment header using only graph database evidence."""
    lines = ["-- [DST_HONEST_LOCATOR_BEGIN]"]
    db: Path | None = None
    try:
        if db_path is not None and Path(db_path).expanduser().is_file():
            db = Path(db_path).expanduser().resolve()
        else:
            db = resolve_graph_db(game_home=game_home)
    except Exception:
        pass

    unknown = "[dynamic/unknown: 须做 nil 判空或按行号核对源码]"
    for component in components:
        name = str(component)
        data: dict[str, Any] = {}
        if db is not None:
            try:
                data = query_component(db, name)
            except Exception:
                pass
        classified = name.lower() == "player_classified"
        if not data.get("found"):
            reason = "[dynamic/unknown: 动态挂载/元表项，须做 nil 判空或按行号核对源码]" if classified else unknown
            lines.append(f"--   {name}: {reason}")
            continue
        if data.get("file"):
            lines.append(f"--   {name}: file {data['file']}")
        if data.get("replica_file"):
            lines.append(f"--   {name}: replica_file {data['replica_file']}")
        kws = tuple(str(k).lower() for k in keywords if str(k).strip())
        ranked = sorted(
            data.get("methods", []),
            key=lambda m: (1 if m["member"] in _DEMOTED_METHODS else 0,
                           0 if kws and any(k in m["member"].lower() for k in kws) else 1,
                           0 if m["member"].startswith(_HOT_METHOD_PREFIXES) else 1, int(m.get("line", 0))),
        )
        for method in ranked[:max(0, int(max_methods_per_component))]:
            params = method.get("params") or ""
            lines.append(
                f"--   {name}:{method['member']}({params})  -- {method['file']}:L{method['line']}"
            )
        if classified:
            lines.append(f"--   {name}: [dynamic/unknown: 动态挂载/元表项，须做 nil 判空或按行号核对源码]")

    for event in events:
        name = str(event)
        if db is not None:
            try:
                data = query_event(db, name)
                sites = [
                    (direction, site)
                    for direction, key in (("push", "pushers"), ("listen", "listeners"))
                    for site in data.get(key, [])
                ][:3]
                for direction, site in sites:
                    lines.append(f"--   {name}: {direction} {site['file']}:L{site['line']}")
            except Exception:
                pass
        lines.append(
            f"--   {name}: [dynamic/unknown: PushEvent data 载荷为动态表，须做 nil 判空或按行号核对源码]"
        )

    for ref in dynamic_refs:
        lines.append(
            f"--   {ref}: [dynamic/unknown: 动态挂载/元表项，须做 nil 判空或按行号核对源码]"
        )
    if components:
        lines.append("-- [subset shown; inspect component file path above for lifecycle/extra methods]")
    lines.append("-- [DST_HONEST_LOCATOR_END]")
    return "\n".join(lines)


def query_prefab(db_path: Path, name: str, limit: int = 50) -> dict[str, Any]:
    with _connect_ro(db_path) as conn:
        exact_rows = conn.execute(
            "SELECT name, kind, file, line, deps FROM prefabs WHERE lower(name) = lower(?) ORDER BY file, line",
            (name,),
        ).fetchall()
        candidates = conn.execute(
            "SELECT name, kind, file, line, deps FROM prefabs WHERE lower(name) LIKE lower(?) "
            "ORDER BY name, file, line LIMIT ?",
            (f"%{name}%", limit),
        ).fetchall()

    return {
        "prefab": name,
        "found": bool(exact_rows),
        "matches": [dict(r) for r in exact_rows],
        "candidates": [dict(r) for r in candidates] if not exact_rows else [],
    }


def _parse_lines_spec(spec: str | None, total_lines: int) -> tuple[int, int]:
    if not spec:
        return 1, total_lines
    raw = spec.strip()
    if ":" in raw:
        left, right = raw.split(":", 1)
        start = int(left) if left.strip() else 1
        end = int(right) if right.strip() else total_lines
    else:
        start = int(raw)
        end = start
    start = max(1, start)
    end = min(total_lines, max(start, end)) if total_lines > 0 else 0
    return start, end


def query_show(db_path: Path, member: str, lines_spec: str | None = None) -> dict[str, Any]:
    target = member.strip().replace("\\", "/").lstrip("/")
    with _connect_ro(db_path) as conn:
        row = conn.execute("SELECT path, category, line_count, content FROM files WHERE lower(path) = lower(?)", (target,)).fetchone()
        if row is None and not target.startswith("scripts/"):
            row = conn.execute(
                "SELECT path, category, line_count, content FROM files WHERE lower(path) = lower(?)",
                (f"scripts/{target}",),
            ).fetchone()
        if row is None:
            row = conn.execute(
                "SELECT path, category, line_count, content FROM files WHERE lower(path) LIKE lower(?) ORDER BY length(path) LIMIT 1",
                (f"%/{target}",),
            ).fetchone()

    if row is None:
        raise FileNotFoundError(f"Member not found in graph index: {member}")

    all_lines = row["content"].splitlines()
    total = len(all_lines)
    start, end = _parse_lines_spec(lines_spec, total)
    sliced = all_lines[start - 1 : end] if total > 0 else []
    return {
        "file": row["path"],
        "category": row["category"],
        "total_lines": total,
        "start_line": start,
        "end_line": end,
        "lines": [{"line": start + idx, "text": text} for idx, text in enumerate(sliced)],
        "text": "\n".join(sliced),
    }


def _print_output(data: dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return
    if "lines" in data and "text" in data:
        print(f"=== {data['file']} ({data['start_line']}:{data['end_line']} / {data['total_lines']}) ===")
        for item in data["lines"]:
            print(f"{item['line']:>5}: {item['text']}")
        return
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _build_arg_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", dest="db_path", help="Explicit SQLite graph database path.")
    common.add_argument("--zip", dest="zip_path", help="Explicit path to scripts.zip.")
    common.add_argument("--game-home", dest="game_home", help="Explicit DST installation directory.")
    common.add_argument("--json", action="store_true", help="Output result as JSON.")

    parser = argparse.ArgumentParser(description="DST scripts.zip SQLite + FTS5 source graph engine.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_build = sub.add_parser("build", parents=[common], help="Build or incrementally verify the graph DB.")
    p_build.add_argument("--rebuild", action="store_true", help="Force full index rebuild.")

    sub.add_parser("info", parents=[common], help="Show indexed database metadata and table counts.")

    p_search = sub.add_parser("search", parents=[common], help="Full-text search across DST Lua source.")
    p_search.add_argument("query", help="FTS5 search query.")
    p_search.add_argument("--glob", dest="glob_pattern", help="Optional path glob filter (e.g. scripts/components/*).")
    p_search.add_argument("--limit", type=int, default=50, help="Maximum matching files to return.")

    p_sym = sub.add_parser("symbol", parents=[common], help="Look up classes, methods, functions, or fields.")
    p_sym.add_argument("name", help="Symbol name.")
    p_sym.add_argument("--kind", help="Optional symbol kind filter (class|method|function|field).")
    p_sym.add_argument("--limit", type=int, default=50, help="Maximum results.")

    p_comp = sub.add_parser("component", parents=[common], help="Inspect component + replica methods & netvars.")
    p_comp.add_argument("name", help="Component name (e.g. health).")

    p_evt = sub.add_parser("event", parents=[common], help="Trace PushEvent and ListenForEvent/EventHandler sites.")
    p_evt.add_argument("event_name", help="Event name (e.g. attacked).")
    p_evt.add_argument("--limit", type=int, default=200, help="Max results per direction.")

    p_pref = sub.add_parser("prefab", parents=[common], help="Look up Prefab / MakePlacer definitions.")
    p_pref.add_argument("name", help="Prefab name.")
    p_pref.add_argument("--limit", type=int, default=50, help="Max fuzzy candidates.")

    p_show = sub.add_parser("show", parents=[common], help="Show source file or line slice from indexed scripts.zip.")
    p_show.add_argument("member", help="Zip member path (e.g. scripts/components/health.lua).")
    p_show.add_argument("--lines", dest="lines_spec", help="Line slice start:end (1-based inclusive).")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    try:
        if args.game_home and not Path(args.game_home).expanduser().is_dir():
            raise FileNotFoundError(f"DST game directory not found: {args.game_home}")
        if args.command == "build":
            res = build_graph(
                zip_path=args.zip_path,
                game_home=args.game_home,
                db_path=args.db_path,
                rebuild=args.rebuild,
            )
            _print_output(res, args.json)
            return 0

        db_file = resolve_graph_db(
            db_path=args.db_path,
            zip_path=args.zip_path,
            game_home=args.game_home,
            auto_build=True,
        )

        if args.command == "info":
            _print_output(query_info(db_file), args.json)
        elif args.command == "search":
            _print_output(query_search(db_file, args.query, glob_pattern=args.glob_pattern, limit=args.limit), args.json)
        elif args.command == "symbol":
            _print_output(query_symbol(db_file, args.name, kind=args.kind, limit=args.limit), args.json)
        elif args.command == "component":
            _print_output(query_component(db_file, args.name), args.json)
        elif args.command == "event":
            _print_output(query_event(db_file, args.event_name, limit=args.limit), args.json)
        elif args.command == "prefab":
            _print_output(query_prefab(db_file, args.name, limit=args.limit), args.json)
        elif args.command == "show":
            _print_output(query_show(db_file, args.member, lines_spec=args.lines_spec), args.json)
        return 0
    except (FileNotFoundError, OSError, ValueError, sqlite3.Error) as exc:
        _print_output({"ok": False, "status": "UNKNOWN", "code": "ENV_MISSING_GAME_FILES", "error": str(exc),
                       "hint": "Provide --zip <scripts.zip> or --game-home <DST_ROOT>, or set DST_GAME_HOME."}, args.json)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
