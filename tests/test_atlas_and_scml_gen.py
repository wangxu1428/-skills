"""Unit tests for dst_atlas_builder.py and dst_scml_gen.py."""
from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import dst_asset_audit  # noqa: E402
import dst_atlas_builder  # noqa: E402
import dst_lint  # noqa: E402
import dst_scml_gen  # noqa: E402


def write_png(path: Path, width: int, height: int, pixel_fn, color_type: int = 6) -> None:
    """Write a valid 8-bit PNG (RGBA or RGB) using only stdlib."""
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = bytearray()
    for y in range(height):
        rows.append(0)
        for x in range(width):
            r, g, b, a = pixel_fn(x, y)
            rows.extend((r, g, b, a) if color_type == 6 else (r, g, b))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(rows))) + chunk(b"IEND", b""))


def icon_color(i: int) -> tuple[int, int, int, int]:
    return (10 + i * 19 % 230, 240 - i * 17 % 200, 30 + i * 41 % 200, 255)


def make_icons(folder: Path, count: int = 12) -> None:
    for i in range(count):
        color = icon_color(i)

        def fn(x: int, y: int, c=color):
            # distinct border colour so edge extrusion is observable
            if x == 0 or y == 0 or x == 63 or y == 63:
                return (255 - c[0], c[1], 255 - c[2], 255)
            return c

        write_png(folder / f"icon_{i:02d}.png", 64, 64, fn)


def read_ktex(path: Path) -> tuple[int, int, int, bytes]:
    data = path.read_bytes()
    assert data[:4] == b"KTEX", "bad KTEX magic"
    header = struct.unpack_from("<I", data, 4)[0]
    mips = (header >> 13) & 0x1F
    width, height, _pitch, size = struct.unpack_from("<HHHI", data, 8)
    data_start = 8 + 10 * mips
    return width, height, mips, data[data_start:data_start + size]


class TestAtlasBuilder(unittest.TestCase):
    def test_twelve_icons_atlas_lua_and_audit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            make_icons(src, 12)
            mod = root / "mod"
            tex = mod / "images/inventoryimages/pack.tex"
            xml = mod / "images/inventoryimages/pack.xml"
            lua = mod / "scripts/demo_atlas_register.lua"
            res = dst_atlas_builder.build_atlas(
                src, out_tex=tex, out_xml=xml, cell_size=64, padding=2,
                mod_id="demo", lua_out=lua,
            )
            self.assertEqual(res["count"], 12)

            width, height, mips, sheet = read_ktex(tex)
            self.assertEqual((width, height), (res["width"], res["height"]))
            for dim in (width, height):
                self.assertGreaterEqual(dim, 256)
                self.assertEqual(dim & (dim - 1), 0)
            self.assertGreater(mips, 1)

            tree = ET.parse(xml)
            self.assertEqual(tree.getroot().find("Texture").get("filename"), "pack.tex")
            elements = tree.getroot().findall(".//Element")
            self.assertEqual(len(elements), 12)
            rects = []
            for el in elements:
                u1, u2, v1, v2 = (float(el.get(k)) for k in ("u1", "u2", "v1", "v2"))
                self.assertTrue(0 <= u1 < u2 <= 1 and 0 <= v1 < v2 <= 1, el.attrib)
                rects.append((u1, u2, v1, v2))
            for i, a in enumerate(rects):
                for b in rects[i + 1:]:
                    disjoint = a[1] <= b[0] or b[1] <= a[0] or a[3] <= b[2] or b[3] <= a[2]
                    self.assertTrue(disjoint, f"overlapping UVs {a} {b}")

            # KTEX rows are bottom-up: sample the data at each element's UV centre.
            def pixel(px: int, row_bottom_up: int) -> tuple[int, ...]:
                o = (row_bottom_up * width + px) * 4
                return tuple(sheet[o:o + 4])

            names = [el.get("name") for el in elements]
            self.assertEqual(names, [f"icon_{i:02d}.tex" for i in range(12)])
            for i, el in enumerate(elements):
                u1, u2, v1, v2 = (float(el.get(k)) for k in ("u1", "u2", "v1", "v2"))
                cx, cy = int((u1 + u2) / 2 * width), int((v1 + v2) / 2 * height)
                self.assertEqual(pixel(cx, cy), icon_color(i), f"icon {i} UV/V-axis mismatch")

            # Edge extrusion: padding pixels replicate the icon's border pixels (incl. corners).
            for i, info in enumerate(res["elements"]):
                x0, y0 = info["x"], info["y"]

                def top(px: int, py: int) -> tuple[int, ...]:
                    return pixel(px, height - 1 - py)

                for pad in (1, 2):
                    self.assertEqual(top(x0 - pad, y0 + 20), top(x0, y0 + 20))
                    self.assertEqual(top(x0 + 63 + pad, y0 + 20), top(x0 + 63, y0 + 20))
                    self.assertEqual(top(x0 + 20, y0 - pad), top(x0 + 20, y0))
                    self.assertEqual(top(x0 + 20, y0 + 63 + pad), top(x0 + 20, y0 + 63))
                    self.assertEqual(top(x0 - pad, y0 - pad), top(x0, y0))
                    self.assertEqual(top(x0 + 63 + pad, y0 + 63 + pad), top(x0 + 63, y0 + 63))
                self.assertNotEqual(top(x0 - 1, y0 + 20), (0, 0, 0, 0))

            audit = dst_asset_audit.audit_mod_assets(mod)
            self.assertEqual(audit["counts"]["error"], 0, audit["issues"])
            self.assertEqual(audit["counts"]["warning"], 0, audit["issues"])
            self.assertEqual(audit["scanned"]["xml"], 1)

            lua_text = lua.read_text(encoding="utf-8")
            self.assertEqual(lua_text.count("RegisterInventoryItemAtlas("), 12)
            self.assertIn('"images/inventoryimages/pack.xml"', lua_text)
            self.assertIn('if type(GLOBAL) == "table" and type(GLOBAL.resolvefilepath) == "function" then', lua_text)
            self.assertIn("ATLAS_PATH = GLOBAL.resolvefilepath(ATLAS_PATH)", lua_text)
            lint = dst_lint.lint_target(lua, strict=True)
            self.assertTrue(lint["ok"], lint["issues"])
            self.assertEqual(lint["counts"]["error"], 0)
            self.assertEqual(lint["counts"]["warning"], 0)

    def test_minimap_lua_and_explicit_list(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_icons(root / "src", 3)
            files = [root / "src" / f"icon_{i:02d}.png" for i in (2, 0, 1)]
            res = dst_atlas_builder.build_atlas(
                files, out_tex=root / "o/m.tex", out_xml=root / "o/m.xml", cell_size=64,
                atlas_rel_path="images/map_icons/m.xml", lua_out=root / "m.lua", minimap=True,
            )
            self.assertEqual([e["name"] for e in res["elements"]], ["icon_00.tex", "icon_01.tex", "icon_02.tex"])
            text = (root / "m.lua").read_text(encoding="utf-8")
            self.assertIn("AddMinimapAtlas(ATLAS_PATH)", text)
            self.assertNotIn("RegisterInventoryItemAtlas", text)
            self.assertTrue(dst_lint.lint_target(root / "m.lua", strict=True)["ok"])

    def test_validation_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_png(root / "src/Bad-Name.png", 8, 8, lambda x, y: (1, 2, 3, 255))
            with self.assertRaises(ValueError):
                dst_atlas_builder.build_atlas(root / "src", out_tex=root / "a.tex", out_xml=root / "a.xml")
            with self.assertRaises(ValueError):
                dst_atlas_builder.build_atlas(root / "empty_missing", out_tex=root / "a.tex", out_xml=root / "a.xml")
            write_png(root / "ok/good.png", 8, 8, lambda x, y: (1, 2, 3, 255))
            with self.assertRaises(ValueError):
                dst_atlas_builder.build_atlas(root / "ok", out_tex=root / "a.tex", out_xml=root / "a.xml", cell_size=48)

    def test_cli_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_icons(root / "src", 4)
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "dst_atlas_builder.py"), str(root / "src"),
                 "--out-tex", str(root / "o/a.tex"), "--out-xml", str(root / "o/a.xml"),
                 "--atlas-rel", "images/a.xml", "--json"],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(proc.stdout)
            self.assertEqual(data["count"], 4)
            self.assertTrue((root / "o/a.tex").read_bytes().startswith(b"KTEX"))


class TestScmlGen(unittest.TestCase):
    EXPECTED = {
        "ground_item": ("ground_item_demo", ["idle"], "0.5", "0.1", "ground_item_demo"),
        "swap_weapon": ("swap_demo", ["idle"], "0.5", "0.5", "swap_object"),
        "structure_static": ("struct_demo", ["idle", "hit", "burnt"], "0.5", "0.05", "struct_demo"),
    }

    def test_presets_pass_audit(self) -> None:
        for preset, (name, anims, px, py, folder) in self.EXPECTED.items():
            with self.subTest(preset=preset), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                src = root / "art.png"
                write_png(src, 96, 80, lambda x, y: (200, 100, 50, 255 if x % 7 else 0))
                mod = root / "mod"
                out_dir = mod / "exported" / name
                res = dst_scml_gen.generate_scml(src, name=name, preset=preset, out_dir=out_dir)
                self.assertEqual(res["animations"], anims)
                self.assertEqual(res["warnings"], [])
                png = out_dir / folder / f"{name}.png"
                self.assertTrue(png.is_file())

                tree = ET.parse(out_dir / f"{name}.scml")
                spriter = tree.getroot()
                self.assertEqual(spriter.tag, "spriter_data")
                self.assertEqual(spriter.get("scml_version"), "1.0")
                file_el = spriter.find("folder/file")
                self.assertEqual(spriter.find("folder").get("name"), folder)
                self.assertEqual(file_el.get("name"), f"{folder}/{name}.png")
                self.assertEqual((file_el.get("width"), file_el.get("height")), ("96", "80"))
                self.assertEqual((file_el.get("pivot_x"), file_el.get("pivot_y")), (px, py))
                self.assertEqual([a.get("name") for a in spriter.findall("entity/animation")], anims)
                for anim in spriter.findall("entity/animation"):
                    self.assertEqual(int(anim.get("length")) % 33, 0)
                    keys = anim.findall("timeline/key")
                    self.assertTrue(keys)
                    for key in keys:
                        self.assertEqual(int(key.get("time")) % 33, 0)
                        self.assertLess(int(key.get("time")), int(anim.get("length")) + 1)
                    self.assertEqual(len(anim.findall("mainline/key")), len(keys))

                audit = dst_asset_audit.audit_mod_assets(mod)
                self.assertEqual(audit["scanned"]["scml"], 1)
                self.assertEqual(audit["counts"]["error"], 0, audit["issues"])
                self.assertEqual(audit["counts"]["warning"], 0, audit["issues"])

    def test_rgb_png_warns_and_bad_png_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_png(root / "rgb.png", 16, 16, lambda x, y: (1, 2, 3, 255), color_type=2)
            res = dst_scml_gen.generate_scml(root / "rgb.png", name="rgbitem", preset="ground_item", out_dir=root / "out")
            self.assertEqual(len(res["warnings"]), 1)
            (root / "fake.png").write_bytes(b"not a png at all")
            with self.assertRaises(ValueError):
                dst_scml_gen.generate_scml(root / "fake.png", name="x", preset="ground_item", out_dir=root / "o2")
            with self.assertRaises(ValueError):
                dst_scml_gen.generate_scml(root / "rgb.png", name="bad name", preset="ground_item", out_dir=root / "o3")
            with self.assertRaises(ValueError):
                dst_scml_gen.generate_scml(root / "rgb.png", name="ok", preset="nope", out_dir=root / "o4")

    def test_find_scml_compiler_from_located_game_common(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game_home = root / "steamapps" / "common" / "Don't Starve Together"
            game_home.mkdir(parents=True)
            exe = root / "steamapps" / "common" / "Don't Starve Mod Tools" / "mod_tools" / "scml.exe"
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b"fake")
            env = {
                "DST_MOD_TOOLS_DIR": str(root / "missing"),
                "ProgramFiles": str(root / "missing"),
                "ProgramFiles(x86)": str(root / "missing"),
            }
            with mock.patch.dict(os.environ, env, clear=True), \
                    mock.patch.object(dst_scml_gen.Path, "home", return_value=root / "home"), \
                    mock.patch.object(dst_scml_gen.dst_locator, "locate_game_home", return_value=game_home), \
                    mock.patch.object(dst_scml_gen.shutil, "which", return_value=None):
                self.assertEqual(exe, dst_scml_gen.find_scml_compiler())
                self.assertEqual(exe, dst_scml_gen.discover_scml_exe())

    def test_find_scml_compiler_from_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "scml.exe"
            exe.write_bytes(b"fake")
            with mock.patch.dict(os.environ, {}, clear=True), \
                    mock.patch.object(dst_scml_gen.Path, "home", return_value=exe.parent / "home"), \
                    mock.patch.object(dst_scml_gen.dst_locator, "locate_game_home", return_value=None), \
                    mock.patch.object(dst_scml_gen.Path, "is_file", return_value=False), \
                    mock.patch.object(dst_scml_gen.shutil, "which", return_value=str(exe)):
                self.assertEqual(exe, dst_scml_gen.find_scml_compiler())

    def test_compile_without_scml_exe_is_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_png(root / "a.png", 16, 16, lambda x, y: (1, 2, 3, 255))
            res = dst_scml_gen.generate_scml(root / "a.png", name="aitem", preset="ground_item", out_dir=root / "out")
            empty_env = {"DST_MOD_TOOLS_DIR": str(root / "none"), "ProgramFiles": str(root / "none"), "ProgramFiles(x86)": str(root / "none")}
            with mock.patch.dict(os.environ, empty_env), mock.patch.object(Path, "home", return_value=root / "home"), \
                    mock.patch.object(dst_scml_gen, "find_scml_compiler", return_value=None):
                out = dst_scml_gen.compile_scml(res["scml"])
                explicit = dst_scml_gen.compile_scml(res["scml"], scml_exe=root / "missing_scml.exe")
            for r in (out, explicit):
                self.assertEqual(r["compiled"], False)
                self.assertEqual(r["status"], "UNKNOWN")
                self.assertEqual(r["reason"], "Don't Starve Mod Tools scml.exe not found")

            proc = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "dst_scml_gen.py"), str(root / "a.png"), "--name", "cli_item",
                 "--preset", "swap_weapon", "--out-dir", str(root / "cli"), "--compile",
                 "--scml-exe", str(root / "missing_scml.exe"), "--json"],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(proc.stdout)
            self.assertEqual(data["compile"]["status"], "UNKNOWN")
            self.assertFalse(data["compile"]["compiled"])
            self.assertTrue((root / "cli/cli_item.scml").is_file())


if __name__ == "__main__":
    unittest.main()
