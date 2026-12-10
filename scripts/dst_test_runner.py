#!/usr/bin/env python3
"""DST headless dedicated server isolated regression runner.

Capabilities:
1. Cross-platform discovery of ``dontstarve_dedicated_server_nullrenderer_x64``
   (or 32-bit / Linux / macOS equivalent), delegating to ``dst_locator.py`` if available.
2. Isolated temporary Cluster generation (``cluster.ini``, ``Master/server.ini``,
   ``Master/modoverrides.lua``, ``dedicated_server_mods_setup.lua``, optional worldgen),
   using free UDP ports and an isolated ``-persistent_storage_root``.
3. Safe temporary mod staging (symlink/junction or copy cleaned up in ``finally``)
   when the target mod is outside ``<game_home>/mods``.
4. Streaming monitor for ready markers (``Sim paused``, ``Server registered``, etc.)
   or first Lua error, followed by guaranteed process-tree termination.
5. First-error + full Lua stack traceback extraction (``extract_first_lua_error``).
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import asdict, dataclass
import importlib.util
import json
import os
from pathlib import Path
import re
import random
import shutil
import signal
import socket
import string
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Sequence
import uuid


DEFAULT_READY_MARKERS: tuple[str, ...] = (
    "Sim paused",
    "Server registered",
    "Server Autopaused",
    "Your Server Will Not Start",  # caught separately if error
)

READY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bSim paused\b", re.IGNORECASE),
    re.compile(r"\bServer registered\b", re.IGNORECASE),
    re.compile(r"\bServer Autopaused\b", re.IGNORECASE),
    re.compile(r"World\s+loaded", re.IGNORECASE),
)

_LOG_PREFIX_RE = re.compile(r"^\[(?:\d{2}:\d{2}:\d{2}|[^\]]+)\]:\s*")
_LUA_STRING_ERR_RE = re.compile(r'\[string\s+"[^"]+"\]:\d+:\s*.+')
_MODINDEX_ERR_RE = re.compile(
    r"(?:LUA ERROR|ERROR:\s*\[string|ModIndex:\s*Error|Could not load mod(?:\s|$)|Error loading mod)",
    re.IGNORECASE,
)


@dataclass(slots=True)
class LuaErrorTrace:
    headline: str
    file: str | None
    line: int | None
    stack_traceback: str
    raw_block: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------------------
# Cross-platform Dedicated Server Discovery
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
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    except Exception:
        return None


def _parse_steam_library_folders(vdf_path: Path) -> list[Path]:
    if not vdf_path.is_file():
        return []
    try:
        text = vdf_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []
    libs: list[Path] = []
    for pat in (r'"path"\s+"([^"]+)"', r'"\d+"\s+"([A-Za-z]:[^"]+|/[^"]+)"'):
        for m in re.finditer(pat, text):
            p = Path(m.group(1).replace("\\\\", "\\"))
            if p.is_dir() and p not in libs:
                libs.append(p)
    return libs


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
            d = Path(f"{drive}:/")
            if not d.exists():
                continue
            for rel in ("Program Files (x86)/Steam", "Program Files/Steam", "Steam", "SteamLibrary"):
                p = d / rel
                if p.is_dir() and p not in roots:
                    roots.append(p)
    elif sys.platform == "darwin":
        p = Path.home() / "Library/Application Support/Steam"
        if p.is_dir():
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


def _server_binary_relpaths() -> tuple[str, ...]:
    if sys.platform.startswith("win"):
        return (
            "bin64/dontstarve_dedicated_server_nullrenderer_x64.exe",
            "bin/dontstarve_dedicated_server_nullrenderer.exe",
        )
    if sys.platform == "darwin":
        return (
            "dontstarve_dedicated_server_nullrenderer.app/Contents/MacOS/dontstarve_dedicated_server_nullrenderer",
            "bin64/dontstarve_dedicated_server_nullrenderer_x64",
            "bin/dontstarve_dedicated_server_nullrenderer",
        )
    return (
        "bin64/dontstarve_dedicated_server_nullrenderer_x64",
        "bin/dontstarve_dedicated_server_nullrenderer",
    )


def _infer_game_home_from_server(server_bin: Path) -> Path:
    parent = server_bin.parent
    if parent.name in ("bin64", "bin"):
        return parent.parent
    if parent.name == "MacOS" and parent.parent.name == "Contents":
        return parent.parent.parent.parent
    return parent


def discover_dedicated_server(
    game_home: str | Path | None = None,
) -> tuple[Path | None, Path | None, str]:
    """Return ``(server_binary, game_home, discovery_method)``."""
    relpaths = _server_binary_relpaths()

    # 1. Explicit --game-home
    if game_home is not None:
        gh = Path(game_home).resolve()
        if gh.is_file():
            return gh, _infer_game_home_from_server(gh), "explicit-binary"
        for rel in relpaths:
            cand = gh / rel
            if cand.is_file():
                return cand, gh, "explicit-game-home"
        return None, gh if gh.is_dir() else None, "explicit-game-home-missing-bin"

    # 2. dst_locator.py integration
    locator = _try_import_dst_locator()
    if locator is not None:
        for fn_name in ("find_dedicated_server", "get_dedicated_server", "locate_dedicated_server"):
            fn = getattr(locator, fn_name, None)
            if callable(fn):
                try:
                    res = fn()
                    if res and Path(res).is_file():
                        p = Path(res).resolve()
                        return p, _infer_game_home_from_server(p), "dst_locator"
                except Exception:
                    pass
        for fn_name in ("locate_dst", "discover_dst", "find_game_home", "locate"):
            fn = getattr(locator, fn_name, None)
            if callable(fn):
                try:
                    res = fn()
                    if isinstance(res, dict):
                        srv = res.get("dedicated_server") or res.get("server_bin")
                        if srv and Path(srv).is_file():
                            p = Path(srv).resolve()
                            gh = Path(res["game_home"]).resolve() if res.get("game_home") else _infer_game_home_from_server(p)
                            return p, gh, "dst_locator"
                        if res.get("game_home"):
                            gh = Path(res["game_home"]).resolve()
                            for rel in relpaths:
                                cand = gh / rel
                                if cand.is_file():
                                    return cand, gh, "dst_locator"
                    elif isinstance(res, (str, Path)):
                        gh = Path(res).resolve()
                        for rel in relpaths:
                            cand = gh / rel
                            if cand.is_file():
                                return cand, gh, "dst_locator"
                except Exception:
                    pass

    # 3. DST_GAME_HOME env var
    env_home = os.environ.get("DST_GAME_HOME")
    if env_home:
        gh = Path(env_home).resolve()
        for rel in relpaths:
            cand = gh / rel
            if cand.is_file():
                return cand, gh, "env:DST_GAME_HOME"

    # 4. Steam libraries (Dedicated Server first, then DST client install which also includes nullrenderer)
    steam_libs: list[Path] = []
    for root in _candidate_steam_roots():
        if root not in steam_libs:
            steam_libs.append(root)
        for lib in _parse_steam_library_folders(root / "steamapps/libraryfolders.vdf"):
            if lib not in steam_libs:
                steam_libs.append(lib)

    for lib in steam_libs:
        for folder in ("Don't Starve Together Dedicated Server", "Don't Starve Together"):
            gh = lib / "steamapps/common" / folder
            if not gh.is_dir():
                continue
            for rel in relpaths:
                cand = gh / rel
                if cand.is_file():
                    return cand, gh, f"steam-auto:{folder}"

    # 5. WeGame apps (Windows)
    if sys.platform.startswith("win"):
        for drive in string.ascii_uppercase:
            wg = Path(f"{drive}:/WeGameApps")
            if not wg.is_dir():
                continue
            try:
                for sub in wg.iterdir():
                    if not sub.is_dir():
                        continue
                    for rel in relpaths:
                        cand = sub / rel
                        if cand.is_file():
                            return cand, sub, "wegame-auto"
            except OSError:
                continue

    # 6. PATH lookup
    for bin_name in (
        "dontstarve_dedicated_server_nullrenderer_x64",
        "dontstarve_dedicated_server_nullrenderer",
    ):
        found = shutil.which(bin_name)
        if found:
            p = Path(found).resolve()
            return p, _infer_game_home_from_server(p), "PATH"

    return None, None, "not-found"


# ---------------------------------------------------------------------------
# First Lua Error & Full Stack Traceback Extraction
# ---------------------------------------------------------------------------


def _strip_log_prefix(line: str) -> str:
    return _LOG_PREFIX_RE.sub("", line.rstrip("\r\n"))


def extract_first_lua_error(log_text: str) -> LuaErrorTrace | None:
    """Extract the first valid DST Lua error and its complete stack traceback."""
    lines = log_text.splitlines()
    n = len(lines)
    i = 0

    while i < n:
        raw_line = lines[i]
        clean = _strip_log_prefix(raw_line).strip()
        if not clean:
            i += 1
            continue

        is_string_err = bool(_LUA_STRING_ERR_RE.search(clean))
        is_explicit_err = bool(_MODINDEX_ERR_RE.search(clean))
        is_traceback_header = clean.startswith("LUA ERROR stack traceback:") or clean == "stack traceback:"

        if not (is_string_err or is_explicit_err or is_traceback_header):
            i += 1
            continue

        # Ignore generic summary noise if there's no error payload
        if "scripts/mainfunctions.lua" in clean and "LUA ERROR" not in clean and not is_string_err:
            pass

        block_lines: list[str] = [raw_line.rstrip("\r\n")]
        headline = clean

        # Extract file and line from `[string "..."]:LINE: msg`
        file_ref: str | None = None
        line_no: int | None = None
        m = re.search(r'\[string\s+"([^"]+)"\]:(\d+):\s*(.+)$', clean)
        if m:
            file_ref = m.group(1)
            line_no = int(m.group(2))
            headline = m.group(3).strip()

        # Collect following stack traceback & indented lines (or immediate error line after ModIndex)
        stack_lines: list[str] = []
        j = i + 1
        in_stack = is_traceback_header
        while j < n:
            nxt_raw = lines[j].rstrip("\r\n")
            nxt_clean = _strip_log_prefix(nxt_raw)
            nxt_stripped = nxt_clean.strip()

            if not nxt_stripped:
                if in_stack:
                    break
                j += 1
                continue

            if nxt_stripped in ("LUA ERROR stack traceback:", "stack traceback:"):
                if in_stack:
                    break
                in_stack = True
                block_lines.append(nxt_raw)
                stack_lines.append(nxt_stripped)
                j += 1
                continue

            # New timestamped non-indented log entry (e.g. cascading error) ends current stack block
            if _LOG_PREFIX_RE.match(nxt_raw) and not nxt_clean.startswith(("\t", "  ")):
                if in_stack:
                    break

            # Stack trace frames are indented with tab or >=2 spaces, or start with `[C]:` / `scripts/` / `../mods/`
            is_indented = nxt_raw.startswith(("\t", "  ")) or nxt_clean.startswith(("\t", "  "))
            is_frame = is_indented or bool(
                re.match(r"^(?:\[C\]|scripts/|mods/|\.\./mods/).*:\s*-?\d+", nxt_stripped)
            )
            if in_stack and is_frame:
                block_lines.append(nxt_raw)
                stack_lines.append(nxt_raw)
                j += 1
                continue

            # If we hit a ModIndex headline immediately followed by `[string ...]:line: ...`
            if not in_stack and _LUA_STRING_ERR_RE.search(nxt_stripped):
                m2 = re.search(r'\[string\s+"([^"]+)"\]:(\d+):\s*(.+)$', nxt_stripped)
                if m2 and file_ref is None:
                    file_ref = m2.group(1)
                    line_no = int(m2.group(2))
                    headline = f"{headline} | {m2.group(3).strip()}"
                block_lines.append(nxt_raw)
                j += 1
                continue

            # Stop if we hit a new unrelated timestamped log message once stack has ended or never started
            if _LOG_PREFIX_RE.match(nxt_raw):
                break
            if in_stack:
                break
            j += 1

        # If headline wasn't accompanied by file/line, check first stack frame for location
        if file_ref is None and stack_lines:
            for sl in stack_lines:
                fm = re.search(r"([^\s:()]+):(\d+)\s+in\b", sl.strip())
                if fm:
                    file_ref = fm.group(1)
                    line_no = int(fm.group(2))
                    break

        return LuaErrorTrace(
            headline=headline,
            file=file_ref,
            line=line_no,
            stack_traceback="\n".join(stack_lines),
            raw_block="\n".join(block_lines),
        )

    return None


# ---------------------------------------------------------------------------
# Isolated Cluster Generation & Safe Mod Staging
# ---------------------------------------------------------------------------


@contextmanager
def _file_mutex(path: Path, timeout_s: float = 10.0):
    try:
        from dst_envelope import FileMutex
        with FileMutex(path, timeout_s): yield
        return
    except ImportError: pass
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        if not handle.seek(0, os.SEEK_END): handle.write(b"\0"); handle.flush()
        deadline = time.monotonic() + timeout_s
        while True:
            try:
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline: raise TimeoutError(f"lock timeout: {path}")
                time.sleep(.03)
        try: yield
        finally:
            handle.seek(0)
            if os.name == "nt": msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else: fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _udp_lease_path() -> Path:
    return Path(tempfile.gettempdir()) / "dst_mod_studio_locks" / "udp_port_leases.json"


def _pid_alive(pid: int) -> bool:
    try:
        from dst_envelope import is_pid_alive
        return is_pid_alive(pid)
    except ImportError:
        pass
    if int(pid) <= 0:
        return False
    if os.name == "nt":
        import ctypes
        k = ctypes.windll.kernel32
        k.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        k.OpenProcess.restype = ctypes.c_void_p
        k.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        k.GetExitCodeProcess.restype = ctypes.c_int
        k.CloseHandle.argtypes = [ctypes.c_void_p]
        k.CloseHandle.restype = ctypes.c_int
        h = k.OpenProcess(0x1000, False, int(pid))
        if not h:
            return False
        try:
            code = ctypes.c_uint32()
            return bool(k.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259
        finally:
            k.CloseHandle(h)
    try:
        os.kill(int(pid), 0)
        return True
    except PermissionError:
        return True
    except (OSError, ValueError):
        return False


def _pick_free_udp_port(default_port: int, *, lease_sink: list[int] | None = None, port_range: tuple[int, int] = (10999, 11099)) -> int:
    try:
        from dst_envelope import lease_udp_ports
        leased = lease_udp_ports(port_range, count=1, lease_dir=_udp_lease_path().parent, ttl_s=600.0)
        if leased:
            if lease_sink is not None:
                lease_sink.extend(leased)
            return leased[0]
        raise OSError(f"no free UDP port in {port_range[0]}..{port_range[1]} (fallback {default_port})")
    except ImportError:
        pass
    first, last = port_range
    width = last - first + 1
    start = random.randrange(width)
    for offset in range(width):
        port = first + (start + offset) % width
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.bind(("127.0.0.1", port))
            if lease_sink is not None:
                lease_sink.append(port)
            return port
        except OSError:
            continue
    raise OSError(f"no free UDP port in {first}..{last} (fallback {default_port})")


def release_udp_ports(ports: Sequence[int]) -> None:
    if not ports:
        return
    try:
        from dst_envelope import release_udp_ports as _release
        _release(ports, lease_dir=_udp_lease_path().parent)
    except ImportError:
        return


def _parse_workshop_id(mod_name: str) -> str | None:
    m = re.fullmatch(r"workshop-(\d+)", mod_name)
    return m.group(1) if m else None


def prepare_isolated_cluster(
    base_dir: Path,
    mod_folder_name: str,
    *,
    cluster_name: str = "DST_QA_Cluster",
    pause_when_empty: bool = True,
    udp_lease_sink: list[int] | None = None,
) -> dict[str, Path]:
    """Create isolated Klei DoNotStarveTogether cluster layout under ``base_dir``."""
    conf_dir = "DoNotStarveTogether"
    cluster_dir = base_dir / conf_dir / cluster_name
    master_dir = cluster_dir / "Master"
    master_dir.mkdir(parents=True, exist_ok=True)

    server_port = _pick_free_udp_port(10999, lease_sink=udp_lease_sink)
    master_server_port = _pick_free_udp_port(27016, lease_sink=udp_lease_sink)
    auth_port = _pick_free_udp_port(8766, lease_sink=udp_lease_sink)

    cluster_ini = cluster_dir / "cluster.ini"
    cluster_ini.write_text(
        "\n".join(
            [
                "[GAMEPLAY]",
                "game_mode = survival",
                "max_players = 1",
                "pvp = false",
                "pause_when_empty = " + ("true" if pause_when_empty else "false"),
                "",
                "[NETWORK]",
                "cluster_name = DST_QA_Regression_Test",
                "cluster_description = Automated isolated mod regression test",
                "cluster_intention = cooperative",
                "offline_cluster = true",
                "cluster_password =",
                "lan_only_cluster = true",
                "",
                "[MISC]",
                "console_enabled = true",
                "",
                "[SHARD]",
                "shard_enabled = false",
                "",
            ]
        ),
        encoding="utf-8",
    )

    cluster_token = cluster_dir / "cluster_token.txt"
    cluster_token.write_text("pds-g^KU_OFFLINE_QA_TEST^offline\n", encoding="utf-8")

    server_ini = master_dir / "server.ini"
    server_ini.write_text(
        "\n".join(
            [
                "[NETWORK]",
                f"server_port = {server_port}",
                "",
                "[SHARD]",
                "is_master = true",
                "",
                "[STEAM]",
                f"master_server_port = {master_server_port}",
                f"authentication_port = {auth_port}",
                "",
            ]
        ),
        encoding="utf-8",
    )

    worldgen = master_dir / "worldgenoverride.lua"
    worldgen.write_text(
        "\n".join(
            [
                "return {",
                "    override_enabled = true,",
                '    preset = "SURVIVAL_TOGETHER",',
                "    overrides = {",
                '        world_size = "small",',
                "    },",
                "}",
                "",
            ]
        ),
        encoding="utf-8",
    )

    escaped_mod = mod_folder_name.replace("\\", "\\\\").replace('"', '\\"')
    modoverrides = master_dir / "modoverrides.lua"
    modoverrides.write_text(
        f'return {{\n    ["{escaped_mod}"] = {{ enabled = true }},\n}}\n',
        encoding="utf-8",
    )

    workshop_id = _parse_workshop_id(mod_folder_name)
    mods_setup = cluster_dir / "dedicated_server_mods_setup.lua"
    if workshop_id:
        mods_setup.write_text(
            f'ServerModSetup("{workshop_id}")\n',
            encoding="utf-8",
        )
    else:
        mods_setup.write_text(
            f'-- Local staged mod: {mod_folder_name} (loaded via Master/modoverrides.lua)\n',
            encoding="utf-8",
        )

    return {
        "persistent_storage_root": base_dir,
        "conf_dir": base_dir / conf_dir,
        "cluster_dir": cluster_dir,
        "cluster_ini": cluster_ini,
        "cluster_token": cluster_token,
        "server_ini": server_ini,
        "worldgenoverride": worldgen,
        "modoverrides": modoverrides,
        "dedicated_server_mods_setup": mods_setup,
        "master_dir": master_dir,
        "server_log": master_dir / "server_log.txt",
    }


def _stage_mod_into_game_mods(
    mod_dir: Path, game_home: Path, *, force: bool = False
) -> tuple[str, Path | None]:
    """Ensure mod is loadable under ``<game_home>/mods`` without overwriting existing mods.

    Returns ``(mod_folder_name_in_mods_dir, temp_staged_path_to_cleanup_or_None)``.
    """
    mods_root = game_home / "mods"
    mods_root.mkdir(parents=True, exist_ok=True)
    resolved_mod = mod_dir.resolve()

    if not force and resolved_mod.parent.resolve() == mods_root.resolve():
        return resolved_mod.name, None

    staged_name = f"__dst_qa_{uuid.uuid4().hex[:8]}_{resolved_mod.name}"
    staged_path = mods_root / staged_name

    # Prefer directory symlink / Windows junction; fall back to full copy
    try:
        os.symlink(resolved_mod, staged_path, target_is_directory=True)
        return staged_name, staged_path
    except OSError:
        pass

    if sys.platform.startswith("win"):
        try:
            res = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(staged_path), str(resolved_mod)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
                check=False,
            )
            if res.returncode == 0 and staged_path.exists():
                return staged_name, staged_path
        except Exception:
            pass

    try:
        shutil.copytree(resolved_mod, staged_path)
        return staged_name, staged_path
    except Exception:
        _cleanup_staged_mod(staged_path)
        raise


def _cleanup_staged_mod(staged_path: Path | None) -> None:
    if staged_path is None:
        return
    try:
        if staged_path.is_symlink():
            staged_path.unlink()
        elif sys.platform.startswith("win") and os.path.isjunction(staged_path):  # type: ignore[attr-defined]
            os.rmdir(staged_path)
        elif staged_path.is_dir():
            shutil.rmtree(staged_path, ignore_errors=True)
        elif staged_path.exists():
            staged_path.unlink()
    except OSError:
        # Windows junction fallback via rmdir / cmd
        if sys.platform.startswith("win"):
            subprocess.run(
                ["cmd", "/c", "rmdir", str(staged_path)],
                capture_output=True,
                check=False,
            )


def _terminate_process_tree(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is not None:
        return
    if sys.platform.startswith("win"):
        try:
            proc.terminate()
            proc.wait(timeout=3)
            return
        except Exception:
            pass
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            capture_output=True,
            timeout=10,
            check=False,
        )
    else:
        try:
            pgid = os.getpgid(proc.pid)
            os.killpg(pgid, signal.SIGTERM)
            proc.wait(timeout=4)
            return
        except Exception:
            pass
        try:
            pgid = os.getpgid(proc.pid)
            os.killpg(pgid, signal.SIGKILL)
        except Exception:
            proc.kill()
    try:
        proc.wait(timeout=5)
    except Exception:
        pass


def _enable_mod_in_overrides(path: Path, mod_name: str) -> None:
    text = path.read_text(encoding="utf-8")
    escaped = mod_name.replace("\\", "\\\\").replace('"', '\\"')
    idx = text.rfind("}")
    if idx != -1:
        text = text[:idx] + f'    ["{escaped}"] = {{ enabled = true }},\n' + text[idx:]
    else:
        text = text + f'\n    ["{escaped}"] = {{ enabled = true }},\n'
    path.write_text(text, encoding="utf-8")


# ---------------------------------------------------------------------------
# Smoke probe mod generation
# ---------------------------------------------------------------------------


def _discover_mod_prefabs(mod_dir: Path) -> list[str]:
    """Read explicit Prefab(...) declarations, falling back to PrefabFiles/filenames."""
    found: list[str] = []
    files_with_explicit: set[str] = set()
    for root in (mod_dir / "scripts" / "prefabs", mod_dir / "prefabs"):
        if root.is_dir():
            for path in sorted(root.glob("*.lua")):
                try:
                    lua = path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                explicit = re.findall(r"\bPrefab\s*\(\s*['\"]([A-Za-z0-9_]+)['\"]", lua)
                if explicit:
                    files_with_explicit.add(path.stem)
                    for value in explicit:
                        if value not in found:
                            found.append(value)
                elif path.stem not in found and re.fullmatch(r"[A-Za-z0-9_]+", path.stem):
                    found.append(path.stem)
    texts: list[str] = []
    for filename in ("modinfo.lua", "modmain.lua"):
        try:
            texts.append((mod_dir / filename).read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
    text = "\n".join(texts)
    match = re.search(r"PrefabFiles\s*=\s*\{([^}]*)\}", text, re.DOTALL)
    if match:
        for value in re.findall(r"['\"]([^'\"]+)['\"]", match.group(1)):
            if (
                re.fullmatch(r"[A-Za-z0-9_]+", value)
                and value not in found
                and value not in files_with_explicit
            ):
                found.append(value)
    return found


def _lua_string(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def _create_smoke_probe_mod(tmp_root: Path, prefabs: Sequence[str], probes: Sequence[str]) -> Path:
    probe_dir = tmp_root / "dst_qa_smoke_probe_mod"
    (probe_dir / "scripts").mkdir(parents=True, exist_ok=True)
    source = Path(__file__).resolve().with_name("dst_smoke_probes.lua")
    shutil.copy2(source, probe_dir / "scripts" / "dst_smoke_probes.lua")
    prefab_lua = "{" + ", ".join(_lua_string(p) for p in prefabs) + "}"
    probes_lua = "{" + ", ".join(_lua_string(p) for p in probes) + "}"
    (probe_dir / "modinfo.lua").write_text(
        'name = "DST QA Smoke Probe"\n' + 'description = "Temporary isolated smoke probes"\n'
        + 'author = "DST QA"\nversion = "1.0.0"\napi_version = 10\n'
        + 'dst_compatible = true\nall_clients_require_mod = false\nclient_only_mod = false\n',
        encoding="utf-8",
    )
    (probe_dir / "modmain.lua").write_text(
        "GLOBAL.rawset(GLOBAL.TUNING, \"__DST_QA_SMOKE_CONFIG\", { prefabs = " + prefab_lua + ", probes = " + probes_lua + " })\n"
        + 'modimport("scripts/dst_smoke_probes.lua")\n',
        encoding="utf-8",
    )
    return probe_dir


def _smoke_report(log_text: str, enabled: bool = True) -> dict[str, Any]:
    markers: list[str] = []
    steps: list[dict[str, str]] = []
    failed_step: str | None = None
    seen_steps: set[tuple[str, str]] = set()
    for line in log_text.splitlines():
        step = re.search(r"\[DST_SMOKE_STEP\]\s+([^=\s]+)=(PASS|FAIL)", line)
        if step:
            item = {"step": step.group(1), "status": step.group(2)}
            key = (item["step"], item["status"])
            marker = step.group(0)
            if key not in seen_steps:
                seen_steps.add(key)
                steps.append(item)
                markers.append(marker)
            if item["status"] == "FAIL" and failed_step is None:
                failed_step = item["step"]
        if "[DST_SMOKE_PASS]" in line and "[DST_SMOKE_PASS]" not in markers:
            markers.append("[DST_SMOKE_PASS]")
        if "[DST_SMOKE_FAIL]" in line:
            marker = line[line.index("[DST_SMOKE_FAIL]"):].strip()
            if marker not in markers:
                markers.append(marker)
            if failed_step is None:
                failed_step = "runtime"
    if failed_step is None and extract_first_lua_error(log_text) is not None:
        failed_step = "attack_inanimate" if "attack_inanimate" in log_text else "runtime"
    passed = enabled and "[DST_SMOKE_PASS]" in log_text and "[DST_SMOKE_FAIL]" not in log_text and failed_step is None
    return {"enabled": enabled, "passed": passed, "steps": steps, "failed_step": failed_step, "markers": markers}


# ---------------------------------------------------------------------------
# Runner Entry Point
# ---------------------------------------------------------------------------


def run_dedicated_test(
    mod_dir: str | Path,
    *,
    game_home: str | Path | None = None,
    timeout: float = 45.0,
    dry_run: bool = False,
    ready_markers: Sequence[str] = (),
    smoke: bool = False,
    smoke_prefabs: Sequence[str] = (),
    smoke_probes: Sequence[str] = (),
) -> dict[str, Any]:
    """Run (or dry-run) isolated headless DST dedicated server regression for a mod."""
    started = time.monotonic()
    target_mod = Path(mod_dir).resolve()
    if not target_mod.is_dir():
        return {
            "ok": False,
            "status": "FAIL",
            "dry_run": dry_run,
            "error": f"Mod directory does not exist: {target_mod}",
            "processes": {"headless_server": 0, "steam_client": 0}, "wall_time_ms": int((time.monotonic()-started)*1000),
        }
    if not (target_mod / "modinfo.lua").is_file():
        return {
            "ok": False,
            "status": "FAIL",
            "dry_run": dry_run,
            "error": f"modinfo.lua not found in mod directory: {target_mod}",
            "processes": {"headless_server": 0, "steam_client": 0}, "wall_time_ms": int((time.monotonic()-started)*1000),
        }

    server_bin, resolved_home, discovery_method = discover_dedicated_server(game_home=game_home)

    custom_patterns = [re.compile(re.escape(m), re.IGNORECASE) for m in ready_markers if m]
    all_ready_patterns = (*READY_PATTERNS, *custom_patterns)

    with tempfile.TemporaryDirectory(prefix="dst_qa_cluster_") as tmp_root_str:
        tmp_root = Path(tmp_root_str)
        staged_paths: list[Path | None] = []
        probe_dir: Path | None = None
        smoke_cfg_prefabs = list(smoke_prefabs) or _discover_mod_prefabs(target_mod)
        smoke_cfg_probes = list(smoke_probes) or [
            "equip_or_use", "attack_living", "attack_inanimate", "save_load", "cleanup_and_delayed", "tweak"
        ]
        proc: subprocess.Popen[str] | None = None
        leased_ports: list[int] = []
        try:
            if dry_run:
                mod_folder_name = target_mod.name
                probe_folder_name: str | None = None
                if smoke:
                    probe_dir = _create_smoke_probe_mod(tmp_root, smoke_cfg_prefabs, smoke_cfg_probes)
                    if resolved_home is not None:
                        mod_folder_name, staged_target = _stage_mod_into_game_mods(target_mod, resolved_home, force=True)
                        staged_paths.append(staged_target)
                        probe_folder_name, staged_probe = _stage_mod_into_game_mods(probe_dir, resolved_home, force=True)
                        staged_paths.append(staged_probe)
                cluster_paths = prepare_isolated_cluster(tmp_root, mod_folder_name, pause_when_empty=not smoke, udp_lease_sink=leased_ports)
                if probe_folder_name:
                    _enable_mod_in_overrides(cluster_paths["modoverrides"], probe_folder_name)
                expected_cmd = [
                    str(server_bin) if server_bin else "<missing_dedicated_server_binary>",
                    "-persistent_storage_root",
                    str(cluster_paths["persistent_storage_root"]),
                    "-conf_dir",
                    "DoNotStarveTogether",
                    "-cluster",
                    "DST_QA_Cluster",
                    "-shard",
                    "Master",
                    "-offline",
                    "-skip_update_server_mods",
                ]
                config_ok = all(
                    cluster_paths[k].is_file()
                    for k in (
                        "cluster_ini",
                        "server_ini",
                        "modoverrides",
                        "dedicated_server_mods_setup",
                    )
                )
                binary_found = server_bin is not None and server_bin.is_file()
                return {
                    "ok": bool(config_ok and binary_found),
                    "status": "PASS" if (config_ok and binary_found) else "UNKNOWN",
                    "dry_run": True,
                    "mod_dir": str(target_mod),
                    "server_binary": str(server_bin) if server_bin else None,
                    "game_home": str(resolved_home) if resolved_home else None,
                    "discovery_method": discovery_method,
                    "command": expected_cmd,
                    "isolated_cluster_validated": config_ok,
                    "generated_files": sorted(
                        p.relative_to(cluster_paths["cluster_dir"]).as_posix()
                        for p in cluster_paths["cluster_dir"].rglob("*")
                        if p.is_file()
                    ),
                    "modoverrides_preview": cluster_paths["modoverrides"].read_text(encoding="utf-8"),
                    "smoke_report": _smoke_report("", smoke),
                    "smoke_probe_generated": bool(probe_dir and (probe_dir / "modmain.lua").is_file()),
                    "smoke_probe_modmain_preview": (probe_dir / "modmain.lua").read_text(encoding="utf-8") if probe_dir else None,
                    "smoke_staged_mod_names": [n for n in (mod_folder_name, probe_folder_name) if n and smoke],
                    "processes": {"headless_server": 0, "steam_client": 0}, "wall_time_ms": int((time.monotonic()-started)*1000),
                }

            if server_bin is None or resolved_home is None:
                return {
                    "ok": False,
                    "status": "UNKNOWN",
                    "dry_run": False,
                    "mod_dir": str(target_mod),
                    "server_binary": None,
                    "game_home": str(resolved_home) if resolved_home else None,
                    "discovery_method": discovery_method,
                    "error": "DST dedicated server binary not found. Pass --game-home or set DST_GAME_HOME.",
                    "processes": {"headless_server": 0, "steam_client": 0}, "wall_time_ms": int((time.monotonic()-started)*1000),
                }

            mod_folder_name, staged_target = _stage_mod_into_game_mods(target_mod, resolved_home, force=smoke)
            staged_paths.append(staged_target)
            probe_folder_name: str | None = None
            if smoke:
                probe_dir = _create_smoke_probe_mod(tmp_root, smoke_cfg_prefabs, smoke_cfg_probes)
                probe_folder_name, staged_probe = _stage_mod_into_game_mods(probe_dir, resolved_home, force=True)
                staged_paths.append(staged_probe)
            cluster_paths = prepare_isolated_cluster(tmp_root, mod_folder_name, pause_when_empty=not smoke, udp_lease_sink=leased_ports)
            if probe_folder_name:
                _enable_mod_in_overrides(cluster_paths["modoverrides"], probe_folder_name)

            cmd = [
                str(server_bin),
                "-persistent_storage_root",
                str(cluster_paths["persistent_storage_root"]),
                "-conf_dir",
                "DoNotStarveTogether",
                "-cluster",
                "DST_QA_Cluster",
                "-shard",
                "Master",
                "-offline",
                "-skip_update_server_mods",
            ]

            popen_kwargs: dict[str, Any] = {
                "cwd": str(server_bin.parent),
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.PIPE,
                "stderr": subprocess.STDOUT,
                "text": True,
                "encoding": "utf-8",
                "errors": "replace",
                "bufsize": 1,
            }
            if sys.platform.startswith("win"):
                popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
            else:
                popen_kwargs["start_new_session"] = True

            stdout_lines: list[str] = []
            proc = subprocess.Popen(cmd, **popen_kwargs)

            def _reader() -> None:
                if proc.stdout is None:
                    return
                for line in proc.stdout:
                    stdout_lines.append(line)

            reader_thread = threading.Thread(target=_reader, daemon=True)
            reader_thread.start()

            start_ts = time.monotonic()
            ready_hit: str | None = None
            first_error: LuaErrorTrace | None = None
            timed_out = False

            try:
                while True:
                    elapsed = time.monotonic() - start_ts
                    log_pieces = list(stdout_lines)
                    srv_log = cluster_paths["server_log"]
                    if srv_log.is_file():
                        try:
                            log_pieces.append(srv_log.read_text(encoding="utf-8", errors="replace"))
                        except OSError:
                            pass
                    combined_log = "\n".join(log_pieces)

                    first_error = extract_first_lua_error(combined_log)
                    if first_error is not None:
                        # Give stderr/server_log a brief grace period to flush trailing stack frames
                        time.sleep(0.5)
                        log_pieces = list(stdout_lines)
                        if srv_log.is_file():
                            try:
                                log_pieces.append(srv_log.read_text(encoding="utf-8", errors="replace"))
                            except OSError:
                                pass
                        combined_log = "\n".join(log_pieces)
                        first_error = extract_first_lua_error(combined_log)
                        break

                    for pat in all_ready_patterns:
                        m = pat.search(combined_log)
                        if m:
                            ready_hit = m.group(0)
                            break
                    if smoke:
                        if "[DST_SMOKE_PASS]" in combined_log or "[DST_SMOKE_FAIL]" in combined_log:
                            break
                    elif ready_hit is not None:
                        break

                    if proc.poll() is not None:
                        break

                    if elapsed >= timeout:
                        timed_out = True
                        break

                    time.sleep(0.25)
            finally:
                _terminate_process_tree(proc)
                reader_thread.join(timeout=2)

            final_parts = list(stdout_lines)
            if cluster_paths["server_log"].is_file():
                try:
                    final_parts.append(
                        cluster_paths["server_log"].read_text(encoding="utf-8", errors="replace")
                    )
                except OSError:
                    pass
            final_log = "\n".join(final_parts)
            if first_error is None:
                first_error = extract_first_lua_error(final_log)

            smoke_report = _smoke_report(final_log, smoke)
            passed = (
                first_error is None and not timed_out and
                (smoke_report["passed"] if smoke else ready_hit is not None)
            )
            status = "PASS" if passed else ("FAIL" if first_error is not None or (smoke and "[DST_SMOKE_FAIL]" in final_log) else "UNKNOWN")

            return {
                "ok": passed,
                "status": status,
                "dry_run": False,
                "mod_dir": str(target_mod),
                "staged_mod_name": mod_folder_name,
                "server_binary": str(server_bin),
                "game_home": str(resolved_home),
                "discovery_method": discovery_method,
                "elapsed_sec": round(time.monotonic() - start_ts, 2),
                "ready_marker": ready_hit,
                "timed_out": timed_out,
                "return_code": proc.returncode,
                "first_lua_error": first_error.to_dict() if first_error else None,
                "log_tail": "\n".join(final_log.splitlines()[-40:]),
                "smoke_report": smoke_report,
                "processes": {"headless_server": 1 if proc else 0, "steam_client": 0},
                "wall_time_ms": int((time.monotonic()-started)*1000),
            }
        finally:
            try:
                if proc is not None:
                    _terminate_process_tree(proc)
            finally:
                for staged in reversed(staged_paths):
                    try:
                        _cleanup_staged_mod(staged)
                    except Exception:
                        continue
                release_udp_ports(leased_ports)


def _format_human_report(result: dict[str, Any]) -> str:
    lines = [
        f"DST Dedicated Server Runner: {result.get('status', 'UNKNOWN')} (dry_run={result.get('dry_run')})",
        f"Mod: {result.get('mod_dir', '-')}",
        f"Server Binary: {result.get('server_binary') or 'NOT FOUND'} ({result.get('discovery_method', '-')})",
    ]
    if result.get("dry_run"):
        lines.append(f"Isolated Cluster Validated: {result.get('isolated_cluster_validated')}")
        lines.append(f"Generated Files: {', '.join(result.get('generated_files', []))}")
    else:
        lines.append(f"Elapsed: {result.get('elapsed_sec')}s | Ready Marker: {result.get('ready_marker') or 'none'}")
        err = result.get("first_lua_error")
        if err:
            lines.append(f"First Lua Error: {err['headline']} ({err.get('file')}:{err.get('line')})")
            if err.get("stack_traceback"):
                lines.append(err["stack_traceback"])
    if result.get("error"):
        lines.append(f"Error: {result['error']}")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="DST isolated headless dedicated server regression runner"
    )
    parser.add_argument("mod_dir", help="Path to DST mod directory containing modinfo.lua")
    parser.add_argument("--game-home", dest="game_home", help="Explicit DST game root or server binary path")
    parser.add_argument("--timeout", type=float, default=45.0, help="Max startup wait seconds (default: 45)")
    parser.add_argument("--dry-run", action="store_true", help="Validate discovery and isolated cluster config only")
    parser.add_argument("--ready-marker", action="append", default=[], help="Extra log text/marker indicating ready")
    parser.add_argument("--smoke", action="store_true", help="Run isolated in-game prefab smoke probes")
    parser.add_argument("--smoke-prefab", action="append", default=[], help="Target prefab to probe (repeatable)")
    parser.add_argument("--smoke-probe", action="append", default=[], help="Probe mode (repeatable)")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    result = run_dedicated_test(
        args.mod_dir,
        game_home=args.game_home,
        timeout=args.timeout,
        dry_run=args.dry_run,
        ready_markers=args.ready_marker,
        smoke=args.smoke,
        smoke_prefabs=args.smoke_prefab,
        smoke_probes=args.smoke_probe,
    )

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(_format_human_report(result))

    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
