"""Deterministic machine response envelopes and bounded run evidence storage."""
from __future__ import annotations

import errno
import hashlib
import json
import os
from pathlib import Path
import random
import re
import socket
import tempfile
import threading
import time
import uuid
from typing import Any, Iterable, Sequence


def _excluded_path_part(part: str) -> bool:
    return part in {".dst_studio_runs", ".git", "__pycache__"} or part.startswith(".tmp")


def compute_workspace_revision(mod_dir: str | Path) -> str:
    """Hash sorted workspace paths and their raw bytes, excluding generated state."""
    root = Path(mod_dir)
    digest = hashlib.sha256()
    files: list[tuple[str, Path]] = []
    for current, dirs, names in os.walk(root):
        dirs[:] = sorted(name for name in dirs if not _excluded_path_part(name))
        current_path = Path(current)
        for name in names:
            path = current_path / name
            rel = path.relative_to(root).as_posix()
            if any(_excluded_path_part(part) for part in Path(rel).parts):
                continue
            if path.is_file():
                files.append((rel, path))
    for rel, path in sorted(files, key=lambda item: item[0]):
        digest.update(rel.encode("utf-8"))
        digest.update(b"\0")
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    return "sha256:" + digest.hexdigest()


def _valid_id(value: str, label: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", value):
        raise ValueError(f"{label} must contain only letters, digits, '_' or '-' and be 1..160 characters")
    return value


_THREAD_LOCKS: dict[str, threading.Lock] = {}
_THREAD_LOCKS_GUARD = threading.Lock()


class FileMutex:
    """A small cross-process lock backed by a one-byte lock file."""

    def __init__(self, lock_path: str | Path, timeout_s: float = 10.0) -> None:
        self.lock_path = Path(lock_path)
        self.timeout_s = max(0.0, float(timeout_s))
        self._handle: Any = None
        self._thread_lock: threading.Lock | None = None
        self._windows = os.name == "nt"

    def __enter__(self) -> "FileMutex":
        deadline = time.monotonic() + self.timeout_s
        key = str(self.lock_path.resolve())
        with _THREAD_LOCKS_GUARD:
            self._thread_lock = _THREAD_LOCKS.setdefault(key, threading.Lock())
        if not self._thread_lock.acquire(timeout=max(0.0, deadline - time.monotonic())):
            raise TimeoutError(f"timed out acquiring lock: {self.lock_path}")
        try:
            self.lock_path.parent.mkdir(parents=True, exist_ok=True)
            self._handle = self.lock_path.open("a+b")
            self._handle.seek(0, os.SEEK_END)
            if self._handle.tell() == 0:
                self._handle.write(b"\0")
                self._handle.flush()
            while True:
                try:
                    self._handle.seek(0)
                    if self._windows:
                        import msvcrt
                        msvcrt.locking(self._handle.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(self._handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return self
                except OSError as exc:
                    if exc.errno not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                        raise
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError(f"timed out acquiring lock: {self.lock_path}") from None
                    time.sleep(min(0.02, remaining))
        except BaseException:
            if self._handle is not None:
                self._handle.close()
                self._handle = None
            self._thread_lock.release()
            raise

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        try:
            if self._handle is not None:
                self._handle.seek(0)
                if self._windows:
                    import msvcrt
                    msvcrt.locking(self._handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self._handle.fileno(), fcntl.LOCK_UN)
        finally:
            if self._handle is not None:
                self._handle.close()
                self._handle = None
            if self._thread_lock is not None:
                self._thread_lock.release()
                self._thread_lock = None


class RunStore:
    """Filesystem-backed run artifacts, evidence, idempotency records, and cache."""

    def __init__(self, mod_dir: str | Path, runs_root: str | Path | None = None) -> None:
        self.mod_dir = Path(mod_dir)
        self.runs_root = Path(runs_root) if runs_root is not None else self.mod_dir / ".dst_studio_runs"

    @staticmethod
    def create_run_id() -> str:
        return "run_" + time.strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]

    def _run_dir(self, run_id: str) -> Path:
        return self.runs_root / _valid_id(run_id, "run_id")

    @staticmethod
    def _atomic_json(path: Path, value: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
        tmp_name: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                "w", encoding="utf-8", newline="\n", prefix=f".{path.name}.",
                dir=str(path.parent), delete=False,
            ) as handle:
                tmp_name = handle.name
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, path)
        except BaseException:
            if tmp_name is not None:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
            raise

    def save_evidence(self, run_id: str, evidence_id: str, content: str | dict[str, Any]) -> str:
        evidence_id = _valid_id(evidence_id, "evidence_id")
        is_json = isinstance(content, dict)
        if not is_json and not isinstance(content, str):
            raise TypeError("evidence content must be str or dict")
        path = self._run_dir(run_id) / "evidence" / (evidence_id + (".json" if is_json else ".txt"))
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(content, ensure_ascii=False, sort_keys=True, indent=2) + "\n" if is_json else content
        fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
                handle.write(text)
            os.replace(tmp_name, path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        return str(path)

    def read_evidence(
        self, run_id: str, evidence_id: str, *, offset: int = 0, max_chars: int = 2400
    ) -> dict[str, Any]:
        evidence_id = _valid_id(evidence_id, "evidence_id")
        result: dict[str, Any] = {
            "ok": False, "run_id": run_id, "evidence_id": evidence_id,
            "content": "", "truncated": False, "total_chars": 0,
        }
        path = self._run_dir(run_id) / "evidence" / (evidence_id + ".txt")
        if not path.is_file():
            json_path = path.with_suffix(".json")
            if json_path.is_file():
                path = json_path
            else:
                return result
        start = max(0, int(offset))
        limit = min(max(0, int(max_chars)), 10000)
        pieces: list[str] = []
        total = 0
        with path.open("r", encoding="utf-8", errors="replace", newline="") as handle:
            while True:
                chunk = handle.read(8192)
                if not chunk:
                    break
                chunk_end = total + len(chunk)
                requested_end = start + limit
                if limit and chunk_end > start and total < requested_end:
                    left = max(0, start - total)
                    right = min(len(chunk), requested_end - total)
                    pieces.append(chunk[left:right])
                total = chunk_end
        result.update(
            ok=True,
            content="".join(pieces),
            truncated=(start > 0 or start + limit < total),
            total_chars=total,
        )
        return result

    def save_envelope(self, run_id: str, envelope: dict[str, Any]) -> Path:
        if not isinstance(envelope, dict):
            raise TypeError("envelope must be a dict")
        path = self._run_dir(run_id) / "envelope.json"
        self._atomic_json(path, envelope)
        return path

    def save_telemetry(self, run_id: str, telemetry: dict[str, Any]) -> Path:
        if not isinstance(telemetry, dict):
            raise TypeError("telemetry must be a dict")
        raw_bytes = int(telemetry.get("raw_log_bytes", 0))
        envelope_bytes = int(telemetry.get("envelope_bytes", 0))
        wall = telemetry.get("wall_time_ms", {})
        wall = wall if isinstance(wall, dict) else {}
        per_slot = telemetry.get("per_slot_prompt_bytes", {})
        value = {
            "raw_log_bytes": raw_bytes,
            "envelope_bytes": envelope_bytes,
            "compression_ratio": round(raw_bytes / max(1, envelope_bytes), 2),
            "headless_server_boots": int(telemetry.get("headless_server_boots", 0)),
            "gui_client_boots": int(telemetry.get("gui_client_boots", 0)),
            "slots_total": int(telemetry.get("slots_total", 0)),
            "slots_filled": int(telemetry.get("slots_filled", 0)),
            "slots_retried": int(telemetry.get("slots_retried", 0)),
            "serial_wall_rounds": int(telemetry.get("serial_wall_rounds", 0)),
            "llm_api_calls_total": int(telemetry.get("llm_api_calls_total", 0)),
            "per_slot_prompt_bytes": {str(key): int(val) for key, val in per_slot.items()} if isinstance(per_slot, dict) else {},
            "llm_calls": list(telemetry.get("llm_calls", [])) if isinstance(telemetry.get("llm_calls"), list) else [],
            "wall_time_ms": {key: int(wall.get(key, 0)) for key in ("static_ms", "server_ms", "client_live_ms", "total_ms")},
            "autofix_applied_codes": [str(code) for code in telemetry.get("autofix_applied_codes", [])],
        }
        path = self._run_dir(run_id) / "telemetry.json"
        self._atomic_json(path, value)
        return path

    def load_envelope(self, run_id: str) -> dict[str, Any] | None:
        path = self._run_dir(run_id) / "envelope.json"
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return value if isinstance(value, dict) else None

    def _load_map(self, filename: str) -> dict[str, Any]:
        path = self.runs_root / filename
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return value if isinstance(value, dict) else {}

    def _save_map(self, filename: str, value: dict[str, Any]) -> None:
        self._atomic_json(self.runs_root / filename, value)

    def check_idempotency(self, op_id: str) -> dict[str, Any] | None:
        with FileMutex(self.runs_root / ".idempotency.lock"):
            value = self._load_map("idempotency.json").get(op_id)
        return value if isinstance(value, dict) else None

    def record_idempotency(self, op_id: str, envelope: dict[str, Any]) -> None:
        if not isinstance(op_id, str) or not op_id:
            raise ValueError("op_id must be a non-empty string")
        if not isinstance(envelope, dict):
            raise TypeError("envelope must be a dict")
        with FileMutex(self.runs_root / ".idempotency.lock"):
            value = self._load_map("idempotency.json")
            prior = value.get(op_id)
            entry = dict(envelope)
            if isinstance(prior, dict) and prior.get("state") == "CLAIMED":
                entry.update({key: prior[key] for key in ("base_revision", "workspace_revision") if key in prior})
                entry["state"] = "COMPLETED"
            value[op_id] = entry
            self._save_map("idempotency.json", value)

    def claim_or_replay_idempotency(
        self, op_id: str, workspace_revision: str, *, base_revision: str | None = None
    ) -> tuple[str, dict[str, Any] | None]:
        if not isinstance(op_id, str) or not op_id:
            raise ValueError("op_id must be a non-empty string")
        with FileMutex(self.runs_root / ".idempotency.lock"):
            value = self._load_map("idempotency.json")
            existing = value.get(op_id)
            if isinstance(existing, dict):
                recorded_base = existing.get("base_revision")
                if base_revision is not None and recorded_base is not None and base_revision != recorded_base:
                    return "REVISION_MISMATCH", existing
                if base_revision is not None and base_revision != workspace_revision and existing.get("state") == "CLAIMED":
                    return "REVISION_MISMATCH", existing
                return "REPLAY", existing
            if base_revision is not None and base_revision != workspace_revision:
                return "REVISION_MISMATCH", None
            value[op_id] = {
                "state": "CLAIMED", "workspace_revision": workspace_revision,
                "base_revision": base_revision,
            }
            self._save_map("idempotency.json", value)
            return "CLAIMED", None

    def get_cache(self, cache_key: str) -> dict[str, Any] | None:
        value = self._load_map("cache.json").get(cache_key)
        return value if isinstance(value, dict) else None

    def set_cache(self, cache_key: str, payload: dict[str, Any]) -> None:
        if not isinstance(cache_key, str) or not cache_key:
            raise ValueError("cache_key must be a non-empty string")
        if not isinstance(payload, dict):
            raise TypeError("payload must be a dict")
        value = self._load_map("cache.json")
        value[cache_key] = payload
        self._save_map("cache.json", value)


def is_pid_alive(pid: int) -> bool:
    if int(pid) <= 0:
        return False
    if os.name == "nt":
        import ctypes
        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        kernel32.GetExitCodeProcess.restype = ctypes.c_int
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int
        handle = kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        try:
            code = ctypes.c_uint32()
            return bool(kernel32.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(int(pid), 0)
        return True
    except PermissionError:
        return True
    except (ProcessLookupError, OverflowError, ValueError):
        return False


def _lease_root(lease_dir: str | Path | None) -> Path:
    return Path(lease_dir) if lease_dir is not None else Path(tempfile.gettempdir()) / "dst_mod_studio_locks"


def _read_leases(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def lease_udp_ports(
    port_range: tuple[int, int] = (10999, 11018), count: int = 1, *,
    lease_dir: str | Path | None = None, ttl_s: float = 120.0, pid: int | None = None,
) -> list[int]:
    low, high = map(int, port_range)
    if low < 1 or high > 65535 or low > high or count < 0 or ttl_s <= 0:
        raise ValueError("invalid port range, count, or lease TTL")
    if count == 0:
        return []
    owner = os.getpid() if pid is None else int(pid)
    if owner <= 0:
        raise ValueError("pid must be positive")
    root = _lease_root(lease_dir)
    root.mkdir(parents=True, exist_ok=True)
    lease_path = root / "udp_port_leases.json"
    with FileMutex(root / ".udp_ports.lock"):
        now = time.time()
        leases = _read_leases(lease_path)
        active: dict[str, Any] = {}
        for port, entry in leases.items():
            try:
                if isinstance(entry, dict) and float(entry.get("expires_at", 0)) >= now and is_pid_alive(int(entry.get("pid", -1))):
                    active[str(port)] = entry
            except (TypeError, ValueError, OverflowError):
                continue
        leases = active
        span = high - low + 1
        offset = random.randrange(span)
        selected: list[int] = []
        for step in range(span):
            port = low + (offset + step) % span
            if str(port) in leases:
                continue
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                    probe.bind(("127.0.0.1", port))
            except OSError:
                continue
            leases[str(port)] = {"pid": owner, "expires_at": now + float(ttl_s)}
            selected.append(port)
            if len(selected) >= count:
                break
        RunStore._atomic_json(lease_path, leases)
        return selected


def release_udp_ports(ports: Sequence[int], *, lease_dir: str | Path | None = None) -> None:
    root = _lease_root(lease_dir)
    root.mkdir(parents=True, exist_ok=True)
    lease_path = root / "udp_port_leases.json"
    with FileMutex(root / ".udp_ports.lock"):
        leases = _read_leases(lease_path)
        for port in ports:
            leases.pop(str(int(port)), None)
        RunStore._atomic_json(lease_path, leases)


_NEXT_READ_RULES: tuple[tuple[tuple[str, ...], str, str, str], ...] = (
    (("STRICT_", "GLOBAL_", "MODINFO_"), "dst-mod-architecture", "核心不变量", "Bind globals through GLOBAL in the entry environment; set the required modinfo compatibility fields."),
    (("MASTERSIM_", "PRISTINE_", "LIFECYCLE_", "REPLICA_", "MISSING_ISMASTERSIM"), "dst-entity-systems", "核心不变量", "Keep component access behind the master simulation guard and preserve the SetPristine boundary."),
    (("ATLAS_", "MISSING_ANIM", "MISSING_TEXTURE", "SCML_"), "dst-assets-vfx", "标准工作流", "Register inventory atlases at modmain top level and pair each Atlas XML with its image TEX asset."),
    (("RPC_", "NETVAR_", "SHARD_"), "dst-networking-shards", "核心不变量", "Validate RPC inputs on the server and declare network variables on both sides before SetPristine."),
    (("RECIPE_", "COOKER_", "CONTAINER_"), "dst-gameplay-survival", "标准工作流", "Register recipes and container parameters on both sides; keep authoritative gameplay checks on the server."),
    (("CLIENT_", "SCENARIO_", "LUA_ERROR"), "dst-qa-verification", "标准工作流（证据闭环）", "Separate static results from runtime verification; investigate the first valid Lua error and its stack."),
)


def resolve_next_read(error_codes: Sequence[str], repo_root: str | Path | None = None) -> dict[str, Any] | None:
    """Return the most relevant skill excerpt for the first recognized issue code."""
    root = Path(repo_root) if repo_root is not None else Path(__file__).resolve().parent.parent
    for code in error_codes:
        code_text = str(code).upper()
        for prefixes, skill, section, fallback in _NEXT_READ_RULES:
            if not any(code_text.startswith(prefix) for prefix in prefixes):
                continue
            rel_path = Path("skills") / skill / "SKILL.md"
            path = root / rel_path
            excerpt = ""
            if path.is_file():
                try:
                    lines = path.read_text(encoding="utf-8").splitlines()
                except OSError:
                    lines = []
                section_index = next(
                    (i for i, line in enumerate(lines) if line.lstrip("# ").strip() == section), None
                )
                if section_index is not None:
                    selected: list[str] = []
                    for line in lines[section_index + 1:]:
                        if line.startswith("## ") or line.startswith("### "):
                            break
                        clean = line.strip()
                        if clean:
                            selected.append(clean)
                        if sum(len(item) + 1 for item in selected) >= 350:
                            break
                    excerpt = " ".join(selected).strip()[:350]
            if not excerpt:
                excerpt = fallback[:350]
            return {
                "code": str(code), "skill": skill, "path": rel_path.as_posix(),
                "section": section, "excerpt": excerpt,
            }
    return None


def build_candidates(finding: dict[str, Any]) -> list[str]:
    """Suggest up to three high-confidence, bounded fix choices for common issues."""
    code = str(finding.get("code", "")).upper()
    options: dict[str, list[str]] = {
        "MISSING_ISMASTERSIM_GUARD": [
            "Move server component access below `if not TheWorld.ismastersim then return inst end`.",
            "Keep shared setup before `SetPristine()` and guard only server components afterward.",
        ],
        "ATLAS_NOT_REGISTERED": [
            "Add `RegisterInventoryItemAtlas(\"images/<name>.xml\", \"<name>.tex\")` in modmain.lua.",
            "Register the atlas from a top-level modimport loaded before recipe registration.",
        ],
        "MISSING_REGISTER_INVENTORY_ITEM_ATLAS": [
            "Register the inventory atlas at modmain top level.",
            "Check that the registered XML and TEX paths use matching names and case.",
        ],
        "STRICT_GLOBAL_READ": [
            "Bind the known global locally with `local NAME = GLOBAL.NAME` in modmain.lua.",
            "Use `GLOBAL.NAME` explicitly where the entry environment provides GLOBAL.",
        ],
        "STRICT_GLOBAL_ASSIGN": [
            "Use `GLOBAL.global(\"NAME\")` for deliberate global creation.",
            "Use `GLOBAL.rawset(GLOBAL, \"NAME\", value)` for an intentional assignment.",
        ],
        "CROSS_PREFAB_FILE_UNREGISTERED": [
            "Add the prefab file stem to the modmain.lua `PrefabFiles` list.",
            "Remove the unused prefab file if it is not part of the mod.",
        ],
        "CROSS_STRINGS_NAME_MISSING": [
            "Add the matching `STRINGS.NAMES.<PREFAB>` entry in a loaded strings file.",
            "Correct the prefab identifier if it does not match the intended item.",
        ],
        "CROSS_STRINGS_RECIPE_DESC_MISSING": [
            "Add the matching `STRINGS.RECIPE_DESC.<PREFAB>` key.",
            "Check that the recipe uses the intended prefab identifier.",
        ],
        "MISSING_ANIM": [
            "Add the referenced animation ZIP as `Asset(\"ANIM\", \"anim/<name>.zip\")`.",
            "Correct the SetBank/SetBuild name to an existing animation build.",
        ],
        "MISSING_TEXTURE": [
            "Add the matching image TEX and atlas XML files.",
            "Correct the atlas path to the existing image asset.",
        ],
    }
    for key, candidates in options.items():
        if code == key or code.startswith(key + "_"):
            return candidates[:3]
    return []


def make_envelope(
    *,
    tool: str,
    status: str,
    code: str,
    summary: str,
    workspace: str | Path | None = None,
    revision: str | None = None,
    run_id: str | None = None,
    cache_hit: bool = False,
    applied_fixes: Iterable[Any] | None = None,
    findings: Iterable[dict[str, Any]] | None = None,
    max_findings: int = 10,
    artifacts: dict[str, Any] | None = None,
    next_read: dict[str, Any] | None = None,
    metrics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    all_findings = list(findings or [])
    trimmed: list[dict[str, Any]] = []
    for finding in all_findings[:max(0, int(max_findings))]:
        item = dict(finding)
        if "candidates" not in item:
            item["candidates"] = build_candidates(item)
        trimmed.append(item)
    if next_read is None:
        next_read = resolve_next_read([str(item.get("code", "")) for item in trimmed])
    return {
        "schema_version": 1,
        "tool": str(tool),
        "status": status,
        "code": code,
        "summary": str(summary)[:160],
        "workspace": str(workspace) if workspace is not None else None,
        "revision": revision,
        "run_id": run_id,
        "cache_hit": bool(cache_hit),
        "applied_fixes": list(applied_fixes or []),
        "findings": trimmed,
        "findings_total": len(all_findings),
        "artifacts": dict(artifacts or {}),
        "next_read": next_read,
        "metrics": dict(metrics or {}),
    }


__all__ = [
    "FileMutex", "RunStore", "build_candidates", "compute_workspace_revision", "is_pid_alive",
    "lease_udp_ports", "make_envelope", "release_udp_ports", "resolve_next_read",
]
