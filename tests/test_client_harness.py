from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import dst_client_harness  # noqa: E402


HAS_LUPA = importlib.util.find_spec("lupa") is not None


class ClientHarnessTests(unittest.TestCase):
    def _make_mod(self, root: Path, *, broken: str | None = None) -> Path:
        mod = root / "client_hud"
        (mod / "tests").mkdir(parents=True)
        (mod / "modinfo.lua").write_text(
            'modinfo.name = "Client HUD"\n'
            'modinfo.description = locale == "zh" and "中文" or "Client HUD"\n'
            'configuration_options = {{name="enabled", default=true}}\n',
            encoding="utf-8",
        )
        if broken == "bare_modinfo":
            (mod / "modinfo.lua").write_text(
                'modinfo.name = tostring("Client HUD")\n', encoding="utf-8"
            )
        modmain = (
            'AddClassPostConstruct("widgets/controls", function(self)\n'
            '  self.client_hook_ran = true\n'
            '  TheInput:AddKeyDownHandler(KEY_F1, function()\n'
            '    if self.HUD:IsChatInputScreenOpen() then return end\n'
            '    self.key_presses = (self.key_presses or 0) + 1\n'
            '  end, self)\n'
            'end)\n'
            'AddClassPostConstruct("screens/playerhud", function(self)\n'
            '  self.active = true\n'
            'end)\n'
            'AddClassPostConstruct("screens/mapscreen", function(self)\n'
            '  self.active = true\n'
            'end)\n'
            'AddSimPostInit(function(world) world.client_ready = true end)\n'
            'AddPlayerPostInit(function(player) player.client_ready = true end)\n'
            'AddPrefabPostInit("test_prefab", function(inst) inst.client_ready = true end)\n'
            'AddComponentPostInit("inventory", function(component) component.client_ready = true end)\n'
        )
        if broken == "global":
            modmain += "ThisGlobalWasNeverDeclared()\n"
        (mod / "modmain.lua").write_text(modmain, encoding="utf-8")
        return mod

    def test_lupa_missing_returns_unknown_without_crashing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mod = self._make_mod(Path(tmp))
            with patch.object(dst_client_harness, "_lua_runtime", return_value=None):
                result = dst_client_harness.run_client_harness(mod)
        self.assertEqual("UNKNOWN", result["status"])
        self.assertIn("unavailable", result["reason"])

    @unittest.skipUnless(HAS_LUPA, "lupa Lua runtime is unavailable")
    def test_client_hud_smoke_passes_and_uses_locale_and_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mod = self._make_mod(Path(tmp))
            result = dst_client_harness.run_client_harness(mod, locale="zh")
        self.assertEqual("PASS", result["status"], result)
        self.assertEqual("中文", result["modinfo"]["description"])
        self.assertEqual("中文", result["modinfo_by_locale"]["zh"]["description"])
        self.assertEqual("Client HUD", result["modinfo_by_locale"]["en"]["description"])
        self.assertEqual({"enabled": True}, result["config_defaults"])
        self.assertTrue(result["lifecycle"]["controls_roots"])
        self.assertTrue(result["lifecycle"]["mapscreen_activated"])
        self.assertTrue(result["lifecycle"]["mapscreen_destroyed"])
        self.assertEqual("PASS", result["phases"]["lifecycle"])
        self.assertEqual(0, result["active_key_handlers_after_cleanup"])

    @unittest.skipUnless(HAS_LUPA, "lupa Lua runtime is unavailable")
    def test_broken_modinfo_and_undeclared_modmain_global_fail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            bare = self._make_mod(base / "bare", broken="bare_modinfo")
            strict = self._make_mod(base / "strict", broken="global")
            bare_result = dst_client_harness.run_client_harness(bare)
            strict_result = dst_client_harness.run_client_harness(strict)
        self.assertEqual("FAIL", bare_result["status"])
        self.assertEqual("FAIL", strict_result["status"])
        self.assertTrue(any("tostring" in error for error in bare_result["errors"]))
        self.assertTrue(any("undeclared global read" in error for error in strict_result["errors"]))

    @unittest.skipUnless(HAS_LUPA, "lupa Lua runtime is unavailable")
    def test_in_mod_require_and_modimport_execute_scripts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mod = self._make_mod(Path(tmp))
            scripts = mod / "scripts"
            scripts.mkdir()
            (scripts / "required_helper.lua").write_text(
                'AddSimPostInit(function(world) world.required_script_ran = true end)\n'
                'return {loaded = true}\n', encoding="utf-8"
            )
            (scripts / "imported_helper.lua").write_text(
                'AddPlayerPostInit(function(player) player.imported_script_ran = true end)\n',
                encoding="utf-8",
            )
            with (mod / "modmain.lua").open("a", encoding="utf-8") as stream:
                stream.write('local helper = require("scripts/required_helper")\n')
                stream.write('assert(helper.loaded)\n')
                stream.write('modimport("scripts/imported_helper.lua")\n')
            result = dst_client_harness.run_client_harness(mod)
        self.assertEqual("PASS", result["status"], result)
        self.assertEqual("PASS", result["phases"]["lifecycle"])

    @unittest.skipUnless(HAS_LUPA, "lupa Lua runtime is unavailable")
    def test_optional_client_smoke_script_runs_in_strict_environment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mod = self._make_mod(Path(tmp))
            (mod / "tests" / "client_smoke.lua").write_text(
                "AddPlayerPostInit(function(player) player.smoke_checked = true end)\n",
                encoding="utf-8",
            )
            result = dst_client_harness.run_client_harness(mod)
        self.assertEqual("PASS", result["status"], result)
        self.assertEqual("PASS", result["client_smoke"])

    def test_json_cli_emits_report(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mod = self._make_mod(Path(tmp))
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS / "dst_client_harness.py"), str(mod), "--locale", "en", "--json"],
                cwd=ROOT,
                text=True,
                encoding="utf-8",
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=30,
                check=False,
            )
        self.assertEqual(0, proc.returncode, proc.stderr + proc.stdout)
        result = json.loads(proc.stdout)
        self.assertIn(result["status"], {"PASS", "UNKNOWN"})
        if not HAS_LUPA:
            self.assertEqual("UNKNOWN", result["status"])


if __name__ == "__main__":
    unittest.main()
