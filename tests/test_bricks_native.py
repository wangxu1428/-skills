from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import dst_composer  # noqa: E402
import dst_conflict_radar  # noqa: E402
import dst_lint  # noqa: E402
import dst_native  # noqa: E402

NATIVE_BRICK_IDS = ("native_dinput8_proxy", "native_egl_pacer", "native_safe_deploy")


class TestNativeBricks(unittest.TestCase):
    def test_native_bricks_conform_and_compose_cleanly(self) -> None:
        bricks = dst_composer.load_bricks(ROOT / "bricks")
        by_id = {b["id"]: b for b in bricks}
        for bid in NATIVE_BRICK_IDS:
            self.assertIn(bid, by_id)
            self.assertEqual("native", by_id[bid]["domain"])
            self.assertEqual("client_only", by_id[bid]["side"])

        with tempfile.TemporaryDirectory() as tmp:
            mod_dir = Path(tmp) / "native_test_mod"
            mod_dir.mkdir()
            (mod_dir / "modinfo.lua").write_text(
                'name = "Native Test"\ndescription = "Test"\nauthor = "Tester"\nversion = "1.0.0"\n'
                "api_version = 10\ndst_compatible = true\nclient_only_mod = true\nall_clients_require_mod = false\n",
                encoding="utf-8",
            )
            (mod_dir / "modmain.lua").write_text("PrefabFiles = {}\nAssets = {}\n", encoding="utf-8")

            res = dst_composer.add_bricks(
                mod_dir,
                ["native_egl_pacer", "native_safe_deploy"],
                bricks,
                mod_id="native_test_mod",
                lint=True,
            )
            self.assertTrue(res["ok"], json.dumps(res, ensure_ascii=False))
            installed_bricks = json.loads((mod_dir / "dst_bricks_manifest.json").read_text(encoding="utf-8"))["bricks"]
            self.assertIn("native_dinput8_proxy", installed_bricks)
            self.assertIn("native_egl_pacer", installed_bricks)
            self.assertIn("native_safe_deploy", installed_bricks)
            self.assertTrue((mod_dir / "native" / "build.json").is_file())
            self.assertTrue((mod_dir / "native" / "src" / "dinput8_proxy.cpp").is_file())
            self.assertTrue((mod_dir / "native" / "src" / "egl_frame_pacer.cpp").is_file())
            self.assertTrue((mod_dir / "scripts" / "deploy_safe.ps1").is_file())

            lint_res = dst_lint.lint_target(mod_dir, strict=True)
            self.assertTrue(lint_res["ok"], json.dumps(lint_res, ensure_ascii=False))
            self.assertEqual(0, lint_res["counts"]["error"])
            self.assertEqual(0, lint_res["counts"]["warning"])

            radar_res = dst_conflict_radar.scan_mods([mod_dir])
            self.assertEqual(0, radar_res["summary"]["total_conflicts"])

            compiler = os.environ.get("DST_CPP_COMPILER")
            if compiler:
                manifest = json.loads((mod_dir / "native" / "build.json").read_text(encoding="utf-8"))
                base = mod_dir / "native"
                bld = dst_native.build_native_dll(
                    [base / s for s in manifest["sources"]],
                    base / manifest["output"],
                    def_file=base / manifest["def_file"],
                    include_dirs=[base / i for i in manifest.get("include_dirs", [])],
                    libs=manifest.get("libs", []),
                    defines=manifest.get("defines", []),
                    compiler=compiler,
                    expected_exports=manifest.get("expected_exports", []),
                )
                self.assertTrue(bld["ok"], json.dumps(bld, ensure_ascii=False))
                ver = dst_native.verify_native_dll(
                    base / manifest["output"],
                    expected_exports=["DirectInput8Create"],
                    load_test=True,
                )
                self.assertTrue(ver["ok"], json.dumps(ver, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
