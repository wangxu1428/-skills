#!/usr/bin/env python3
"""Cross-platform Don't Starve Together (DST) installation & asset locator.

Discovery order for ``locate_game_home``:
1. Explicit ``game_home`` argument.
2. ``DST_GAME_HOME`` environment variable.
3. OS-specific auto-discovery (Windows Steam registry + ``libraryfolders.vdf``,
   WeGame registry/common folders, Linux/macOS Steam libraries and common paths).

Standard library only; zero hardcoded user paths; strictly read-only.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import string
import sys
from pathlib import Path
from typing import Any

DST_APP_DIR_NAMES: tuple[str, ...] = (
    "Don't Starve Together",
    "Don't Starve Together Dedicated Server",
)

WEGAME_DIR_HINTS: tuple[str, ...] = (
    "饥荒联机版",
    "饥荒：联机版",
    "Don't Starve Together",
)

_VDF_PATH_KEY_RE = re.compile(r'"path"\s+"([^"]+)"', re.IGNORECASE)
_VDF_LEGACY_LIB_RE = re.compile(r'^\s*"\d+"\s+"([A-Za-z]:[^"]+|/[^"]+)"\s*$', re.MULTILINE)


def _is_64bit_os() -> bool:
    machine = platform.machine().lower()
    return sys.maxsize > 2**32 or machine in {"amd64", "x86_64", "arm64", "aarch64"}


def _clean_env_path(var_name: str) -> Path | None:
    raw = os.environ.get(var_name, "").strip()
    if not raw:
        return None
    return Path(raw).expanduser()


def _candidate_scripts_zips(home: Path) -> list[Path]:
    return [
        home / "data" / "databundles" / "scripts.zip",
        home / "dontstarve_steam.app" / "Contents" / "data" / "databundles" / "scripts.zip",
        home / "data" / "scripts.zip",
    ]


def _candidate_version_files(home: Path) -> list[Path]:
    return [
        home / "version.txt",
        home / "dontstarve_steam.app" / "Contents" / "version.txt",
    ]


def _candidate_dedicated_servers(home: Path) -> list[Path]:
    is_win = sys.platform == "win32"
    is_mac = sys.platform == "darwin"
    prefer_64 = _is_64bit_os()

    if is_win:
        rels = [
            Path("bin64/dontstarve_dedicated_server_nullrenderer_x64.exe"),
            Path("bin/dontstarve_dedicated_server_nullrenderer.exe"),
        ]
    elif is_mac:
        rels = [
            Path("dontstarve_dedicated_server_nullrenderer.app/Contents/MacOS/dontstarve_dedicated_server_nullrenderer"),
            Path("dontstarve_steam.app/Contents/MacOS/dontstarve_dedicated_server_nullrenderer"),
            Path("bin64/dontstarve_dedicated_server_nullrenderer_x64"),
            Path("bin/dontstarve_dedicated_server_nullrenderer"),
        ]
    else:
        rels = [
            Path("bin64/dontstarve_dedicated_server_nullrenderer_x64"),
            Path("bin/dontstarve_dedicated_server_nullrenderer"),
        ]

    if not prefer_64 and len(rels) >= 2 and "bin64" in str(rels[0]):
        rels = [rels[1], rels[0], *rels[2:]]
    return [home / rel for rel in rels]


def _candidate_clients(home: Path) -> list[Path]:
    is_win = sys.platform == "win32"
    is_mac = sys.platform == "darwin"
    prefer_64 = _is_64bit_os()

    if is_win:
        rels = [
            Path("bin64/dontstarve_steam_x64.exe"),
            Path("bin/dontstarve_steam.exe"),
            Path("bin64/dontstarve_rail_x64.exe"),
            Path("bin/dontstarve_rail.exe"),
        ]
    elif is_mac:
        rels = [
            Path("dontstarve_steam.app/Contents/MacOS/dontstarve_steam"),
            Path("bin64/dontstarve_steam_x64"),
            Path("bin/dontstarve_steam"),
        ]
    else:
        rels = [
            Path("bin64/dontstarve_steam_x64"),
            Path("bin/dontstarve_steam"),
        ]

    if not prefer_64 and not is_mac and len(rels) >= 2:
        rels = [rels[1], rels[0], *rels[2:]]
    return [home / rel for rel in rels]


def _is_valid_game_home(path: Path) -> bool:
    if not path.is_dir():
        return False
    if any(p.is_file() for p in _candidate_scripts_zips(path)):
        return True
    if any(p.is_file() for p in _candidate_dedicated_servers(path)):
        return True
    if any(p.is_file() for p in _candidate_clients(path)):
        return True
    return False


def parse_steam_library_folders(vdf_text: str) -> list[Path]:
    """Parse Steam ``libraryfolders.vdf`` text and return normalized library roots."""
    libs: list[Path] = []
    seen: set[str] = set()

    for match in _VDF_PATH_KEY_RE.finditer(vdf_text):
        raw = match.group(1).replace("\\\\", "\\").strip()
        if raw:
            key = os.path.normcase(raw)
            if key not in seen:
                seen.add(key)
                libs.append(Path(raw))

    for match in _VDF_LEGACY_LIB_RE.finditer(vdf_text):
        raw = match.group(1).replace("\\\\", "\\").strip()
        if raw:
            key = os.path.normcase(raw)
            if key not in seen:
                seen.add(key)
                libs.append(Path(raw))

    return libs


def _collect_steam_roots() -> list[Path]:
    roots: list[Path] = []
    seen: set[str] = set()

    def add_root(candidate: Path | None) -> None:
        if candidate is None:
            return
        try:
            resolved = candidate.expanduser()
        except Exception:
            return
        key = os.path.normcase(str(resolved))
        if key not in seen and resolved.exists():
            seen.add(key)
            roots.append(resolved)

    if sys.platform == "win32":
        try:
            import winreg  # type: ignore[import-not-found]

            reg_targets = [
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
                (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
                (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "InstallPath"),
            ]
            for hive, subkey, value_name in reg_targets:
                try:
                    with winreg.OpenKey(hive, subkey) as key:
                        val, _ = winreg.QueryValueEx(key, value_name)
                        if isinstance(val, str) and val.strip():
                            add_root(Path(val.strip()))
                except OSError:
                    continue
        except ImportError:
            pass

        for env_key in ("PROGRAMFILES(X86)", "PROGRAMFILES"):
            base = os.environ.get(env_key)
            if base:
                add_root(Path(base) / "Steam")

        for letter in string.ascii_uppercase:
            drive = Path(f"{letter}:\\")
            if drive.exists():
                add_root(drive / "Steam")
                add_root(drive / "SteamLibrary")
    elif sys.platform == "darwin":
        home = Path.home()
        add_root(home / "Library" / "Application Support" / "Steam")
    else:
        home = Path.home()
        add_root(home / ".local" / "share" / "Steam")
        add_root(home / ".steam" / "steam")
        add_root(home / ".steam" / "root")
        add_root(home / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam")

    expanded: list[Path] = []
    expanded_seen: set[str] = set()

    def add_expanded(p: Path) -> None:
        key = os.path.normcase(str(p))
        if key not in expanded_seen:
            expanded_seen.add(key)
            expanded.append(p)

    for root in roots:
        add_expanded(root)
        vdf = root / "steamapps" / "libraryfolders.vdf"
        if vdf.is_file():
            try:
                text = vdf.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for lib in parse_steam_library_folders(text):
                if lib.exists():
                    add_expanded(lib)

    return expanded


def _collect_wegame_candidates() -> list[Path]:
    if sys.platform != "win32":
        return []

    rail_roots: list[Path] = []
    try:
        import winreg  # type: ignore[import-not-found]

        reg_targets = [
            (winreg.HKEY_CURRENT_USER, r"Software\Tencent\WeGame"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Tencent\WeGame"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Tencent\WeGame"),
        ]
        for hive, subkey in reg_targets:
            try:
                with winreg.OpenKey(hive, subkey) as key:
                    for val_name in ("InstallPath", "installpath", "AppsPath", "GameInstallPath"):
                        try:
                            val, _ = winreg.QueryValueEx(key, val_name)
                            if isinstance(val, str) and val.strip():
                                p = Path(val.strip())
                                rail_roots.extend([p, p / "rail_apps", p.parent / "WeGameApps" / "rail_apps"])
                        except OSError:
                            continue
            except OSError:
                continue
    except ImportError:
        pass

    for letter in string.ascii_uppercase:
        drive = Path(f"{letter}:\\")
        if drive.exists():
            rail_roots.extend(
                [
                    drive / "WeGameApps" / "rail_apps",
                    drive / "WeGame" / "rail_apps",
                    drive / "Program Files (x86)" / "WeGameApps" / "rail_apps",
                ]
            )

    candidates: list[Path] = []
    seen: set[str] = set()
    for root in rail_roots:
        if not root.is_dir():
            continue
        try:
            children = list(root.iterdir())
        except OSError:
            continue
        for child in children:
            if not child.is_dir():
                continue
            name_lower = child.name.lower()
            if any(hint.lower() in name_lower or hint in child.name for hint in WEGAME_DIR_HINTS):
                key = os.path.normcase(str(child))
                if key not in seen:
                    seen.add(key)
                    candidates.append(child)
    return candidates


def _iter_auto_game_home_candidates() -> list[Path]:
    candidates: list[Path] = []
    seen: set[str] = set()

    def push(path: Path) -> None:
        key = os.path.normcase(str(path))
        if key not in seen:
            seen.add(key)
            candidates.append(path)

    for lib in _collect_steam_roots():
        common = lib / "steamapps" / "common"
        for app_dir in DST_APP_DIR_NAMES:
            push(common / app_dir)
        push(lib)

    for wg in _collect_wegame_candidates():
        push(wg)

    if sys.platform != "win32":
        home = Path.home()
        for p in (
            home / "steamcmd" / "dst_dedicated_server",
            home / "dst_dedicated_server",
            Path("/opt/dst_dedicated_server"),
            Path("/srv/dst_dedicated_server"),
        ):
            push(p)

    return candidates


def default_cache_dir() -> Path:
    """Return the cross-platform default cache directory for DST Mod Studio."""
    override = _clean_env_path("DST_MOD_STUDIO_CACHE_DIR")
    if override is not None:
        return override

    if sys.platform == "win32":
        base = _clean_env_path("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")
        return base / "dst-mod-studio" / "cache"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "dst-mod-studio"
    xdg_cache = _clean_env_path("XDG_CACHE_HOME") or (Path.home() / ".cache")
    return xdg_cache / "dst-mod-studio"


def _locate_game_home_with_source(game_home: str | os.PathLike[str] | None = None) -> tuple[Path | None, str | None]:
    if game_home is not None:
        explicit = Path(game_home).expanduser()
        if _is_valid_game_home(explicit):
            return explicit.resolve(), "explicit"
        return None, None

    env_home = _clean_env_path("DST_GAME_HOME")
    if env_home is not None:
        if _is_valid_game_home(env_home):
            return env_home.resolve(), "env:DST_GAME_HOME"
        return None, None

    for candidate in _iter_auto_game_home_candidates():
        if _is_valid_game_home(candidate):
            return candidate.resolve(), "auto"

    return None, None


def locate_game_home(game_home: str | os.PathLike[str] | None = None) -> Path | None:
    """Locate the DST game installation root directory."""
    resolved, _ = _locate_game_home_with_source(game_home)
    return resolved


def locate_scripts_zip(
    zip_path: str | os.PathLike[str] | None = None,
    game_home: str | os.PathLike[str] | None = None,
) -> Path | None:
    """Locate ``data/databundles/scripts.zip`` without modifying game files."""
    if zip_path is not None:
        explicit_zip = Path(zip_path).expanduser()
        return explicit_zip.resolve() if explicit_zip.is_file() else None

    if game_home is not None:
        home = locate_game_home(game_home)
        if home is not None:
            for cand in _candidate_scripts_zips(home):
                if cand.is_file():
                    return cand.resolve()
        return None

    env_zip = _clean_env_path("DST_SCRIPTS_ZIP")
    if env_zip is not None:
        return env_zip.resolve() if env_zip.is_file() else None

    home = locate_game_home(None)
    if home is not None:
        for cand in _candidate_scripts_zips(home):
            if cand.is_file():
                return cand.resolve()

    return None


def locate_dedicated_server(game_home: str | os.PathLike[str] | None = None) -> Path | None:
    """Locate the DST dedicated server executable (preferring 64-bit on 64-bit OS)."""
    home = locate_game_home(game_home)
    if home is not None:
        for cand in _candidate_dedicated_servers(home):
            if cand.is_file():
                return cand.resolve()
        if game_home is not None:
            return None

    # Fallback: check separate Steam Dedicated Server install when game_home wasn't pinned
    if game_home is None and _clean_env_path("DST_GAME_HOME") is None:
        for candidate_home in _iter_auto_game_home_candidates():
            for cand in _candidate_dedicated_servers(candidate_home):
                if cand.is_file():
                    return cand.resolve()
    return None


def locate_client(game_home: str | os.PathLike[str] | None = None) -> Path | None:
    """Locate the DST client executable (preferring 64-bit on 64-bit OS)."""
    home = locate_game_home(game_home)
    if home is None:
        return None
    for cand in _candidate_clients(home):
        if cand.is_file():
            return cand.resolve()
    return None


def get_game_build(game_home: str | os.PathLike[str] | None = None) -> str | None:
    """Read the numeric/string DST build ID from ``version.txt``."""
    home = locate_game_home(game_home)
    if home is None:
        return None
    for ver_file in _candidate_version_files(home):
        if ver_file.is_file():
            try:
                val = ver_file.read_text(encoding="utf-8", errors="ignore").strip()
            except OSError:
                continue
            if val:
                return val.splitlines()[0].strip()
    return None


def locate_all(
    game_home: str | os.PathLike[str] | None = None,
    zip_path: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Return a structured summary of all resolved DST paths and metadata."""
    resolved_home, source = _locate_game_home_with_source(game_home)
    resolved_zip = locate_scripts_zip(zip_path=zip_path, game_home=game_home)
    if resolved_home is None and resolved_zip is not None:
        # Infer home from <home>/data/databundles/scripts.zip if possible
        parents = resolved_zip.parents
        if len(parents) >= 3 and parents[0].name == "databundles" and parents[1].name == "data":
            maybe_home = parents[2]
            if _is_valid_game_home(maybe_home):
                resolved_home = maybe_home
                source = source or "inferred_from_zip"

    build = get_game_build(resolved_home) if resolved_home is not None else None
    if build is None and resolved_zip is not None:
        parents = resolved_zip.parents
        if len(parents) >= 3 and parents[0].name == "databundles" and parents[1].name == "data":
            ver = parents[2] / "version.txt"
            if ver.is_file():
                try:
                    build = ver.read_text(encoding="utf-8", errors="ignore").strip().splitlines()[0].strip()
                except OSError:
                    build = None

    dedi = locate_dedicated_server(resolved_home if game_home is not None else game_home)
    client = locate_client(resolved_home) if resolved_home is not None else None

    return {
        "platform": sys.platform,
        "source": source,
        "game_home": str(resolved_home) if resolved_home is not None else None,
        "scripts_zip": str(resolved_zip) if resolved_zip is not None else None,
        "build": build,
        "dedicated_server": str(dedi) if dedi is not None else None,
        "client": str(client) if client is not None else None,
        "cache_dir": str(default_cache_dir()),
    }


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Locate Don't Starve Together installation and scripts.zip."
    )
    parser.add_argument("--game-home", help="Explicit DST installation directory.")
    parser.add_argument("--zip", dest="zip_path", help="Explicit path to scripts.zip.")
    parser.add_argument("--json", action="store_true", help="Output result as JSON.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(argv)
    info = locate_all(game_home=args.game_home, zip_path=args.zip_path)
    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
    else:
        for key, val in info.items():
            print(f"{key}: {val}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
