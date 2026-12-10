#!/usr/bin/env python3
"""DST Mod automatic log doctor and root-cause diagnostic engine.

Features:
1. Cross-platform discovery of DST client logs (``client_log.txt``) and the
   latest dedicated server cluster logs (``Cluster_*/Master/server_log.txt``
   and ``Cluster_*/Caves/server_log.txt``), plus explicit ``--log`` and
   inline ``--text`` snippet diagnosis.
2. Strict first-valid Mod Lua error + complete stack traceback extraction,
   filtering out standalone summary markers and cascading secondary errors.
3. Built-in 33-rule regex + static/symptom diagnostic rule base covering
   ``__STRICT``, ``components`` nil, ``RegisterInventoryItemAtlas`` white icons,
   ``PrefabFiles``, ``SetPristine``, ``net_*``, Caves shards, ``AddRecipe2``,
   ``modinfo.lua`` sandbox, UTF-8 BOM/encoding, and Mod conflicts.
4. Human-friendly Chinese diagnostic cards and machine-readable ``--json`` output.

Standard library only; zero hardcoded personal paths; strictly read-only.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
from typing import Any, Sequence
import xml.etree.ElementTree as ET


SCHEMA_VERSION = 1
MAX_STACK_LINES = 100
MAX_STACK_BYTES = 16 * 1024
MAX_FOLLOW_UP_ERRORS = 20

SYMPTOM_ALIASES: dict[str, str] = {
    "white-icon": "white-icon",
    "white_icon": "white-icon",
    "whiteicon": "white-icon",
    "白块": "white-icon",
    "recipe-missing": "recipe-missing",
    "recipe_missing": "recipe-missing",
    "missing-recipe": "recipe-missing",
    "缺配方": "recipe-missing",
    "caves": "caves",
    "cave": "caves",
    "shard": "caves",
    "洞穴": "caves",
    "join-failure": "join-failure",
    "join_failure": "join-failure",
    "mismatch": "join-failure",
    "进不去": "join-failure",
    "mod-conflict": "mod-conflict",
    "mod_conflict": "mod-conflict",
    "conflict": "mod-conflict",
    "冲突": "mod-conflict",
}

CONFIDENCE_LABELS: dict[str, str] = {
    "high": "高",
    "medium": "中",
    "low": "低",
}

_LOG_PREFIX_RE = re.compile(
    r"^(?:\[\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?[^\]]*\]"
    r"|\[\d{2}:\d{2}:\d{2}(?:\.\d+)?\])(?::\s*|\s+)?"
)
_STRING_ERR_RE = re.compile(
    r'^(?:ERROR:\s*)?\[string\s+"([^"]+)"\]:(\d+):\s*(.+)$',
    re.IGNORECASE,
)
_FILE_ERR_RE = re.compile(
    r"^(?:ERROR:\s*)?([^\s:][^:\n]*\.lua):(\d+):\s*(.+)$",
    re.IGNORECASE,
)
_PANIC_ERR_RE = re.compile(
    r"PANIC:\s*unprotected error in call to Lua API\s*\((.+)\)\s*$",
    re.IGNORECASE,
)
_LUA_SYNTAX_HINT_RE = re.compile(
    r"(?:syntax error|unexpected symbol|unfinished string|'<eof>'|<eof>|expected\b)",
    re.IGNORECASE,
)
_SUMMARY_NOISE_RE = re.compile(
    r"^(?:ModIndex:\s*Error|Could not load mod|Error loading mod|Your Server Will Not Start)",
    re.IGNORECASE,
)
_TRACEBACK_HEADER_RE = re.compile(
    r"^(?:LUA ERROR\s+)?stack traceback:\s*$",
    re.IGNORECASE,
)
_STACK_FRAME_RE = re.compile(
    r"^(?:\[C\]:-?\d+|[^\s:()]+:\s*-?\d+\s+in\b|\[string\s+\"[^\"]+\"\]:\d+\s+in\b)"
)
_FRAME_LOC_RE = re.compile(
    r'(?:\[string\s+"([^"]+)"\]|([^\s:()]+)):(\d+)\s+in\b'
)
_MOD_PATH_RE = re.compile(r"(?:^|/)(?:\.\./)?mods/([^/]+)/(.+)$", re.IGNORECASE)
_NETVAR_CALL_RE = re.compile(
    r"\bnet_(?:bool|tinybyte|smallbyte|byte|shortint|ushortint|int|uint|"
    r"float|hash|string|entity|event|bytearray|smallbytearray|ushortarray)\s*\("
)


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class LogSource:
    kind: str  # client | server_master | server_caves | explicit | text
    path: str
    discovered_by: str
    selection_reason: str
    modified_utc: str | None = None
    modified_ns: int = 0
    size_bytes: int = 0
    readable: bool = True
    error: str | None = None
    inline_text: str | None = None


@dataclass(slots=True)
class LogText:
    source: LogSource
    text: str
    lines: list[str]
    decoding_warning: str | None = None


@dataclass(slots=True)
class SourceLocation:
    file: str
    line: int
    raw_file: str | None = None
    mod_id: str | None = None


@dataclass(slots=True)
class LogEvent:
    line_start: int
    line_end: int
    headline: str
    raw_headline: str
    error_location: SourceLocation | None
    mod_location: SourceLocation | None
    stack_trace: list[str]
    raw_excerpt: str
    is_lua_error: bool = True


@dataclass(slots=True)
class LuaError:
    headline: str
    raw_headline: str
    log_line_start: int
    log_line_end: int
    error_location: SourceLocation | None
    mod_location: SourceLocation | None
    has_mod_frame: bool
    stack_trace: list[str]
    raw_excerpt: str


@dataclass(slots=True)
class ModFinding:
    rule_id: str
    file: str
    line: int
    detail: str
    confidence: str = "high"


@dataclass(slots=True)
class ModEvidence:
    mod_dir: str
    valid: bool
    error: str | None = None
    has_modinfo: bool = False
    has_modmain: bool = False
    bom_files: list[str] = field(default_factory=list)
    invalid_utf8_files: list[str] = field(default_factory=list)
    findings: list[ModFinding] = field(default_factory=list)
    snippets: dict[str, str] = field(default_factory=dict)


@dataclass(slots=True)
class Diagnosis:
    rule_id: str
    title: str
    confidence: str
    plain_cause: str
    root_cause: str
    repair_file: str
    repair_template: str
    evidence: list[str] = field(default_factory=list)
    priority: int = 100


@dataclass(frozen=True, slots=True)
class RuleDef:
    rule_id: str
    title: str
    priority: int
    scope: str  # runtime | static | symptom | hybrid
    pattern: re.Pattern[str] | None
    symptoms: tuple[str, ...]
    plain_cause: str
    root_cause: str
    repair_file: str
    repair_template: str
    suppress_if_matched: tuple[str, ...] = ()
    needs_bom_or_line1_for_high: bool = False


# ---------------------------------------------------------------------------
# Cross-Platform Documents & Log Discovery
# ---------------------------------------------------------------------------


def _norm_key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _dedup_paths(candidates: Sequence[Path]) -> list[Path]:
    result: list[Path] = []
    seen: set[str] = set()
    for p in candidates:
        key = _norm_key(p)
        if key not in seen:
            seen.add(key)
            result.append(p)
    return result


def _parse_xdg_user_dirs(config_file: Path) -> Path | None:
    if not config_file.is_file():
        return None
    try:
        content = config_file.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    m = re.search(r'^\s*XDG_DOCUMENTS_DIR\s*=\s*"([^"]+)"', content, re.MULTILINE)
    if not m:
        return None
    raw = m.group(1).strip()
    raw = raw.replace("$HOME", str(Path.home())).replace("${HOME}", str(Path.home()))
    return Path(os.path.expandvars(raw)).expanduser()


def discover_documents_dirs() -> tuple[list[tuple[Path, str]], list[str]]:
    """Discover candidate user Documents directories without touching unrelated paths."""
    candidates: list[tuple[Path, str]] = []
    notes: list[str] = []

    def add(path: Path | None, reason: str) -> None:
        if path is None:
            return
        try:
            expanded = Path(os.path.expandvars(str(path))).expanduser()
        except Exception as exc:
            notes.append(f"skip {path}: {exc}")
            return
        candidates.append((expanded, reason))

    if sys.platform == "win32":
        try:
            import winreg  # type: ignore[import-not-found]

            reg_paths = (
                (
                    r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
                    "Personal",
                    "winreg_user_shell_folders",
                ),
                (
                    r"Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders",
                    "Personal",
                    "winreg_shell_folders",
                ),
            )
            for subkey, val_name, label in reg_paths:
                try:
                    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey) as key:
                        val, _ = winreg.QueryValueEx(key, val_name)
                        if isinstance(val, str) and val.strip():
                            add(Path(val.strip()), label)
                except OSError as exc:
                    notes.append(f"{label}: {exc}")
        except ImportError:
            notes.append("winreg unavailable")

        userprofile = os.environ.get("USERPROFILE", "").strip()
        if userprofile:
            add(Path(userprofile) / "Documents", "env_userprofile")
        add(Path.home() / "Documents", "home_documents")

        for env_key in ("OneDrive", "OneDriveCommercial", "OneDriveConsumer"):
            od = os.environ.get(env_key, "").strip()
            if od:
                add(Path(od) / "Documents", f"onedrive_{env_key.lower()}")
                add(Path(od) / "文档", f"onedrive_cn_{env_key.lower()}")
        add(Path.home() / "OneDrive" / "Documents", "home_onedrive")

    elif sys.platform == "darwin":
        add(Path.home() / "Documents", "home_documents")
    else:
        xdg_env = os.environ.get("XDG_DOCUMENTS_DIR", "").strip()
        if xdg_env:
            add(Path(xdg_env), "env_xdg_documents_dir")
        xdg_cfg_dir = os.environ.get("XDG_CONFIG_HOME", "").strip()
        cfg_base = Path(xdg_cfg_dir).expanduser() if xdg_cfg_dir else Path.home() / ".config"
        xdg_parsed = _parse_xdg_user_dirs(cfg_base / "user-dirs.dirs")
        if xdg_parsed is not None:
            add(xdg_parsed, "xdg_user_dirs_file")
        add(Path.home() / "Documents", "home_documents")

    deduped: list[tuple[Path, str]] = []
    seen: set[str] = set()
    for p, reason in candidates:
        key = _norm_key(p)
        if key in seen:
            continue
        seen.add(key)
        if p.is_dir():
            deduped.append((p, reason))
        else:
            notes.append(f"documents missing ({reason}): {p}")
    return deduped, notes


def _resolve_klei_dst_from_base(base: Path) -> list[Path]:
    """Resolve candidate DoNotStarveTogether folders from a Klei/Documents/DST path."""
    if not base.exists() or not base.is_dir():
        return []
    name_lower = base.name.lower()
    raw_cands: list[Path] = []
    if name_lower in ("donotstarvetogether", "donotstarvetogetherrail"):
        raw_cands.append(base)
    elif name_lower == "klei":
        raw_cands.extend(
            [
                base / "DoNotStarveTogether",
                base / "DoNotStarveTogetherRail",
            ]
        )
    else:
        raw_cands.extend(
            [
                base / "Klei" / "DoNotStarveTogether",
                base / "Klei" / "DoNotStarveTogetherRail",
                base / "DoNotStarveTogether",
                base / "DoNotStarveTogetherRail",
            ]
        )
        if (base / "client_log.txt").is_file() or any(base.glob("Cluster_*")):
            raw_cands.append(base)
    return [p for p in _dedup_paths(raw_cands) if p.is_dir()]


def resolve_klei_dst_dirs(
    klei_dir: str | os.PathLike[str] | None = None,
) -> tuple[list[tuple[Path, str]], list[str]]:
    """Resolve Klei DST userdata directories from explicit arg, env, or Documents."""
    notes: list[str] = []
    results: list[tuple[Path, str]] = []
    seen: set[str] = set()

    def add_dst_dir(dst_dir: Path, reason: str) -> None:
        key = _norm_key(dst_dir)
        if key not in seen:
            seen.add(key)
            results.append((dst_dir, reason))

    if klei_dir is not None:
        p = Path(klei_dir).expanduser()
        resolved = _resolve_klei_dst_from_base(p)
        if not resolved:
            notes.append(f"klei_dir not found or lacks DoNotStarveTogether: {p}")
        for r in resolved:
            add_dst_dir(r, "explicit_klei_dir")
        return results, notes

    env_dir = os.environ.get("DST_KLEI_DIR", "").strip()
    if env_dir:
        p = Path(env_dir).expanduser()
        resolved = _resolve_klei_dst_from_base(p)
        if not resolved:
            notes.append(f"DST_KLEI_DIR not found or lacks DoNotStarveTogether: {p}")
        for r in resolved:
            add_dst_dir(r, "env_DST_KLEI_DIR")
        if results:
            return results, notes

    docs, doc_notes = discover_documents_dirs()
    notes.extend(doc_notes)
    for doc_path, doc_reason in docs:
        for dst_dir in _resolve_klei_dst_from_base(doc_path):
            add_dst_dir(dst_dir, doc_reason)

    return results, notes


def _stat_log_file(
    path: Path,
    *,
    kind: str,
    discovered_by: str,
    selection_reason: str,
) -> LogSource:
    try:
        st = path.stat()
        mtime_ns = getattr(st, "st_mtime_ns", int(st.st_mtime * 1_000_000_000))
        mod_utc = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        with path.open("rb") as f:
            f.read(1)
        return LogSource(
            kind=kind,
            path=str(path),
            discovered_by=discovered_by,
            selection_reason=selection_reason,
            modified_utc=mod_utc,
            modified_ns=mtime_ns,
            size_bytes=st.st_size,
            readable=True,
        )
    except OSError as exc:
        return LogSource(
            kind=kind,
            path=str(path),
            discovered_by=discovered_by,
            selection_reason=selection_reason,
            readable=False,
            error=f"Cannot read log '{path}': {exc}",
        )


def _auto_discover_client_logs(dst_dirs: Sequence[tuple[Path, str]]) -> LogSource | None:
    best: LogSource | None = None
    for dst_dir, reason in dst_dirs:
        cand = dst_dir / "client_log.txt"
        if not cand.is_file():
            continue
        src = _stat_log_file(
            cand,
            kind="client",
            discovered_by=reason,
            selection_reason=f"latest client_log.txt via {reason}",
        )
        if best is None or src.modified_ns > best.modified_ns:
            best = src
    return best


def _auto_discover_server_logs(dst_dirs: Sequence[tuple[Path, str]]) -> list[LogSource]:
    clusters: list[tuple[int, Path, str, list[LogSource]]] = []
    seen_clusters: set[str] = set()

    for dst_dir, reason in dst_dirs:
        try:
            entries = sorted(dst_dir.glob("Cluster_*"))
        except OSError:
            continue
        for cluster_dir in entries:
            if not cluster_dir.is_dir():
                continue
            ckey = _norm_key(cluster_dir)
            if ckey in seen_clusters:
                continue
            seen_clusters.add(ckey)

            shard_sources: list[LogSource] = []
            max_ns = -1
            for shard_name, kind in (("Master", "server_master"), ("Caves", "server_caves")):
                log_path = cluster_dir / shard_name / "server_log.txt"
                if not log_path.is_file():
                    continue
                src = _stat_log_file(
                    log_path,
                    kind=kind,
                    discovered_by=reason,
                    selection_reason=f"latest cluster {cluster_dir.name}/{shard_name}",
                )
                shard_sources.append(src)
                if src.modified_ns > max_ns:
                    max_ns = src.modified_ns

            if shard_sources:
                clusters.append((max_ns, cluster_dir, reason, shard_sources))

    if not clusters:
        return []
    clusters.sort(key=lambda item: item[0], reverse=True)
    return clusters[0][3]


def discover_log_sources(
    *,
    logs: Sequence[str] = (),
    client_logs: Sequence[str] = (),
    server_logs: Sequence[str] = (),
    inline_text: str | None = None,
    klei_dir: str | os.PathLike[str] | None = None,
    source_mode: str | None = None,
) -> tuple[list[LogSource], list[str]]:
    """Discover explicit and/or automatic DST log sources."""
    sources: list[LogSource] = []
    notes: list[str] = []
    seen: set[str] = set()

    def append_unique(src: LogSource) -> None:
        if src.kind == "text":
            sources.append(src)
            return
        key = _norm_key(Path(src.path))
        if key not in seen:
            seen.add(key)
            sources.append(src)

    if inline_text is not None:
        sources.append(
            LogSource(
                kind="text",
                path="<inline-text>",
                discovered_by="cli_text",
                selection_reason="explicit --text snippet",
                size_bytes=len(inline_text.encode("utf-8", errors="replace")),
                readable=True,
                inline_text=inline_text,
            )
        )

    explicit_specs: list[tuple[str, str]] = []
    for p in logs:
        explicit_specs.append(("explicit", p))
    for p in client_logs:
        explicit_specs.append(("client", p))
    for p in server_logs:
        explicit_specs.append(("server", p))

    for kind, raw_path in explicit_specs:
        p = Path(raw_path).expanduser()
        if not p.exists():
            append_unique(
                LogSource(
                    kind=kind,
                    path=str(p),
                    discovered_by="explicit_arg",
                    selection_reason="explicit path",
                    readable=False,
                    error=f"Explicit log path does not exist: {p}",
                )
            )
            continue
        if not p.is_file():
            append_unique(
                LogSource(
                    kind=kind,
                    path=str(p),
                    discovered_by="explicit_arg",
                    selection_reason="explicit path",
                    readable=False,
                    error=f"Explicit log path is not a file: {p}",
                )
            )
            continue
        append_unique(
            _stat_log_file(
                p,
                kind=kind,
                discovered_by="explicit_arg",
                selection_reason="explicit path",
            )
        )

    has_explicit = bool(explicit_specs) or inline_text is not None
    effective_mode = source_mode or ("explicit" if has_explicit else "auto")

    if effective_mode in ("auto", "client", "server", "all"):
        dst_dirs, dir_notes = resolve_klei_dst_dirs(klei_dir)
        notes.extend(dir_notes)
        if effective_mode in ("auto", "client", "all"):
            client_src = _auto_discover_client_logs(dst_dirs)
            if client_src is not None:
                append_unique(client_src)
        if effective_mode in ("auto", "server", "all"):
            for srv_src in _auto_discover_server_logs(dst_dirs):
                append_unique(srv_src)

    return sources, notes


def read_log(source: LogSource) -> LogText:
    """Read a log file cleanly with UTF-8-SIG first and replacement fallback."""
    if source.inline_text is not None:
        normalized = source.inline_text.replace("\r\n", "\n").replace("\r", "\n")
        return LogText(source=source, text=normalized, lines=normalized.split("\n"))

    if not source.readable:
        raise OSError(source.error or f"Unreadable log source: {source.path}")

    raw_bytes = Path(source.path).read_bytes()
    warning: str | None = None
    try:
        decoded = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        decoded = raw_bytes.decode("utf-8", errors="replace")
        warning = f"UTF-8 decode fallback with replacement characters at byte {exc.start}"

    normalized = decoded.replace("\r\n", "\n").replace("\r", "\n")
    return LogText(
        source=source,
        text=normalized,
        lines=normalized.split("\n"),
        decoding_warning=warning,
    )


# ---------------------------------------------------------------------------
# Log Event & First Lua Error Extraction
# ---------------------------------------------------------------------------


def _strip_log_prefix(line: str) -> str:
    return _LOG_PREFIX_RE.sub("", line)


def _normalize_mod_location(file_ref: str, line_no: int) -> SourceLocation | None:
    norm = file_ref.replace("\\", "/")
    m = _MOD_PATH_RE.match(norm)
    if not m:
        return None
    return SourceLocation(
        file=m.group(2),
        line=line_no,
        raw_file=file_ref,
        mod_id=m.group(1),
    )


def _extract_location_from_error_line(clean: str) -> tuple[SourceLocation | None, str] | None:
    m_str = _STRING_ERR_RE.match(clean)
    if m_str:
        file_ref = m_str.group(1).strip()
        line_no = int(m_str.group(2))
        msg = m_str.group(3).strip()
        return SourceLocation(file=file_ref, line=line_no), msg

    m_file = _FILE_ERR_RE.match(clean)
    if m_file:
        file_ref = m_file.group(1).strip()
        line_no = int(m_file.group(2))
        msg = m_file.group(3).strip()
        return SourceLocation(file=file_ref, line=line_no), msg

    m_panic = _PANIC_ERR_RE.search(clean)
    if m_panic:
        inner = m_panic.group(1).strip()
        nested = _extract_location_from_error_line(inner)
        if nested is not None:
            return nested
        return None, inner

    m_wrapped = re.search(r'\[string\s+"([^"]+)"\]:(\d+):\s*(.+)$', clean)
    if m_wrapped:
        return (
            SourceLocation(file=m_wrapped.group(1).strip(), line=int(m_wrapped.group(2))),
            m_wrapped.group(3).strip(),
        )

    return None


def _is_stack_frame_line(raw_line: str, clean_line: str) -> bool:
    stripped = clean_line.strip()
    if not stripped:
        return False
    if _STRING_ERR_RE.match(stripped) or _FILE_ERR_RE.match(stripped):
        return False
    if _TRACEBACK_HEADER_RE.match(stripped):
        return False
    is_indented = raw_line.startswith(("\t", "  ")) or clean_line.startswith(("\t", "  "))
    if is_indented:
        if _STACK_FRAME_RE.match(stripped) or " in " in stripped or stripped == "...":
            return True
    return bool(_STACK_FRAME_RE.match(stripped))


def _first_mod_location_in_stack(stack_frames: Sequence[str]) -> SourceLocation | None:
    for frame in stack_frames:
        m = _FRAME_LOC_RE.search(frame.strip())
        if not m:
            continue
        file_ref = (m.group(1) or m.group(2) or "").strip()
        line_no = int(m.group(3))
        mod_loc = _normalize_mod_location(file_ref, line_no)
        if mod_loc is not None:
            return mod_loc
    return None


def _first_any_location_in_stack(stack_frames: Sequence[str]) -> SourceLocation | None:
    for frame in stack_frames:
        m = _FRAME_LOC_RE.search(frame.strip())
        if not m:
            continue
        file_ref = (m.group(1) or m.group(2) or "").strip()
        if file_ref == "[C]":
            continue
        return SourceLocation(file=file_ref, line=int(m.group(3)))
    return None


def parse_error_events(log_text: LogText) -> list[LogEvent]:
    """Scan log text for ordered Lua error events with bounded stack capture."""
    lines = log_text.lines
    n = len(lines)
    events: list[LogEvent] = []
    i = 0

    while i < n:
        raw_line = lines[i]
        clean = _strip_log_prefix(raw_line).strip()
        if not clean:
            i += 1
            continue

        parsed_loc_msg = _extract_location_from_error_line(clean)
        is_explicit_lua_err = bool(
            re.match(r"^(?:LUA ERROR|ERROR:\s*LUA)\b", clean, re.IGNORECASE)
            and not _TRACEBACK_HEADER_RE.match(clean)
        )
        is_traceback_header = bool(_TRACEBACK_HEADER_RE.match(clean))
        is_summary = bool(_SUMMARY_NOISE_RE.match(clean))

        if not (parsed_loc_msg or is_explicit_lua_err or is_traceback_header or is_summary):
            i += 1
            continue

        # Summary lines (e.g., ModIndex: Error) only start an event if real payload follows shortly.
        if is_summary and not parsed_loc_msg:
            found_payload = False
            for k in range(i + 1, min(n, i + 6)):
                nxt_clean = _strip_log_prefix(lines[k]).strip()
                if not nxt_clean:
                    continue
                if _extract_location_from_error_line(nxt_clean) or _TRACEBACK_HEADER_RE.match(nxt_clean):
                    found_payload = True
                    break
                if _LOG_PREFIX_RE.match(lines[k]) and not _SUMMARY_NOISE_RE.match(nxt_clean):
                    break
            if not found_payload:
                i += 1
                continue

        block_lines: list[str] = [raw_line]
        stack_frames: list[str] = []
        error_loc: SourceLocation | None = parsed_loc_msg[0] if parsed_loc_msg else None
        headline: str = parsed_loc_msg[1] if parsed_loc_msg else clean
        raw_headline: str = clean
        has_payload = bool(parsed_loc_msg) or (
            is_explicit_lua_err and len(clean) > len("LUA ERROR:")
        )

        j = i + 1
        in_stack = is_traceback_header
        collected_bytes = len(raw_line.encode("utf-8", errors="replace"))

        while j < n and (j - i) < MAX_STACK_LINES and collected_bytes < MAX_STACK_BYTES:
            nxt_raw = lines[j]
            nxt_clean_full = _strip_log_prefix(nxt_raw)
            nxt_stripped = nxt_clean_full.strip()

            if not nxt_stripped:
                if in_stack:
                    break
                j += 1
                continue

            if _TRACEBACK_HEADER_RE.match(nxt_stripped):
                if in_stack:
                    break
                in_stack = True
                block_lines.append(nxt_raw)
                collected_bytes += len(nxt_raw.encode("utf-8", errors="replace"))
                j += 1
                continue

            if in_stack:
                if _is_stack_frame_line(nxt_raw, nxt_clean_full):
                    block_lines.append(nxt_raw)
                    stack_frames.append(nxt_stripped)
                    collected_bytes += len(nxt_raw.encode("utf-8", errors="replace"))
                    j += 1
                    continue
                break

            nxt_parsed = _extract_location_from_error_line(nxt_stripped)
            if nxt_parsed is not None and not has_payload:
                error_loc, headline = nxt_parsed
                raw_headline = nxt_stripped
                has_payload = True
                block_lines.append(nxt_raw)
                collected_bytes += len(nxt_raw.encode("utf-8", errors="replace"))
                j += 1
                continue

            if _SUMMARY_NOISE_RE.match(nxt_stripped) and not has_payload:
                block_lines.append(nxt_raw)
                j += 1
                continue

            # Stop looking if a new unrelated prefixed line begins before stack/payload
            if _LOG_PREFIX_RE.match(nxt_raw):
                break
            break

        # Validate event: must have real error payload+location OR traceback with >=1 source frame
        valid_syntax_only = bool(
            error_loc is not None and _LUA_SYNTAX_HINT_RE.search(headline)
        )
        valid_payload = bool(error_loc is not None and headline) or (
            has_payload and len(stack_frames) > 0
        )
        valid_traceback_frames = len(stack_frames) > 0 and (
            _first_any_location_in_stack(stack_frames) is not None
        )

        if valid_payload or valid_syntax_only or valid_traceback_frames:
            if error_loc is None:
                error_loc = _first_any_location_in_stack(stack_frames)
            mod_loc: SourceLocation | None = None
            if error_loc is not None:
                mod_loc = _normalize_mod_location(error_loc.file, error_loc.line)
            if mod_loc is None:
                mod_loc = _first_mod_location_in_stack(stack_frames)

            events.append(
                LogEvent(
                    line_start=i + 1,
                    line_end=i + len(block_lines),
                    headline=headline,
                    raw_headline=raw_headline,
                    error_location=error_loc,
                    mod_location=mod_loc,
                    stack_trace=stack_frames,
                    raw_excerpt="\n".join(block_lines),
                    is_lua_error=True,
                )
            )
            i = j
            continue

        i += 1

    return events


def extract_first_lua_error(
    events: Sequence[LogEvent],
) -> tuple[LuaError | None, list[LogEvent]]:
    """Return the earliest valid Lua error and remaining cascading follow-up events."""
    if not events:
        return None, []
    first = events[0]
    lua_err = LuaError(
        headline=first.headline,
        raw_headline=first.raw_headline,
        log_line_start=first.line_start,
        log_line_end=first.line_end,
        error_location=first.error_location,
        mod_location=first.mod_location,
        has_mod_frame=first.mod_location is not None,
        stack_trace=list(first.stack_trace),
        raw_excerpt=first.raw_excerpt,
    )
    follow_ups = list(events[1 : 1 + MAX_FOLLOW_UP_ERRORS])
    return lua_err, follow_ups


# ---------------------------------------------------------------------------
# Mod Static Evidence Collection (Read-Only)
# ---------------------------------------------------------------------------


def _strip_lua_comments(code: str) -> str:
    """Strip Lua block and line comments while keeping line count identical."""
    # Replace block comments --[[ ... ]] preserving newlines
    def _keep_newlines(m: re.Match[str]) -> str:
        return "\n" * m.group(0).count("\n")

    no_block = re.sub(r"--\[(=*)\[[\s\S]*?\]\1\]", _keep_newlines, code)
    return re.sub(r"--[^\n]*", "", no_block)


def _read_mod_file_with_checks(
    file_path: Path,
    rel: str,
    evidence: ModEvidence,
) -> str | None:
    try:
        raw = file_path.read_bytes()
    except OSError:
        return None

    if raw.startswith(b"\xef\xbb\xbf"):
        evidence.bom_files.append(rel)
        evidence.findings.append(
            ModFinding(
                rule_id="UTF8_BOM",
                file=rel,
                line=1,
                detail=f"{rel} 文件头包含 UTF-8 BOM (EF BB BF)",
                confidence="high",
            )
        )
        raw = raw[3:]

    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        evidence.invalid_utf8_files.append(rel)
        evidence.findings.append(
            ModFinding(
                rule_id="INVALID_UTF8",
                file=rel,
                line=1,
                detail=f"{rel} 不是合法 UTF-8 编码 (字节偏移 {exc.start})",
                confidence="high",
            )
        )
        return raw.decode("utf-8", errors="replace")


def _extract_snippet(text: str, target_line: int, radius: int = 2) -> str:
    lines = text.splitlines()
    start = max(1, target_line - radius)
    end = min(len(lines), target_line + radius)
    return "\n".join(f"{ln}: {lines[ln - 1]}" for ln in range(start, end + 1))


def _check_exact_case_path(root: Path, rel_path: str) -> tuple[bool, str | None]:
    """Verify path exists and check case sensitivity even on Windows/macOS."""
    parts = [p for p in rel_path.replace("\\", "/").split("/") if p and p != "."]
    cur = root
    for part in parts:
        if not cur.is_dir():
            return False, None
        try:
            names = {entry.name: entry for entry in cur.iterdir()}
        except OSError:
            return False, None
        if part in names:
            cur = names[part]
            continue
        lower_map = {k.lower(): k for k in names}
        if part.lower() in lower_map:
            return True, f"路径大小写不一致: 代码写 '{part}'，磁盘实际为 '{lower_map[part.lower()]}'"
        return False, None
    return cur.exists(), None


def collect_mod_evidence(
    mod_dir: str | os.PathLike[str],
    first_error: LuaError | None = None,
) -> ModEvidence:
    """Collect read-only static evidence from a Mod directory."""
    root = Path(mod_dir).expanduser()
    if not root.is_dir():
        return ModEvidence(
            mod_dir=str(root),
            valid=False,
            error=f"Mod directory does not exist: {root}",
        )

    ev = ModEvidence(mod_dir=str(root), valid=True)
    modinfo_path = root / "modinfo.lua"
    modmain_path = root / "modmain.lua"
    ev.has_modinfo = modinfo_path.is_file()
    ev.has_modmain = modmain_path.is_file()

    # 1. Inspect modinfo.lua
    has_prefabs_or_netvars = False
    all_clients_false = False
    if ev.has_modinfo:
        mi_raw = _read_mod_file_with_checks(modinfo_path, "modinfo.lua", ev)
        if mi_raw is not None:
            mi_clean = _strip_lua_comments(mi_raw)
            for m in re.finditer(
                r"\b(pairs|ipairs|require|tostring|tonumber|table\.\w+|math\.\w+)\s*\(",
                mi_clean,
            ):
                ln = mi_clean[: m.start()].count("\n") + 1
                ev.findings.append(
                    ModFinding(
                        rule_id="MODINFO_SANDBOX",
                        file="modinfo.lua",
                        line=ln,
                        detail=f"modinfo.lua 第 {ln} 行调用了受限全局/库函数 {m.group(1)}()",
                    )
                )
                break

            has_api = bool(re.search(r"\bapi_version\s*=", mi_clean))
            dst_compat = re.search(r"\bdst_compatible\s*=\s*(true|false)\b", mi_clean)
            client_only = re.search(r"\bclient_only_mod\s*=\s*(true|false)\b", mi_clean)
            all_clients = re.search(r"\ball_clients_require_mod\s*=\s*(true|false)\b", mi_clean)
            server_only = re.search(r"\bserver_only_mod\s*=\s*(true|false)\b", mi_clean)

            if not has_api:
                ev.findings.append(
                    ModFinding(
                        rule_id="MODINFO_FIELDS",
                        file="modinfo.lua",
                        line=1,
                        detail="modinfo.lua 缺少 api_version = 10",
                    )
                )
            if dst_compat is not None and dst_compat.group(1) == "false":
                ev.findings.append(
                    ModFinding(
                        rule_id="MODINFO_FIELDS",
                        file="modinfo.lua",
                        line=1,
                        detail="modinfo.lua 中 dst_compatible = false",
                    )
                )
            if (
                client_only
                and all_clients
                and client_only.group(1) == "true"
                and all_clients.group(1) == "true"
            ):
                ev.findings.append(
                    ModFinding(
                        rule_id="MODINFO_FIELDS",
                        file="modinfo.lua",
                        line=1,
                        detail="client_only_mod = true 与 all_clients_require_mod = true 冲突",
                    )
                )
            if (
                client_only
                and server_only
                and client_only.group(1) == "true"
                and server_only.group(1) == "true"
            ):
                ev.findings.append(
                    ModFinding(
                        rule_id="MODINFO_FIELDS",
                        file="modinfo.lua",
                        line=1,
                        detail="client_only_mod = true 与 server_only_mod = true 冲突",
                    )
                )
            if all_clients and all_clients.group(1) == "false":
                all_clients_false = True

    # 2. Inspect modmain.lua & modworldgenmain.lua
    declared_prefabs: set[str] = set()
    registered_atlases: set[tuple[str, str]] = set()
    declared_assets: list[tuple[str, str, str, int]] = []  # (file, type, path, line)
    uses_inventoryitem = False
    set_images: list[tuple[str, str, int]] = []

    for top_name in ("modmain.lua", "modworldgenmain.lua"):
        top_path = root / top_name
        if not top_path.is_file():
            continue
        code_raw = _read_mod_file_with_checks(top_path, top_name, ev)
        if code_raw is None:
            continue
        code = _strip_lua_comments(code_raw)

        # PrefabFiles = { "a", "b" } or table.insert(PrefabFiles, "a")
        pf_match = re.search(r"\bPrefabFiles\s*=\s*(?:PrefabFiles\s+or\s+)?\{([\s\S]*?)\}", code)
        if pf_match:
            for item in re.findall(r'["\']([^"\']+)["\']', pf_match.group(1)):
                declared_prefabs.add(item)
                has_prefabs_or_netvars = True
        local_str_vars = {
            lm.group(1): lm.group(2)
            for lm in re.finditer(r'\blocal\s+([A-Za-z_]\w*)\s*=\s*["\']([^"\']+)["\']', code)
        }
        for im in re.finditer(r'table\.insert\s*\(\s*PrefabFiles\s*,\s*([^)]+)\)', code):
            arg = im.group(1).strip()
            lit = re.match(r'^["\']([^"\']+)["\']$', arg)
            name = lit.group(1) if lit else local_str_vars.get(arg)
            if name:
                declared_prefabs.add(name)
                has_prefabs_or_netvars = True

        # Assets = { Asset("ATLAS", "..."), ... }
        for am in re.finditer(r'Asset\s*\(\s*["\']([A-Z_]+)["\']\s*,\s*["\']([^"\']+)["\']\s*\)', code):
            ln = code[: am.start()].count("\n") + 1
            declared_assets.append((top_name, am.group(1), am.group(2), ln))

        # RegisterInventoryItemAtlas (direct string or resolvefilepath("..."))
        for rm in re.finditer(
            r'RegisterInventoryItemAtlas\s*\(\s*(?:(?:[A-Za-z_]\w*\.)?resolvefilepath\s*\(\s*)?["\']([^"\']+)["\']\s*\)?\s*,\s*["\']([^"\']+)["\']\s*\)',
            code,
        ):
            registered_atlases.add((rm.group(1), rm.group(2)))

        # GLOBAL.X = ... / bare GLOBAL.X
        for gm in re.finditer(r"\bGLOBAL\.([A-Za-z_]\w*)\s*=(?!=)", code):
            ln = code[: gm.start()].count("\n") + 1
            ev.findings.append(
                ModFinding(
                    rule_id="STRICT_GLOBAL_ASSIGN",
                    file=top_name,
                    line=ln,
                    detail=f"{top_name}:{ln} 直接写入 GLOBAL.{gm.group(1)} = ...",
                    confidence="medium",
                )
            )
            break

        # AddRecipe2 inside ismastersim check (with simple block-depth tracking)
        master_depth = 0
        for ln_idx, line in enumerate(code.splitlines(), start=1):
            stripped_ln = line.strip()
            if master_depth == 0:
                if re.search(
                    r"\bif\s+(?:TheWorld\s+and\s+)?TheWorld\.ismastersim\b",
                    stripped_ln,
                ) and not re.search(r"\bif\s+not\b", stripped_ln):
                    if not re.search(r"\bend\s*$", stripped_ln):
                        master_depth = 1
            else:
                if re.search(r"\bAddRecipe2\s*\(", stripped_ln):
                    ev.findings.append(
                        ModFinding(
                            rule_id="RECIPE_SERVER_ONLY",
                            file=top_name,
                            line=ln_idx,
                            detail=f"{top_name}:{ln_idx} 在 ismastersim 分支内调用 AddRecipe2()",
                            confidence="high",
                        )
                    )
                if re.search(r"^(?:if|for|while)\b", stripped_ln) and not re.search(r"\bend\s*$", stripped_ln):
                    master_depth += 1
                elif re.search(r"\bfunction\b", stripped_ln) and not re.search(r"\bend\s*$", stripped_ln):
                    master_depth += 1
                if re.match(r"^end\b", stripped_ln):
                    master_depth = max(0, master_depth - 1)

    # 3. Inspect scripts/prefabs/*.lua and other lua files
    prefabs_dir = root / "scripts" / "prefabs"
    if prefabs_dir.is_dir():
        for pfile in sorted(prefabs_dir.glob("*.lua")):
            rel = f"scripts/prefabs/{pfile.name}"
            if pfile.is_file():
                has_prefabs_or_netvars = True
            stem = pfile.stem
            if declared_prefabs and stem not in declared_prefabs:
                ev.findings.append(
                    ModFinding(
                        rule_id="PREFABFILES_MISSING",
                        file="modmain.lua",
                        line=1,
                        detail=f"存在 {rel} 但 modmain.lua 的 PrefabFiles 中未列出 '{stem}'",
                        confidence="high",
                    )
                )
            elif not declared_prefabs and ev.has_modmain:
                ev.findings.append(
                    ModFinding(
                        rule_id="PREFABFILES_MISSING",
                        file="modmain.lua",
                        line=1,
                        detail=f"存在 {rel} 但 modmain.lua 未声明 PrefabFiles",
                        confidence="high",
                    )
                )

            praw = _read_mod_file_with_checks(pfile, rel, ev)
            if praw is None:
                continue
            pcode = _strip_lua_comments(praw)

            for am in re.finditer(r'Asset\s*\(\s*["\']([A-Z_]+)["\']\s*,\s*["\']([^"\']+)["\']\s*\)', pcode):
                ln = pcode[: am.start()].count("\n") + 1
                declared_assets.append((rel, am.group(1), am.group(2), ln))

            if "inventoryitem" in pcode:
                uses_inventoryitem = True
                for sm in re.finditer(r'SetImageName\s*\(\s*["\']([^"\']+)["\']\s*\)', pcode):
                    ln = pcode[: sm.start()].count("\n") + 1
                    set_images.append((rel, sm.group(1), ln))

            if _NETVAR_CALL_RE.search(pcode):
                has_prefabs_or_netvars = True

            # Check Prefab("name", ...)
            prefab_decl = re.search(r'\bPrefab\s*\(\s*["\']([^"\']+)["\']', pcode)
            if prefab_decl and prefab_decl.group(1) != stem:
                ln = pcode[: prefab_decl.start()].count("\n") + 1
                ev.findings.append(
                    ModFinding(
                        rule_id="PREFAB_NAME_MISMATCH",
                        file=rel,
                        line=ln,
                        detail=f"{rel}:{ln} 注册 Prefab('{prefab_decl.group(1)}') 与文件名 '{stem}' 不一致",
                        confidence="medium",
                    )
                )

            # Check SetPristine / ismastersim / net_* ordering
            if "AddNetwork" in pcode:
                pristine_m = re.search(r"SetPristine\s*\(", pcode)
                if pristine_m is None:
                    ev.findings.append(
                        ModFinding(
                            rule_id="SETPRISTINE_MISSING",
                            file=rel,
                            line=1,
                            detail=f"{rel} 调用了 AddNetwork() 但缺少 inst.entity:SetPristine()",
                            confidence="high",
                        )
                    )
                else:
                    pristine_pos = pristine_m.start()
                    pristine_line = pcode[:pristine_pos].count("\n") + 1
                    for nm in _NETVAR_CALL_RE.finditer(pcode):
                        if nm.start() > pristine_pos:
                            nline = pcode[: nm.start()].count("\n") + 1
                            ev.findings.append(
                                ModFinding(
                                    rule_id="NETVAR_AFTER_PRISTINE",
                                    file=rel,
                                    line=nline,
                                    detail=f"{rel}:{nline} 在 SetPristine() (第 {pristine_line} 行) 之后声明 net_* 变量",
                                    confidence="high",
                                )
                            )
                            break

                    master_guard = re.search(
                        r"\bif\s+not\s+(?:TheWorld\s+and\s+)?TheWorld\.ismastersim\b",
                        pcode,
                    )
                    if master_guard is None and (
                        "AddComponent(" in pcode or ".components." in pcode
                    ):
                        comp_m = re.search(r"AddComponent\s*\(|\.components\.", pcode)
                        cline = pcode[: comp_m.start()].count("\n") + 1 if comp_m else 1
                        ev.findings.append(
                            ModFinding(
                                rule_id="COMPONENTS_NIL",
                                file=rel,
                                line=cline,
                                detail=f"{rel}:{cline} 操作组件但缺少 if not TheWorld.ismastersim then return inst end",
                                confidence="high",
                            )
                        )
                    elif master_guard is not None:
                        guard_pos = master_guard.start()
                        comp_m = re.search(r"inst:AddComponent\s*\(|inst\.components\.", pcode)
                        if comp_m is not None and comp_m.start() < guard_pos:
                            cline = pcode[: comp_m.start()].count("\n") + 1
                            ev.findings.append(
                                ModFinding(
                                    rule_id="COMPONENTS_NIL",
                                    file=rel,
                                    line=cline,
                                    detail=f"{rel}:{cline} 在 ismastersim 早退守卫之前操作了组件",
                                    confidence="high",
                                )
                            )
                        for nm in _NETVAR_CALL_RE.finditer(pcode):
                            if nm.start() > guard_pos:
                                nline = pcode[: nm.start()].count("\n") + 1
                                ev.findings.append(
                                    ModFinding(
                                        rule_id="NETVAR_ORDER_MISMATCH",
                                        file=rel,
                                        line=nline,
                                        detail=f"{rel}:{nline} 在 ismastersim 判断后声明 net_*，会导致客户端与服务器错位",
                                        confidence="high",
                                    )
                                )
                                break

    # 4. Inspect remaining Lua files under scripts/ (for BOM/UTF-8 and target error snippet)
    scripts_dir = root / "scripts"
    if scripts_dir.is_dir():
        for lua_file in sorted(scripts_dir.rglob("*.lua")):
            if lua_file.parent == prefabs_dir:
                continue
            rel = lua_file.relative_to(root).as_posix()
            _read_mod_file_with_checks(lua_file, rel, ev)

    # 5. Asset / Atlas verification
    for decl_file, asset_type, asset_path, ln in declared_assets:
        if asset_type not in ("ATLAS", "IMAGE", "ANIM", "SOUND", "SHADER"):
            continue
        exists, case_issue = _check_exact_case_path(root, asset_path)
        if case_issue:
            ev.findings.append(
                ModFinding(
                    rule_id="ASSET_FILE_MISSING",
                    file=decl_file,
                    line=ln,
                    detail=f"{decl_file}:{ln} 资源 '{asset_path}' {case_issue}",
                    confidence="high",
                )
            )
        elif not exists:
            ev.findings.append(
                ModFinding(
                    rule_id="ASSET_FILE_MISSING",
                    file=decl_file,
                    line=ln,
                    detail=f"{decl_file}:{ln} 声明的资源文件不存在: {asset_path}",
                    confidence="high",
                )
            )

    # Verify XML Atlas elements vs RegisterInventoryItemAtlas
    for atlas_xml, tex_name in registered_atlases:
        xml_path = root / atlas_xml
        if not xml_path.is_file():
            ev.findings.append(
                ModFinding(
                    rule_id="ASSET_FILE_MISSING",
                    file="modmain.lua",
                    line=1,
                    detail=f"RegisterInventoryItemAtlas 指向的 XML 不存在: {atlas_xml}",
                    confidence="high",
                )
            )
            continue
        try:
            tree = ET.parse(xml_path)
            elem_names = {
                el.attrib.get("name", "")
                for el in tree.getroot().findall(".//Element")
            }
            if elem_names and tex_name not in elem_names:
                ev.findings.append(
                    ModFinding(
                        rule_id="ATLAS_ELEMENT_NOT_FOUND",
                        file=atlas_xml,
                        line=1,
                        detail=f"{atlas_xml} 中找不到 Element name='{tex_name}'（已有: {sorted(elem_names)[:5]}）",
                        confidence="high",
                    )
                )
        except ET.ParseError as exc:
            ev.findings.append(
                ModFinding(
                    rule_id="ASSET_FILE_MISSING",
                    file=atlas_xml,
                    line=1,
                    detail=f"Atlas XML 解析失败 ({atlas_xml}): {exc}",
                    confidence="high",
                )
            )

    if uses_inventoryitem and not registered_atlases:
        ev.findings.append(
            ModFinding(
                rule_id="ATLAS_NOT_REGISTERED",
                file="modmain.lua",
                line=1,
                detail="Prefab 使用了 inventoryitem，但 modmain.lua 未调用 RegisterInventoryItemAtlas()",
                confidence="medium",
            )
        )

    if has_prefabs_or_netvars and all_clients_false:
        ev.findings.append(
            ModFinding(
                rule_id="MOD_NOT_ALL_CLIENTS",
                file="modinfo.lua",
                line=1,
                detail="Mod 包含 Prefab 或网络变量，但 modinfo.lua 中 all_clients_require_mod = false",
                confidence="high",
            )
        )

    # 6. Check specific target error file snippet if available
    if first_error and first_error.mod_location:
        target_rel = first_error.mod_location.file.replace("\\", "/")
        target_path = root / target_rel
        if target_path.is_file():
            text = _read_mod_file_with_checks(target_path, target_rel, ev)
            if text is not None:
                ev.snippets[target_rel] = _extract_snippet(text, first_error.mod_location.line)

    return ev


# ---------------------------------------------------------------------------
# Built-in 33-Rule Diagnostic Library
# ---------------------------------------------------------------------------


def _r(
    rule_id: str,
    title: str,
    priority: int,
    scope: str,
    pattern: str | None,
    symptoms: tuple[str, ...],
    plain_cause: str,
    root_cause: str,
    repair_file: str,
    repair_template: str,
    *,
    suppress_if_matched: tuple[str, ...] = (),
    needs_bom_or_line1_for_high: bool = False,
) -> RuleDef:
    compiled = re.compile(pattern, re.IGNORECASE) if pattern else None
    return RuleDef(
        rule_id=rule_id,
        title=title,
        priority=priority,
        scope=scope,
        pattern=compiled,
        symptoms=symptoms,
        plain_cause=plain_cause,
        root_cause=root_cause,
        repair_file=repair_file,
        repair_template=repair_template.strip("\n"),
        suppress_if_matched=suppress_if_matched,
        needs_bom_or_line1_for_high=needs_bom_or_line1_for_high,
    )


RULES: tuple[RuleDef, ...] = (
    _r(
        "UTF8_BOM",
        "Lua 文件开头带有 UTF-8 BOM 隐藏标记",
        10,
        "hybrid",
        r"unexpected symbol near ['\"]?(?:\xef\xbb\xbf|ï»¿|\\xef\\xbb\\xbf|\\239\\187\\191|\\ufeff|\ufeff)",
        (),
        "文件开头藏了一个编辑器自带的隐形标记，Lua 把它当成非法代码字符了。",
        "脚本被保存成带 BOM 的 UTF-8（记事本或某些 IDE 默认），DST 的 Lua 加载器没有跳过文件头 BOM。",
        "出错的 .lua 文件第 1 行",
        """-- 用 VS Code / Notepad++ 把该文件转为「UTF-8 (无 BOM)」编码后保存
-- 确保第 1 行直接从合法 Lua 代码开始：
PrefabFiles = {}""",
        needs_bom_or_line1_for_high=True,
    ),
    _r(
        "INVALID_UTF8",
        "文件编码不是合法 UTF-8",
        12,
        "hybrid",
        r"(?:invalid utf-8|UnicodeDecodeError|cannot decode|malformed utf-8)",
        (),
        "文件字节不是有效 UTF-8，里面的中文台词或符号可能乱码甚至读取报错。",
        "文件被用 ANSI / GBK 等本地编码保存，和 DST 默认 UTF-8 解析器不一致。",
        "出错的 .lua 文件",
        """-- 在编辑器右下角将编码改为「UTF-8」(无 BOM) 并重新保存：
STRINGS.NAMES.MYMOD_ITEM = "我的物品" """,
    ),
    _r(
        "NON_ASCII_PATH",
        "非 ASCII / 乱码路径导致文件打开失败",
        14,
        "runtime",
        r"(?:cannot open|no such file|failed to load|file not found).{0,200}(?:[\u4e00-\u9fff]|\?{2,}|\ufffd)",
        (),
        "游戏按日志里的路径找文件失败，而且路径里包含中文或乱码字符。",
        "部分系统环境、打包工具或命令行传参对非 ASCII 路径处理不一致，导致路径被截断或乱码。",
        "modmain.lua / Mod 文件夹命名",
        """-- Mod 文件夹、资源路径和代码引用统一使用纯英文小写+下划线：
Assets = {
    Asset("IMAGE", "images/inventoryimages/my_item.tex"),
}""",
    ),
    _r(
        "STRICT_GLOBAL_READ",
        "读取了未声明的全局变量（__STRICT 拦截）",
        15,
        "hybrid",
        r"(?:variable|global)\s+['\"]?([A-Za-z_]\w*)['\"]?\s+is not declared",
        (),
        "游戏问“这个名字是谁”，但 Mod 没有先定义它就被直接拿来用了。",
        "DST 开启了 __STRICT 严格全局检查：任何直接读取未声明全局变量（包括可选联动 Mod API）都会直接报错崩溃。",
        "modmain.lua",
        """-- 读取可能不存在的全局/联动 Mod API 时，必须用 rawget：
local OptionalAPI = GLOBAL.rawget(GLOBAL, "OptionalAPI")
if OptionalAPI ~= nil then
    OptionalAPI()
end""",
    ),
    _r(
        "STRICT_GLOBAL_ASSIGN",
        "直接往全局表赋值触发 __STRICT 警告/报错",
        16,
        "hybrid",
        r"(?:assign to undeclared global|strict\.lua.*assign)",
        (),
        "代码在函数里直接往全局表塞变量，严格模式不让这么写。",
        "普通变量应加 local；确实要导出全局符号时，必须用 GLOBAL.global() 或 GLOBAL.rawset()。",
        "modmain.lua",
        """local my_value = 1

-- 确实需要对外暴露全局变量时：
GLOBAL.rawset(GLOBAL, "MyModValue", my_value)""",
    ),
    _r(
        "COMPONENTS_NIL",
        "客户端访问了服务器专属组件（components 为 nil）",
        18,
        "hybrid",
        r"attempt to index field ['\"]components['\"] \(a nil value\)",
        (),
        "这段代码正在玩家客户端上跑，但它去读取只有主机才创建的 inst.components。",
        "Prefab 构造函数会在主机和客户端同时执行；只有主机端才允许挂载和访问权威 components，客户端必须提前 return。",
        "scripts/prefabs/你的物品.lua",
        """local inst = CreateEntity()
inst.entity:AddTransform()
inst.entity:AddNetwork()

-- 网络变量与标签写在这里（两端共用）
inst.entity:SetPristine()

if not TheWorld.ismastersim then
    return inst
end

-- 只有主机端才会走到这里
inst:AddComponent("health")""",
    ),
    _r(
        "THEPLAYER_NIL",
        "在专服或无本地玩家环境访问了 ThePlayer",
        20,
        "runtime",
        r"attempt to index global ['\"]ThePlayer['\"] \(a nil value\)",
        (),
        "专用服务器或世界初始化阶段根本没有“当前本地玩家”，代码却直接用了 ThePlayer。",
        "ThePlayer 只在带画面的客户端进入世界后才存在；专用服务器、洞穴分片、WorldGen 阶段它永远是 nil。",
        "modmain.lua",
        """if ThePlayer ~= nil then
    -- 只放客户端本地玩家相关的 UI / 视角逻辑
end""",
    ),
    _r(
        "THEWORLD_WRONG_CONTEXT",
        "在菜单/WorldGen/顶层加载阶段访问了 TheWorld",
        21,
        "runtime",
        r"attempt to index global ['\"]TheWorld['\"] \(a nil value\)",
        (),
        "这段代码在主菜单、创世阶段或 modmain 顶层就运行了，那时世界对象还没建出来。",
        "modmain.lua 顶层执行时 TheWorld 尚未创建；世界相关逻辑应放进 AddPrefabPostInit / AddSimPostInit / Prefab 函数内并判空。",
        "modmain.lua",
        """AddSimPostInit(function()
    if TheWorld ~= nil and TheWorld.ismastersim then
        -- 世界就绪后再执行
    end
end)""",
    ),
    _r(
        "MODINFO_SANDBOX",
        "modinfo.lua 中调用了沙箱禁止的函数",
        22,
        "hybrid",
        r"(?:modinfo\.lua|modinfo).{0,120}(?:attempt to call|sandbox|nil value)|attempt to call global ['\"](?:pairs|ipairs|require|tostring|tonumber|table|math|print)['\"]",
        (),
        "modinfo.lua 的运行环境超级精简，不能像普通 Lua 脚本那样随便调用 pairs/require/table。",
        "DST 用极简沙箱读取 modinfo.lua，连标准库都没有注入；里面只能写纯字面量配置和简单表。",
        "modinfo.lua",
        """name = "我的模组"
description = "模组说明"
author = "作者"
version = "1.0.0"
api_version = 10
dst_compatible = true""",
    ),
    _r(
        "MODINFO_FIELDS",
        "modinfo.lua 元数据缺失或客户端/服务端标记冲突",
        23,
        "hybrid",
        r"(?:api_version|dst_compatible|client_only_mod|all_clients_require_mod|server_only_mod).{0,80}(?:missing|invalid|conflict)|dst_compatible\s*=\s*false",
        (),
        "模组兼容声明没填全，或者“纯客户端”和“全端必装/纯服务端”开关互相打架了。",
        "缺少 api_version = 10 或 dst_compatible = true，或者同时把互斥的安装标记设成了 true。",
        "modinfo.lua",
        """api_version = 10
dst_compatible = true

-- 联机内容 Mod（新增物品/生物/网络变量）按下面三行配：
all_clients_require_mod = true
client_only_mod = false
server_only_mod = false""",
    ),
    _r(
        "NETVAR_AFTER_PRISTINE",
        "网络变量（net_*）写在了 SetPristine() 之后",
        25,
        "hybrid",
        r"net_(?:bool|tinybyte|smallbyte|byte|shortint|ushortint|int|uint|float|hash|string|entity|event).{0,80}(?:SetPristine|after pristine)",
        (),
        "实体结构已经封板发给客户端了，才想起补注册网络变量，客户端根本收不到。",
        "所有 Prefab 直挂的 net_* 必须在 inst.entity:SetPristine() 之前创建，才能完成实体结构注册。",
        "scripts/prefabs/你的物品.lua",
        """inst._enabled = net_bool(inst.GUID, "mymod_item.enabled", "mymod_item_enabled_dirty")
inst.entity:SetPristine()

if not TheWorld.ismastersim then
    return inst
end""",
    ),
    _r(
        "NETVAR_ORDER_MISMATCH",
        "客户端与服务端 net_* 网络变量声明顺序或数量不一致",
        26,
        "hybrid",
        r"(?:netvar|net variable|network variable).{0,100}(?:mismatch|order|count|deserialize|replicat)|(?:serialize|deserialize).{0,80}net",
        (),
        "客户端和服务器给网络变量排的座次表对不上，同步数据全串行了。",
        "Prefab 直挂的 net_* 必须在客户端和主机端以完全相同的顺序、名称和类型声明，禁止放进 ismastersim 分支里。",
        "scripts/prefabs/你的物品.lua",
        """-- 两端都必须按完全相同的顺序执行，禁止放进 if TheWorld.ismastersim：
inst._enabled = net_bool(inst.GUID, "mymod_item.enabled", "mymod_item_enabled_dirty")
inst._mode = net_tinybyte(inst.GUID, "mymod_item.mode", "mymod_item_mode_dirty")
inst.entity:SetPristine()""",
    ),
    _r(
        "SETPRISTINE_MISSING",
        "Prefab 缺少 SetPristine() 客主机边界",
        27,
        "hybrid",
        r"(?:SetPristine|pristine|replicat).{0,80}(?:missing|not called|deserialize|failed)",
        (),
        "实体还没告诉客户端“公共外观和网络字段已建好”，就一头扎进了服务器逻辑。",
        "带网络组件（AddNetwork）的 Prefab 必须先调用 inst.entity:SetPristine()，紧接着判断 if not TheWorld.ismastersim then return inst end。",
        "scripts/prefabs/你的物品.lua",
        """local inst = CreateEntity()
inst.entity:AddTransform()
inst.entity:AddAnimState()
inst.entity:AddNetwork()

inst.entity:SetPristine()
if not TheWorld.ismastersim then
    return inst
end""",
    ),
    _r(
        "DUPLICATE_PREFAB",
        "Prefab 或配方名与其他 Mod / 原版重名冲突",
        28,
        "runtime",
        r"(?:duplicate|already registered|already exists|overwriting).{0,80}(?:prefab|recipe)|(?:prefab|recipe).{0,80}(?:duplicate|already registered|already exists)",
        ("mod-conflict",),
        "两个 Mod 注册了同名的物品或配方，后加载的把先加载的顶掉了。",
        "Prefab 名、Recipe 名处于游戏全局命名空间，未加 Mod 专属前缀极易撞车。",
        "modmain.lua / scripts/prefabs/",
        """-- 统一加上专属 Mod 前缀（文件名、Prefab 名、配方名保持一致）：
PrefabFiles = { "mymod_my_item" }

-- scripts/prefabs/mymod_my_item.lua
return Prefab("mymod_my_item", fn, assets, prefabs)""",
    ),
    _r(
        "PREFABFILES_MISSING",
        "新 Prefab 忘记登记到 modmain.lua 的 PrefabFiles",
        29,
        "hybrid",
        r"(?:PrefabFiles|prefab).{0,80}(?:not found|missing|could not load|failed|not registered)",
        (),
        "scripts/prefabs/ 里写了新物品文件，但没在 modmain.lua 登记，游戏压根没加载它。",
        "DST 只加载 PrefabFiles 表里列出的文件名（对应 scripts/prefabs/<名字>.lua，不带 .lua 后缀）。",
        "modmain.lua",
        """PrefabFiles = {
    "my_item", -- 对应 scripts/prefabs/my_item.lua
}""",
    ),
    _r(
        "PREFAB_NAME_MISMATCH",
        "Prefab 文件名、注册名或 SpawnPrefab 名对不上",
        30,
        "hybrid",
        r"(?:could not find|unknown|missing|invalid).{0,40}prefab",
        (),
        "游戏想生成这个名字的实体，但实际注册出来的名字拼写或大小写不一样。",
        "modmain.lua 的 PrefabFiles 文件名、Prefab(\"名称\", ...) 第一个参数、SpawnPrefab(\"名称\") 三者必须逐字一致。",
        "scripts/prefabs/my_item.lua",
        """-- modmain.lua
PrefabFiles = { "my_item" }

-- scripts/prefabs/my_item.lua
return Prefab("my_item", fn, assets, prefabs)
-- 生成时：SpawnPrefab("my_item")""",
    ),
    _r(
        "MODULE_NOT_FOUND",
        "Lua 模块路径或 modimport / require 用法错误",
        31,
        "runtime",
        r"(?:module .{1,100} not found|cannot open .{1,160}\.lua|failed to load .{1,100}module)",
        (),
        "游戏按代码给的路径去找 Lua 文件，但根本没找到。",
        "常见原因是把 modimport('scripts/xxx.lua') 和 require('xxx') 的路径基准搞混，或者文件名大小写不一致。",
        "modmain.lua",
        """-- 方式 1：共享 Mod 环境执行辅助脚本（带 scripts/ 和 .lua）
modimport("scripts/myhooks.lua")

-- 方式 2：加载纯模块（文件位于 scripts/my_module.lua，不写 scripts/ 和 .lua）
local my_module = require("my_module")""",
    ),
    _r(
        "COOKBOOK_ATLAS_MISSING",
        "食谱书图标缺图或白块",
        32,
        "hybrid",
        r"(?:cookbook|recipe).{0,100}(?:atlas|icon|texture|tex).{0,80}(?:missing|not found|nil|white|failed)",
        ("white-icon",),
        "物品栏图标正常，但打开烹饪指南/食谱书时对应图标变白块或找不到图。",
        "食谱书单独读取 cookbook_atlas 和 cookbook_tex 字段，路径或 .tex 元素名不对就会显示白块。",
        "modmain.lua",
        """AddRecipe2(
    "my_food",
    { Ingredient("twigs", 2) },
    TECH.NONE,
    {
        cookbook_atlas = "images/inventoryimages/my_food.xml",
        cookbook_tex = "my_food.tex",
    }
)""",
    ),
    _r(
        "ATLAS_NOT_REGISTERED",
        "物品栏图标白块（未注册 RegisterInventoryItemAtlas）",
        33,
        "hybrid",
        r"(?:RegisterInventoryItemAtlas|GetInventoryItemAtlas|AtlasContains).{0,100}(?:nil|not found|missing|false|failed)",
        ("white-icon",),
        "游戏不知道去哪张图集找这个物品的格子图标，于是给你画了个纯白方块。",
        "必须在 modmain.lua 顶层提前调用 RegisterInventoryItemAtlas()，且图集和图片必须放入 Assets（失败结果会被引擎缓存）。",
        "modmain.lua",
        """Assets = {
    Asset("ATLAS", "images/inventoryimages/my_item.xml"),
    Asset("IMAGE", "images/inventoryimages/my_item.tex"),
}

-- 在 modmain.lua 顶层注册（注意：第二参数只写图集里的 Element 名，通常带 .tex）
RegisterInventoryItemAtlas("images/inventoryimages/my_item.xml", "my_item.tex")""",
    ),
    _r(
        "ATLAS_ELEMENT_NOT_FOUND",
        "XML 图集里找不到指定的 .tex 元素名",
        34,
        "hybrid",
        r"(?:atlas.{0,60}element|element.{0,60}not found|SetImage.{0,80}(?:failed|not found|missing))",
        ("white-icon",),
        "XML 图集文件确实存在，但里面根本没有代码要找的那个图片元素名。",
        "RegisterInventoryItemAtlas 第二参数、inst.components.inventoryitem:SetImageName() 必须和 XML 内 <Element name=\"...\"> 完全一致。",
        "images/inventoryimages/你的图集.xml",
        """<!-- 打开你的 .xml 核对 <Element name="..."> -->
<Atlas>
  <Texture filename="my_item.tex" />
  <Elements>
    <Element name="my_item.tex" u1="0.0" u2="1.0" v1="0.0" v2="1.0" />
  </Elements>
</Atlas>""",
    ),
    _r(
        "ASSET_FILE_MISSING",
        "资源文件（.tex/.xml/.zip/.scml）缺失或大小写不符",
        35,
        "hybrid",
        r"(?:failed|could not|unable)(?:\s+to)?\s+(?:load|open|find).{0,160}\.(?:tex|xml|zip|scml)|(?:asset|atlas|texture).{0,80}(?:missing|not found)",
        ("white-icon",),
        "代码声明的贴图、图集或动画包在磁盘上找不到，或者文件名大小写差了一点。",
        "Linux 专服和打包工具严格区分路径大小写；Asset() 里的路径必须与实际文件路径大小写一模一样。",
        "modmain.lua / 资源目录",
        """Assets = {
    Asset("ATLAS", "images/inventoryimages/my_item.xml"),
    Asset("IMAGE", "images/inventoryimages/my_item.tex"),
}
-- 请核对磁盘文件真实路径与大小写是否和上面字符串完全一致""",
    ),
    _r(
        "ADDRECIPE2_ARGUMENT",
        "AddRecipe2 配方参数类型或位置写错",
        36,
        "runtime",
        r"(?:AddRecipe2|Recipe2).{0,100}(?:bad argument|invalid|attempt|nil|error)|bad argument.{0,80}AddRecipe2",
        ("recipe-missing",),
        "新配方注册函数收到的材料表、科技树或配置表格式不对。",
        "DST 新版统一用 AddRecipe2(name, ingredients, tech, config, filters)，常见错误是把旧版 Recipe 参数顺序套上来或漏了花括号。",
        "modmain.lua",
        """AddRecipe2(
    "my_item",
    { Ingredient("twigs", 2) },
    TECH.NONE,
    {
        atlas = "images/inventoryimages/my_item.xml",
        image = "my_item.tex",
    },
    { "TOOLS" }
)""",
    ),
    _r(
        "TECH_OR_PROTOTYPER_INVALID",
        "配方科技（TECH）或制作站配置无效",
        37,
        "runtime",
        r"\b(?:TECH|prototyper)\b.{0,100}(?:nil|unknown|not found|invalid|missing)|attempt to index.{0,60}\bTECH\b",
        ("recipe-missing",),
        "配方写的科技等级或自定义制作站名称游戏不认识。",
        "TECH 常量在全局环境定义，拼错字段或使用未注册的制作站名会导致配方报错或游戏内完全不显示。",
        "modmain.lua",
        """-- 先用原版确定存在的 TECH 测试（如 TECH.NONE / TECH.SCIENCE_ONE）：
AddRecipe2(
    "my_item",
    { Ingredient("twigs", 2) },
    TECH.SCIENCE_ONE,
    {}
)""",
    ),
    _r(
        "RECIPE_INGREDIENT_OR_PRODUCT",
        "配方材料或产物 Prefab 名不存在",
        38,
        "runtime",
        r"(?:ingredient|recipe|product).{0,100}(?:unknown|not found|invalid|missing)|(?:AllRecipes|recipe).{0,50}nil",
        ("recipe-missing",),
        "配方里写的某个材料名字或产物名字，游戏根本查无此物。",
        "Ingredient(\"名称\", 数量) 和配方产物必须是已注册的有效 Prefab 名；自定义产物必须先列入 PrefabFiles。",
        "modmain.lua",
        """PrefabFiles = { "my_item" }

AddRecipe2(
    "my_item",
    { Ingredient("twigs", 2), Ingredient("flint", 1) },
    TECH.NONE,
    {}
)""",
    ),
    _r(
        "RECIPE_SERVER_ONLY",
        "只在主机端注册了配方（客户端看不见制作栏）",
        39,
        "hybrid",
        r"(?:AddRecipe2.{0,80}(?:ismastersim|server only|client only)|recipe.{0,80}not registered on client)",
        ("recipe-missing",),
        "主机上注册了配方，但玩家客户端没注册，客户端制作栏里根本找不到这件物品。",
        "AddRecipe2 必须在 modmain.lua 顶层执行（让客户端与服务端共同加载），不能包在 TheWorld.ismastersim 判断里。",
        "modmain.lua",
        """-- 直接放在 modmain.lua 顶层执行，不要放进 ismastersim 分支：
AddRecipe2("my_item", { Ingredient("twigs", 2) }, TECH.NONE, {})""",
    ),
    _r(
        "MOD_NOT_ALL_CLIENTS",
        "联机内容 Mod 未配置全端同步（all_clients_require_mod）",
        40,
        "hybrid",
        r"(?:mod.{0,80}(?:mismatch|not installed|missing|version mismatch)|all_clients_require_mod.{0,40}(?:false|mismatch|required|conflict)|failed to download mods)",
        ("join-failure",),
        "房主和客机加载的 Mod 内容不一致，或者玩家进房时无法自动同步下载该 Mod。",
        "包含自定义 Prefab、动画、配方或 net_* 的联机 Mod 必须在 modinfo.lua 中设置 all_clients_require_mod = true。",
        "modinfo.lua",
        """all_clients_require_mod = true
client_only_mod = false
server_only_mod = false""",
    ),
    _r(
        "MOD_CONFLICT",
        "多个 Mod 之间发生资源劫持或 Hook 冲突",
        41,
        "hybrid",
        r"(?:mod.{0,60}conflict|incompatible mod|memoizedFilePaths|already hooked|clobber)",
        ("mod-conflict",),
        "两个 Mod 同时改了同一个原版函数或覆盖了同名资产，导致功能失灵或掉原版贴图。",
        "强行覆盖原版函数/全局路径缓存（如粗暴改写 memoizedFilePaths 或不调用旧函数）会截断其他 Mod 的逻辑。",
        "modmain.lua",
        """-- Hook 原版组件方法时务必保存并调用 old_fn，避免直接覆盖：
AddComponentPostInit("combat", function(self)
    local old_DoAttack = self.DoAttack
    self.DoAttack = function(self, target, ...)
        -- 你的前置逻辑
        return old_DoAttack(self, target, ...)
    end
end)""",
    ),
    _r(
        "CAVES_SHARD_CONFIG",
        "洞穴（Caves）分片未启用或联机配置对不上",
        42,
        "hybrid",
        r"(?:shard.{0,80}(?:not enabled|not configured|failed|not found)|(?:Master|Caves).{0,80}(?:failed to start|not configured|lost connection)|Failed to connect to master|Your Server Will Not Start)",
        ("caves", "join-failure"),
        "地面（Master）和洞穴（Caves）服务器没配成一对，或者分片总开关没打开导致起服/进洞失败。",
        "cluster.ini 必须开启 shard_enabled = true，Master/server.ini 设 is_master = true，Caves/server.ini 设 is_master = false 并配对相同 cluster_key 和有效 server_token。",
        "Cluster_*/cluster.ini 与 Master/Caves server.ini",
        """; cluster.ini
[SHARD]
shard_enabled = true
bind_ip = 127.0.0.1
master_ip = 127.0.0.1
master_port = 10888
cluster_key = my_secret_key

; Master/server.ini -> is_master = true
; Caves/server.ini  -> is_master = false""",
    ),
    _r(
        "MOD_RPC_INVALID",
        "ModRPC 通道注册或发包参数错误",
        43,
        "runtime",
        r"(?:ModRPC|AddModRPCHandler|SendModRPCTo|GetModRPCHandler|Invalid RPC).{0,100}(?:nil|invalid|missing|not found|error|bad argument)",
        ("join-failure",),
        "客户端和服务端之间发通信指令时，找不到对应的 RPC 接口或传参不对。",
        "AddModRPCHandler 的命名空间（namespace）和接口名必须两端一致且在 modmain.lua 顶层注册，并且不能直接传不可序列化的 Lua 表/实体错误参数。",
        "modmain.lua",
        """-- modmain.lua 顶层（客户端与服务端都会执行）：
AddModRPCHandler("MyModNamespace", "DoAction", function(player, count)
    if player == nil or type(count) ~= "number" then
        return
    end
    -- 在服务端校验后执行逻辑
end)""",
    ),
    _r(
        "PERSISTENCE_LOAD_ERROR",
        "读档 / OnLoad / LoadPostPass 时字段为空导致崩服",
        44,
        "runtime",
        r"(?:OnLoad|LoadPostPass|SetPersistData).{0,100}(?:nil value|attempt to index|bad argument)|attempt to index (?:local|upvalue) ['\"]data['\"] \(a nil value\)",
        (),
        "新建档没事，一读老存档就崩服，因为老存档里没有 Mod 新加的保存字段。",
        "OnLoad(inst, data) 在全新生成或旧存档加载时 data 或 data.xxx 可能为 nil，必须加判空兼容迁移。",
        "scripts/prefabs/你的物品.lua",
        """local function OnLoad(inst, data)
    if data ~= nil and data.my_count ~= nil then
        inst._my_count = data.my_count
    end
end""",
    ),
    _r(
        "COMPONENT_METHOD_MISSING",
        "调用了组件或 Replica 上不存在的方法",
        45,
        "runtime",
        r"attempt to call method ['\"]?([A-Za-z_]\w*)['\"]? \(a nil value\)|(?:component|replica).{0,80}method.{0,80}(?:not found|missing)",
        (),
        "代码让组件去干一件事，但这个组件根本没有这个方法（可能是拼错名字，或把客户端 Replica 当服务端组件用）。",
        "服务器端 component 与客户端 replica 方法名并不完全一致；请用 scripts/dst_graph.py 或 scripts/dst_lint.py 核对真实方法名。",
        "scripts/prefabs/你的物品.lua",
        """local health = inst.components.health
if health ~= nil then
    health:DoDelta(-1)
end
-- 若在客户端，只能访问 inst.replica.health 的客户端只读方法""",
    ),
    _r(
        "NIL_FIELD_ACCESS",
        "访问了空值（nil）对象的属性或字段",
        70,
        "runtime",
        r"attempt to index (?:field|local|upvalue) ['\"]?([A-Za-z_]\w*)['\"]? \(a nil value\)",
        (),
        "代码以为这个变量一定有值，但真跑起来的时候它是空的（nil）。",
        "回调函数触发时机、实体已被销毁（IsValid() 为 false）、客户端缺组件或旧存档字段缺失都会导致对象为 nil；访问前需判空。",
        "出错位置所在 .lua 文件",
        """local target_comp = inst.components.inventory
if target_comp ~= nil then
    -- 确认非 nil 后再读取字段或调用方法
end""",
        suppress_if_matched=(
            "COMPONENTS_NIL",
            "THEPLAYER_NIL",
            "THEWORLD_WRONG_CONTEXT",
            "TECH_OR_PROTOTYPER_INVALID",
            "PERSISTENCE_LOAD_ERROR",
        ),
    ),
    _r(
        "LUA_SYNTAX",
        "Lua 语法错误（括号、引号或 end 未闭合）",
        80,
        "hybrid",
        r"(?:syntax error|unexpected symbol|unfinished string|'<eof>'|<eof>|expected.{0,30}end)",
        (),
        "Lua 代码写漏了引号、括号或者少了一个 end，游戏还没启动就解析失败了。",
        "日志报出的行号是编译器发现语法卡壳的位置（缺的 end 有时在上面几行）；修完这一处就能消除后续连锁报错。",
        "报错指出的 .lua 文件",
        """-- 检查成对出现的 function/if/for 与 end，以及成对括号/引号：
if enabled then
    print("ready")
end""",
        suppress_if_matched=("UTF8_BOM",),
    ),
)


# ---------------------------------------------------------------------------
# Matching & Diagnosis Pipeline
# ---------------------------------------------------------------------------


def _scan_non_lua_log_signals(log_text: LogText) -> list[tuple[int, str]]:
    """Collect candidate log lines when no Lua traceback exists."""
    hits: list[tuple[int, str]] = []
    for idx, line in enumerate(log_text.lines, start=1):
        clean = _strip_log_prefix(line).strip()
        if clean:
            hits.append((idx, clean))
    return hits


def _resolve_repair_file(default_file: str, first_error: LuaError | None) -> str:
    if first_error is None:
        return default_file
    if first_error.mod_location is not None and (
        "你的" in default_file or "出错" in default_file
    ):
        return first_error.mod_location.file
    if first_error.error_location is not None and (
        "你的" in default_file or "出错" in default_file
    ):
        return first_error.error_location.file
    return default_file


def _diagnose_from_runtime(
    first_error: LuaError | None,
    log_text: LogText | None,
    mod_evidence: ModEvidence | None,
) -> list[Diagnosis]:
    diagnoses: list[Diagnosis] = []
    matched_ids: set[str] = set()

    ordered_rules = sorted(RULES, key=lambda r: r.priority)

    if first_error is not None:
        haystack = "\n".join(
            part
            for part in (
                first_error.raw_headline,
                first_error.headline,
                first_error.raw_excerpt,
            )
            if part
        )
        for rule in ordered_rules:
            if rule.pattern is None:
                continue
            if any(sup in matched_ids for sup in rule.suppress_if_matched):
                continue
            m = rule.pattern.search(haystack)
            if not m:
                continue

            ev_list = [f"日志首错第 {first_error.log_line_start} 行命中特征: {m.group(0)[:120]}"]
            if first_error.mod_location is not None:
                confidence = "high"
                ev_list.append(
                    f"定位到 Mod 源码: {first_error.mod_location.file}:{first_error.mod_location.line}"
                )
            elif first_error.error_location is not None:
                confidence = "medium"
                ev_list.append(
                    f"暂仅定位到引擎/外部位置: {first_error.error_location.file}:{first_error.error_location.line}（栈内未发现 mods/ 帧）"
                )
            else:
                confidence = "medium"

            if rule.needs_bom_or_line1_for_high:
                line_num = (
                    first_error.mod_location.line
                    if first_error.mod_location
                    else (first_error.error_location.line if first_error.error_location else None)
                )
                has_static_bom = bool(mod_evidence and mod_evidence.bom_files)
                if not has_static_bom and line_num not in (None, 1):
                    confidence = "medium"
                    ev_list.append("错误未发生在第 1 行且尚未通过 --mod-dir 核验首字节 BOM")
                elif has_static_bom:
                    ev_list.append(f"静态核验确认 BOM 文件: {', '.join(mod_evidence.bom_files)}")

            if mod_evidence is not None:
                static_hits = [f for f in mod_evidence.findings if f.rule_id == rule.rule_id]
                for sf in static_hits[:3]:
                    ev_list.append(f"静态佐证: {sf.detail}")
                if static_hits:
                    confidence = "high"

            matched_ids.add(rule.rule_id)
            diagnoses.append(
                Diagnosis(
                    rule_id=rule.rule_id,
                    title=rule.title,
                    confidence=confidence,
                    plain_cause=rule.plain_cause,
                    root_cause=rule.root_cause,
                    repair_file=_resolve_repair_file(rule.repair_file, first_error),
                    repair_template=rule.repair_template,
                    evidence=ev_list,
                    priority=rule.priority,
                )
            )
    elif log_text is not None:
        clean_lines = [_strip_log_prefix(ln).strip() for ln in log_text.lines]
        if log_text.decoding_warning:
            clean_lines.insert(0, f"invalid utf-8: {log_text.decoding_warning}")
        clean_blob = "\n".join(clean_lines)
        for rule in ordered_rules:
            if rule.pattern is None or rule.rule_id in matched_ids:
                continue
            if any(sup in matched_ids for sup in rule.suppress_if_matched):
                continue
            m = rule.pattern.search(clean_blob)
            if not m:
                continue
            lineno = clean_blob[: m.start()].count("\n") + 1
            sig = clean_lines[lineno - 1]
            matched_ids.add(rule.rule_id)
            diagnoses.append(
                Diagnosis(
                    rule_id=rule.rule_id,
                    title=rule.title,
                    confidence="medium",
                    plain_cause=rule.plain_cause,
                    root_cause=rule.root_cause,
                    repair_file=rule.repair_file,
                    repair_template=rule.repair_template,
                    evidence=[f"日志第 {lineno} 行非 Lua 异常信号: {sig[:140]}"],
                    priority=rule.priority,
                )
            )

    return diagnoses


def _diagnoses_from_static_and_symptoms(
    mod_evidence: ModEvidence | None,
    symptoms: Sequence[str],
    already_matched: set[str],
) -> list[Diagnosis]:
    rule_map = {r.rule_id: r for r in RULES}
    results: list[Diagnosis] = []
    local_matched = set(already_matched)

    if mod_evidence is not None and mod_evidence.valid:
        grouped: dict[str, list[ModFinding]] = {}
        for f in mod_evidence.findings:
            grouped.setdefault(f.rule_id, []).append(f)

        for rule_id, flist in grouped.items():
            if rule_id in local_matched:
                continue
            rule = rule_map.get(rule_id)
            if rule is None:
                continue
            local_matched.add(rule_id)
            best_conf = (
                "high"
                if any(x.confidence == "high" for x in flist)
                else "medium"
            )
            results.append(
                Diagnosis(
                    rule_id=rule.rule_id,
                    title=rule.title,
                    confidence=best_conf,
                    plain_cause=rule.plain_cause,
                    root_cause=rule.root_cause,
                    repair_file=flist[0].file or rule.repair_file,
                    repair_template=rule.repair_template,
                    evidence=[f"Mod 静态核查: {x.detail}" for x in flist[:4]],
                    priority=rule.priority,
                )
            )

    norm_symptoms = [SYMPTOM_ALIASES.get(s.lower().strip(), s.lower().strip()) for s in symptoms]
    if norm_symptoms:
        for rule in sorted(RULES, key=lambda r: r.priority):
            if rule.rule_id in local_matched:
                continue
            if not any(sym in rule.symptoms for sym in norm_symptoms):
                continue
            local_matched.add(rule.rule_id)
            ev_notes = [
                f"按症状 '{', '.join(s for s in norm_symptoms if s in rule.symptoms)}' 匹配疑似规则；"
                "建议补充 --log 或 --mod-dir 进一步实证"
            ]
            results.append(
                Diagnosis(
                    rule_id=rule.rule_id,
                    title=rule.title,
                    confidence="low",
                    plain_cause=rule.plain_cause,
                    root_cause=rule.root_cause,
                    repair_file=rule.repair_file,
                    repair_template=rule.repair_template,
                    evidence=ev_notes,
                    priority=rule.priority,
                )
            )

    results.sort(key=lambda d: d.priority)
    return results


# ---------------------------------------------------------------------------
# Report Building & Card Formatting
# ---------------------------------------------------------------------------


def _serialize_location(loc: SourceLocation | None, *, include_mod_fields: bool) -> dict[str, Any] | None:
    if loc is None:
        return None
    data: dict[str, Any] = {"file": loc.file, "line": loc.line}
    if include_mod_fields:
        if loc.raw_file is not None:
            data["raw_file"] = loc.raw_file
        if loc.mod_id is not None:
            data["mod_id"] = loc.mod_id
    return data


def _serialize_diagnosis(diag: Diagnosis) -> dict[str, Any]:
    return {
        "rule_id": diag.rule_id,
        "title": diag.title,
        "confidence": diag.confidence,
        "plain_cause": diag.plain_cause,
        "root_cause": diag.root_cause,
        "repair_file": diag.repair_file,
        "repair_template": diag.repair_template,
        "evidence": diag.evidence,
    }


def analyze(
    *,
    logs: Sequence[str] = (),
    client_logs: Sequence[str] = (),
    server_logs: Sequence[str] = (),
    inline_text: str | None = None,
    klei_dir: str | os.PathLike[str] | None = None,
    source_mode: str | None = None,
    mod_dir: str | os.PathLike[str] | None = None,
    symptoms: Sequence[str] = (),
) -> dict[str, Any]:
    """Run full read-only log + optional Mod static + symptom diagnosis."""
    sources, notes = discover_log_sources(
        logs=logs,
        client_logs=client_logs,
        server_logs=server_logs,
        inline_text=inline_text,
        klei_dir=klei_dir,
        source_mode=source_mode,
    )

    errors: list[str] = []
    mod_evidence: ModEvidence | None = None
    if mod_dir is not None:
        mod_evidence = collect_mod_evidence(mod_dir)
        if not mod_evidence.valid and mod_evidence.error:
            errors.append(mod_evidence.error)

    for src in sources:
        if not src.readable and src.error:
            errors.append(src.error)

    analyses: list[dict[str, Any]] = []
    matched_rule_ids_overall: set[str] = set()
    any_lua_error = False

    for src in sources:
        if not src.readable:
            continue
        try:
            log_text = read_log(src)
        except OSError as exc:
            errors.append(f"Failed to read '{src.path}': {exc}")
            continue

        events = parse_error_events(log_text)
        first_err, follow_ups = extract_first_lua_error(events)
        if first_err is not None:
            any_lua_error = True
            # Enrich snippet if mod_dir was given
            if mod_evidence is not None and mod_evidence.valid and first_err.mod_location:
                target_rel = first_err.mod_location.file.replace("\\", "/")
                target_path = Path(mod_evidence.mod_dir) / target_rel
                if target_path.is_file() and target_rel not in mod_evidence.snippets:
                    try:
                        txt = target_path.read_text(encoding="utf-8", errors="replace")
                        mod_evidence.snippets[target_rel] = _extract_snippet(
                            txt, first_err.mod_location.line
                        )
                    except OSError:
                        pass

        diags = _diagnose_from_runtime(first_err, log_text, mod_evidence)
        for d in diags:
            matched_rule_ids_overall.add(d.rule_id)

        first_err_dict: dict[str, Any] | None = None
        if first_err is not None:
            first_err_dict = {
                "headline": first_err.headline,
                "raw_headline": first_err.raw_headline,
                "log_line_start": first_err.log_line_start,
                "log_line_end": first_err.log_line_end,
                "error_location": _serialize_location(
                    first_err.error_location, include_mod_fields=False
                ),
                "mod_location": _serialize_location(
                    first_err.mod_location, include_mod_fields=True
                ),
                "has_mod_frame": first_err.has_mod_frame,
                "stack_trace": first_err.stack_trace,
                "raw_excerpt": first_err.raw_excerpt,
            }

        follow_up_dicts = [
            {
                "headline": ev.headline,
                "log_line_start": ev.line_start,
                "error_location": _serialize_location(ev.error_location, include_mod_fields=False),
                "mod_location": _serialize_location(ev.mod_location, include_mod_fields=True),
            }
            for ev in follow_ups
        ]

        analyses.append(
            {
                "source_kind": src.kind,
                "source_path": src.path,
                "decoding_warning": log_text.decoding_warning,
                "first_error": first_err_dict,
                "diagnoses": [_serialize_diagnosis(d) for d in diags],
                "follow_up_errors": follow_up_dicts,
            }
        )

    # Extra static / symptom diagnoses not yet surfaced from log runtime errors
    if (mod_evidence is not None and mod_evidence.valid) or symptoms:
        extra_diags = _diagnoses_from_static_and_symptoms(
            mod_evidence,
            symptoms,
            matched_rule_ids_overall,
        )
        if extra_diags:
            if len(analyses) == 1 and not analyses[0]["diagnoses"] and analyses[0]["first_error"] is None:
                analyses[0]["diagnoses"] = [_serialize_diagnosis(d) for d in extra_diags]
            else:
                analyses.append(
                    {
                        "source_kind": "mod_static" if (mod_evidence and mod_evidence.valid) else "symptom",
                        "source_path": mod_evidence.mod_dir if mod_evidence else "<symptom>",
                        "decoding_warning": None,
                        "first_error": None,
                        "diagnoses": [_serialize_diagnosis(d) for d in extra_diags],
                        "follow_up_errors": [],
                    }
                )

    if not sources and mod_evidence is None and not symptoms and not errors:
        errors.append(
            "未发现任何 DST 日志文件。可通过 --log <路径>、--klei-dir <目录> 或 --text \"<报错片段>\" 指定输入。"
        )
        if notes:
            errors.extend(notes[:5])

    total_diagnoses = sum(len(a["diagnoses"]) for a in analyses)

    if errors:
        ok = False
        status = "error"
    elif total_diagnoses > 0:
        ok = True
        status = "diagnosed"
    elif any_lua_error:
        ok = True
        status = "unknown"
    else:
        ok = True
        status = "clean"

    return {
        "schema_version": SCHEMA_VERSION,
        "tool": "dst_doctor",
        "ok": ok,
        "status": status,
        "rule_count": len(RULES),
        "sources": [
            {
                "kind": s.kind,
                "path": s.path,
                "discovered_by": s.discovered_by,
                "selection_reason": s.selection_reason,
                "modified_utc": s.modified_utc,
                "size_bytes": s.size_bytes,
                "readable": s.readable,
                "error": s.error,
            }
            for s in sources
        ],
        "analyses": analyses,
        "mod_evidence": asdict(mod_evidence) if mod_evidence is not None else None,
        "discovery_notes": notes,
        "errors": errors,
    }


def format_cards(
    report: dict[str, Any],
    *,
    max_cards: int = 5,
    full_stack: bool = False,
) -> str:
    """Format diagnostic report as beginner-friendly Chinese cards."""
    lines: list[str] = []
    status = report["status"]

    if status == "error":
        lines.append("【诊断无法完成】读取输入或参数出错：")
        for err in report.get("errors", []):
            lines.append(f"- {err}")
        return "\n".join(lines)

    if status == "clean":
        sources = report.get("sources", [])
        lines.append("【体检通过】未在日志或检查范围内发现 Lua 报错或已知故障特征。")
        for s in sources:
            lines.append(f"- 已检查 ({s['kind']}): {s['path']}")
        return "\n".join(lines)

    cards_emitted = 0
    limit = max_cards if max_cards > 0 else 9999

    for analysis in report.get("analyses", []):
        if cards_emitted >= limit:
            break
        src_name = Path(analysis["source_path"]).name if analysis["source_path"] not in ("<inline-text>", "<symptom>") else analysis["source_path"]
        first_err = analysis.get("first_error")
        diags = analysis.get("diagnoses", [])
        follow_ups = analysis.get("follow_up_errors", [])

        if first_err is not None and not diags:
            cards_emitted += 1
            if cards_emitted > limit:
                break
            err_loc = first_err.get("error_location")
            mod_loc = first_err.get("mod_location")
            lines.append("【最先修的错误】UNKNOWN_LUA_ERROR（置信度：低｜暂未匹配内置规则）")
            lines.append(f"日志位置：{src_name} 第 {first_err['log_line_start']} 行")
            if mod_loc:
                lines.append(f"Mod 位置：{mod_loc['file']}:{mod_loc['line']}")
            elif err_loc:
                lines.append(f"报错位置：{err_loc['file']}:{err_loc['line']}（栈中未出现 mods/ 帧，尚未定位到具体 Mod）")
            lines.append("")
            lines.append("原始报错：")
            lines.append(first_err["headline"])
            stack = first_err.get("stack_trace", [])
            if stack:
                shown = stack if full_stack else stack[:6]
                lines.append("")
                lines.append("调用栈摘要：")
                lines.extend(f"  {frame}" for frame in shown)
                if not full_stack and len(stack) > 6:
                    lines.append(f"  ...（共 {len(stack)} 帧，加 --full-stack 查看完整堆栈）")
            lines.append("-" * 60)
            continue

        for idx, diag in enumerate(diags):
            cards_emitted += 1
            if cards_emitted > limit:
                break
            tag = "【最先修的错误】" if (idx == 0 and cards_emitted == 1) else "【补充诊断】"
            conf_cn = CONFIDENCE_LABELS.get(diag["confidence"], diag["confidence"])
            lines.append(f"{tag}{diag['rule_id']} - {diag['title']}（置信度：{conf_cn}）")
            if first_err is not None and idx == 0:
                lines.append(f"日志位置：{src_name} 第 {first_err['log_line_start']} 行")
                mod_loc = first_err.get("mod_location")
                err_loc = first_err.get("error_location")
                if mod_loc:
                    lines.append(f"Mod 位置：{mod_loc['file']}:{mod_loc['line']}")
                elif err_loc:
                    lines.append(f"报错位置：{err_loc['file']}:{err_loc['line']}（暂未在栈内直接看到 mods/ 帧）")
            else:
                lines.append(f"涉及文件：{diag['repair_file']}")

            lines.append("")
            lines.append("你看到的是：")
            lines.append(diag["plain_cause"])
            lines.append("")
            lines.append("为什么会这样：")
            lines.append(diag["root_cause"])
            if diag.get("evidence"):
                lines.append("")
                lines.append("诊断依据：")
                for ev in diag["evidence"]:
                    lines.append(f"- {ev}")
            lines.append("")
            lines.append("照着改：")
            lines.append(diag["repair_template"])

            if first_err is not None and idx == 0 and first_err.get("stack_trace"):
                stack = first_err["stack_trace"]
                shown = stack if full_stack else stack[:6]
                lines.append("")
                lines.append("调用栈：")
                lines.extend(f"  {frame}" for frame in shown)
                if not full_stack and len(stack) > 6:
                    lines.append(f"  ...（共 {len(stack)} 帧，加 --full-stack 查看完整堆栈）")

            lines.append("")
            lines.append("修完后：")
            lines.append("先只修第一条根错误，再重新进图或运行 python scripts/dst_lint.py <MOD_DIR> --json 验证。")
            if follow_ups and idx == 0:
                lines.append(f"（已自动跳过后续 {len(follow_ups)} 条连锁报错，请先修完第一条再复测）")
            lines.append("-" * 60)

    return "\n".join(lines).rstrip("-\n ")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="DST Mod log doctor: locate the first real Lua error and provide beginner-friendly Chinese fix recipes."
    )
    parser.add_argument(
        "logs",
        nargs="*",
        help="Optional explicit log file path(s) (drag-and-drop supported).",
    )
    parser.add_argument(
        "--log",
        dest="extra_logs",
        action="append",
        default=[],
        help="Explicit log file path (repeatable).",
    )
    parser.add_argument(
        "--client-log",
        dest="client_logs",
        action="append",
        default=[],
        help="Explicit client_log.txt path (repeatable).",
    )
    parser.add_argument(
        "--server-log",
        dest="server_logs",
        action="append",
        default=[],
        help="Explicit server_log.txt path (repeatable).",
    )
    parser.add_argument(
        "--text",
        help="Diagnose a pasted error snippet directly (use '-' to read from stdin).",
    )
    parser.add_argument(
        "--klei-dir",
        help="Explicit Klei / DoNotStarveTogether userdata root directory.",
    )
    parser.add_argument(
        "--source",
        choices=("auto", "client", "server", "all"),
        default=None,
        help="Log auto-discovery mode (default: auto when no explicit log/text is given).",
    )
    parser.add_argument(
        "--mod-dir",
        help="Optional read-only Mod directory for cross-checking PrefabFiles, modinfo.lua, Atlas, SetPristine, and BOM.",
    )
    parser.add_argument(
        "--symptom",
        action="append",
        default=[],
        help="Diagnose symptom without a Lua traceback (e.g. white-icon, recipe-missing, caves, join-failure, mod-conflict).",
    )
    parser.add_argument(
        "--format",
        choices=("cards", "text", "json"),
        default="cards",
        help="Output format (default: cards).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Shortcut for --format json.",
    )
    parser.add_argument(
        "--max-cards",
        type=int,
        default=5,
        help="Maximum diagnostic cards to print in text/cards mode (default: 5).",
    )
    parser.add_argument(
        "--full-stack",
        action="store_true",
        help="Print full stack traceback in cards output.",
    )
    parser.add_argument(
        "--no-color",
        action="store_true",
        help="Disable ANSI color output (accepted for CLI compatibility).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    inline_text = args.text
    if inline_text == "-":
        inline_text = sys.stdin.read()

    raw_symptoms: list[str] = []
    for item in args.symptom:
        for part in item.split(","):
            p = part.strip()
            if p:
                raw_symptoms.append(p)

    all_logs = [*args.logs, *args.extra_logs]
    report = analyze(
        logs=all_logs,
        client_logs=args.client_logs,
        server_logs=args.server_logs,
        inline_text=inline_text,
        klei_dir=args.klei_dir,
        source_mode=args.source,
        mod_dir=args.mod_dir,
        symptoms=raw_symptoms,
    )

    use_json = args.json or args.format == "json"
    if use_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(
            format_cards(
                report,
                max_cards=args.max_cards,
                full_stack=args.full_stack,
            )
        )

    status = report["status"]
    if status == "clean":
        return 0
    if status == "error":
        return 2
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
