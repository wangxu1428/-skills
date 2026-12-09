from __future__ import annotations

import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import dst_lint  # noqa: E402
import dst_test_runner  # noqa: E402


class _FakeProcess:
    pid = 424242
    returncode = 0

    def __init__(self, *_args, **_kwargs):
        self.stdout = io.StringIO(
            "[DST_SMOKE_STEP] attack_inanimate:sample_weapon=PASS\n[DST_SMOKE_PASS]\n"
        )

    def poll(self):
        return 0

    def wait(self, timeout=None):
        return 0


class SmokeProbeTests(unittest.TestCase):
    def _make_mod(self, root: Path) -> Path:
        mod = root / "sample_mod"
        mod.mkdir()
        (mod / "modinfo.lua").write_text(
            'name = "Sample"\ndescription = "Sample mod"\nauthor = "DST QA"\n', encoding="utf-8"
        )
        (mod / "modmain.lua").write_text(
            'PrefabFiles = { "sample_weapon" }\n-- unchanged target file\n', encoding="utf-8"
        )
        (mod / "scripts" / "prefabs").mkdir(parents=True)
        (mod / "scripts" / "prefabs" / "sample_weapon.lua").write_text(
            "return {}\n", encoding="utf-8"
        )
        return mod

    def _fake_home(self, root: Path) -> Path:
        home = root / "game_home"
        binary = home / dst_test_runner._server_binary_relpaths()[0]
        binary.parent.mkdir(parents=True)
        binary.write_text("fake binary", encoding="utf-8")
        return home

    def test_probe_lua_passes_strict_lint_and_compliance(self):
        lua_path = ROOT / "scripts" / "dst_smoke_probes.lua"
        result = dst_lint.lint_target(lua_path, strict=True)
        self.assertTrue(result["ok"], msg=result["issues"])
        text = lua_path.read_text(encoding="utf-8")
        self.assertIn("xpcall", text)
        self.assertIn("[DST_SMOKE_FAIL]", text)
        self.assertNotRegex(text, r"(?:steam|workshop)[-_ ]?\d{5,}")
        self.assertNotRegex(text, r"\b(?:\d{1,3}\.){3}\d{1,3}\b")

    def test_smoke_dry_run_generates_isolated_probe_without_target_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mod = self._make_mod(root)
            original = {p.relative_to(mod): p.read_bytes() for p in mod.rglob("*") if p.is_file()}
            home = self._fake_home(root)
            result = dst_test_runner.run_dedicated_test(
                mod, game_home=home, dry_run=True, smoke=True
            )
            self.assertTrue(result["smoke_probe_generated"])
            self.assertEqual(len(result["smoke_staged_mod_names"]), 2)
            self.assertTrue(all(name.startswith("__dst_qa_") for name in result["smoke_staged_mod_names"]))
            self.assertIn(result["smoke_staged_mod_names"][0], result["modoverrides_preview"])
            self.assertIn('"sample_weapon"', result["smoke_probe_modmain_preview"])
            self.assertEqual(original, {p.relative_to(mod): p.read_bytes() for p in mod.rglob("*") if p.is_file()})
            self.assertEqual([], list((home / "mods").glob("__dst_qa_*")))

    def test_smoke_report_parses_pass_fail_and_inanimate_crash(self):
        passed = dst_test_runner._smoke_report(
            "[DST_SMOKE_STEP] spawn:sample_weapon=PASS\n[DST_SMOKE_PASS]\n"
        )
        self.assertTrue(passed["passed"])
        failed = dst_test_runner._smoke_report(
            "[DST_SMOKE_STEP] attack_inanimate:sample_weapon=FAIL\n"
            "[DST_SMOKE_FAIL] nil health dereference\n"
        )
        self.assertFalse(failed["passed"])
        self.assertEqual("attack_inanimate:sample_weapon", failed["failed_step"])
        self.assertTrue(any("[DST_SMOKE_FAIL]" in marker for marker in failed["markers"]))
        crashed = dst_test_runner._smoke_report(
            '[00:00:01]: [string "smoke_probe/attack_inanimate"]:12: nil health dereference\n'
        )
        self.assertEqual("attack_inanimate", crashed["failed_step"])

    def test_staged_mods_are_cleaned_when_process_start_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mod = self._make_mod(root)
            home = self._fake_home(root)
            with patch.object(dst_test_runner, "discover_dedicated_server", return_value=(
                home / dst_test_runner._server_binary_relpaths()[0], home, "test"
            )), patch.object(dst_test_runner.subprocess, "Popen", side_effect=OSError("launch failed")):
                with self.assertRaisesRegex(OSError, "launch failed"):
                    dst_test_runner.run_dedicated_test(mod, game_home=home, smoke=True)
            self.assertEqual([], list((home / "mods").glob("__dst_qa_*")))

    def test_runner_consumes_smoke_marker_after_server_ready_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mod = self._make_mod(root)
            home = self._fake_home(root)
            with patch.object(dst_test_runner, "discover_dedicated_server", return_value=(
                home / dst_test_runner._server_binary_relpaths()[0], home, "test"
            )), patch.object(dst_test_runner.subprocess, "Popen", _FakeProcess):
                result = dst_test_runner.run_dedicated_test(mod, game_home=home, smoke=True)
            self.assertTrue(result["ok"], result)
            self.assertTrue(result["smoke_report"]["passed"])
            self.assertEqual([], list((home / "mods").glob("__dst_qa_*")))


if __name__ == "__main__":
    unittest.main()
