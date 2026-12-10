#!/usr/bin/env python3
"""DST Mod deep static linter and multiplayer synchronization auditor.

Features:
1. Lua 5.1 syntax checking:
   - Priority 1: lupa (Lua 5.1 runtime via loadstring, zero execution)
   - Priority 2: luac5.1 / luac -p
   - Priority 3: Built-in Lua 5.1 lexical + bracket/block balance fallback
2. Component / Replica method verification:
   - Scans ``components.X:Method(`` and ``replica.X:Method(``
   - Resolves declarations in order: Mod itself -> ``--with`` deps -> DST ``scripts.zip``
   - Integrates with ``dst_locator.py`` when importable, with cross-platform fallback discovery
3. DST multiplayer sync & anti-pattern rules:
   - ``modinfo.lua`` missing fields & conflicting flags
   - Bare ``GLOBAL.XXX`` read/write triggering ``__STRICT``
   - Prefab / AddPrefabPostInit ``inst.components.*`` access without ``ismastersim`` guard
   - Unpaired ``DoPeriodicTask`` / cross-entity ``ListenForEvent`` cleanup
   - Compliance guardrail against official skin/entitlement spoofing
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import string
import subprocess
import sys
from typing import Any, Iterable, Sequence
import zipfile


SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}

KNOWN_SAFE_GLOBALS: frozenset[str] = frozenset(
    {
        # Lua standard library
        "_G",
        "_VERSION",
        "assert",
        "collectgarbage",
        "coroutine",
        "debug",
        "dofile",
        "error",
        "getfenv",
        "getmetatable",
        "io",
        "ipairs",
        "load",
        "loadfile",
        "loadstring",
        "math",
        "module",
        "next",
        "os",
        "package",
        "pairs",
        "pcall",
        "print",
        "rawequal",
        "rawget",
        "rawlen",
        "rawset",
        "require",
        "select",
        "setfenv",
        "setmetatable",
        "string",
        "table",
        "tonumber",
        "tostring",
        "type",
        "unpack",
        "xpcall",
        # DST core engine / global singletons and tables
        "ACTIONS",
        "ActionHandler",
        "AllPlayers",
        "AllRecipes",
        "ANCHOR_BOTTOM",
        "ANCHOR_LEFT",
        "ANCHOR_MIDDLE",
        "ANCHOR_RIGHT",
        "ANCHOR_TOP",
        "ANIM_ORIENTATION",
        "Asset",
        "AwardPlayerAchievement",
        "BufferedAction",
        "BUILDINGS",
        "CHARACTER_GENDERS",
        "CHARACTER_INGREDIENT",
        "Class",
        "COLLISION",
        "CONSTRUCTION_PLANS",
        "CONTROL_ACCEPT",
        "CONTROL_ACTION",
        "CONTROL_ATTACK",
        "CONTROL_CANCEL",
        "CONTROL_FORCE_ATTACK",
        "CONTROL_INSPECT",
        "CONTROL_PRIMARY",
        "CONTROL_SECONDARY",
        "CreateEntity",
        "CRAFTING_FILTERS",
        "CUSTOM_RECIPETABS",
        "EQUIPSLOT_IDS",
        "DeconstructRecipe",
        "DEPLOYMODE",
        "DEPLOYSPACING",
        "DistSq",
        "DONT_STARVE_TOGETHER_APPID",
        "EQUIPSLOTS",
        "EventHandler",
        "FACING_DOWN",
        "FACING_LEFT",
        "FACING_RIGHT",
        "FACING_UP",
        "FindEntity",
        "FindWalkableOffset",
        "FOODGROUP",
        "FOODTYPE",
        "FRAMES",
        "FUELTYPE",
        "GetClosestInstWithTag",
        "GetPlayer",
        "GetRandomItem",
        "GetTime",
        "GetTimeReal",
        "GetValidRecipe",
        "GetWorld",
        "GROUND",
        "Ingredient",
        "IsConsole",
        "IsDST",
        "IsInFront",
        "IsNotConsole",
        "IsRail",
        "IsSteam",
        "KnownModIndex",
        "LOC",
        "MATERIALS",
        "MODS_ROOT",
        "ModManager",
        "MoveTo",
        "net_bool",
        "net_byte",
        "net_bytearray",
        "net_entity",
        "net_float",
        "net_hash",
        "net_int",
        "net_shortint",
        "net_smallbyte",
        "net_smallbytearray",
        "net_string",
        "net_tinybyte",
        "net_uint",
        "net_ushortarray",
        "net_ushortint",
        "NUM_HOVER_TEXT_LINES",
        "PI",
        "Point",
        "Prefab",
        "Profile",
        "PROTOTYPER_DEFS",
        "Recipe",
        "Recipe2",
        "RECIPETABS",
        "Resolvefilepath",
        "RPC",
        "RPC_HANDLERS",
        "SCALEMODE_FILLSCREEN",
        "SCALEMODE_FIXEDPROPORTIONAL",
        "SCALEMODE_PROPORTIONAL",
        "SEASONS",
        "SendModRPCToClient",
        "SendModRPCToServer",
        "SendModRPCToShard",
        "Shard_IsMaster",
        "Shard_IsSecondary",
        "SHARDID",
        "Sleep",
        "SpawnPrefab",
        "State",
        "STRINGS",
        "TECH",
        "TheCamera",
        "TheFocalPoint",
        "TheFrontEnd",
        "TheGameService",
        "TheInput",
        "TheInventory",
        "TheItems",
        "TheMixer",
        "TheNet",
        "ThePlayer",
        "TheShard",
        "TheSim",
        "TheWorld",
        "TimeEvent",
        "TUNING",
        "Vector3",
        "WEAPONS",
        "WORLD_TILES",
        "Yield",
        "global",
        "kleifileexists",
        "kleiloadlua",
        "resolvefilepath",
        "resolvefilepath_soft",
    }
)

LUA_KEYWORDS: frozenset[str] = frozenset(
    {
        "and",
        "break",
        "do",
        "else",
        "elseif",
        "end",
        "false",
        "for",
        "function",
        "if",
        "in",
        "local",
        "nil",
        "not",
        "or",
        "repeat",
        "return",
        "then",
        "true",
        "until",
        "while",
    }
)


@dataclass(slots=True)
class LintIssue:
    code: str
    severity: str  # "error" | "warning" | "info"
    file: str
    line: int
    message: str
    rule_category: str
    suggestion: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        if self.suggestion is None:
            data.pop("suggestion", None)
        return data


@dataclass(slots=True)
class LuaToken:
    kind: str  # "ident" | "string" | "number" | "symbol" | "comment" | "eof"
    value: str
    line: int
    col: int


@dataclass(slots=True)
class SyntaxCheckResult:
    ok: bool
    backend: str
    check_level: str
    line: int | None = None
    error: str | None = None


@dataclass(slots=True)
class ComponentDecl:
    name: str
    kind: str  # "component" | "replica"
    source: str
    methods: set[str] = field(default_factory=set)
    has_dynamic_metatable: bool = False


# ---------------------------------------------------------------------------
# Locator & scripts.zip discovery (uses dst_locator.py if available)
# ---------------------------------------------------------------------------


def _try_import_dst_locator() -> Any | None:
    scripts_dir = Path(__file__).resolve().parent
    locator_path = scripts_dir / "dst_locator.py"
    if not locator_path.is_file():
        return None
    try:
        spec = importlib.util.spec_from_file_location("dst_locator", locator_path)
        if spec is None or spec.loader is None:
            return None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    except Exception:
        return None


def _parse_steam_library_folders(vdf_path: Path) -> list[Path]:
    if not vdf_path.is_file():
        return []
    try:
        text = vdf_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []
    libraries: list[Path] = []
    for match in re.finditer(r'"path"\s+"([^"]+)"', text):
        raw = match.group(1).replace("\\\\", "\\")
        p = Path(raw)
        if p.is_dir() and p not in libraries:
            libraries.append(p)
    # Legacy libraryfolders.vdf format: "1"  "D:\SteamLibrary"
    for match in re.finditer(r'"\d+"\s+"([A-Za-z]:[^"]+|/[^"]+)"', text):
        raw = match.group(1).replace("\\\\", "\\")
        p = Path(raw)
        if p.is_dir() and p not in libraries:
            libraries.append(p)
    return libraries


def _candidate_steam_roots() -> list[Path]:
    roots: list[Path] = []
    if sys.platform.startswith("win"):
        try:
            import winreg  # type: ignore

            for hive, subkey, val in (
                (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
            ):
                try:
                    with winreg.OpenKey(hive, subkey) as key:
                        raw, _ = winreg.QueryValueEx(key, val)
                        if isinstance(raw, str) and raw:
                            p = Path(raw)
                            if p.is_dir() and p not in roots:
                                roots.append(p)
                except OSError:
                    continue
        except ImportError:
            pass
        for drive in string.ascii_uppercase:
            drive_root = Path(f"{drive}:/")
            if not drive_root.exists():
                continue
            for rel in (
                "Program Files (x86)/Steam",
                "Program Files/Steam",
                "Steam",
                "SteamLibrary",
            ):
                p = drive_root / rel
                if p.is_dir() and p not in roots:
                    roots.append(p)
    elif sys.platform == "darwin":
        for p in (Path.home() / "Library/Application Support/Steam",):
            if p.is_dir() and p not in roots:
                roots.append(p)
    else:
        for p in (
            Path.home() / ".local/share/Steam",
            Path.home() / ".steam/steam",
            Path.home() / ".steam/root",
            Path.home() / ".var/app/com.valvesoftware.Steam/.local/share/Steam",
        ):
            if p.is_dir() and p not in roots:
                roots.append(p)
    return roots


def _candidate_game_homes() -> list[Path]:
    candidates: list[Path] = []
    env_home = os.environ.get("DST_GAME_HOME")
    if env_home:
        p = Path(env_home)
        if p.is_dir():
            candidates.append(p)

    steam_libraries: list[Path] = []
    for root in _candidate_steam_roots():
        if root not in steam_libraries:
            steam_libraries.append(root)
        for lib in _parse_steam_library_folders(root / "steamapps/libraryfolders.vdf"):
            if lib not in steam_libraries:
                steam_libraries.append(lib)

    for lib in steam_libraries:
        for folder in ("Don't Starve Together", "Don't Starve Together Dedicated Server"):
            p = lib / "steamapps/common" / folder
            if p.is_dir() and p not in candidates:
                candidates.append(p)

    if sys.platform.startswith("win"):
        for drive in string.ascii_uppercase:
            wg = Path(f"{drive}:/WeGameApps")
            if wg.is_dir():
                try:
                    for sub in wg.iterdir():
                        if sub.is_dir() and (sub / "data/databundles/scripts.zip").is_file():
                            if sub not in candidates:
                                candidates.append(sub)
                except OSError:
                    continue
    return candidates


def discover_scripts_zip(
    zip_path: str | Path | None = None,
    game_home: str | Path | None = None,
) -> Path | None:
    """Locate DST ``scripts.zip`` via CLI args, dst_locator, env var, or auto-discovery."""
    if zip_path is not None:
        p = Path(zip_path)
        return p if p.is_file() else None

    if game_home is not None:
        gh = Path(game_home)
        for rel in ("data/databundles/scripts.zip", "Contents/data/databundles/scripts.zip"):
            p = gh / rel
            if p.is_file():
                return p

    locator = _try_import_dst_locator()
    if locator is not None:
        for fn_name in ("find_scripts_zip", "get_scripts_zip", "locate_scripts_zip"):
            fn = getattr(locator, fn_name, None)
            if callable(fn):
                try:
                    res = fn(game_home=str(game_home) if game_home else None)
                    if res and Path(res).is_file():
                        return Path(res)
                except TypeError:
                    try:
                        res = fn()
                        if res and Path(res).is_file():
                            return Path(res)
                    except Exception:
                        pass
                except Exception:
                    pass
        for fn_name in ("locate_dst", "discover_dst", "find_game_home", "locate"):
            fn = getattr(locator, fn_name, None)
            if callable(fn):
                try:
                    res = fn()
                    if isinstance(res, dict):
                        for key in ("scripts_zip", "scripts_zip_path"):
                            if res.get(key) and Path(res[key]).is_file():
                                return Path(res[key])
                        if res.get("game_home"):
                            cand = Path(res["game_home"]) / "data/databundles/scripts.zip"
                            if cand.is_file():
                                return cand
                    elif isinstance(res, (str, Path)):
                        cand = Path(res) / "data/databundles/scripts.zip"
                        if cand.is_file():
                            return cand
                except Exception:
                    pass

    env_zip = os.environ.get("DST_SCRIPTS_ZIP")
    if env_zip and Path(env_zip).is_file():
        return Path(env_zip)

    for gh in _candidate_game_homes():
        for rel in ("data/databundles/scripts.zip", "Contents/data/databundles/scripts.zip"):
            cand = gh / rel
            if cand.is_file():
                return cand
    return None


# ---------------------------------------------------------------------------
# Lua 5.1 Lexer & Syntax Checking (lupa -> luac -> built-in fallback)
# ---------------------------------------------------------------------------


def _match_long_bracket(text: str, pos: int) -> int | None:
    """If text[pos:] begins with '[' '='* '[', return number of '=' chars, else None."""
    n = len(text)
    if pos >= n or text[pos] != "[":
        return None
    i = pos + 1
    while i < n and text[i] == "=":
        i += 1
    if i < n and text[i] == "[":
        return i - pos - 1
    return None


def tokenize_lua(
    text: str,
    *,
    include_comments: bool = False,
) -> tuple[list[LuaToken], tuple[int, str] | None]:
    """Tokenize Lua 5.1 source.

    Returns ``(tokens, lexical_error)`` where ``lexical_error`` is ``(line, message)``
    for unterminated strings or long comments.
    """
    if text.startswith("\ufeff"):
        text = text[1:]
    tokens: list[LuaToken] = []
    n = len(text)
    i = 0
    line = 1
    col = 1

    def advance(count: int = 1) -> None:
        nonlocal i, line, col
        for _ in range(count):
            if i >= n:
                return
            ch = text[i]
            i += 1
            if ch == "\n":
                line += 1
                col = 1
            else:
                col += 1

    while i < n:
        ch = text[i]
        if ch in " \t\r\n\f\v":
            advance()
            continue

        # Comments
        if ch == "-" and i + 1 < n and text[i + 1] == "-":
            start_line, start_col = line, col
            advance(2)
            eq_count = _match_long_bracket(text, i)
            if eq_count is not None:
                advance(eq_count + 2)
                close_seq = "]" + ("=" * eq_count) + "]"
                end_idx = text.find(close_seq, i)
                if end_idx == -1:
                    return tokens, (start_line, "unterminated long comment")
                comment_body = text[i:end_idx]
                advance(end_idx - i + len(close_seq))
                if include_comments:
                    tokens.append(LuaToken("comment", comment_body, start_line, start_col))
            else:
                start = i
                while i < n and text[i] != "\n":
                    advance()
                if include_comments:
                    tokens.append(LuaToken("comment", text[start:i], start_line, start_col))
            continue

        # Long string [[...]] or [=[...]=]
        if ch == "[":
            eq_count = _match_long_bracket(text, i)
            if eq_count is not None:
                start_line, start_col = line, col
                advance(eq_count + 2)
                close_seq = "]" + ("=" * eq_count) + "]"
                end_idx = text.find(close_seq, i)
                if end_idx == -1:
                    return tokens, (start_line, "unterminated long string")
                body = text[i:end_idx]
                advance(end_idx - i + len(close_seq))
                tokens.append(LuaToken("string", body, start_line, start_col))
                continue

        # Quoted string '...' or "..."
        if ch in ("'", '"'):
            quote = ch
            start_line, start_col = line, col
            advance()
            chars: list[str] = []
            closed = False
            while i < n:
                c = text[i]
                if c == "\\":
                    advance()
                    if i >= n:
                        return tokens, (start_line, "unterminated string escape")
                    esc = text[i]
                    if esc == "\r" and i + 1 < n and text[i + 1] == "\n":
                        advance(2)
                    else:
                        advance()
                    chars.append("\\" + esc)
                    continue
                if c == "\n" or c == "\r":
                    return tokens, (start_line, f"unfinished string near '{quote}'")
                if c == quote:
                    advance()
                    closed = True
                    break
                chars.append(c)
                advance()
            if not closed:
                return tokens, (start_line, f"unfinished string near '{quote}'")
            tokens.append(LuaToken("string", "".join(chars), start_line, start_col))
            continue

        # Numbers
        if ch.isdigit() or (ch == "." and i + 1 < n and text[i + 1].isdigit()):
            start_line, start_col = line, col
            start = i
            if text[i : i + 2].lower() == "0x":
                advance(2)
                while i < n and text[i] in "0123456789abcdefABCDEF":
                    advance()
            else:
                while i < n and text[i].isdigit():
                    advance()
                if i < n and text[i] == "." and not (i + 1 < n and text[i + 1] == "."):
                    advance()
                    while i < n and text[i].isdigit():
                        advance()
                if i < n and text[i] in "eE":
                    advance()
                    if i < n and text[i] in "+-":
                        advance()
                    while i < n and text[i].isdigit():
                        advance()
            tokens.append(LuaToken("number", text[start:i], start_line, start_col))
            continue

        # Identifiers / keywords
        if ch.isalpha() or ch == "_":
            start_line, start_col = line, col
            start = i
            while i < n and (text[i].isalnum() or text[i] == "_"):
                advance()
            tokens.append(LuaToken("ident", text[start:i], start_line, start_col))
            continue

        # Multi-character operators / punctuation
        start_line, start_col = line, col
        three = text[i : i + 3]
        two = text[i : i + 2]
        if three == "...":
            advance(3)
            tokens.append(LuaToken("symbol", "...", start_line, start_col))
        elif two in ("..", "==", "~=", "<=", ">="):
            advance(2)
            tokens.append(LuaToken("symbol", two, start_line, start_col))
        else:
            advance()
            tokens.append(LuaToken("symbol", ch, start_line, start_col))

    tokens.append(LuaToken("eof", "", line, col))
    return tokens, None


def strip_comments_preserve_lines(text: str) -> str:
    """Replace Lua comments and string contents with spaces/placeholders keeping line numbers."""
    if text.startswith("\ufeff"):
        text = text[1:]
    out: list[str] = []
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        if ch == "-" and i + 1 < n and text[i + 1] == "-":
            i += 2
            eq = _match_long_bracket(text, i)
            if eq is not None:
                i += eq + 2
                close_seq = "]" + ("=" * eq) + "]"
                end_idx = text.find(close_seq, i)
                segment = text[i:] if end_idx == -1 else text[i:end_idx]
                out.append("".join("\n" if c == "\n" else " " for c in segment))
                i = n if end_idx == -1 else end_idx + len(close_seq)
            else:
                while i < n and text[i] != "\n":
                    i += 1
            continue
        if ch == "[":
            eq = _match_long_bracket(text, i)
            if eq is not None:
                i += eq + 2
                close_seq = "]" + ("=" * eq) + "]"
                end_idx = text.find(close_seq, i)
                segment = text[i:] if end_idx == -1 else text[i:end_idx]
                out.append('""')
                out.append("".join("\n" if c == "\n" else "" for c in segment))
                i = n if end_idx == -1 else end_idx + len(close_seq)
                continue
        if ch in ("'", '"'):
            quote = ch
            i += 1
            while i < n:
                c = text[i]
                if c == "\\":
                    i += 2
                    continue
                if c == "\n":
                    out.append("\n")
                    i += 1
                    break
                if c == quote:
                    i += 1
                    break
                i += 1
            out.append('""')
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def check_lua_syntax_fallback(text: str) -> SyntaxCheckResult:
    """Built-in Lua 5.1 lexical + delimiter/block-pairing fallback checker."""
    tokens, lex_err = tokenize_lua(text)
    if lex_err is not None:
        return SyntaxCheckResult(
            ok=False,
            backend="builtin-lexer-fallback",
            check_level="lexical-and-block-balance",
            line=lex_err[0],
            error=lex_err[1],
        )

    significant = tokens[:-1]
    binary_ops = {"and", "or", "+", "-", "*", "/", "%", "^", "..", "==", "~=", "<", ">", "<=", ">="}
    expr_starts = {"(", "{", "...", "-", "+", "#", "not", "function", "nil", "true", "false"}
    expr_ends = {")", "]", "}", ",", ";", "end", "else", "elseif", "until", "then", "do", "in", "and", "or"}
    for i, tok in enumerate(significant):
        prev = significant[i - 1] if i else None
        nxt = significant[i + 1] if i + 1 < len(significant) else None
        if tok.kind == "ident" and tok.value == "local":
            if nxt is None or (nxt.kind != "ident" and nxt.value != "function") or nxt.value == "local":
                return SyntaxCheckResult(False, "builtin-lexer-fallback", "lexical-and-block-balance", tok.line, "'local' must be followed by a name or function")
            if nxt.value == "function" and (i + 2 >= len(significant) or significant[i + 2].kind != "ident"):
                return SyntaxCheckResult(False, "builtin-lexer-fallback", "lexical-and-block-balance", tok.line, "'local function' must be followed by a name")
        if tok.kind == "symbol" and tok.value == "=":
            lhs_ok = prev is not None and (prev.kind == "ident" and prev.value not in LUA_KEYWORDS or prev.kind == "symbol" and prev.value in (",", "]", ")"))
            rhs_ok = nxt is not None and (nxt.kind in ("ident", "number", "string") and nxt.value not in expr_ends and nxt.value != "local" or nxt.kind == "symbol" and nxt.value in expr_starts)
            if not lhs_ok or not rhs_ok:
                return SyntaxCheckResult(False, "builtin-lexer-fallback", "lexical-and-block-balance", tok.line, "assignment is missing a valid left-hand side or value")
        if (tok.kind == "symbol" and tok.value in binary_ops or tok.kind == "ident" and tok.value in ("and", "or", "not")) and (nxt is None or nxt.value in expr_ends):
            return SyntaxCheckResult(False, "builtin-lexer-fallback", "lexical-and-block-balance", tok.line, f"operator '{tok.value}' is missing its right-hand operand")
    delimiters: list[tuple[str, int]] = []
    blocks: list[tuple[str, int]] = []
    pairs = {"(": ")", "[": "]", "{": "}"}
    closing_to_open = {")": "(", "]": "[", "}": "{"}

    prev_tok: LuaToken | None = None
    for tok in tokens:
        if tok.kind == "eof":
            break
        if tok.kind == "symbol":
            if tok.value in pairs:
                delimiters.append((tok.value, tok.line))
            elif tok.value in closing_to_open:
                expected = closing_to_open[tok.value]
                if not delimiters or delimiters[-1][0] != expected:
                    return SyntaxCheckResult(
                        ok=False,
                        backend="builtin-lexer-fallback",
                        check_level="lexical-and-block-balance",
                        line=tok.line,
                        error=f"unexpected '{tok.value}' without matching '{expected}'",
                    )
                delimiters.pop()
        elif tok.kind == "ident":
            # In Lua 5.1 keywords cannot be bare identifiers after '.' or ':'
            if (
                tok.value in LUA_KEYWORDS
                and prev_tok is not None
                and prev_tok.kind == "symbol"
                and prev_tok.value in (".", ":")
            ):
                return SyntaxCheckResult(
                    ok=False,
                    backend="builtin-lexer-fallback",
                    check_level="lexical-and-block-balance",
                    line=tok.line,
                    error=f"keyword '{tok.value}' cannot follow '{prev_tok.value}' in Lua 5.1",
                )

            if tok.value in ("function", "if", "do"):
                blocks.append((tok.value, tok.line))
            elif tok.value == "repeat":
                blocks.append(("repeat", tok.line))
            elif tok.value == "until":
                if not blocks or blocks[-1][0] != "repeat":
                    return SyntaxCheckResult(
                        ok=False,
                        backend="builtin-lexer-fallback",
                        check_level="lexical-and-block-balance",
                        line=tok.line,
                        error="'until' without matching 'repeat'",
                    )
                blocks.pop()
            elif tok.value in ("else", "elseif"):
                if not blocks or blocks[-1][0] != "if":
                    return SyntaxCheckResult(
                        ok=False,
                        backend="builtin-lexer-fallback",
                        check_level="lexical-and-block-balance",
                        line=tok.line,
                        error=f"'{tok.value}' without matching 'if'",
                    )
            elif tok.value == "end":
                if not blocks:
                    return SyntaxCheckResult(
                        ok=False,
                        backend="builtin-lexer-fallback",
                        check_level="lexical-and-block-balance",
                        line=tok.line,
                        error="'end' without matching block opener",
                    )
                opener, open_line = blocks.pop()
                if opener == "repeat":
                    return SyntaxCheckResult(
                        ok=False,
                        backend="builtin-lexer-fallback",
                        check_level="lexical-and-block-balance",
                        line=tok.line,
                        error=f"'repeat' opened on line {open_line} must be closed with 'until', not 'end'",
                    )
        prev_tok = tok

    if delimiters:
        opener, open_line = delimiters[-1]
        return SyntaxCheckResult(
            ok=False,
            backend="builtin-lexer-fallback",
            check_level="lexical-and-block-balance",
            line=open_line,
            error=f"unclosed '{opener}' opened on line {open_line}",
        )
    if blocks:
        opener, open_line = blocks[-1]
        closer = "until" if opener == "repeat" else "end"
        return SyntaxCheckResult(
            ok=False,
            backend="builtin-lexer-fallback",
            check_level="lexical-and-block-balance",
            line=open_line,
            error=f"unclosed '{opener}' opened on line {open_line} (expected '{closer}')",
        )

    return SyntaxCheckResult(
        ok=True,
        backend="builtin-lexer-fallback",
        check_level="lexical-and-block-balance",
    )


class LuaSyntaxChecker:
    """Resolves best available Lua 5.1 syntax backend once per lint session."""

    def __init__(self, force_backend: str | None = None) -> None:
        self._lupa_check: Any = None
        self._luac_bin: str | None = None
        self._luac_level: str = "full-parser"
        self.backend_name: str = "builtin-lexer-fallback"
        self.check_level: str = "lexical-and-block-balance"

        if force_backend == "fallback":
            return

        if force_backend in (None, "lupa"):
            if self._init_lupa():
                return

        if force_backend in (None, "luac"):
            if self._init_luac():
                return

    def _init_lupa(self) -> bool:
        try:
            import lupa  # type: ignore

            lua_mod = getattr(lupa, "lua51", None)
            if lua_mod is not None and hasattr(lua_mod, "LuaRuntime"):
                rt = lua_mod.LuaRuntime()
                self._lupa_check = rt.eval(
                    "function(src, name) local fn, err = loadstring(src, name); return fn ~= nil, err end"
                )
                self.backend_name = "lupa-lua51"
                self.check_level = "full-lua51-parser"
                return True
            if hasattr(lupa, "LuaRuntime"):
                rt = lupa.LuaRuntime()
                ver = str(rt.eval("_VERSION"))
                if "5.1" in ver:
                    self._lupa_check = rt.eval(
                        "function(src, name) local fn, err = loadstring(src, name); return fn ~= nil, err end"
                    )
                    self.backend_name = "lupa-lua51"
                    self.check_level = "full-lua51-parser"
                    return True
        except Exception:
            return False
        return False

    def _init_luac(self) -> bool:
        for exe in ("luac5.1", "luac51", "luac"):
            found = shutil.which(exe)
            if not found:
                continue
            try:
                proc = subprocess.run(
                    [found, "-v"],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
                ver_text = (proc.stdout or "") + (proc.stderr or "")
                is_51 = "5.1" in ver_text
                self._luac_bin = found
                self.backend_name = f"luac ({Path(found).name})"
                self.check_level = "full-lua51-parser" if is_51 else "luac-non-5.1-parser"
                return True
            except Exception:
                continue
        return False

    def check(self, text: str, filename: str) -> SyntaxCheckResult:
        clean = text[1:] if text.startswith("\ufeff") else text

        if self._lupa_check is not None:
            try:
                ok, err = self._lupa_check(clean, f"@{filename}")
                if ok:
                    return SyntaxCheckResult(
                        ok=True,
                        backend=self.backend_name,
                        check_level=self.check_level,
                    )
                err_str = str(err or "syntax error")
                line = 1
                m = re.search(r":(\d+):\s*(.+)$", err_str)
                if m:
                    line = int(m.group(1))
                    err_str = m.group(2)
                return SyntaxCheckResult(
                    ok=False,
                    backend=self.backend_name,
                    check_level=self.check_level,
                    line=line,
                    error=err_str,
                )
            except Exception:
                pass

        if self._luac_bin is not None:
            try:
                proc = subprocess.run(
                    [self._luac_bin, "-p", "-"],
                    input=clean,
                    capture_output=True,
                    text=True,
                    timeout=10,
                    check=False,
                )
                if proc.returncode == 0:
                    return SyntaxCheckResult(
                        ok=True,
                        backend=self.backend_name,
                        check_level=self.check_level,
                    )
                err_text = (proc.stderr or proc.stdout or "syntax error").strip()
                line = 1
                m = re.search(r":(\d+):\s*(.+)$", err_text)
                if m:
                    line = int(m.group(1))
                    err_text = m.group(2)
                return SyntaxCheckResult(
                    ok=False,
                    backend=self.backend_name,
                    check_level=self.check_level,
                    line=line,
                    error=err_text,
                )
            except Exception:
                pass

        return check_lua_syntax_fallback(clean)


# ---------------------------------------------------------------------------
# Component & Replica Method Declaration Indexer
# ---------------------------------------------------------------------------

_COMPONENT_CALL_RE = re.compile(
    r"(?<!\w)(components|replica)\.([A-Za-z_][A-Za-z0-9_]*):([A-Za-z_][A-Za-z0-9_]*)\s*\("
)


def parse_component_methods(lua_text: str, comp_name: str, kind: str, source: str) -> ComponentDecl:
    """Extract declared methods from a DST component or replica Lua file."""
    code = strip_comments_preserve_lines(lua_text)
    decl = ComponentDecl(name=comp_name, kind=kind, source=source)

    class_vars: set[str] = {"self"}
    for m in re.finditer(r"\b(?:local\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*Class\s*\(", code):
        class_vars.add(m.group(1))
    for m in re.finditer(r"^\s*return\s+([A-Za-z_][A-Za-z0-9_]*)\b", code, re.M):
        class_vars.add(m.group(1))

    if re.search(r"\bsetmetatable\s*\(", code):
        decl.has_dynamic_metatable = True

    # function Class:Method(...) or function Class.Method(...)
    for m in re.finditer(r"\bfunction\s+([A-Za-z_][A-Za-z0-9_]*)[:.]([A-Za-z_][A-Za-z0-9_]*)\s*\(", code):
        cls_var, meth = m.group(1), m.group(2)
        if cls_var in class_vars or len(class_vars) <= 1:
            decl.methods.add(meth)

    # Class.Method = function(...)
    for m in re.finditer(
        r"\b([A-Za-z_][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)\s*=\s*function\s*\(", code
    ):
        cls_var, meth = m.group(1), m.group(2)
        if cls_var in class_vars or len(class_vars) <= 1:
            decl.methods.add(meth)

    # Class.Alias = Class.Original (method alias)
    for m in re.finditer(
        r"\b([A-Za-z_][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)\s*=\s*([A-Za-z_][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)\b",
        code,
    ):
        lhs_cls, lhs_meth, rhs_cls, _ = m.groups()
        if lhs_cls in class_vars and rhs_cls in class_vars:
            decl.methods.add(lhs_meth)

    # Class["Method"] = ...
    for m in re.finditer(
        r"""\b([A-Za-z_][A-Za-z0-9_]*)\[\s*["']([A-Za-z_][A-Za-z0-9_]*)["']\s*\]\s*=\s*function\s*\(""",
        code,
    ):
        if m.group(1) in class_vars:
            decl.methods.add(m.group(2))

    return decl


def _collect_postinit_methods(lua_files: Iterable[Path]) -> dict[str, set[str]]:
    """Collect methods injected via AddComponentPostInit / AddReplicaPostInit."""
    extras: dict[str, set[str]] = {}
    postinit_re = re.compile(
        r"""Add(?:Component|Replica)PostInit\s*\(\s*["']([A-Za-z_][A-Za-z0-9_]*)["']\s*,\s*function\s*\(\s*([A-Za-z_][A-Za-z0-9_]*)"""
    )
    for file_path in lua_files:
        try:
            text = file_path.read_text(encoding="utf-8-sig", errors="ignore")
        except OSError:
            continue
        code = strip_comments_preserve_lines(text)
        for m in postinit_re.finditer(code):
            comp_name, param = m.group(1), m.group(2)
            # Scan reasonable window after AddComponentPostInit for param:Method / param.Method = function
            snippet = code[m.start() : m.start() + 6000]
            methods = extras.setdefault(comp_name, set())
            for fn_m in re.finditer(
                rf"\bfunction\s+{re.escape(param)}[:.]([A-Za-z_][A-Za-z0-9_]*)\s*\(",
                snippet,
            ):
                methods.add(fn_m.group(1))
            for fn_m in re.finditer(
                rf"\b{re.escape(param)}\.([A-Za-z_][A-Za-z0-9_]*)\s*=\s*function\s*\(",
                snippet,
            ):
                methods.add(fn_m.group(1))
    return extras


class ComponentResolver:
    """Resolves component/replica declarations across Mod -> --with deps -> scripts.zip."""

    def __init__(
        self,
        mod_root: Path | None,
        dep_roots: Sequence[Path],
        scripts_zip_path: Path | None,
    ) -> None:
        self.mod_root = mod_root
        self.dep_roots = list(dep_roots)
        self.scripts_zip_path = scripts_zip_path
        self._zip: zipfile.ZipFile | None = None
        self._zip_names: set[str] = set()
        if scripts_zip_path is not None and scripts_zip_path.is_file():
            try:
                self._zip = zipfile.ZipFile(scripts_zip_path, "r")
                self._zip_names = set(self._zip.namelist())
            except Exception:
                self._zip = None
                self._zip_names = set()

        self._cache: dict[tuple[str, str], ComponentDecl | None] = {}
        self._postinit_extras: dict[str, set[str]] = {}
        lua_sources: list[Path] = []
        for root in [r for r in [mod_root, *dep_roots] if r is not None and r.is_dir()]:
            lua_sources.extend(root.rglob("*.lua"))
        self._postinit_extras = _collect_postinit_methods(lua_sources)

    def close(self) -> None:
        if self._zip is not None:
            try:
                self._zip.close()
            except Exception:
                pass
            self._zip = None

    @property
    def has_vanilla_reference(self) -> bool:
        return self._zip is not None

    def resolve(self, comp_name: str, kind: str) -> ComponentDecl | None:
        key = (kind, comp_name)
        if key in self._cache:
            return self._cache[key]

        filename = f"{comp_name}_replica.lua" if kind == "replica" else f"{comp_name}.lua"
        rel_path = f"scripts/components/{filename}"
        decl: ComponentDecl | None = None

        # 1. Mod itself
        if self.mod_root is not None:
            cand = self.mod_root / rel_path
            if cand.is_file():
                text = cand.read_text(encoding="utf-8-sig", errors="ignore")
                decl = parse_component_methods(text, comp_name, kind, f"mod:{rel_path}")

        # 2. --with dependency mods
        if decl is None:
            for dep in self.dep_roots:
                cand = dep / rel_path
                if cand.is_file():
                    text = cand.read_text(encoding="utf-8-sig", errors="ignore")
                    decl = parse_component_methods(text, comp_name, kind, f"dep:{dep.name}/{rel_path}")
                    break

        # 3. DST scripts.zip
        if decl is None and self._zip is not None:
            zip_entry = None
            if rel_path in self._zip_names:
                zip_entry = rel_path
            elif f"components/{filename}" in self._zip_names:
                zip_entry = f"components/{filename}"
            if zip_entry is not None:
                text = self._zip.read(zip_entry).decode("utf-8-sig", errors="ignore")
                decl = parse_component_methods(text, comp_name, kind, f"scripts.zip:{zip_entry}")

        if decl is not None and comp_name in self._postinit_extras:
            decl.methods.update(self._postinit_extras[comp_name])

        self._cache[key] = decl
        return decl


# ---------------------------------------------------------------------------
# modinfo.lua Validation & Static Sync Rules
# ---------------------------------------------------------------------------


def _parse_modinfo_fields(text: str) -> tuple[dict[str, Any], dict[str, int]]:
    """Parse top-level scalar assignments from ``modinfo.lua`` (using lupa sandbox or regex)."""
    fields: dict[str, Any] = {}
    line_map: dict[str, int] = {}

    clean = text[1:] if text.startswith("\ufeff") else text
    skip_to = 0
    assignment_re = re.finditer(r"(?m)^[ \t]*([A-Za-z_][A-Za-z0-9_]*)[ \t]*=[ \t]*", clean)
    for match in assignment_re:
        if match.start() < skip_to:
            continue
        key = match.group(1)
        line_map.setdefault(key, clean.count("\n", 0, match.start()) + 1)
        value_start = match.end()
        eq_count = _match_long_bracket(clean, value_start)
        if eq_count is not None:
            content_start = value_start + eq_count + 2
            close_seq = "]" + "=" * eq_count + "]"
            close = clean.find(close_seq, content_start)
            if close >= 0:
                fields[key] = clean[content_start:close]
                skip_to = close + len(close_seq)
                continue
        line_end = clean.find("\n", value_start)
        val_raw = (clean[value_start:] if line_end < 0 else clean[value_start:line_end]).strip().rstrip(",;")
        val_plain = re.sub(r"\s*--.*$", "", val_raw).strip()
        localized = re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]*\s+and\s+(['\"])(.*?)\1\s+or\s+(['\"])(.*?)\3(?:\s*--.*)?", val_raw)
        if localized:
            fields[key] = localized.group(4) or localized.group(2)
        elif val_plain in ("true", "false", "nil"):
            fields[key] = {"true": True, "false": False, "nil": None}[val_plain]
        elif re.fullmatch(r"-?\d+(?:\.\d+)?", val_plain):
            fields[key] = float(val_plain) if "." in val_plain else int(val_plain)
        elif (quoted := re.fullmatch(r"(['\"])(.*?)\1(?:\s*--.*)?", val_raw)):
            fields[key] = quoted.group(2)
        else:
            fields[key] = val_plain
    # Try sandboxed Lua 5.1 evaluation if lupa is present for richer fields
    try:
        import lupa  # type: ignore

        lua_mod = getattr(lupa, "lua51", None)
        if lua_mod is not None and hasattr(lua_mod, "LuaRuntime"):
            rt = lua_mod.LuaRuntime(unpack_returned_tuples=True)
            env_fn = rt.eval(
                """
                function(src)
                    local env = {
                        locale = "en",
                        ChooseTranslationTable = function(t)
                            if type(t) ~= "table" then return "" end
                            return t.en or t[1] or ""
                        end,
                        folder_name = "test_mod",
                    }
                    local fn, err = loadstring(src, "@modinfo.lua")
                    if not fn then return nil end
                    setfenv(fn, env)
                    local ok = pcall(fn)
                    if not ok then return nil end
                    return env
                end
                """
            )
            env = env_fn(clean)
            if env is not None:
                for key in (
                    "name",
                    "description",
                    "author",
                    "version",
                    "api_version",
                    "api_version_dst",
                    "dst_compatible",
                    "dont_starve_compatible",
                    "reign_of_giants_compatible",
                    "shipwrecked_compatible",
                    "all_clients_require_mod",
                    "client_only_mod",
                    "server_only_mod",
                    "icon_atlas",
                    "icon",
                ):
                    try:
                        val = env[key]
                        if val is not None:
                            fields[key] = val
                    except Exception:
                        pass
    except Exception:
        pass

    return fields, line_map


parse_modinfo_fields = _parse_modinfo_fields


def lint_modinfo(mod_root: Path) -> list[LintIssue]:
    issues: list[LintIssue] = []
    modinfo_path = mod_root / "modinfo.lua"
    if not modinfo_path.is_file():
        issues.append(
            LintIssue(
                code="MODINFO_MISSING",
                severity="error",
                file="modinfo.lua",
                line=1,
                rule_category="modinfo",
                message="modinfo.lua is missing from mod root directory",
                suggestion="Create modinfo.lua with name, author, version, api_version = 10, and dst_compatible = true.",
            )
        )
        return issues

    text = modinfo_path.read_text(encoding="utf-8-sig", errors="ignore")
    fields, lines = _parse_modinfo_fields(text)

    for req_field in ("name", "author", "version"):
        val = fields.get(req_field)
        if val is None or (isinstance(val, str) and not val.strip()):
            issues.append(
                LintIssue(
                    code="MODINFO_MISSING_FIELD",
                    severity="warning",
                    file="modinfo.lua",
                    line=lines.get(req_field, 1),
                    rule_category="modinfo",
                    message=f"modinfo.lua missing recommended metadata field '{req_field}'",
                )
            )

    api_ver = fields.get("api_version_dst", fields.get("api_version"))
    if api_ver is None:
        issues.append(
            LintIssue(
                code="MODINFO_MISSING_API_VERSION",
                severity="error",
                file="modinfo.lua",
                line=1,
                rule_category="modinfo",
                message="modinfo.lua is missing 'api_version' (DST requires api_version = 10)",
                suggestion="Set api_version = 10 in modinfo.lua.",
            )
        )
    elif isinstance(api_ver, int) and api_ver != 10:
        issues.append(
            LintIssue(
                code="MODINFO_INVALID_API_VERSION",
                severity="warning",
                file="modinfo.lua",
                line=lines.get("api_version_dst", lines.get("api_version", 1)),
                rule_category="modinfo",
                message=f"api_version is {api_ver}, expected 10 for Don't Starve Together",
            )
        )

    dst_compat = fields.get("dst_compatible")
    if dst_compat is not True:
        issues.append(
            LintIssue(
                code="MODINFO_DST_INCOMPATIBLE",
                severity="error" if dst_compat is False else "warning",
                file="modinfo.lua",
                line=lines.get("dst_compatible", 1),
                rule_category="modinfo",
                message="modinfo.lua should set dst_compatible = true for DST mods",
            )
        )

    all_clients = fields.get("all_clients_require_mod") is True
    client_only = fields.get("client_only_mod") is True
    server_only = fields.get("server_only_mod") is True

    if all_clients and client_only:
        issues.append(
            LintIssue(
                code="MODINFO_CONFLICT_CLIENT_FLAGS",
                severity="error",
                file="modinfo.lua",
                line=lines.get("client_only_mod", lines.get("all_clients_require_mod", 1)),
                rule_category="modinfo",
                message="all_clients_require_mod = true conflicts with client_only_mod = true",
                suggestion="Use either client_only_mod = true (all_clients_require_mod = false) or all_clients_require_mod = true (client_only_mod = false).",
            )
        )

    if server_only and all_clients:
        issues.append(
            LintIssue(
                code="MODINFO_CONFLICT_SERVER_CLIENT_FLAGS",
                severity="error",
                file="modinfo.lua",
                line=lines.get("server_only_mod", lines.get("all_clients_require_mod", 1)),
                rule_category="modinfo",
                message="server_only_mod = true conflicts with all_clients_require_mod = true",
            )
        )

    if server_only and client_only:
        issues.append(
            LintIssue(
                code="MODINFO_CONFLICT_SERVER_ONLY_AND_CLIENT_ONLY",
                severity="error",
                file="modinfo.lua",
                line=lines.get("server_only_mod", 1),
                rule_category="modinfo",
                message="server_only_mod = true conflicts with client_only_mod = true",
            )
        )

    return issues


def _lint_strict_globals(code: str, rel_path: str) -> list[LintIssue]:
    issues: list[LintIssue] = []
    if rel_path == "modinfo.lua":
        return issues

    lines = code.splitlines()
    # Global assignment: GLOBAL.Foo = ... (outside rawset)
    assign_re = re.compile(r"\bGLOBAL\.([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)")
    # Global read: GLOBAL.Foo (not followed by '=' assignment, not preceded by rawget/global)
    read_re = re.compile(r"\bGLOBAL\.([A-Za-z_][A-Za-z0-9_]*)\b")

    for lineno, line in enumerate(lines, start=1):
        for m in assign_re.finditer(line):
            sym = m.group(1)
            issues.append(
                LintIssue(
                    code="STRICT_GLOBAL_ASSIGN",
                    severity="warning",
                    file=rel_path,
                    line=lineno,
                    rule_category="strict_global",
                    message=f"Direct assignment 'GLOBAL.{sym} = ...' triggers __STRICT error inside functions",
                    suggestion=f"Use GLOBAL.global('{sym}') or GLOBAL.rawset(GLOBAL, '{sym}', value) instead.",
                )
            )

        for m in read_re.finditer(line):
            sym = m.group(1)
            # Skip if this occurrence is an assignment handled above
            after = line[m.end() :].lstrip()
            if after.startswith("=") and not after.startswith("=="):
                continue
            # Check conditional existence test like `if GLOBAL.X` or `GLOBAL.X == nil`
            before = line[: m.start()].rstrip()
            is_existence_check = bool(
                re.search(r"\b(?:if|elseif|not|and|or)\s*$", before)
                or re.match(r"^(?:==|~=)\s*nil\b", after)
            )
            if sym not in KNOWN_SAFE_GLOBALS or is_existence_check:
                issues.append(
                    LintIssue(
                        code="STRICT_GLOBAL_READ",
                        severity="warning",
                        file=rel_path,
                        line=lineno,
                        rule_category="strict_global",
                        message=f"Bare read 'GLOBAL.{sym}' can raise \"variable '{sym}' is not declared\" under DST __STRICT",
                        suggestion=f"Use GLOBAL.rawget(GLOBAL, '{sym}') or rawget(_G, '{sym}') for safe optional lookup.",
                    )
                )
    return issues


def _lint_ismastersim_guards(code: str, rel_path: str) -> list[LintIssue]:
    """Detect inst.components.* / inst:AddComponent(...) in prefabs without ismastersim protection."""
    issues: list[LintIssue] = []
    norm = rel_path.replace("\\", "/")
    is_prefab_file = norm.startswith("scripts/prefabs/") or "/prefabs/" in norm
    has_prefab_postinit = "AddPrefabPostInit" in code
    if not is_prefab_file and not has_prefab_postinit:
        return issues

    lines = code.splitlines()
    # Track function-level scopes conservatively
    func_stack: list[dict[str, Any]] = []
    block_depth = 0
    # Track `if ... ismastersim ... then` scopes by block_depth
    mastersim_if_depths: list[int] = []

    comp_access_re = re.compile(
        r"\b(?:inst|target)\.(?:components\.[A-Za-z_][A-Za-z0-9_]*)\b|\binst:AddComponent\s*\("
    )
    func_open_re = re.compile(r"\bfunction\b[^(]*\(([^)]*)\)")
    early_return_master_re = re.compile(
        r"\bif\s+not\s+(?:TheWorld\s+and\s+)?(?:TheWorld\.ismastersim|ismastersim)\b.*\bthen\s+return\b"
    )
    multiline_not_master_re = re.compile(
        r"\bif\s+not\s+(?:TheWorld\s+and\s+)?(?:TheWorld\.ismastersim|ismastersim)\b"
    )
    master_if_re = re.compile(
        r"\bif\s+(?:TheWorld\s+and\s+)?(?:TheWorld\.ismastersim|ismastersim)\b.*\bthen\b"
    )

    pending_not_master_depth: int | None = None

    for lineno, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not stripped:
            continue

        # Detect function definitions
        f_match = func_open_re.search(line)
        if f_match:
            params = f_match.group(1)
            is_prefab_ctor = is_prefab_file or "AddPrefabPostInit" in line
            # Skip obvious inner callbacks (event listeners/tasks) unless named fn
            is_inst_ctor = "inst" in [p.strip() for p in params.split(",")] or (
                is_prefab_file and re.search(r"\bfunction\s+fn\s*\(", line) is not None
            )
            func_stack.append(
                {
                    "depth": block_depth,
                    "active": is_prefab_ctor and is_inst_ctor,
                    "guarded": False,
                }
            )

        # Check early return `if not TheWorld.ismastersim then return inst end`
        if early_return_master_re.search(line) and func_stack:
            func_stack[-1]["guarded"] = True
        elif multiline_not_master_re.search(line):
            pending_not_master_depth = block_depth + 1
        elif pending_not_master_depth is not None and re.search(r"\breturn\b", line):
            if func_stack:
                func_stack[-1]["guarded"] = True
            pending_not_master_depth = None

        # Open blocks in line
        opened = len(re.findall(r"\b(?:function|if|do)\b", line))
        if master_if_re.search(line):
            mastersim_if_depths.append(block_depth + 1)
        block_depth += opened

        # Check unsafe access when in a prefab/postinit constructor and not guarded
        if func_stack and func_stack[-1]["active"]:
            inside_master_if = bool(mastersim_if_depths) or (
                "TheWorld.ismastersim" in line and "and" in line
            )
            if not func_stack[-1]["guarded"] and not inside_master_if:
                m = comp_access_re.search(line)
                if m:
                    issues.append(
                        LintIssue(
                            code="MISSING_ISMASTERSIM_GUARD",
                            severity="warning",
                            file=rel_path,
                            line=lineno,
                            rule_category="sync_safety",
                            message=f"'{m.group(0).strip()}' accessed in prefab constructor/postinit without 'TheWorld.ismastersim' guard",
                            suggestion="Add 'if not TheWorld.ismastersim then return inst end' before accessing inst.components.* or inst:AddComponent(...).",
                        )
                    )

        closed = len(re.findall(r"\bend\b", line))
        for _ in range(closed):
            while mastersim_if_depths and mastersim_if_depths[-1] >= block_depth:
                mastersim_if_depths.pop()
            if pending_not_master_depth is not None and pending_not_master_depth >= block_depth:
                pending_not_master_depth = None
            block_depth = max(0, block_depth - 1)
            if func_stack and block_depth <= func_stack[-1]["depth"]:
                func_stack.pop()

    return issues


def _lint_itemtestfn_components(code: str, rel_path: str, source_path: str | None = None) -> list[LintIssue]:
    """Forbid client-unsafe component access in item filters and widget Lua."""
    lines = code.splitlines()
    norm = (source_path or rel_path).replace("\\", "/")
    widgets = "/scripts/widgets/" in "/" + norm.strip("/") + "/"
    container_context = "containers.params" in code or "ContainerUI.Register" in code
    if not widgets and not container_context:
        return []

    issues: list[LintIssue] = []
    itemtestfn_depth = 0
    register_depth = 0
    register_function = False
    for lineno, line in enumerate(lines, 1):
        if re.search(r"\bContainerUI\.Register\s*\(", line):
            register_depth = line.count("(") - line.count(")")
            register_function = bool(re.search(r"\bfunction\b", line))
        elif register_depth:
            register_depth += line.count("(") - line.count(")")
        in_register = register_depth > 0
        if re.search(r"\bitemtestfn\s*=\s*function\b", line):
            itemtestfn_depth = 1
        elif in_register and re.search(r"\bfunction\b", line):
            register_function = True
        if re.search(r"\.components\b", line) and (widgets or itemtestfn_depth or register_function):
            issues.append(LintIssue(
                code="ITEMTESTFN_COMPONENTS_ACCESS", severity="error", file=rel_path, line=lineno,
                rule_category="sync_safety",
                message="itemtestfn runs on both client and server; use HasTag(...), prefab, or replica instead of .components.*.",
                suggestion="Replace component access with item:HasTag(...), item.prefab, or a replicated value.",
            ))
        if itemtestfn_depth:
            opened = len(re.findall(r"\b(?:function|if|do)\b", line))
            closed = len(re.findall(r"\bend\b", line))
            itemtestfn_depth = max(0, itemtestfn_depth + opened - closed - (1 if re.search(r"\bitemtestfn\s*=\s*function\b", line) else 0))
        if register_depth <= 0:
            register_function = False
    return issues


def _lint_lifecycle_cleanup(code: str, rel_path: str) -> list[LintIssue]:
    """Check DoPeriodicTask and cross-entity ListenForEvent without paired cleanup."""
    issues: list[LintIssue] = []
    if rel_path == "modinfo.lua":
        return issues

    lines = code.splitlines()
    has_cancel = bool(
        re.search(r":Cancel\s*\(|CancelAllPendingTasks|OnRemoveEntity|OnRemoveFromEntity", code)
    )
    has_remove_cb = bool(
        re.search(r":RemoveEventCallback\s*\(|OnRemoveEntity|OnRemoveFromEntity", code)
    )

    periodic_re = re.compile(r"\b([A-Za-z_][A-Za-z0-9_.]*):DoPeriodicTask\s*\(")
    listen_re = re.compile(r"\b([A-Za-z_][A-Za-z0-9_.]*):ListenForEvent\s*\(([^)]*)\)")

    for lineno, line in enumerate(lines, start=1):
        pm = periodic_re.search(line)
        if pm and not has_cancel:
            issues.append(
                LintIssue(
                    code="UNPAIRED_PERIODIC_TASK",
                    severity="warning",
                    file=rel_path,
                    line=lineno,
                    rule_category="lifecycle",
                    message="DoPeriodicTask called without paired task:Cancel() or OnRemoveEntity/OnRemoveFromEntity cleanup in file",
                    suggestion="Store the returned task handle and call task:Cancel() in OnRemoveEntity/OnRemoveFromEntity or cleanup paths.",
                )
            )

        lm = listen_re.search(line)
        if lm and not has_remove_cb:
            target_expr = lm.group(1)
            args_str = lm.group(2)
            # Cross-entity listener: target is not inst/self/self.inst (e.g. TheWorld, target, owner)
            # Note: inst:ListenForEvent("evt", fn, target) IS auto-cleaned by DST when inst is removed,
            # unless target:ListenForEvent("evt", fn) is called on an external object without self-cleanup!
            is_self_target = target_expr in ("inst", "self", "self.inst")
            arg_parts = [a.strip() for a in args_str.split(",") if a.strip()]
            third_arg = arg_parts[2] if len(arg_parts) >= 3 else None
            if not is_self_target and third_arg not in ("inst", "self", "self.inst"):
                issues.append(
                    LintIssue(
                        code="UNPAIRED_CROSS_LISTEN",
                        severity="warning",
                        file=rel_path,
                        line=lineno,
                        rule_category="lifecycle",
                        message=f"Cross-entity '{target_expr}:ListenForEvent(...)' without paired RemoveEventCallback or OnRemove cleanup",
                        suggestion="Pass the owning entity as the 3rd argument to ListenForEvent or call RemoveEventCallback on removal.",
                    )
                )

    return issues


def _lint_compliance(code: str, rel_path: str) -> list[LintIssue]:
    """Flag attempts to bypass official Klei skin/entitlement ownership verification."""
    issues: list[LintIssue] = []
    patterns = (
        (
            re.compile(r"\b(?:InventoryProxy|TheInventory)\s*[:.]\s*CheckOwnership(?:GetLatest)?\b"),
            "Overriding or tampering with InventoryProxy/TheInventory:CheckOwnership",
        ),
        (
            re.compile(r"\bCheckOwnership(?:GetLatest)?\s*="),
            "Reassigning CheckOwnership / CheckOwnershipGetLatest entitlement check",
        ),
        (
            re.compile(r"\b(?:TheInventory|InventoryProxy)\s*[:.]\s*(?:GetOwnedItemCount|SetItemCollection)\b"),
            "Tampering with official TheInventory/InventoryProxy ownership API",
        ),
        (
            re.compile(r"\bHasSkinForCharacter\s*="),
            "Overriding official HasSkinForCharacter entitlement check",
        ),
    )

    for lineno, line in enumerate(code.splitlines(), start=1):
        for pat, desc in patterns:
            if pat.search(line):
                issues.append(
                    LintIssue(
                        code="COMPLIANCE_SKIN_BYPASS",
                        severity="error",
                        file=rel_path,
                        line=lineno,
                        rule_category="compliance",
                        message=f"Compliance violation: {desc} (official entitlement/skin ownership spoofing is prohibited)",
                        suggestion="Only implement original mod assets and official Mod APIs without bypassing Klei entitlement checks.",
                    )
                )
    return issues


def _lint_component_calls(
    code: str,
    rel_path: str,
    resolver: ComponentResolver,
) -> list[LintIssue]:
    issues: list[LintIssue] = []
    for lineno, line in enumerate(code.splitlines(), start=1):
        for m in _COMPONENT_CALL_RE.finditer(line):
            access_kind, comp_name, method_name = m.groups()
            kind = "replica" if access_kind == "replica" else "component"
            decl = resolver.resolve(comp_name, kind)
            if decl is None:
                if resolver.has_vanilla_reference or kind == "replica":
                    # Only report unknown component if we have vanilla reference (otherwise avoid false positives)
                    if resolver.has_vanilla_reference:
                        issues.append(
                            LintIssue(
                                code="UNKNOWN_COMPONENT" if kind == "component" else "UNKNOWN_REPLICA",
                                severity="warning",
                                file=rel_path,
                                line=lineno,
                                rule_category="component_api",
                                message=f"{kind} '{comp_name}' not found in mod scripts/components/, --with deps, or DST scripts.zip (calling :{method_name})",
                            )
                        )
                continue

            if method_name not in decl.methods and not decl.has_dynamic_metatable:
                issues.append(
                    LintIssue(
                        code="MISSING_COMPONENT_METHOD" if kind == "component" else "MISSING_REPLICA_METHOD",
                        severity="error",
                        file=rel_path,
                        line=lineno,
                        rule_category="component_api",
                        message=f"{kind} '{comp_name}' (resolved from {decl.source}) has no declared method '{method_name}'",
                        suggestion=f"Check method spelling or declare {comp_name}:{method_name}(...) in {decl.source}.",
                    )
                )
    return issues


# ---------------------------------------------------------------------------
# Main Lint Orchestration
# ---------------------------------------------------------------------------


def lint_target(
    target: str | Path,
    *,
    zip_path: str | Path | None = None,
    game_home: str | Path | None = None,
    with_mods: Sequence[str | Path] = (),
    strict: bool = False,
    force_syntax_backend: str | None = None,
) -> dict[str, Any]:
    """Run full static lint and multiplayer sync audit on a mod directory or Lua file."""
    target_path = Path(target).resolve()
    if not target_path.exists():
        raise FileNotFoundError(f"Target path does not exist: {target_path}")

    is_dir = target_path.is_dir()
    mod_root = target_path if is_dir else target_path.parent
    dep_roots = [Path(p).resolve() for p in with_mods if Path(p).is_dir()]
    resolved_zip = discover_scripts_zip(zip_path=zip_path, game_home=game_home)

    syntax_checker = LuaSyntaxChecker(force_backend=force_syntax_backend)
    resolver = ComponentResolver(
        mod_root=mod_root if is_dir else None,
        dep_roots=dep_roots,
        scripts_zip_path=resolved_zip,
    )

    issues: list[LintIssue] = []
    files_scanned: list[str] = []

    try:
        if is_dir:
            issues.extend(lint_modinfo(mod_root))
            lua_files = sorted(
                p for p in mod_root.rglob("*.lua") if p.is_file()
            )
        else:
            lua_files = [target_path]

        for lua_path in lua_files:
            rel_path = (
                lua_path.relative_to(mod_root).as_posix()
                if is_dir
                else lua_path.name
            )
            files_scanned.append(rel_path)

            try:
                raw_text = lua_path.read_text(encoding="utf-8-sig", errors="replace")
            except OSError as exc:
                issues.append(
                    LintIssue(
                        code="FILE_READ_ERROR",
                        severity="error",
                        file=rel_path,
                        line=1,
                        rule_category="io",
                        message=f"Failed to read file: {exc}",
                    )
                )
                continue

            syn = syntax_checker.check(raw_text, rel_path)
            if not syn.ok:
                issues.append(
                    LintIssue(
                        code="LUA_SYNTAX_ERROR",
                        severity="error",
                        file=rel_path,
                        line=syn.line or 1,
                        rule_category="syntax",
                        message=f"Lua 5.1 syntax error ({syn.backend}): {syn.error}",
                    )
                )

            stripped_code = strip_comments_preserve_lines(raw_text)
            issues.extend(_lint_strict_globals(stripped_code, rel_path))
            issues.extend(_lint_ismastersim_guards(stripped_code, rel_path))
            issues.extend(_lint_itemtestfn_components(stripped_code, rel_path, str(lua_path)))
            issues.extend(_lint_lifecycle_cleanup(stripped_code, rel_path))
            issues.extend(_lint_compliance(stripped_code, rel_path))
            issues.extend(_lint_component_calls(stripped_code, rel_path, resolver))
    finally:
        resolver.close()

    issues.sort(key=lambda i: (SEVERITY_ORDER.get(i.severity, 9), i.file, i.line, i.code))
    counts = {
        "error": sum(1 for i in issues if i.severity == "error"),
        "warning": sum(1 for i in issues if i.severity == "warning"),
        "info": sum(1 for i in issues if i.severity == "info"),
    }
    failed = counts["error"] > 0 or (strict and counts["warning"] > 0)
    unavailable = syntax_checker.backend_name == "builtin-lexer-fallback"
    passed = not failed and not unavailable
    status = "FAIL" if failed else "UNKNOWN" if unavailable else "PASS"
    code = "LINT_FAIL" if failed else "SYNTAX_BACKEND_UNAVAILABLE" if unavailable else "LINT_PASS"
    result = {
        "ok": passed,
        "status": status,
        "code": code,
        "strict": strict,
        "target": str(target_path),
        "syntax_backend": syntax_checker.backend_name,
        "syntax_check_level": syntax_checker.check_level,
        "scripts_zip": str(resolved_zip) if resolved_zip else None,
        "files_scanned": len(files_scanned),
        "counts": counts,
        "issues": [i.to_dict() for i in issues],
    }
    if unavailable and not failed:
        result["hint"] = "install lupa or luac to enable strict Lua syntax verification"
    return result


def _format_human_report(result: dict[str, Any]) -> str:
    status = result.get("status", "PASS" if result.get("ok") else "FAIL")
    lines = [
        f"DST Lint Result: {status}",
        f"Code: {result.get('code', 'LINT_PASS' if result.get('ok') else 'LINT_FAIL')}",
        *([f"Hint: {result['hint']}"] if result.get("hint") else []),
        f"Target: {result['target']}",
        f"Syntax Backend: {result['syntax_backend']} ({result['syntax_check_level']})",
        f"Scripts Zip: {result['scripts_zip'] or 'not found (vanilla component check skipped)'}",
        (
            f"Files: {result['files_scanned']} | "
            f"Errors: {result['counts']['error']} | "
            f"Warnings: {result['counts']['warning']} | "
            f"Info: {result['counts']['info']}"
        ),
    ]
    for issue in result["issues"]:
        lines.append(
            f"  [{issue['severity'].upper()}] {issue['file']}:{issue['line']} "
            f"{issue['code']} - {issue['message']}"
        )
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="DST Mod Lua 5.1 static linter & multiplayer sync auditor"
    )
    parser.add_argument("target", help="Path to mod directory or single .lua file")
    parser.add_argument("--zip", dest="zip_path", help="Explicit path to DST scripts.zip")
    parser.add_argument("--game-home", dest="game_home", help="Explicit path to DST game root")
    parser.add_argument(
        "--with",
        dest="with_mods",
        action="append",
        default=[],
        help="Dependency mod directory (repeatable)",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Treat warnings as failures (non-zero exit code)",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    try:
        result = lint_target(
            args.target,
            zip_path=args.zip_path,
            game_home=args.game_home,
            with_mods=args.with_mods,
            strict=args.strict,
        )
    except FileNotFoundError as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(_format_human_report(result))

    return 0 if result.get("status") == "PASS" else 2 if result.get("status") == "UNKNOWN" else 1


if __name__ == "__main__":
    raise SystemExit(main())
