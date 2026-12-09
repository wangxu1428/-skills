from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import dst_packager  # noqa: E402


class TestDstPackager(unittest.TestCase):
    def _make_mod(self, root: Path, name: str = "分享武器") -> Path:
        mod = root / name
        mod.mkdir(parents=True)
        (mod / "modinfo.lua").write_text(
            f'''name = "{name}"
author = "Tester"
version = "2.3.4"
all_clients_require_mod = true
client_only_mod = false
''',
            encoding="utf-8",
        )
        (mod / "modmain.lua").write_text("-- clean file\n", encoding="utf-8")
        return mod

    def test_packages_mod_and_includes_guide_and_top_level_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mod = self._make_mod(root)
            out = root / "share.zip"
            result = dst_packager.package_mod(
                mod,
                out,
                run_lint=False,
                server_test_result={"status": "PASS", "ready_marker": "Sim paused", "elapsed_sec": 3.2},
            )
            self.assertTrue(result["ok"])
            self.assertEqual(result["mod_name"], "分享武器")
            self.assertEqual(result["version"], "2.3.4")
            self.assertIn("分享武器/安装与分享说明.txt", result["files"])
            self.assertEqual(len(result["sha256"]), 64)
            with zipfile.ZipFile(out) as archive:
                names = archive.namelist()
                self.assertIn("分享武器/modinfo.lua", names)
                guide_name = "分享武器/安装与分享说明.txt"
                self.assertIn(guide_name, names)
                guide = archive.read(guide_name).decode("utf-8")
                self.assertIn("安装与分享说明", guide)
                self.assertIn("安装步骤", guide)
                self.assertIn("Sim paused", guide)

    def test_excludes_backup_cache_and_junk(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mod = self._make_mod(root)
            (mod / "old.lua.bak").write_text("backup", encoding="utf-8")
            (mod / "draft.tmp").write_text("temp", encoding="utf-8")
            (mod / "trace.log").write_text("log", encoding="utf-8")
            (mod / "Thumbs.db").write_bytes(b"junk")
            (mod / "__pycache__").mkdir()
            (mod / "__pycache__" / "mod.cpython-312.pyc").write_bytes(b"cache")
            (mod / ".git").mkdir()
            (mod / ".git" / "config").write_text("git", encoding="utf-8")
            (mod / "studio_backups").mkdir()
            (mod / "studio_backups" / "old.lua").write_text("backup", encoding="utf-8")
            out = root / "clean.zip"
            result = dst_packager.package_mod(mod, out, run_lint=False)
            with zipfile.ZipFile(out) as archive:
                names = archive.namelist()
            self.assertFalse(any("__pycache__" in name or ".git/" in name or "studio_backups" in name for name in names))
            self.assertFalse(any(name.endswith((".bak", ".tmp", ".log", ".pyc", "Thumbs.db")) for name in names))
            self.assertGreaterEqual(len(result["excluded_files"]), 7)

    def test_rejects_symlink_escape(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mod = self._make_mod(root, "mod")
            outside = root / "outside.lua"
            outside.write_text("secret", encoding="utf-8")
            link = mod / "escape.lua"
            try:
                link.symlink_to(outside)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"Symlink creation unavailable: {exc}")
            with self.assertRaisesRegex(ValueError, "escapes"):
                dst_packager.package_mod(mod, root / "escape.zip", run_lint=False)

    def test_missing_modinfo_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mod = Path(tmp) / "empty_mod"
            mod.mkdir()
            with self.assertRaisesRegex(ValueError, "modinfo.lua"):
                dst_packager.package_mod(mod, run_lint=False)

    def test_runs_strict_lint_without_game_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mod = self._make_mod(root, "lint_mod")
            (mod / "modinfo.lua").write_text(
                '''name = "Lint Mod"
description = "A clean test mod"
author = "Tester"
version = "1.0.0"
api_version = 10
dst_compatible = true
all_clients_require_mod = true
client_only_mod = false
''',
                encoding="utf-8",
            )
            result = dst_packager.package_mod(mod, root / "lint.zip")
            self.assertIsInstance(result["lint_ok"], bool)
            self.assertEqual(set(result["lint_counts"]), {"error", "warning", "info"})

    def test_cli_json_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mod = self._make_mod(root, "cli_mod")
            out = root / "cli.zip"
            completed = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "dst_packager.py"), str(mod), "--out", str(out), "--no-lint", "--json"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            result = json.loads(completed.stdout)
            self.assertTrue(result["ok"])
            self.assertEqual(result["zip_name"], "cli.zip")
            self.assertTrue(out.is_file())


    def test_indented_make_option_does_not_overwrite_top_level_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mod = self._make_mod(root, "bilingual_mod")
            (mod / "modinfo.lua").write_text(
                'local is_zh = locale == "zh"\n'
                'name = is_zh and "月光长矛" or "Moon Spear"\n'
                'author = "Modder"\n'
                'version = "1.0.0"\n'
                'local function MakeOption(opt_name)\n'
                '    return {\n'
                '        name = opt_name,\n'
                '    }\n'
                'end\n',
                encoding="utf-8",
            )
            result = dst_packager.package_mod(mod, root / "bilingual.zip", run_lint=False)
            self.assertEqual(result["mod_name"], "月光长矛")
            self.assertIn("Mod 名称：月光长矛", result["guide_text"])


if __name__ == "__main__":
    unittest.main()
