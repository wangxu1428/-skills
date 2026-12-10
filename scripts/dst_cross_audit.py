#!/usr/bin/env python3
"""DST cross-file contract auditor and mod-local symbol graph (stdlib only).

Six audits over every ``.lua`` file in a mod (``.git``/``tests``/``native``/``dist``/
``__pycache__`` pruned):

1. ``event_mismatch``        custom ``PushEvent`` / ``ListenForEvent`` reconciliation
2. ``rpc_contract_mismatch`` ``AddModRPCHandler`` vs ``SendModRPC*`` names and payload arity
3. ``prefab_file_mismatch``  ``PrefabFiles`` vs ``scripts/prefabs/*.lua``
4. ``asset_file_mismatch``   ``Asset(...)`` paths vs files on disk
5. ``strings_coverage``      ``Prefab`` / ``AddRecipe2`` names vs ``STRINGS`` entries
6. ``mod_graph``             compact deterministic symbol/dependency map

Matching is token based (``dst_lint.tokenize_lua``), so calls inside comments or string
literals never match. Dynamic (non-literal) calls suppress the corresponding "missing"
findings instead of guessing, to keep false positives at zero.

CLI: ``python scripts/dst_cross_audit.py <MOD_DIR> [--strict] [--graph] [--json]``
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterator, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))

import dst_lint  # noqa: E402

EXCLUDED_DIRS = frozenset({".git", "tests", "native", "dist", "__pycache__", "node_modules"})
MAX_FILE_BYTES = 3 * 1024 * 1024

AUDIT_NAMES = (
    "event_mismatch",
    "rpc_contract_mismatch",
    "prefab_file_mismatch",
    "asset_file_mismatch",
    "strings_coverage",
    "mod_graph",
)

# ---------------------------------------------------------------------------
# Vanilla knowledge (allowlists)
# ---------------------------------------------------------------------------

VANILLA_EVENTS: frozenset[str] = frozenset(
    """
    death died attacked onhitother onmissother blocked killed killedbyother
    equip unequip equipped unequipped equipskinneditem unequipskinneditem itemget itemlose dropitem
    gotnewitem newactiveitem stacksizechange onremove onbuilt builditem buildstructure
    ms_playerjoined ms_playerleft ms_playerjoined ms_newplayerspawned ms_respawnedfromghost
    ms_playerdespawn ms_playerdespawnanddelete ms_playerdespawnandmigrate
    playeractivated playerdeactivated playerentered playerexited
    animover animqueueover animover locomote newstate statechange
    healthdelta sanitydelta hungerdelta temperaturedelta moisturedelta wetnessdelta
    stopstarving startstarving startfreezing stopfreezing startoverheating stopoverheating
    startfiredamage stopfiredamage onignite onextinguish burntup onburnt
    cycles phase season isday isdusk isnight isnight iscaveday iscavedusk iscavenight
    seasontick clocktick weathertick temperaturetick moistureratetick
    worked onopen onclose onfinish onstartedworking onfinishedwork finishedwork working
    unwrapped picked pickup onpickup onpickupitem dug onattackother
    enterlimbo exitlimbo entitysleep entitywake enterdark enterlight
    startfollowing stopfollowing newcombattarget droppedtarget losttarget
    knockedout knockedout wakeup gotosleep onwakeup ongotosleep
    respawnfromghost respawnfromcorpse becameghost ghostdelta
    onsink onfallinvoid onputininventory onactivate ondeactivate
    onhammered onfinishedcooking oncooked ondropped ondeploy deployitem
    onactivated trade trade_to
    mounted dismounted riderchanged
    fishingcatch fishingstrain fishingloserod fishingcollect fishingnibble
    harvestsomething picksomething takesomefood oneat eat feedincontainer
    performaction startaction actionfailed buildstructure
    ontalk donetalking ontalk
    cantwork spawned spawn ondespawn
    freeze unfreeze onfreeze onthaw
    stunned onstun
    emote
    sleepy
    snared
    jumponto
    monsterdied
    toolbroke tooldurability
    perishchange perished
    itemranout armorbroke armordamaged
    percentusedchange durabilitydelta
    onstartrowing
    lightdirty
    spellcast
    consumeitem
    on_loot_dropped loot_prefab_spawned
    gainrabbitwithsupply
    dropitems
    """.split()
)
VANILLA_EVENT_PREFIXES: tuple[str, ...] = ("ms_",)
VANILLA_EVENT_SUFFIXES: tuple[str, ...] = ("dirty",)

# Asset file stems that vanilla ships (mods legitimately reference them).
VANILLA_ASSET_STEMS: frozenset[str] = frozenset(
    {
        "hud", "inventoryimages", "inventoryimages1", "inventoryimages2", "inventoryimages3",
        "frontend", "minimap", "fx", "ui_board_5x5", "ui_chest_3x3", "ui_cookpot_1x4",
        "player_basic", "player_idles", "wilson", "ghost_wilson_build", "player_ghost_withhat",
        "map_icons", "spiderden", "swap_signal",
    }
)
ASSET_TYPES = frozenset({"ATLAS", "IMAGE", "ANIM", "SOUND", "SHADER", "ATLAS_BUILD"})
VANILLA_ASSET_PREFIXES: tuple[str, ...] = ("anim/player_", "anim/ghost_", "anim/wilson", "anim/ui_")

NON_FATAL_NAME_SUFFIXES: tuple[str, ...] = (
    "_fx", "_placer", "_blueprint", "_proj", "_projectile", "_marker", "_indicator", "_classified",
)
FX_MARKER_STRINGS = frozenset({"FX", "NOCLICK", "CLASSIFIED"})

_QUICK_RE = re.compile(
    r"\b(?:PushEvent|ListenForEvent|SendModRPC\w*|Get\w*ModRPC|MOD_RPC|PrefabFiles|Asset|STRINGS|"
    r"Prefab|AddRecipe2?|require|modimport|Add[A-Z]\w*|function)\b"
)
_HOOK_RE = re.compile(r"^Add[A-Za-z]*(?:PostInit|PostConstruct)$")
_HOOK_EXTRA = frozenset(
    {
        "AddAction", "AddComponentAction", "AddStategraphState", "AddStategraphEvent",
        "AddStategraphActionHandler", "AddReplicableComponent", "AddMinimapAtlas", "AddModCharacter",
        "AddCookerRecipe", "AddIngredientValues", "AddRecipeFilter", "AddRecipeTab",
    }
)
_RPC_HANDLER_KIND = {
    "AddModRPCHandler": "server",
    "AddClientModRPCHandler": "client",
    "AddShardModRPCHandler": "shard",
}
_RPC_SENDER_KIND = {
    "SendModRPCToServer": ("server", 1),
    "SendModRPCToClient": ("client", 2),
    "SendModRPCToShard": ("shard", 2),
}
_RPC_GET_KIND = {"GetModRPC": "server", "GetClientModRPC": "client", "GetShardModRPC": "shard"}
_RPC_TABLE_KIND = {"MOD_RPC": "server", "CLIENT_MOD_RPC": "client", "SHARD_MOD_RPC": "shard"}
_HANDLER_DROP = {"server": 1, "client": 0, "shard": 1}

_TARGET_CALLS = frozenset(
    {
        "PushEvent", "ListenForEvent", "RemoveEventCallback", "Asset", "Prefab", "AddRecipe2", "AddRecipe",
        "AddComponent", "require", "modimport", "AddReplicableComponent",
        *_RPC_HANDLER_KIND, *_RPC_SENDER_KIND, *_RPC_GET_KIND, *_HOOK_EXTRA,
    }
)
_OPEN = {"(", "[", "{"}
_CLOSE = {")", "]", "}"}


# ---------------------------------------------------------------------------
# Token helpers
# ---------------------------------------------------------------------------


class _Src:
    __slots__ = ("rel", "tokens", "defs", "lex_error")

    def __init__(self, rel: str, tokens: list[Any], lex_error: tuple[int, str] | None) -> None:
        self.rel = rel
        self.tokens = tokens
        self.defs: dict[str, tuple[list[str], bool]] = {}
        self.lex_error = lex_error


def _is_sym(tok: Any, value: str) -> bool:
    return tok.kind == "symbol" and tok.value == value


def _parse_args(tokens: list[Any], open_idx: int) -> tuple[list[list[Any]], int]:
    """Split call arguments at top level; returns (args, index_of_closing_paren)."""
    depth = 0
    block = 0
    args: list[list[Any]] = [[]]
    i = open_idx
    n = len(tokens)
    while i < n:
        t = tokens[i]
        if t.kind == "symbol":
            if t.value in _OPEN:
                depth += 1
                if depth == 1:
                    i += 1
                    continue
            elif t.value in _CLOSE:
                depth -= 1
                if depth == 0:
                    break
            elif t.value == "," and depth == 1 and block == 0:
                args.append([])
                i += 1
                continue
        elif t.kind == "ident":
            if t.value in ("function", "if", "do", "repeat"):
                block += 1
            elif t.value in ("end", "until"):
                block -= 1
        args[-1].append(t)
        i += 1
    if args == [[]]:
        args = []
    return args, i


def _iter_calls(tokens: list[Any], names: frozenset[str] | set[str]) -> Iterator[tuple[str, int, list[list[Any]]]]:
    n = len(tokens)
    for i, t in enumerate(tokens):
        if t.kind != "ident" or t.value not in names:
            continue
        if i + 1 >= n or not _is_sym(tokens[i + 1], "("):
            continue
        if i > 0 and tokens[i - 1].kind == "ident" and tokens[i - 1].value == "function":
            continue
        args, _end = _parse_args(tokens, i + 1)
        yield t.value, t.line, args


def _str_arg(arg: list[Any]) -> str | None:
    if len(arg) == 1 and arg[0].kind == "string":
        return arg[0].value
    return None


def _arg_repr(arg: list[Any]) -> str:
    s = _str_arg(arg)
    if s is not None:
        return s
    text = "".join(t.value for t in arg)
    if text.startswith("GLOBAL."):
        text = text[len("GLOBAL."):]
    return "<" + text + ">"


def _parse_params(tokens: list[Any], open_idx: int) -> tuple[list[str], bool, int]:
    params: list[str] = []
    vararg = False
    i = open_idx + 1
    while i < len(tokens) and not _is_sym(tokens[i], ")"):
        t = tokens[i]
        if t.kind == "ident":
            params.append(t.value)
        elif _is_sym(t, "..."):
            vararg = True
        i += 1
    return params, vararg, i


def _index_defs(src: _Src) -> None:
    tokens = src.tokens
    n = len(tokens)
    for i, t in enumerate(tokens):
        if t.kind != "ident" or t.value != "function":
            continue
        if i + 1 >= n:
            continue
        nxt = tokens[i + 1]
        if nxt.kind == "ident":
            j = i + 1
            key = [nxt.value]
            method = False
            while j + 2 < n and tokens[j + 1].kind == "symbol" and tokens[j + 1].value in (".", ":"):
                if tokens[j + 2].kind != "ident":
                    break
                if tokens[j + 1].value == ":":
                    method = True
                key.append(tokens[j + 2].value)
                j += 2
            if j + 1 < n and _is_sym(tokens[j + 1], "("):
                params, vararg, _ = _parse_params(tokens, j + 1)
                src.defs[".".join(key) + (":m" if method else "")] = (params, vararg)
        elif _is_sym(nxt, "(") and i >= 2 and _is_sym(tokens[i - 1], "="):
            key: list[str] = []
            j = i - 2
            while j >= 0 and tokens[j].kind == "ident":
                key.insert(0, tokens[j].value)
                if j >= 1 and _is_sym(tokens[j - 1], "."):
                    j -= 2
                else:
                    break
            if key:
                params, vararg, _ = _parse_params(tokens, i + 1)
                src.defs[".".join(key)] = (params, vararg)


def _resolve_handler(
    arg: list[Any], src: _Src, all_defs: dict[str, tuple[list[str], bool]]
) -> tuple[list[str], bool] | None:
    if len(arg) >= 2 and arg[0].kind == "ident" and arg[0].value == "function" and _is_sym(arg[1], "("):
        params, vararg, _ = _parse_params(arg, 1)
        return params, vararg
    if arg and all((t.kind == "ident") if k % 2 == 0 else _is_sym(t, ".") for k, t in enumerate(arg)) \
            and len(arg) % 2 == 1:
        key = "".join(t.value for t in arg)
        if key in src.defs:
            return src.defs[key]
        return all_defs.get(key)
    return None


def _rpc_ref(arg: list[Any]) -> tuple[str, str, str] | None:
    """Return (kind, ns_repr, name) from GetModRPC(ns, name) or MOD_RPC[ns][name] forms."""
    for i, t in enumerate(arg):
        if t.kind != "ident":
            continue
        if t.value in _RPC_GET_KIND and i + 1 < len(arg) and _is_sym(arg[i + 1], "("):
            inner, _ = _parse_args(arg, i + 1)
            if len(inner) == 2 and _str_arg(inner[1]) is not None:
                return _RPC_GET_KIND[t.value], _arg_repr(inner[0]), _str_arg(inner[1]) or ""
            return None
        if t.value in _RPC_TABLE_KIND:
            rest = arg[i + 1:]
            keys: list[str] = []
            k = 0
            while k < len(rest) and len(keys) < 2:
                if _is_sym(rest[k], "[") and k + 2 < len(rest) and rest[k + 1].kind == "string" and _is_sym(rest[k + 2], "]"):
                    keys.append(rest[k + 1].value)
                    k += 3
                elif _is_sym(rest[k], ".") and k + 1 < len(rest) and rest[k + 1].kind == "ident":
                    keys.append(rest[k + 1].value)
                    k += 2
                else:
                    break
            if len(keys) == 2:
                return _RPC_TABLE_KIND[t.value], keys[0], keys[1]
            return None
    return None


def _payload_unknown(args: list[list[Any]]) -> bool:
    """True when the trailing argument may expand to several values (call or vararg)."""
    if not args:
        return False
    last = args[-1]
    if any(_is_sym(t, "...") for t in last):
        return True
    if len(last) >= 2 and _is_sym(last[-1], ")") and not _is_sym(last[0], "("):
        return True
    return False


# ---------------------------------------------------------------------------
# File discovery / loading
# ---------------------------------------------------------------------------


def _discover(mod_dir: Path) -> list[Path]:
    found: list[Path] = []
    for root, dirs, files in os.walk(mod_dir):
        dirs[:] = sorted(d for d in dirs if d not in EXCLUDED_DIRS)
        for name in sorted(files):
            if name.lower().endswith(".lua"):
                found.append(Path(root) / name)
    return found


def _load_sources(mod_dir: Path) -> tuple[list[str], list[_Src], list[dict[str, Any]]]:
    rels: list[str] = []
    sources: list[_Src] = []
    notes: list[dict[str, Any]] = []
    for path in _discover(mod_dir):
        rel = path.relative_to(mod_dir).as_posix()
        rels.append(rel)
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                notes.append(_issue("mod_graph", "CROSS_FILE_TOO_LARGE", "info", rel, 1,
                                    f"skipped (> {MAX_FILE_BYTES} bytes)"))
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            notes.append(_issue("mod_graph", "CROSS_FILE_UNREADABLE", "warning", rel, 1, f"cannot read: {exc}"))
            continue
        code = dst_lint.strip_comments_preserve_lines(text)
        if not _QUICK_RE.search(code):
            continue
        tokens, lex_error = dst_lint.tokenize_lua(text)
        if lex_error is not None:
            notes.append(_issue("mod_graph", "CROSS_FILE_LEX_ERROR", "warning", rel, lex_error[0],
                                f"cannot analyse file: {lex_error[1]}"))
            continue
        src = _Src(rel, tokens, None)
        _index_defs(src)
        sources.append(src)
    return rels, sources, notes


def _issue(
    audit: str, code: str, severity: str, file: str, line: int, message: str, suggestion: str | None = None
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "audit": audit,
        "code": code,
        "severity": severity,
        "file": file,
        "line": line,
        "message": message,
        "rule_category": audit,
    }
    if suggestion:
        item["suggestion"] = suggestion
    return item


def _exact_exists(root: Path, rel: str) -> tuple[bool, bool]:
    """Return (exists_exact_case, exists_case_insensitively)."""
    cur = root
    exact = True
    for part in [p for p in rel.replace("\\", "/").split("/") if p and p != "."]:
        if part == "..":
            return False, False
        try:
            names = os.listdir(cur)
        except OSError:
            return False, False
        if part in names:
            cur = cur / part
            continue
        lowered = [n for n in names if n.lower() == part.lower()]
        if not lowered:
            return False, False
        exact = False
        cur = cur / lowered[0]
    return exact, True


# ---------------------------------------------------------------------------
# Fact extraction (single pass per file)
# ---------------------------------------------------------------------------


def _collect_facts(sources: list[_Src]) -> dict[str, Any]:
    all_defs: dict[str, tuple[list[str], bool]] = {}
    for src in sources:
        for key, val in src.defs.items():
            all_defs.setdefault(key, val)

    facts: dict[str, Any] = {
        "pushed": defaultdict(list),
        "listened": defaultdict(list),
        "dynamic_push": 0,
        "dynamic_listen": 0,
        "handlers": [],
        "dynamic_handlers": 0,
        "senders": [],
        "dynamic_senders": 0,
        "rpc_refs": set(),
        "prefab_files": [],  # (name, file, line)
        "prefab_files_dynamic": False,
        "prefab_files_seen": False,
        "assets": [],  # (type, path, file, line)
        "prefabs": [],  # (name, file, line)
        "recipes": [],  # (name, file, line)
        "imports": defaultdict(lambda: {"require": [], "modimport": []}),
        "components_added": defaultdict(set),
        "hooks": defaultdict(list),
        "fx_files": set(),
        "strings": {"names": set(), "recipe_desc": set(), "describe": set(),
                    "dynamic_names": False, "dynamic_recipe_desc": False},
    }

    for src in sources:
        tokens = src.tokens
        if any(t.kind == "string" and t.value in FX_MARKER_STRINGS for t in tokens):
            facts["fx_files"].add(src.rel)
        for name, line, args in _iter_calls(tokens, _TARGET_CALLS):
            first = _str_arg(args[0]) if args else None
            if name == "PushEvent":
                if first is None:
                    facts["dynamic_push"] += 1
                else:
                    facts["pushed"][first].append((src.rel, line))
            elif name == "ListenForEvent":
                if first is None:
                    facts["dynamic_listen"] += 1
                else:
                    facts["listened"][first].append((src.rel, line))
            elif name in _RPC_HANDLER_KIND:
                kind = _RPC_HANDLER_KIND[name]
                rpc_name = _str_arg(args[1]) if len(args) > 1 else None
                if rpc_name is None or not args:
                    facts["dynamic_handlers"] += 1
                    continue
                decl = _resolve_handler(args[2], src, all_defs) if len(args) > 2 else None
                facts["handlers"].append(
                    {"kind": kind, "ns": _arg_repr(args[0]), "name": rpc_name, "file": src.rel, "line": line,
                     "params": None if decl is None else decl[0], "vararg": None if decl is None else decl[1]}
                )
            elif name in _RPC_SENDER_KIND:
                kind, skip = _RPC_SENDER_KIND[name]
                ref = _rpc_ref(args[0]) if args else None
                if ref is None:
                    facts["dynamic_senders"] += 1
                    continue
                rkind, ns, rpc_name = ref
                facts["rpc_refs"].add((rkind, ns, rpc_name))
                count = None if _payload_unknown(args) else max(0, len(args) - skip)
                facts["senders"].append(
                    {"kind": kind, "ns": ns, "name": rpc_name, "file": src.rel, "line": line, "args": count}
                )
            elif name in _RPC_GET_KIND:
                if len(args) == 2 and _str_arg(args[1]) is not None:
                    facts["rpc_refs"].add((_RPC_GET_KIND[name], _arg_repr(args[0]), _str_arg(args[1])))
                else:
                    facts["dynamic_senders"] += 1
            elif name == "Asset":
                if len(args) >= 2 and first is not None and first.upper() in ASSET_TYPES \
                        and _str_arg(args[1]) is not None:
                    facts["assets"].append((first.upper(), _str_arg(args[1]), src.rel, line))
            elif name == "Prefab":
                if first is not None:
                    facts["prefabs"].append((first.replace("\\", "/").rsplit("/", 1)[-1], src.rel, line))
            elif name in ("AddRecipe2", "AddRecipe"):
                if first is not None:
                    facts["recipes"].append((first, src.rel, line))
            elif name == "AddComponent":
                if first is not None:
                    facts["components_added"][first].add(src.rel)
            elif name in ("require", "modimport"):
                if first is not None:
                    bucket = facts["imports"][src.rel][name]
                    if first not in bucket:
                        bucket.append(first)
            if name in _HOOK_EXTRA or _HOOK_RE.match(name):
                facts["hooks"][name].append(
                    {"target": "" if not args else _arg_repr(args[0]), "file": src.rel, "line": line}
                )
            if name == "AddReplicableComponent" and first is not None:
                facts["components_added"][first].add(src.rel)
        _collect_hooks_nocall(src, facts)
        _collect_prefab_files(src, facts)
        _collect_strings(src, facts["strings"])
    return facts


def _collect_hooks_nocall(src: _Src, facts: dict[str, Any]) -> None:
    """Record ``AddSimPostInit(function ...)`` style hooks whose first arg is not a string."""
    # Calls through _iter_calls only cover names in _TARGET_CALLS; add generic PostInit hooks here.
    tokens = src.tokens
    n = len(tokens)
    for i, t in enumerate(tokens):
        if t.kind == "ident" and t.value in ("require", "modimport") and i + 1 < n \
                and tokens[i + 1].kind == "string":
            bucket = facts["imports"][src.rel][t.value]
            if tokens[i + 1].value not in bucket:
                bucket.append(tokens[i + 1].value)
            continue
        if t.kind != "ident" or not _HOOK_RE.match(t.value) or t.value in _HOOK_EXTRA:
            continue
        if i + 1 >= n or not _is_sym(tokens[i + 1], "("):
            continue
        if i > 0 and tokens[i - 1].kind == "ident" and tokens[i - 1].value == "function":
            continue
        args, _ = _parse_args(tokens, i + 1)
        facts["hooks"][t.value].append(
            {"target": "" if not args or not _str_arg(args[0]) else _str_arg(args[0]) or "",
             "file": src.rel, "line": t.line}
        )


def _collect_prefab_files(src: _Src, facts: dict[str, Any]) -> None:
    tokens = src.tokens
    n = len(tokens)
    for i, t in enumerate(tokens):
        if t.kind != "ident":
            continue
        if t.value == "PrefabFiles" and i + 2 < n and _is_sym(tokens[i + 1], "=") and _is_sym(tokens[i + 2], "{"):
            facts["prefab_files_seen"] = True
            depth = 0
            j = i + 2
            while j < n:
                tk = tokens[j]
                if tk.kind == "symbol" and tk.value in _OPEN:
                    depth += 1
                    if depth > 1:
                        facts["prefab_files_dynamic"] = True
                elif tk.kind == "symbol" and tk.value in _CLOSE:
                    depth -= 1
                    if depth == 0:
                        break
                elif depth == 1:
                    if tk.kind == "string":
                        facts["prefab_files"].append((tk.value, src.rel, tk.line))
                    elif _is_sym(tk, ",") or _is_sym(tk, ";"):
                        pass
                    else:
                        facts["prefab_files_dynamic"] = True
                j += 1
        elif t.value == "PrefabFiles":
            # any other use (table.insert, concat, loops, reassignment from a call)
            prev_insert = i >= 2 and _is_sym(tokens[i - 1], "(") and tokens[i - 2].value == "insert"
            if prev_insert and i + 2 < n and _is_sym(tokens[i + 1], ",") and tokens[i + 2].kind == "string" \
                    and i + 3 < n and _is_sym(tokens[i + 3], ")"):
                facts["prefab_files_seen"] = True
                facts["prefab_files"].append((tokens[i + 2].value, src.rel, tokens[i + 2].line))
            elif i + 1 < n and _is_sym(tokens[i + 1], "=") and not (i + 2 < n and _is_sym(tokens[i + 2], "{")):
                facts["prefab_files_seen"] = True
                facts["prefab_files_dynamic"] = True
            elif prev_insert:
                facts["prefab_files_seen"] = True
                facts["prefab_files_dynamic"] = True


_STRING_CATEGORIES = {"NAMES": "names", "RECIPE_DESC": "recipe_desc"}


def _read_chain(tokens: list[Any], i: int) -> tuple[list[str | None], int]:
    """Read ``.A["B"].C`` segments starting at tokens[i]; None marks a dynamic key."""
    segs: list[str | None] = []
    n = len(tokens)
    while i < n:
        t = tokens[i]
        if _is_sym(t, ".") and i + 1 < n and tokens[i + 1].kind == "ident":
            segs.append(tokens[i + 1].value)
            i += 2
        elif _is_sym(t, "["):
            depth = 1
            j = i + 1
            while j < n and depth:
                if _is_sym(tokens[j], "["):
                    depth += 1
                elif _is_sym(tokens[j], "]"):
                    depth -= 1
                j += 1
            inner = tokens[i + 1:j - 1]
            segs.append(inner[0].value if len(inner) == 1 and inner[0].kind == "string" else None)
            i = j
        else:
            break
    return segs, i


def _table_keys(tokens: list[Any], open_idx: int) -> list[str]:
    keys: list[str] = []
    depth = 0
    j = open_idx
    n = len(tokens)
    while j < n:
        t = tokens[j]
        if t.kind == "symbol" and t.value in _OPEN:
            depth += 1
        elif t.kind == "symbol" and t.value in _CLOSE:
            depth -= 1
            if depth == 0:
                break
        elif depth == 1 and t.kind == "ident" and j + 1 < n and _is_sym(tokens[j + 1], "=") \
                and (_is_sym(tokens[j - 1], "{") or _is_sym(tokens[j - 1], ",") or _is_sym(tokens[j - 1], ";")):
            keys.append(t.value)
        elif depth == 2 and _is_sym(t, "[") and j + 3 < n and tokens[j + 1].kind == "string" \
                and _is_sym(tokens[j + 2], "]") and _is_sym(tokens[j + 3], "="):
            keys.append(tokens[j + 1].value)
        j += 1
    return keys


def _collect_strings(src: _Src, out: dict[str, Any]) -> None:
    tokens = src.tokens
    n = len(tokens)
    aliases: dict[str, str] = {}

    def classify(segs: list[str | None]) -> tuple[str, list[str | None]] | None:
        if segs and segs[0] in _STRING_CATEGORIES:
            return _STRING_CATEGORIES[segs[0]], segs[1:]
        if len(segs) >= 3 and segs[0] == "CHARACTERS" and segs[2] == "DESCRIBE":
            return "describe", segs[3:]
        return None

    # pass 1: aliases  (local X = STRINGS.NAMES)
    for i, t in enumerate(tokens):
        if t.kind == "ident" and t.value == "STRINGS" and (i == 0 or not _is_sym(tokens[i - 1], ".")
                                                          or (i >= 2 and tokens[i - 2].value == "GLOBAL")):
            segs, end = _read_chain(tokens, i + 1)
            cls = classify(segs)
            s = i - 2 if (i >= 2 and _is_sym(tokens[i - 1], ".") and tokens[i - 2].value == "GLOBAL") else i
            if cls and not cls[1] and s >= 2 and _is_sym(tokens[s - 1], "=") and tokens[s - 2].kind == "ident":
                aliases[tokens[s - 2].value] = cls[0]
    # pass 2: assignments
    for i, t in enumerate(tokens):
        if t.kind != "ident":
            continue
        if i > 0 and (_is_sym(tokens[i - 1], ".") or _is_sym(tokens[i - 1], ":")) and not (
            i >= 2 and tokens[i - 2].kind == "ident" and tokens[i - 2].value == "GLOBAL"
        ):
            continue
        cat: str | None = None
        segs: list[str | None] = []
        end = i + 1
        if t.value == "STRINGS":
            segs, end = _read_chain(tokens, i + 1)
            cls = classify(segs)
            if cls is None:
                continue
            cat, segs = cls
        elif t.value in aliases:
            cat = aliases[t.value]
            segs, end = _read_chain(tokens, i + 1)
        else:
            continue
        is_assign = end < n and _is_sym(tokens[end], "=")
        if not is_assign:
            continue
        dyn_key = "dynamic_names" if cat == "names" else "dynamic_recipe_desc" if cat == "recipe_desc" else None
        if not segs:
            # whole-table assignment: STRINGS.NAMES = { A = "x" } or merged dynamically
            if end + 1 < n and _is_sym(tokens[end + 1], "{"):
                out[cat].update(k.upper() for k in _table_keys(tokens, end + 1))
            elif dyn_key:
                out[dyn_key] = True
            continue
        key = segs[0]
        if key is None:
            if dyn_key:
                out[dyn_key] = True
            continue
        if cat == "describe" and key == "":
            continue
        out[cat].add(key.upper())


# ---------------------------------------------------------------------------
# Audits
# ---------------------------------------------------------------------------


def _is_vanilla_event(name: str) -> bool:
    return (
        name in VANILLA_EVENTS
        or name.startswith(VANILLA_EVENT_PREFIXES)
        or name.endswith(VANILLA_EVENT_SUFFIXES)
    )


def _audit_events(facts: dict[str, Any]) -> list[dict[str, Any]]:
    audit = "event_mismatch"
    pushed: dict[str, list[tuple[str, int]]] = facts["pushed"]
    listened: dict[str, list[tuple[str, int]]] = facts["listened"]
    custom_push = {n for n in pushed if not _is_vanilla_event(n)}
    custom_listen = {n for n in listened if not _is_vanilla_event(n)}
    only_push = sorted(n for n in custom_push if n not in listened)
    only_listen = sorted(n for n in custom_listen if n not in pushed)
    issues: list[dict[str, Any]] = []
    typo_pushed: set[str] = set()
    typo_listened: set[str] = set()

    for p in only_push:
        close = difflib.get_close_matches(p, only_listen, n=1, cutoff=0.8)
        if close:
            typo_pushed.add(p)
            typo_listened.add(close[0])
            for f, ln in pushed[p]:
                issues.append(_issue(audit, "CROSS_EVENT_TYPO", "error", f, ln,
                                     f"event '{p}' is pushed but only '{close[0]}' is listened for (likely typo)",
                                     f"Did you mean '{close[0]}'? Align the PushEvent/ListenForEvent names."))
    for lname in sorted(typo_listened):
        close = difflib.get_close_matches(lname, sorted(typo_pushed), n=1, cutoff=0.8)
        sug = close[0] if close else ""
        for f, ln in listened[lname]:
            issues.append(_issue(audit, "CROSS_EVENT_TYPO", "error", f, ln,
                                 f"event '{lname}' is listened for but only '{sug}' is pushed (likely typo)",
                                 f"Did you mean '{sug}'? Align the PushEvent/ListenForEvent names."))

    if facts["dynamic_listen"] == 0:
        for p in only_push:
            if p in typo_pushed:
                continue
            for f, ln in pushed[p]:
                issues.append(_issue(audit, "CROSS_EVENT_NO_LISTENER", "warning", f, ln,
                                     f"custom event '{p}' is pushed but nothing in this mod listens for it",
                                     "Add ListenForEvent or remove the PushEvent (ignore if another mod listens)."))
    if facts["dynamic_push"] == 0:
        vanilla_list = sorted(VANILLA_EVENTS)
        for lname in only_listen:
            if lname in typo_listened:
                continue
            close_v = difflib.get_close_matches(lname, vanilla_list, n=1, cutoff=0.85)
            sug = (f"Did you mean vanilla event '{close_v[0]}'?" if close_v
                   else "Add the matching PushEvent or remove the listener (ignore if pushed by another mod).")
            for f, ln in listened[lname]:
                issues.append(_issue(audit, "CROSS_EVENT_NO_PUSHER", "warning", f, ln,
                                     f"custom event '{lname}' is listened for but nothing in this mod pushes it", sug))
    return issues


def _audit_rpc(facts: dict[str, Any]) -> list[dict[str, Any]]:
    audit = "rpc_contract_mismatch"
    issues: list[dict[str, Any]] = []
    handlers: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for h in facts["handlers"]:
        handlers[(h["kind"], h["ns"], h["name"])].append(h)

    for s in facts["senders"]:
        key = (s["kind"], s["ns"], s["name"])
        label = f"{s['ns']}.{s['name']}"
        if key not in handlers:
            if facts["dynamic_handlers"] == 0:
                issues.append(_issue(audit, "CROSS_RPC_NO_HANDLER", "error", s["file"], s["line"],
                                     f"{s['kind']} RPC '{label}' is sent but no matching handler is registered",
                                     "Register it with AddModRPCHandler/AddClientModRPCHandler/AddShardModRPCHandler."))
            continue
        if s["args"] is None:
            continue
        expectations: list[int] = []
        for h in handlers[key]:
            if h["params"] is None or h["vararg"]:
                expectations = []
                break
            expectations.append(max(0, len(h["params"]) - _HANDLER_DROP[h["kind"]]))
        if expectations and s["args"] not in expectations:
            h0 = handlers[key][0]
            issues.append(_issue(
                audit, "CROSS_RPC_ARITY", "error", s["file"], s["line"],
                f"{s['kind']} RPC '{label}' sends {s['args']} payload arg(s) but handler at "
                f"{h0['file']}:{h0['line']} expects {expectations[0]}",
                "Make handler parameters and SendModRPC arguments agree (or use `...` in the handler)."))

    if facts["dynamic_senders"] == 0:
        for key, hs in sorted(handlers.items()):
            if key in facts["rpc_refs"]:
                continue
            for h in hs:
                issues.append(_issue(audit, "CROSS_RPC_UNUSED_HANDLER", "info", h["file"], h["line"],
                                     f"{h['kind']} RPC handler '{h['ns']}.{h['name']}' is never sent in this mod"))
    return issues


def _audit_prefab_files(mod: Path, facts: dict[str, Any], sources: list[_Src]) -> list[dict[str, Any]]:
    audit = "prefab_file_mismatch"
    issues: list[dict[str, Any]] = []
    if not (mod / "modmain.lua").is_file():
        return issues
    prefab_dir = mod / "scripts" / "prefabs"
    on_disk = sorted(p.name for p in prefab_dir.glob("*.lua")) if prefab_dir.is_dir() else []
    disk_stems = {Path(n).stem: n for n in on_disk}
    lower_stems = {s.lower(): s for s in disk_stems}
    registered = {name for name, _f, _l in facts["prefab_files"]}

    for name, f, ln in facts["prefab_files"]:
        if name in disk_stems:
            continue
        if name.lower() in lower_stems:
            issues.append(_issue(audit, "CROSS_PREFAB_FILE_CASE", "error", f, ln,
                                 f"PrefabFiles entry '{name}' only matches scripts/prefabs/{lower_stems[name.lower()]}.lua "
                                 "case-insensitively (fails on Linux servers)",
                                 f"Rename entry or file so the case matches exactly."))
        else:
            issues.append(_issue(audit, "CROSS_PREFAB_FILE_MISSING", "error", f, ln,
                                 f"PrefabFiles entry '{name}' has no scripts/prefabs/{name}.lua on disk",
                                 "Create the prefab file or remove the entry."))

    if not facts["prefab_files_dynamic"]:
        required: set[str] = set()
        for src in sources:
            for imp in facts["imports"].get(src.rel, {}).get("require", []):
                if imp.startswith("prefabs/"):
                    required.add(imp[len("prefabs/"):])
        for stem, fname in sorted(disk_stems.items()):
            if stem in registered or stem in required:
                continue
            issues.append(_issue(audit, "CROSS_PREFAB_FILE_UNREGISTERED", "warning", f"scripts/prefabs/{fname}", 1,
                                 f"scripts/prefabs/{fname} is never registered in PrefabFiles",
                                 f"Add \"{stem}\" to PrefabFiles in modmain.lua."))
    return issues


def _looks_vanilla_asset(path: str) -> bool:
    low = path.lower().replace("\\", "/")
    stem = low.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    return stem in VANILLA_ASSET_STEMS or low.startswith(VANILLA_ASSET_PREFIXES)


def _audit_assets(mod: Path, facts: dict[str, Any], mod_prefix_names: set[str]) -> list[dict[str, Any]]:
    audit = "asset_file_mismatch"
    issues: list[dict[str, Any]] = []
    seen: set[tuple[str, str, int]] = set()
    for atype, path, f, ln in facts["assets"]:
        if (f, path, ln) in seen:
            continue
        seen.add((f, path, ln))
        norm = path.replace("\\", "/").lstrip("/")
        exact, ci = _exact_exists(mod, norm)
        if exact:
            continue
        if ci:
            issues.append(_issue(audit, "CROSS_ASSET_CASE", "warning", f, ln,
                                 f"Asset {atype} '{path}' differs only by letter case from the file on disk "
                                 "(breaks on Linux servers)", "Match the exact on-disk case."))
            continue
        if _looks_vanilla_asset(norm):
            continue
        stem = norm.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        parent = (mod / norm).parent
        sibling = parent.is_dir() and any(p.stem == stem for p in parent.iterdir() if p.is_file())
        owned = (
            sibling
            or (mod / "exported" / stem).exists()
            or any(stem == n or (len(n) >= 4 and (stem.startswith(n) or stem.endswith(n) or stem.startswith("swap_" + n)))
                   for n in mod_prefix_names)
        )
        if owned:
            severity = "error"
        elif atype in ("ATLAS", "IMAGE", "ATLAS_BUILD"):
            severity = "error" if f == "modmain.lua" else "warning"
        else:
            severity = "info"  # ANIM/SOUND/SHADER may be vanilla built-ins; cannot be proven missing
        issues.append(_issue(audit, "CROSS_ASSET_MISSING", severity, f, ln,
                             f"Asset {atype} '{path}' does not exist in the mod folder",
                             "Add the file, fix the path, or remove the Asset entry (vanilla assets are not flagged)."))
    return issues


def _audit_strings(mod: Path, facts: dict[str, Any]) -> list[dict[str, Any]]:
    audit = "strings_coverage"
    issues: list[dict[str, Any]] = []
    strings = facts["strings"]
    prefab_dir = mod / "scripts" / "prefabs"
    declared: dict[str, tuple[str, int]] = {}
    for name, f, ln in facts["prefabs"]:
        declared.setdefault(name, (f, ln))
    prefixes = {n.split("_", 1)[0] for n in declared if "_" in n and len(n.split("_", 1)[0]) >= 3}
    custom: dict[str, tuple[str, int, bool]] = {}  # name -> (file, line, from_recipe)
    for name, (f, ln) in declared.items():
        low = name.lower()
        if low.endswith(NON_FATAL_NAME_SUFFIXES) or f in facts["fx_files"]:
            continue
        custom[name] = (f, ln, False)
    recipe_names: dict[str, tuple[str, int]] = {}
    for name, f, ln in facts["recipes"]:
        recipe_names.setdefault(name, (f, ln))
        is_custom = (
            name in declared
            or (prefab_dir / f"{name}.lua").is_file()
            or ("_" in name and name.split("_", 1)[0] in prefixes and len(name.split("_", 1)[0]) >= 3)
        )
        if is_custom and name not in custom:
            custom[name] = (f, ln, True)

    if not strings["dynamic_names"]:
        for name, (f, ln, _r) in sorted(custom.items()):
            if name.upper() not in strings["names"]:
                issues.append(_issue(audit, "CROSS_STRINGS_NAME_MISSING", "warning", f, ln,
                                     f"custom '{name}' has no STRINGS.NAMES.{name.upper()} entry",
                                     f"Add STRINGS.NAMES.{name.upper()} = \"...\" (e.g. in modmain.lua)."))
    if not strings["dynamic_recipe_desc"]:
        for name, (f, ln) in sorted(recipe_names.items()):
            if name not in custom:
                continue
            if name.upper() not in strings["recipe_desc"]:
                issues.append(_issue(audit, "CROSS_STRINGS_RECIPE_DESC_MISSING", "info", f, ln,
                                     f"custom recipe '{name}' has no STRINGS.RECIPE_DESC.{name.upper()} entry",
                                     f"Add STRINGS.RECIPE_DESC.{name.upper()} = \"...\"."))
    return issues


# ---------------------------------------------------------------------------
# Graph
# ---------------------------------------------------------------------------


def _loc(items: list[tuple[str, int]]) -> list[str]:
    return sorted({f"{f}:{ln}" for f, ln in items})


def _build_graph(mod: Path, rels: list[str], facts: dict[str, Any]) -> dict[str, Any]:
    registered = {name for name, _f, _l in facts["prefab_files"]}
    prefabs: dict[str, dict[str, Any]] = {}
    for name, f, ln in sorted(facts["prefabs"]):
        prefabs.setdefault(name, {"file": f, "line": ln, "registered": Path(f).stem in registered})
    comp_dir = mod / "scripts" / "components"
    defined = sorted(p.stem for p in comp_dir.glob("*.lua")) if comp_dir.is_dir() else []
    hooks = {
        kind: sorted(items, key=lambda d: (d["file"], d["line"], d["target"]))
        for kind, items in sorted(facts["hooks"].items())
    }
    rpcs_defined: dict[str, Any] = {}
    for h in facts["handlers"]:
        key = f"{h['kind']}:{h['ns']}.{h['name']}"
        arity = None
        if h["params"] is not None and not h["vararg"]:
            arity = max(0, len(h["params"]) - _HANDLER_DROP[h["kind"]])
        rpcs_defined[key] = {"file": h["file"], "line": h["line"], "params": h["params"],
                             "vararg": h["vararg"], "payload_args": arity}
    rpcs_called: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for s in facts["senders"]:
        rpcs_called[f"{s['kind']}:{s['ns']}.{s['name']}"].append(
            {"file": s["file"], "line": s["line"], "payload_args": s["args"]}
        )
    return {
        "files": sorted(rels),
        "imports": {f: {k: sorted(v) for k, v in d.items() if v} for f, d in sorted(facts["imports"].items())
                    if any(d.values())},
        "prefabs": dict(sorted(prefabs.items())),
        "prefab_files": sorted(registered),
        "components": {
            "defined": defined,
            "added": {k: sorted(v) for k, v in sorted(facts["components_added"].items())},
        },
        "hooks": hooks,
        "events_pushed": {k: _loc(v) for k, v in sorted(facts["pushed"].items())},
        "events_listened": {k: _loc(v) for k, v in sorted(facts["listened"].items())},
        "rpcs_defined": dict(sorted(rpcs_defined.items())),
        "rpcs_called": {k: sorted(v, key=lambda d: (d["file"], d["line"])) for k, v in sorted(rpcs_called.items())},
    }


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def audit_mod(mod_dir: str | Path) -> dict[str, Any]:
    mod = Path(mod_dir)
    if not mod.is_dir():
        return {"ok": False, "error": f"Mod directory does not exist: {mod}",
                "counts": {"error": 1, "warning": 0, "info": 0}, "issues": []}
    mod = mod.resolve()
    rels, sources, notes = _load_sources(mod)
    facts = _collect_facts(sources)

    issues: list[dict[str, Any]] = list(notes)
    issues += _audit_events(facts)
    issues += _audit_rpc(facts)
    issues += _audit_prefab_files(mod, facts, sources)
    prefix_names = {n for n, _f, _l in facts["prefabs"]}
    prefix_names |= {n.split("_", 1)[0] + "_" for n in list(prefix_names) if "_" in n and len(n.split("_", 1)[0]) >= 3}
    issues += _audit_assets(mod, facts, prefix_names)
    issues += _audit_strings(mod, facts)
    issues.sort(key=lambda d: (d["file"], d["line"], d["code"], d["message"]))

    counts = {"error": 0, "warning": 0, "info": 0}
    per_audit = {name: 0 for name in AUDIT_NAMES}
    for item in issues:
        counts[item["severity"]] += 1
        per_audit[item["audit"]] = per_audit.get(item["audit"], 0) + 1
    return {
        "ok": counts["error"] == 0,
        "mod_dir": str(mod),
        "files_scanned": len(rels),
        "counts": counts,
        "audits": per_audit,
        "issues": issues,
        "graph": _build_graph(mod, rels, facts),
    }


def _format_human_report(result: dict[str, Any], strict: bool) -> str:
    c = result["counts"]
    lines = [
        f"DST Cross-File Audit: {'PASS' if _passed(result, strict) else 'FAIL'} "
        f"({c['error']} error, {c['warning']} warning, {c['info']} info; {result.get('files_scanned', 0)} files)",
    ]
    for item in result["issues"]:
        lines.append(f"  [{item['severity']}] {item['file']}:{item['line']} {item['code']} - {item['message']}")
        if item.get("suggestion"):
            lines.append(f"      hint: {item['suggestion']}")
    return "\n".join(lines)


def _passed(result: dict[str, Any], strict: bool) -> bool:
    c = result["counts"]
    return c["error"] == 0 and (not strict or c["warning"] == 0)


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(description="DST cross-file contract auditor & mod-local symbol graph")
    parser.add_argument("mod_dir", help="Path to the DST mod directory")
    parser.add_argument("--strict", action="store_true", help="Treat warnings as failures")
    parser.add_argument("--graph", action="store_true", help="Include the mod-local symbol graph")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    result = audit_mod(args.mod_dir)
    if "error" in result:
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(f"Error: {result['error']}", file=sys.stderr)
        return 2

    ok = _passed(result, args.strict)
    result["ok"] = ok
    result["strict"] = args.strict
    graph = result["graph"]
    if not args.graph:
        result.pop("graph")
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=False))
    else:
        print(_format_human_report(result, args.strict))
        if args.graph:
            print(json.dumps(graph, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
