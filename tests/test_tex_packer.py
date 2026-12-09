from __future__ import annotations

import importlib.util
import json
import struct
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("dst_tex_packer", ROOT / "scripts" / "dst_tex_packer.py")
packer = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(packer)


def png_chunk(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload) & 0xffffffff)


def make_png(path: Path, width: int, height: int, color_type: int, rows: list[bytes]) -> None:
    channels = {2: 3, 6: 4}[color_type]
    raw = b"".join(b"\0" + row for row in rows)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + png_chunk(b"IHDR", ihdr)
        + png_chunk(b"IDAT", zlib.compress(raw))
        + png_chunk(b"IEND", b"")
    )


class TexPackerTests(unittest.TestCase):
    def test_rgba_ktex_header_xml_and_asset_audit(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "rgba.png"
            # Two rows with distinct colors also exercise the required Y flip.
            make_png(source, 2, 2, 6, [bytes((255, 0, 0, 255, 0, 255, 0, 128)), bytes((0, 0, 255, 255, 255, 255, 255, 0))])
            output = root / "build"
            mod = root / "mod"
            result = packer.pack(source, output, "test_icon", size=2, inject_mod=mod)
            tex = Path(result["tex"]).read_bytes()
            self.assertEqual(tex[:4], b"KTEX")
            header = struct.unpack_from("<I", tex, 4)[0]
            self.assertEqual((header >> 4) & 0x1f, 4)  # RGBA, uncompressed
            self.assertEqual((header >> 9) & 0x0f, 1)  # 2D
            self.assertEqual((header >> 13) & 0x1f, 2)  # full 2x2 mip chain
            self.assertEqual(struct.unpack_from("<HHHI", tex, 8), (2, 2, 8, 16))
            self.assertEqual(struct.unpack_from("<HHHI", tex, 18), (1, 1, 4, 4))
            # Mipmap headers precede payloads; each level is stored bottom-up.
            self.assertEqual(tex[28:32], bytes((0, 0, 255, 255)))
            atlas = Path(result["xml"])
            xml_root = ET.parse(atlas).getroot()
            self.assertEqual(xml_root.tag, "Atlas")
            self.assertEqual(xml_root.find("Texture").get("filename"), "test_icon.tex")
            elem = xml_root.find("./Elements/Element")
            self.assertEqual(elem.get("name"), "test_icon.tex")
            self.assertEqual((elem.get("u1"), elem.get("u2"), elem.get("v1"), elem.get("v2")), ("0", "1", "0", "1"))
            audit = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "dst_asset_audit.py"), str(mod), "--json"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(audit.returncode, 0, audit.stdout + audit.stderr)
            report = json.loads(audit.stdout)
            self.assertEqual(report["counts"]["error"], 0, audit.stdout)

    def test_rgb_png_expands_opaque_alpha(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "rgb.png"
            make_png(source, 1, 1, 2, [bytes((12, 34, 56))])
            width, height, rgba = packer.decode_png(source)
            self.assertEqual((width, height, rgba), (1, 1, bytes((12, 34, 56, 255))))

    def test_bilinear_resize_uses_premultiplied_alpha(self) -> None:
        pixels = bytes((255, 0, 0, 0, 0, 0, 255, 255))
        resized = packer.resize_rgba(2, 1, pixels, 1)
        self.assertEqual(resized, bytes((0, 0, 255, 128)))

    def test_all_png_filters_are_decoded(self) -> None:
        # A single-pixel row gives every filter the same valid reconstructed value.
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "filters.png"
            target = bytes((31, 63, 127))
            encoded_rows = []
            prior = bytes(3)
            for kind in range(5):
                if kind == 0:
                    encoded = target
                elif kind == 1:
                    encoded = bytes((target[i] - (target[i - 3] if i >= 3 else 0)) & 255 for i in range(3))
                elif kind == 2:
                    encoded = bytes((target[i] - prior[i]) & 255 for i in range(3))
                elif kind == 3:
                    encoded = bytes((target[i] - ((prior[i]) >> 1)) & 255 for i in range(3))
                else:
                    encoded = bytes((target[i] - prior[i]) & 255 for i in range(3))
                encoded_rows.append(bytes((kind,)) + encoded)
                prior = target
            raw = b"".join(encoded_rows)
            ihdr = struct.pack(">IIBBBBB", 1, 5, 8, 2, 0, 0, 0)
            source.write_bytes(b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", ihdr) + png_chunk(b"IDAT", zlib.compress(raw)) + png_chunk(b"IEND", b""))
            width, height, rgba = packer.decode_png(source)
            self.assertEqual((width, height), (1, 5))
            self.assertEqual(rgba, bytes((31, 63, 127, 255)) * 5)


if __name__ == "__main__":
    unittest.main()
