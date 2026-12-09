#!/usr/bin/env python3
"""Read-only PE64 engine inspector, x64 DLL builder, and isolated ABI verifier for DST Mod Studio."""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path
from typing import Any, Sequence

IMAGE_FILE_MACHINE_AMD64 = 0x8664
PE32PLUS_MAGIC = 0x20B

SYSTEM_DLL_ALLOWLIST: frozenset[str] = frozenset(
    {
        "kernel32.dll",
        "user32.dll",
        "gdi32.dll",
        "winmm.dll",
        "advapi32.dll",
        "shell32.dll",
        "ole32.dll",
        "opengl32.dll",
        "dwmapi.dll",
        "d3d9.dll",
        "dxgi.dll",
        "msvcrt.dll",
        "ucrtbase.dll",
        "ntdll.dll",
        "psapi.dll",
        "shlwapi.dll",
        "version.dll",
        "ws2_32.dll",
        "api-ms-win-crt-runtime-l1-1-0.dll",
        "api-ms-win-crt-heap-l1-1-0.dll",
        "api-ms-win-crt-stdio-l1-1-0.dll",
        "api-ms-win-crt-string-l1-1-0.dll",
        "api-ms-win-crt-math-l1-1-0.dll",
        "api-ms-win-crt-time-l1-1-0.dll",
        "api-ms-win-crt-convert-l1-1-0.dll",
        "api-ms-win-crt-environment-l1-1-0.dll",
        "api-ms-win-crt-filesystem-l1-1-0.dll",
        "api-ms-win-crt-locale-l1-1-0.dll",
    }
)

TIMING_IMPORT_NAMES: frozenset[str] = frozenset(
    {
        "Sleep",
        "SleepEx",
        "SwitchToThread",
        "QueryPerformanceCounter",
        "QueryPerformanceFrequency",
        "GetTickCount",
        "GetTickCount64",
        "timeGetTime",
        "timeBeginPeriod",
        "timeEndPeriod",
        "WaitForSingleObject",
        "WaitForSingleObjectEx",
        "MsgWaitForMultipleObjects",
        "DwmFlush",
        "SDL_Delay",
        "SDL_GetTicks",
        "SDL_GetPerformanceCounter",
        "SDL_GetPerformanceFrequency",
    }
)

GRAPHICS_IMPORT_NAMES: frozenset[str] = frozenset(
    {
        "SwapBuffers",
        "wglSwapBuffers",
        "wglGetProcAddress",
        "wglMakeCurrent",
        "wglCreateContext",
        "eglSwapBuffers",
        "eglSwapInterval",
        "eglGetDisplay",
        "eglGetCurrentDisplay",
        "eglMakeCurrent",
        "eglGetProcAddress",
        "eglInitialize",
        "eglCreateWindowSurface",
        "eglCreateContext",
        "glFinish",
        "glFlush",
        "SDL_GL_SwapWindow",
        "SDL_GL_SetSwapInterval",
        "SDL_GL_GetSwapInterval",
        "Direct3DCreate9",
        "Direct3DCreate9Ex",
        "CreateDXGIFactory",
        "CreateDXGIFactory1",
        "EnumDisplaySettingsA",
        "EnumDisplaySettingsW",
        "ChangeDisplaySettingsA",
        "ChangeDisplaySettingsW",
    }
)

INTERESTING_STRING_RE = re.compile(
    rb"[ -~]{5,140}"
)
INTERESTING_KEYWORDS = (
    b"wglSwapInterval",
    b"SwapInterval",
    b"SwapBuffers",
    b"RefreshRate",
    b"refresh_rate",
    b"netbook",
    b"NetbookMode",
    b"fps",
    b"FPS",
    b"vsync",
    b"VSync",
    b"DirectInput8",
    b"SDL_GL_",
    b"RenderThread",
    b"FrameTime",
    b"fixed_dt",
    b"TickRate",
)


def _read_cstr(data: bytes, offset: int, max_len: int = 512) -> str:
    if offset < 0 or offset >= len(data):
        return ""
    end = data.find(b"\x00", offset, min(len(data), offset + max_len))
    if end == -1:
        end = min(len(data), offset + max_len)
    return data[offset:end].decode("ascii", errors="replace")


def _rva_to_offset(sections: list[dict[str, Any]], rva: int) -> int | None:
    if rva == 0:
        return None
    for sec in sections:
        vaddr = sec["virtual_address"]
        span = max(sec["virtual_size"], sec["raw_size"])
        if vaddr <= rva < vaddr + span:
            delta = rva - vaddr
            if delta < sec["raw_size"]:
                return sec["raw_ptr"] + delta
    return None


def parse_pe64(path: Path) -> dict[str, Any]:
    """Read-only pure-stdlib PE64 parser extracting headers, sections, imports, and exports."""
    data = path.read_bytes()
    if len(data) < 0x40 or data[:2] != b"MZ":
        raise ValueError(f"Not a valid PE binary (missing MZ header): {path}")

    pe_off = struct.unpack_from("<I", data, 0x3C)[0]
    if pe_off + 24 > len(data) or data[pe_off : pe_off + 4] != b"PE\x00\x00":
        raise ValueError(f"Invalid PE signature in {path}")

    machine, num_sections, timestamp, _, _, opt_size, characteristics = struct.unpack_from(
        "<HHIIIHH", data, pe_off + 4
    )
    opt_off = pe_off + 24
    if opt_off + opt_size > len(data):
        raise ValueError(f"Truncated optional header in {path}")

    magic = struct.unpack_from("<H", data, opt_off)[0]
    is_pe64 = magic == PE32PLUS_MAGIC and machine == IMAGE_FILE_MACHINE_AMD64
    if not is_pe64:
        raise ValueError(f"Expected PE32+ x64 binary, got machine=0x{machine:04X}, magic=0x{magic:04X}")

    image_base = struct.unpack_from("<Q", data, opt_off + 24)[0]
    num_rva_and_sizes = struct.unpack_from("<I", data, opt_off + 108)[0]
    dd_off = opt_off + 112

    def data_dir(index: int) -> tuple[int, int]:
        if index >= num_rva_and_sizes or dd_off + (index + 1) * 8 > len(data):
            return 0, 0
        return struct.unpack_from("<II", data, dd_off + index * 8)

    export_rva, export_size = data_dir(0)
    import_rva, import_size = data_dir(1)

    sec_off = opt_off + opt_size
    sections: list[dict[str, Any]] = []
    for idx in range(num_sections):
        off = sec_off + idx * 40
        if off + 40 > len(data):
            break
        raw_name, vsize, vaddr, rsize, rptr, _, _, _, _, sec_chars = struct.unpack_from("<8sIIIIIIHHI", data, off)
        name = raw_name.split(b"\x00", 1)[0].decode("ascii", errors="replace")
        sections.append(
            {
                "name": name,
                "virtual_size": vsize,
                "virtual_address": vaddr,
                "raw_size": rsize,
                "raw_ptr": rptr,
                "characteristics": sec_chars,
            }
        )

    # Parse Import Directory.
    imports: dict[str, list[str]] = {}
    imp_off = _rva_to_offset(sections, import_rva)
    if imp_off is not None and import_size > 0:
        pos = imp_off
        while pos + 20 <= len(data):
            orig_first_thunk, _, _, name_rva, first_thunk = struct.unpack_from("<IIIII", data, pos)
            if orig_first_thunk == 0 and name_rva == 0 and first_thunk == 0:
                break
            name_off = _rva_to_offset(sections, name_rva)
            dll_name = _read_cstr(data, name_off) if name_off is not None else ""
            thunk_rva = orig_first_thunk or first_thunk
            thunk_off = _rva_to_offset(sections, thunk_rva)
            funcs: list[str] = []
            if thunk_off is not None:
                tpos = thunk_off
                while tpos + 8 <= len(data):
                    entry = struct.unpack_from("<Q", data, tpos)[0]
                    if entry == 0:
                        break
                    if entry & (1 << 63):
                        funcs.append(f"ordinal#{entry & 0xFFFF}")
                    else:
                        hint_off = _rva_to_offset(sections, entry & 0x7FFFFFFF)
                        if hint_off is not None and hint_off + 2 < len(data):
                            funcs.append(_read_cstr(data, hint_off + 2))
                    tpos += 8
            if dll_name:
                imports[dll_name] = funcs
            pos += 20

    # Parse Export Directory.
    exports: list[dict[str, Any]] = []
    exp_off = _rva_to_offset(sections, export_rva)
    if exp_off is not None and export_size > 0 and exp_off + 40 <= len(data):
        (
            _,
            _,
            _,
            _,
            ord_base,
            num_funcs,
            num_names,
            addr_funcs_rva,
            addr_names_rva,
            addr_ords_rva,
        ) = struct.unpack_from("<IIIIIIIII I".replace(" ", ""), data, exp_off)
        funcs_off = _rva_to_offset(sections, addr_funcs_rva)
        names_off = _rva_to_offset(sections, addr_names_rva)
        ords_off = _rva_to_offset(sections, addr_ords_rva)
        if funcs_off is not None and names_off is not None and ords_off is not None:
            for i in range(num_names):
                if names_off + (i + 1) * 4 > len(data) or ords_off + (i + 1) * 2 > len(data):
                    break
                name_rva = struct.unpack_from("<I", data, names_off + i * 4)[0]
                ord_idx = struct.unpack_from("<H", data, ords_off + i * 2)[0]
                fn_name_off = _rva_to_offset(sections, name_rva)
                fn_name = _read_cstr(data, fn_name_off) if fn_name_off is not None else ""
                fn_rva = 0
                forwarder = None
                if ord_idx < num_funcs and funcs_off + (ord_idx + 1) * 4 <= len(data):
                    fn_rva = struct.unpack_from("<I", data, funcs_off + ord_idx * 4)[0]
                    if export_rva <= fn_rva < export_rva + export_size:
                        fwd_off = _rva_to_offset(sections, fn_rva)
                        if fwd_off is not None:
                            forwarder = _read_cstr(data, fwd_off)
                exports.append(
                    {
                        "name": fn_name,
                        "ordinal": ord_base + ord_idx,
                        "rva": fn_rva,
                        "forwarder": forwarder,
                    }
                )

    non_system_imports = sorted(
        dll for dll in imports
        if dll.lower() not in SYSTEM_DLL_ALLOWLIST and not dll.lower().startswith("api-ms-win-crt-")
    )
    return {
        "path": str(path),
        "size_bytes": len(data),
        "arch": "x64",
        "timestamp": timestamp,
        "characteristics": characteristics,
        "image_base": f"0x{image_base:X}",
        "sections": sections,
        "imports": imports,
        "exports": exports,
        "non_system_imports": non_system_imports,
    }


def find_rip_xrefs(
    data: bytes, pe: dict[str, Any], target_rvas: Sequence[int]
) -> dict[int, list[dict[str, Any]]]:
    """Find common x64 RIP-relative instructions that reference the requested RVAs."""
    opcode_prefixes = (
        b"\xF3\x0F\x10",  # movss
        b"\xF2\x0F\x10",  # movsd
        b"\x0F\x2F",        # comiss
        b"\xF3\x0F\x59",  # mulss
        b"\x48\x8D",        # lea
        b"\x4C\x8D",        # lea
        b"\x48\x8B",        # mov
        b"\x8B",              # mov
    )
    targets = set(target_rvas)
    results: dict[int, list[dict[str, Any]]] = {target: [] for target in target_rvas}
    if not targets:
        return results
    for sec in pe.get("sections", []):
        if sec.get("name") != ".text":
            continue
        raw_start = sec["raw_ptr"]
        raw_end = min(len(data), raw_start + sec["raw_size"])
        text_rva = sec["virtual_address"]
        for disp_offset in range(raw_start + 4, raw_end - 3):
            modrm = data[disp_offset - 1]
            if modrm & 0xC7 != 0x05:
                continue
            instr_prefix = None
            for prefix in opcode_prefixes:
                candidate_start = disp_offset - 1 - len(prefix)
                if candidate_start >= raw_start and data[candidate_start : candidate_start + len(prefix)] == prefix:
                    instr_prefix = prefix
                    break
            if instr_prefix is None:
                continue
            instr_start = disp_offset - 1 - len(instr_prefix)
            instr_rva = text_rva + (instr_start - raw_start)
            instr_len = (disp_offset + 4) - instr_start
            displacement = struct.unpack_from("<i", data, disp_offset)[0]
            target_rva = instr_rva + instr_len + displacement
            if target_rva not in targets or len(results[target_rva]) >= 20:
                continue
            inst_end = disp_offset + 4
            results[target_rva].append(
                {
                    "target_rva": target_rva,
                    "text_rva": instr_rva,
                    "bytes_hex": data[instr_start:inst_end].hex(),
                    "context_before_hex": data[max(raw_start, instr_start - 8):instr_start].hex(),
                    "context_after_hex": data[inst_end:min(raw_end, inst_end + 8)].hex(),
                }
            )
    return results


def _normalize_dll_filter(dll_filter: Sequence[str] | None) -> set[str] | None:
    if not dll_filter:
        return None
    names = {Path(name.replace("\\", "/")).name.lower() for name in dll_filter}
    return {name if name.endswith(".dll") else f"{name}.dll" for name in names}


def _find_dst_game_home(explicit: str | None = None) -> Path | None:
    if explicit:
        p = Path(explicit).expanduser()
        return p if p.is_dir() else None
    env_home = os.environ.get("DST_GAME_HOME")
    if env_home:
        p = Path(env_home).expanduser()
        if p.is_dir():
            return p
    # Reuse dst_graph locator if available.
    try:
        import importlib.util

        graph_py = Path(__file__).resolve().parent / "dst_graph.py"
        spec = importlib.util.spec_from_file_location("_dst_graph_helper", graph_py)
        if spec and spec.loader:
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            if hasattr(mod, "locate_game_home"):
                found = mod.locate_game_home()
                if found:
                    return Path(found)
    except Exception:
        pass
    for drive in ("C", "D", "E", "F"):
        for rel in (
            r"Program Files (x86)\Steam\steamapps\common\Don't Starve Together",
            r"SteamLibrary\steamapps\common\Don't Starve Together",
            r"steam\steamapps\common\Don't Starve Together",
            r"Games\Steam\steamapps\common\Don't Starve Together",
        ):
            cand = Path(f"{drive}:\\{rel}")
            if (cand / "bin64" / "dontstarve_steam_x64.exe").is_file():
                return cand
    return None


def inspect_game_binary(
    binary_path: Path,
    max_strings: int = 80,
    *,
    dll_filter: Sequence[str] | None = None,
    xref_rvas: Sequence[int] = (),
) -> dict[str, Any]:
    """Read-only inspection of a DST client binary (e.g. dontstarve_steam_x64.exe)."""
    pe = parse_pe64(binary_path)
    data = binary_path.read_bytes()
    selected_dlls = _normalize_dll_filter(dll_filter)
    selected_dll_imports = {
        dll: funcs
        for dll, funcs in pe["imports"].items()
        if selected_dlls is None or Path(dll).name.lower() in selected_dlls
    }
    imports = selected_dll_imports if selected_dlls is not None else pe["imports"]

    timing_hits: dict[str, list[str]] = {}
    graphics_hits: dict[str, list[str]] = {}
    proxy_candidates: dict[str, list[str]] = {}
    for dll, funcs in imports.items():
        t_matches = [f for f in funcs if f in TIMING_IMPORT_NAMES]
        if t_matches:
            timing_hits[dll] = sorted(t_matches)
        g_matches = [f for f in funcs if f in GRAPHICS_IMPORT_NAMES]
        if g_matches:
            graphics_hits[dll] = sorted(g_matches)
        if dll.lower() in ("dinput8.dll", "version.dll", "winmm.dll", "dwmapi.dll"):
            proxy_candidates[dll] = sorted(funcs)

    # Scan read-only data sections for relevant engine strings & 1/60 / 1/30 float constants.
    matched_strings: list[dict[str, Any]] = []
    seen_strings: set[str] = set()
    frame_constants: list[dict[str, Any]] = []
    targets = (
        ("f32_1_over_60", struct.pack("<f", 1.0 / 60.0)),
        ("f64_1_over_60", struct.pack("<d", 1.0 / 60.0)),
        ("f32_1_over_30", struct.pack("<f", 1.0 / 30.0)),
        ("f64_1_over_30", struct.pack("<d", 1.0 / 30.0)),
        ("f64_16_6667ms", struct.pack("<d", 1000.0 / 60.0)),
    )
    for sec in pe["sections"]:
        if sec["name"] not in (".rdata", ".data", ".text"):
            continue
        blob = data[sec["raw_ptr"] : sec["raw_ptr"] + sec["raw_size"]]
        if sec["name"] in (".rdata", ".data"):
            for label, needle in targets:
                count = blob.count(needle)
                if count:
                    first_off = blob.find(needle)
                    frame_constants.append(
                        {
                            "section": sec["name"],
                            "constant": label,
                            "count": count,
                            "first_rva": f"0x{sec['virtual_address'] + first_off:X}",
                        }
                    )
            for match in INTERESTING_STRING_RE.finditer(blob):
                raw = match.group(0)
                if any(kw in raw for kw in INTERESTING_KEYWORDS):
                    text = raw.decode("ascii", errors="replace")
                    if text not in seen_strings:
                        seen_strings.add(text)
                        matched_strings.append(
                            {
                                "section": sec["name"],
                                "rva": f"0x{sec['virtual_address'] + match.start():X}",
                                "value": text,
                            }
                        )
                        if len(matched_strings) >= max_strings:
                            break
        if len(matched_strings) >= max_strings:
            break

    return {
        "ok": True,
        "binary_name": binary_path.name,
        "arch": pe["arch"],
        "size_bytes": pe["size_bytes"],
        "image_base": pe["image_base"],
        "section_names": [s["name"] for s in pe["sections"]],
        "imported_dlls": sorted(imports.keys()),
        "imports": imports,
        "selected_dll_imports": selected_dll_imports,
        "proxy_candidates": proxy_candidates,
        "graphics_imports": graphics_hits,
        "timing_imports": timing_hits,
        "frame_constants": frame_constants,
        "engine_strings": matched_strings,
        "xref_results": {
            f"0x{rva:X}": xref_hits
            for rva, xref_hits in find_rip_xrefs(data, pe, xref_rvas).items()
        },
    }


def _probe_compiler(kind: str, exe: Path) -> dict[str, Any] | None:
    if not exe.is_file():
        return None
    cmd = [str(exe), "version"] if kind == "zig" else [str(exe), "--version"]
    if kind == "msvc":
        cmd = [str(exe)]
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
        first_line = (proc.stdout or "").strip().splitlines()[0] if (proc.stdout or "").strip() else ""
        return {"kind": kind, "path": str(exe), "version": first_line}
    except Exception:
        return None


def find_cpp_compiler(explicit: str | None = None) -> dict[str, Any] | None:
    """Discover an available x64 C++ compiler without hardcoding personal paths."""
    candidates: list[tuple[str, Path]] = []

    def add_candidate(raw: str | Path) -> None:
        p = Path(raw).expanduser()
        low = p.name.lower()
        if "zig" in low:
            candidates.append(("zig", p))
        elif "clang" in low:
            candidates.append(("clang++", p))
        elif "g++" in low:
            candidates.append(("g++", p))
        elif low == "cl.exe" or low == "cl":
            candidates.append(("msvc", p))
        else:
            candidates.append(("clang++", p))

    if explicit:
        add_candidate(explicit)
    env_cc = os.environ.get("DST_CPP_COMPILER")
    if env_cc:
        add_candidate(env_cc)

    for tool, kind in (("zig", "zig"), ("clang++", "clang++"), ("g++", "g++"), ("cl", "msvc")):
        found = shutil.which(tool)
        if found:
            candidates.append((kind, Path(found)))

    # Standard OS install locations (generic only).
    for kind, std_path in (
        ("clang++", Path(r"C:\Program Files\LLVM\bin\clang++.exe")),
        ("g++", Path(r"C:\msys64\mingw64\bin\g++.exe")),
        ("g++", Path(r"C:\msys64\ucrt64\bin\g++.exe")),
        ("g++", Path(r"C:\mingw64\bin\g++.exe")),
    ):
        if std_path.is_file():
            candidates.append((kind, std_path))

    seen: set[str] = set()
    for kind, path in candidates:
        key = str(path).lower()
        if key in seen:
            continue
        seen.add(key)
        info = _probe_compiler(kind, path)
        if info is not None:
            return info
    return None


def build_native_dll(
    sources: Sequence[Path],
    output_dll: Path,
    *,
    def_file: Path | None = None,
    include_dirs: Sequence[Path] = (),
    libs: Sequence[str] = (),
    defines: Sequence[str] = (),
    compiler: str | None = None,
    expected_exports: Sequence[str] = (),
    allow_external_runtime: bool = False,
    win32: bool = False,
    zig: bool = False,
) -> dict[str, Any]:
    """Compile C++ sources into a standalone Windows x64 DLL and validate PE64 ABI."""
    cc = find_cpp_compiler(compiler)
    if zig and (cc is None or cc["kind"] != "zig"):
        zig_path = shutil.which("zig")
        cc = find_cpp_compiler(zig_path) if zig_path else None
    if cc is None:
        return {
            "ok": False,
            "error": "No C++ compiler found. Pass --compiler or set DST_CPP_COMPILER (zig, clang++, g++, or cl).",
        }

    if not sources:
        return {"ok": False, "error": "No C++ source files provided."}
    for src in sources:
        if not src.is_file():
            return {"ok": False, "error": f"Source file not found: {src}"}
    if def_file is not None and not def_file.is_file():
        return {"ok": False, "error": f"Module definition (.def) file not found: {def_file}"}

    output_dll.parent.mkdir(parents=True, exist_ok=True)
    kind = cc["kind"]
    cc_path = cc["path"]

    if kind == "zig":
        cmd = [
            cc_path,
            "c++",
            "-target",
            "x86_64-windows-gnu",
            "-shared",
            "-O2",
            "-std=c++20",
            "-fno-exceptions",
            "-fno-rtti",
        ]
        for inc in include_dirs:
            cmd.extend(["-I", str(inc)])
        for d in defines:
            cmd.append(f"-D{d}")
        cmd.extend(str(s) for s in sources)
        if def_file is not None:
            cmd.append(str(def_file))
        cmd.extend(["-o", str(output_dll)])
        for lib in libs:
            cmd.append(f"-l{lib}")
    elif kind in ("g++", "clang++"):
        cmd = [cc_path]
        if win32 and kind == "clang++":
            cmd.append("--target=x86_64-windows-gnu")
        cmd.extend([
            "-shared",
            "-O2",
            "-std=c++20",
            "-fno-exceptions",
            "-fno-rtti",
            "-static-libgcc",
            "-static-libstdc++",
        ])
        for inc in include_dirs:
            cmd.extend(["-I", str(inc)])
        for d in defines:
            cmd.append(f"-D{d}")
        cmd.extend(str(s) for s in sources)
        if def_file is not None:
            cmd.append(str(def_file))
        cmd.extend(["-o", str(output_dll)])
        for lib in libs:
            cmd.append(f"-l{lib}")
    else:
        cmd = [cc_path, "/nologo", "/O2", "/std:c++20", "/LD", "/MT"]
        for inc in include_dirs:
            cmd.append(f"/I{inc}")
        for d in defines:
            cmd.append(f"/D{d}")
        cmd.extend(str(s) for s in sources)
        cmd.append(f"/Fe:{output_dll}")
        cmd.append("/link")
        if def_file is not None:
            cmd.append(f"/DEF:{def_file}")
        for lib in libs:
            cmd.append(lib if lib.lower().endswith(".lib") else f"{lib}.lib")

    proc = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    if proc.returncode != 0 or not output_dll.is_file():
        return {
            "ok": False,
            "compiler": cc,
            "returncode": proc.returncode,
            "output": (proc.stdout or "")[-4000:],
        }

    pe = parse_pe64(output_dll)
    exported_names = {e["name"] for e in pe["exports"] if e.get("name")}
    missing_exports = [name for name in expected_exports if name not in exported_names]
    disallowed_deps = [] if allow_external_runtime else pe["non_system_imports"]
    abi_ok = (len(missing_exports) == 0) and (len(disallowed_deps) == 0)

    return {
        "ok": abi_ok,
        "compiler": cc,
        "output_dll": str(output_dll),
        "size_bytes": pe["size_bytes"],
        "arch": pe["arch"],
        "exports": sorted(exported_names),
        "missing_exports": missing_exports,
        "imports": sorted(pe["imports"].keys()),
        "non_system_imports": disallowed_deps,
        "build_log": (proc.stdout or "").strip()[-2000:],
    }


def verify_native_dll(
    dll_path: Path,
    *,
    expected_exports: Sequence[str] = (),
    load_test: bool = True,
) -> dict[str, Any]:
    """Validate PE64 structure, exports, standalone deps, and isolated LoadLibrary/FreeLibrary."""
    if not dll_path.is_file():
        return {"ok": False, "error": f"DLL not found: {dll_path}"}

    pe = parse_pe64(dll_path)
    exported_names = {e["name"] for e in pe["exports"] if e.get("name")}
    missing_exports = [name for name in expected_exports if name not in exported_names]
    non_sys = pe["non_system_imports"]

    load_result: dict[str, Any] = {"ran": False, "ok": True}
    if load_test and sys.platform == "win32":
        probe_code = (
            "import ctypes, json, sys\n"
            "dll_path = sys.argv[1]\n"
            "exports = json.loads(sys.argv[2])\n"
            "k32 = ctypes.WinDLL('kernel32', use_last_error=True)\n"
            "k32.LoadLibraryW.argtypes = [ctypes.c_wchar_p]\n"
            "k32.LoadLibraryW.restype = ctypes.c_void_p\n"
            "k32.GetProcAddress.argtypes = [ctypes.c_void_p, ctypes.c_char_p]\n"
            "k32.GetProcAddress.restype = ctypes.c_void_p\n"
            "k32.FreeLibrary.argtypes = [ctypes.c_void_p]\n"
            "k32.FreeLibrary.restype = ctypes.c_int\n"
            "h = k32.LoadLibraryW(dll_path)\n"
            "if not h:\n"
            "    print(json.dumps({'ok': False, 'error': f'LoadLibraryW failed (err={ctypes.get_last_error()})'}))\n"
            "    sys.exit(1)\n"
            "resolved = {}\n"
            "missing = []\n"
            "for name in exports:\n"
            "    addr = k32.GetProcAddress(h, name.encode('ascii'))\n"
            "    resolved[name] = bool(addr)\n"
            "    if not addr: missing.append(name)\n"
            "freed = bool(k32.FreeLibrary(h))\n"
            "print(json.dumps({'ok': len(missing) == 0 and freed, 'resolved': resolved, 'missing': missing, 'freed': freed}))\n"
            "sys.exit(0 if (len(missing) == 0 and freed) else 1)\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", probe_code, str(dll_path.resolve()), json.dumps(list(expected_exports))],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
        )
        try:
            parsed = json.loads((proc.stdout or "").strip().splitlines()[-1])
        except Exception:
            parsed = {"ok": False, "error": (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()}
        load_result = {"ran": True, **parsed, "returncode": proc.returncode}

    ok = (len(missing_exports) == 0) and (len(non_sys) == 0) and bool(load_result.get("ok"))
    return {
        "ok": ok,
        "dll": str(dll_path),
        "arch": pe["arch"],
        "size_bytes": pe["size_bytes"],
        "exports": sorted(exported_names),
        "missing_exports": missing_exports,
        "non_system_imports": non_sys,
        "load_test": load_result,
    }


def _parse_rva(value: str) -> int:
    try:
        return int(value, 0)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("RVA must be an integer (decimal or 0x-prefixed hex)") from exc


def _emit(payload: dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="DST Mod Studio native x64 companion toolchain (read-only PE64 inspect, build, and ABI verify)."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_doc = sub.add_parser("doctor", help="Check available C++ compiler toolchains.")
    p_doc.add_argument("--compiler", help="Explicit C++ compiler path (zig, clang++, g++, cl).")
    p_doc.add_argument("--json", action="store_true")

    p_ins = sub.add_parser("inspect", help="Read-only PE64 analysis of DST client executable.")
    p_ins.add_argument("--binary", help="Explicit path to PE64 binary (default: auto-detect dontstarve_steam_x64.exe).")
    p_ins.add_argument("--game-home", help="Explicit DST installation directory.")
    p_ins.add_argument("--max-strings", type=int, default=80)
    p_ins.add_argument("--dll", action="append", default=[], help="Limit import reporting to this DLL (repeatable).")
    p_ins.add_argument("--xref-rva", action="append", default=[], type=_parse_rva, help="Find rel32/RIP-relative references to this RVA (repeatable; decimal or hex).")
    p_ins.add_argument("--json", action="store_true")

    p_bld = sub.add_parser("build", help="Compile native C++ proxy DLL and verify PE64 exports.")
    p_bld.add_argument("--manifest", help="Path to native/build.json manifest.")
    p_bld.add_argument("--source", action="append", default=[], help="C++ source file(s).")
    p_bld.add_argument("--def", dest="def_file", help="Module definition (.def) file.")
    p_bld.add_argument("--include", action="append", default=[], help="Include directory(s).")
    p_bld.add_argument("--lib", action="append", default=[], help="Linker library name(s).")
    p_bld.add_argument("--define", action="append", default=[], help="Preprocessor macro(s).")
    p_bld.add_argument("--out", help="Output DLL path.")
    p_bld.add_argument("--compiler", help="Explicit C++ compiler path.")
    p_bld.add_argument("--expect-export", action="append", default=[], help="Required export symbol(s).")
    p_bld.add_argument("--allow-external-runtime", action="store_true")
    p_bld.add_argument("--win32", action="store_true", help="Target Windows x64 when using clang++.")
    p_bld.add_argument("--zig", action="store_true", help="Require the Zig C++ compiler.")
    p_bld.add_argument("--json", action="store_true")

    p_ver = sub.add_parser("verify-dll", help="Verify PE64 exports, standalone deps, and isolated LoadLibrary.")
    p_ver.add_argument("dll", help="Path to compiled x64 DLL.")
    p_ver.add_argument("--expect-export", action="append", default=[])
    p_ver.add_argument("--no-load-test", action="store_true")
    p_ver.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)

    if args.command == "doctor":
        cc = find_cpp_compiler(args.compiler)
        payload = {"ok": cc is not None, "compiler": cc}
        _emit(payload, args.json)
        return 0 if payload["ok"] else 1

    if args.command == "inspect":
        if args.binary:
            bin_path = Path(args.binary).expanduser()
        else:
            gh = _find_dst_game_home(args.game_home)
            if gh is None:
                _emit({"ok": False, "error": "Could not locate DST installation. Pass --game-home or --binary."}, args.json)
                return 2
            bin_path = gh / "bin64" / "dontstarve_steam_x64.exe"
        if not bin_path.is_file():
            _emit({"ok": False, "error": f"Binary not found: {bin_path}"}, args.json)
            return 2
        try:
            payload = inspect_game_binary(
                bin_path,
                max_strings=args.max_strings,
                dll_filter=args.dll,
                xref_rvas=args.xref_rva,
            )
        except Exception as exc:
            _emit({"ok": False, "error": str(exc)}, args.json)
            return 2
        _emit(payload, args.json)
        return 0

    if args.command == "build":
        sources = [Path(s) for s in args.source]
        def_file = Path(args.def_file) if args.def_file else None
        include_dirs = [Path(i) for i in args.include]
        libs = list(args.lib)
        defines = list(args.define)
        out_dll = Path(args.out) if args.out else None
        expected_exports = list(args.expect_export)

        if args.manifest:
            mpath = Path(args.manifest).expanduser().resolve()
            base = mpath.parent
            manifest = json.loads(mpath.read_text(encoding="utf-8"))
            sources = [base / s for s in manifest.get("sources", [])] + sources
            if not def_file and manifest.get("def_file"):
                def_file = base / manifest["def_file"]
            include_dirs = [base / i for i in manifest.get("include_dirs", [])] + include_dirs
            libs = list(manifest.get("libs", [])) + libs
            defines = list(manifest.get("defines", [])) + defines
            if out_dll is None and manifest.get("output"):
                out_dll = base / manifest["output"]
            expected_exports = list(manifest.get("expected_exports", [])) + expected_exports

        if out_dll is None:
            _emit({"ok": False, "error": "Missing --out or manifest output path."}, args.json)
            return 2

        payload = build_native_dll(
            sources,
            out_dll,
            def_file=def_file,
            include_dirs=include_dirs,
            libs=libs,
            defines=defines,
            compiler=args.compiler,
            expected_exports=expected_exports,
            allow_external_runtime=args.allow_external_runtime,
            win32=args.win32,
            zig=args.zig,
        )
        _emit(payload, args.json)
        return 0 if payload["ok"] else 1

    if args.command == "verify-dll":
        payload = verify_native_dll(
            Path(args.dll),
            expected_exports=args.expect_export,
            load_test=not args.no_load_test,
        )
        _emit(payload, args.json)
        return 0 if payload["ok"] else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
