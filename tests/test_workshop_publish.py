from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest
import shutil

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import dst_workshop_publish as publisher  # noqa: E402


class WorkshopPublisherTests(unittest.TestCase):
    def make_mod(self, root: Path) -> Path:
        mod = root / "sample"
        mod.mkdir()
        (mod / "modinfo.lua").write_text('''name = "A \\\"quoted\\\" mod"
description = "Description \\\\ path"
author = "Tester"
version = "1.0"
api_version = 10
dst_compatible = true
icon_atlas = "modicon.xml"
icon = "modicon.tex"
''', encoding="utf-8")
        (mod / "modicon.xml").write_text("<Atlas />", encoding="utf-8")
        (mod / "modicon.tex").write_bytes(b"texture")
        (mod / "preview.jpg").write_bytes(b"\xff\xd8\xff" + b"data")
        (mod / "modmain.lua").write_text("-- runtime", encoding="utf-8")
        return mod

    def test_preflight_validates_metadata_preview_and_icons(self):
        with tempfile.TemporaryDirectory() as temp:
            mod = self.make_mod(Path(temp))
            result = publisher.preflight_check(mod, skip_lint=True, skip_assets=True)
            self.assertTrue(result["ok"], result["errors"])
            (mod / "modicon.tex").unlink()
            result = publisher.preflight_check(mod, skip_lint=True, skip_assets=True)
            self.assertFalse(result["ok"])
            self.assertTrue(any("icon file does not exist" in error for error in result["errors"]))

    def test_preview_magic_size_and_auto_generation(self):
        with tempfile.TemporaryDirectory() as temp:
            mod = self.make_mod(Path(temp))
            (mod / "preview.jpg").write_bytes(b"not an image")
            result = publisher.preflight_check(mod, skip_lint=True, skip_assets=True)
            self.assertTrue(any("valid JPEG or PNG" in error for error in result["errors"]))
            result = publisher.preflight_check(mod, skip_lint=True, skip_assets=True, auto_preview=True)
            self.assertTrue(result["ok"], result["errors"])
            self.assertTrue(Path(result["preview"]).is_file())
            (mod / "preview.jpg").write_bytes(b"\xff\xd8\xff" + b"x" * publisher.MAX_PREVIEW_BYTES)
            result = publisher.preflight_check(mod, skip_lint=True, skip_assets=True)
            self.assertTrue(any("smaller than" in error for error in result["errors"]))

    def test_bundle_excludes_junk_and_quotes_vdf(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            mod = self.make_mod(root)
            (mod / ".git").mkdir()
            (mod / ".git" / "config").write_text("secret")
            (mod / "tests").mkdir()
            (mod / "tests" / "bad.lua").write_text("test")
            (mod / "trace.log").write_text("log")
            (mod / "dst_scaffold_manifest.json").write_text("{}")
            (mod / "dst_bricks_manifest.json").write_text("{}")
            (mod / "dist").mkdir()
            (mod / "dist" / "proxy.dll").write_bytes(b"MZ")
            (mod / "dist" / "proxy.pdb").write_bytes(b"PDB")
            (mod / "extra.lib").write_bytes(b"LIB")
            bundle = publisher.prepare_publish_bundle(mod, skip_lint=True, skip_assets=True, title='say "hi" \\ now', changenote='line\none', visibility="friends")
            try:
                self.assertIn("modmain.lua", bundle["files"])
                self.assertNotIn("trace.log", bundle["files"])
                self.assertNotIn("tests/bad.lua", bundle["files"])
                self.assertNotIn("dst_bricks_manifest.json", bundle["files"])
                self.assertNotIn("dist/proxy.dll", bundle["files"])
                self.assertNotIn("dist/proxy.pdb", bundle["files"])
                self.assertNotIn("extra.lib", bundle["files"])
                vdf = Path(bundle["vdf"]).read_text(encoding="utf-8")
                self.assertIn('"appid"\t"322330"', vdf)
                self.assertIn('"publishedfileid"\t"0"', vdf)
                self.assertIn('"visibility"\t"1"', vdf)
                self.assertIn('say \\\"hi\\\" \\\\ now', vdf)
                self.assertIn('line\\none', vdf)
                self.assertFalse((mod / "trace.log").is_file() is False)
            finally:
                shutil.rmtree(bundle["staging_dir"], ignore_errors=True)

    def test_published_id_and_visibility(self):
        with tempfile.TemporaryDirectory() as temp:
            mod = self.make_mod(Path(temp))
            (mod / "publishedfileid.txt").write_text("123456")
            bundle = publisher.prepare_publish_bundle(mod, skip_lint=True, skip_assets=True, visibility="public")
            try:
                self.assertEqual(bundle["publishedfileid"], "123456")
                self.assertEqual(bundle["visibility"], "public")
            finally:
                shutil.rmtree(bundle["staging_dir"], ignore_errors=True)
            with self.assertRaisesRegex(ValueError, "digits"):
                publisher.prepare_publish_bundle(mod, skip_lint=True, skip_assets=True, published_id="../bad")

    def test_live_publish_requires_explicit_confirmation_and_username(self):
        with self.assertRaisesRegex(ValueError, "confirm-publish"):
            publisher.publish(".", dry_run=False, confirm_publish=False, steam_user="user")
        with self.assertRaisesRegex(ValueError, "steam-user"):
            publisher.publish(".", dry_run=False, confirm_publish=True)

    def test_symlink_escape_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            mod = self.make_mod(root)
            external = root / "outside.lua"
            external.write_text("secret")
            link = mod / "escape.lua"
            try:
                link.symlink_to(external)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(str(exc))
            with self.assertRaisesRegex(ValueError, "Symlink escapes"):
                publisher.prepare_publish_bundle(mod, skip_lint=True, skip_assets=True)


if __name__ == "__main__":
    unittest.main()
