from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import dst_native  # noqa: E402


def _make_minimal_pe64(path: Path) -> None:
    """Create a valid minimal PE32+ x64 file with a .rdata section for offline parser tests."""
    buf = bytearray(0x600)
    buf[0:2] = b"MZ"
    pe_off = 0x80
    struct.pack_into("<I", buf, 0x3C, pe_off)
    buf[pe_off : pe_off + 4] = b"PE\x00\x00"
    # COFF: AMD64, 1 section, optional header size = 0xF0
    struct.pack_into("<HHIIIHH", buf, pe_off + 4, 0x8664, 1, 0, 0, 0, 0xF0, 0x2022)
    opt_off = pe_off + 24
    struct.pack_into("<H", buf, opt_off, 0x20B)  # PE32+
    struct.pack_into("<Q", buf, opt_off + 24, 0x140000000)
    struct.pack_into("<I", buf, opt_off + 108, 16)
    sec_off = opt_off + 0xF0
    struct.pack_into("<8sIIIIIIHHI", buf, sec_off, b".rdata\x00\x00", 0x200, 0x1000, 0x200, 0x200, 0, 0, 0, 0, 0x40000040)
    # Write a recognizable engine string and 1/60 float inside .rdata
    payload = b"wglSwapIntervalEXT\x00" + struct.pack("<f", 1.0 / 60.0) + b"\x00NetbookMode\x00"
    buf[0x200 : 0x200 + len(payload)] = payload
    path.write_bytes(bytes(buf))


def _make_pe64_with_rip_movss(path: Path) -> tuple[bytes, dict]:
    """Create .text containing movss xmm0, [rip + disp32] and a .rdata target."""
    buf = bytearray(0x600)
    buf[:2] = b"MZ"
    pe_off = 0x80
    struct.pack_into("<I", buf, 0x3C, pe_off)
    buf[pe_off : pe_off + 4] = b"PE\x00\x00"
    struct.pack_into("<HHIIIHH", buf, pe_off + 4, 0x8664, 2, 0, 0, 0, 0xF0, 0x2022)
    opt_off = pe_off + 24
    struct.pack_into("<H", buf, opt_off, 0x20B)
    struct.pack_into("<Q", buf, opt_off + 24, 0x140000000)
    struct.pack_into("<I", buf, opt_off + 108, 16)
    sec_off = opt_off + 0xF0
    struct.pack_into("<8sIIIIIIHHI", buf, sec_off, b".text\x00\x00\x00", 0x200, 0x1000, 0x200, 0x200, 0, 0, 0, 0, 0x60000020)
    struct.pack_into("<8sIIIIIIHHI", buf, sec_off + 40, b".rdata\x00\x00", 0x200, 0x2000, 0x200, 0x400, 0, 0, 0, 0, 0x40000040)
    instr_offset = 0x210
    instr_rva = 0x1000 + (instr_offset - 0x200)
    target_rva = 0x2000
    instruction = b"\xF3\x0F\x10\x05" + struct.pack("<i", target_rva - (instr_rva + 8))
    buf[instr_offset : instr_offset + len(instruction)] = instruction
    buf[0x400:0x404] = struct.pack("<f", 1.0 / 60.0)
    path.write_bytes(bytes(buf))
    return bytes(buf), {"sections": [
        {"name": ".text", "virtual_address": 0x1000, "raw_ptr": 0x200, "raw_size": 0x200, "characteristics": 0x60000020},
        {"name": ".rdata", "virtual_address": 0x2000, "raw_ptr": 0x400, "raw_size": 0x200, "characteristics": 0x40000040},
    ]}


class TestDstNative(unittest.TestCase):
    def test_parse_pe64_and_inspect_synthetic_binary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "fake_x64.exe"
            _make_minimal_pe64(exe)
            pe = dst_native.parse_pe64(exe)
            self.assertEqual("x64", pe["arch"])
            self.assertEqual("0x140000000", pe["image_base"])
            self.assertEqual([".rdata"], [s["name"] for s in pe["sections"]])
            self.assertEqual([], pe["exports"])

            report = dst_native.inspect_game_binary(exe)
            self.assertTrue(report["ok"])
            strings = {item["value"] for item in report["engine_strings"]}
            self.assertIn("wglSwapIntervalEXT", strings)
            self.assertIn("NetbookMode", strings)
            consts = {c["constant"] for c in report["frame_constants"]}
            self.assertIn("f32_1_over_60", consts)

    def test_cli_inspect_json_on_synthetic_pe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "fake_x64.exe"
            _make_minimal_pe64(exe)
            proc = subprocess.run(
                [sys.executable, str(ROOT / "dst.py"), "native", "inspect", "--binary", str(exe), "--json"],
                cwd=ROOT,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
            self.assertEqual(0, proc.returncode, proc.stderr + proc.stdout)
            data = json.loads(proc.stdout)
            self.assertTrue(data["ok"])
            self.assertEqual("x64", data["arch"])

    def test_find_rip_xrefs_matches_rip_relative_movss(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "rip_xref.exe"
            data, pe = _make_pe64_with_rip_movss(exe)
            target_rva = 0x2000
            hits = dst_native.find_rip_xrefs(data, pe, [target_rva])
            self.assertEqual(1, len(hits[target_rva] if isinstance(hits, dict) else hits))
            hit = hits[target_rva][0] if isinstance(hits, dict) else hits[0]
            self.assertEqual(target_rva, hit["target_rva"])
            self.assertEqual(0x1010, hit["text_rva"])
            self.assertTrue(hit["bytes_hex"].lower().startswith("f30f1005"))
            self.assertIn("context_before_hex", hit)
            self.assertIn("context_after_hex", hit)

    def test_inspect_game_binary_filters_selected_dlls(self) -> None:
        from unittest.mock import patch

        fake_pe = {
            "arch": "x64", "size_bytes": 16, "image_base": "0x140000000",
            "sections": [],
            "imports": {
                "libEGL.dll": ["eglSwapBuffers", "eglInitialize"],
                "KERNEL32.dll": ["Sleep", "GetTickCount"],
            },
        }
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "imports.exe"
            binary.write_bytes(b"synthetic")
            with patch.object(dst_native, "parse_pe64", return_value=fake_pe):
                report = dst_native.inspect_game_binary(binary, dll_filter=["libEGL.dll"])
        self.assertEqual({"libEGL.dll": ["eglSwapBuffers", "eglInitialize"]}, report["selected_dll_imports"])

    @unittest.skipUnless(os.environ.get("DST_CPP_COMPILER"), "DST_CPP_COMPILER is not configured")
    def test_cli_native_build_with_configured_compiler(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "native_probe.cpp"
            source.write_text('extern "C" __declspec(dllexport) int NativeProbe() { return 7; }\n', encoding="utf-8")
            manifest = root / "build.json"
            manifest.write_text(json.dumps({
                "sources": [source.name],
                "def_file": "",
                "libs": [],
                "output": "native_probe.dll",
                "expected_exports": ["NativeProbe"],
            }), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(ROOT / "dst.py"), "native", "build", "--manifest", str(manifest), "--json"],
                cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                encoding="utf-8", errors="replace", timeout=120,
            )
            self.assertEqual(0, proc.returncode, proc.stderr + proc.stdout)
            self.assertTrue(json.loads(proc.stdout)["ok"])
            self.assertTrue((root / "native_probe.dll").is_file())

    def test_verify_dll_missing_file_returns_error(self) -> None:
        res = dst_native.verify_native_dll(Path("__nonexistent_test_file__.dll"), load_test=False)
        self.assertFalse(res["ok"])


if __name__ == "__main__":
    unittest.main()
