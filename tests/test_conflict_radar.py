from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))
import dst_conflict_radar as radar  # noqa: E402


class ConflictRadarTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def mod(self, dirname: str, name: str, *, client: bool = False, required: bool = True, info_extra: str = "") -> Path:
        path = self.root / dirname
        path.mkdir()
        (path / "modinfo.lua").write_text(
            f'name = "{name}"\nclient_only_mod = {str(client).lower()}\nall_clients_require_mod = {str(required).lower()}\n{info_extra}',
            encoding="utf-8",
        )
        return path

    def lua(self, mod: Path, text: str) -> None:
        (mod / "main.lua").write_text(text, encoding="utf-8")

    def categories(self, result: dict) -> set[str]:
        return {c["category"] for c in result["conflicts"]}

    def test_detects_all_six_categories_and_priority(self) -> None:
        a = self.mod("alpha", "Alpha", client=True, required=False, info_extra='PrefabFiles = { "shared_prefab" }\n')
        b = self.mod("beta", "Beta", info_extra='PrefabFiles = { "shared_prefab" }\n')
        self.lua(a, '''
AddComponentPostInit("health", function(self)
    self.Foo = function(...) return true end
end)
AddModRPCHandler("ns", "same", fn)
AddAction("SAME", "same", fn)
GLOBAL.CustomThing = 1
TheInput:AddKeyDownHandler(KEY_F, fn)
AddRecipe2("thing", {}, TECH.NONE)
''')
        self.lua(b, '''
AddComponentPostInit("health", function(self)
    self.Foo = function(...) return false end
end)
AddModRPCHandler("ns", "same", fn)
AddAction("SAME", "same", fn)
TheInput:AddKeyUpHandler(KEY_F, fn)
''')
        result = radar.scan_mods([a, b])
        cats = self.categories(result)
        self.assertTrue({"destructive_hook_overwrite", "duplicate_prefab", "duplicate_rpc", "global_pollution", "keybind_collision", "modinfo_side_contradiction"} <= cats, cats)
        self.assertTrue(all(c["recommended_priority"] == "P1" for c in result["conflicts"] if c["severity"] == "high"))
        self.assertEqual(2, len(result["scanned_mods"]))
        self.assertTrue(all(not Path(loc["file"]).is_absolute() for c in result["conflicts"] for loc in c["locations"]))

    def test_comments_and_strings_do_not_trigger_patterns(self) -> None:
        a = self.mod("a", "A")
        b = self.mod("b", "B")
        self.lua(a, '''-- AddModRPCHandler("x", "same", fn)
local s = "AddModRPCHandler('x', 'same', fn)"
local comment = [=[Prefab("ghost", fn)]=]
''')
        self.lua(b, '''-- TheInput:AddKeyDownHandler(KEY_F, fn)
local s = "GLOBAL.Bad = 1"
''')
        result = radar.scan_mods([a, b])
        self.assertEqual([], result["conflicts"])

    def test_saved_and_invoked_old_function_is_safe(self) -> None:
        a = self.mod("a", "A")
        self.lua(a, '''AddComponentPostInit("health", function(self)
    local orig = self.Foo
    self.Foo = function(...)
        return orig(...)
    end
end)
if GLOBAL.CustomFlag == true then
    local x = GLOBAL.CustomFlag
end
''')
        result = radar.scan_mods([a])
        self.assertNotIn("destructive_hook_overwrite", self.categories(result))
        self.assertNotIn("global_pollution", self.categories(result))

    def test_colon_function_overwrite_and_key_constant_vs_literal(self) -> None:
        a = self.mod("a", "A")
        b = self.mod("b", "B")
        self.lua(a, '''AddComponentPostInit("combat", function(self)
    function self:DoAttack(...)
        return false
    end
end)
TheInput:AddKeyDownHandler(KEY_F, fn)
''')
        self.lua(b, '''TheInput:AddKeyDownHandler("KEY_F", fn)
''')
        result = radar.scan_mods([a, b])
        self.assertIn("destructive_hook_overwrite", self.categories(result))
        self.assertNotIn("keybind_collision", self.categories(result))

    def test_json_cli_output(self) -> None:
        a = self.mod("a", "A")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            rc = radar.main(["--mods", str(a), "--timeout-ms", "5000", "--json"])
        self.assertEqual(0, rc)
        decoded = json.loads(output.getvalue())
        self.assertTrue(decoded["ok"])
        self.assertEqual("A", decoded["scanned_mods"][0]["name"])

    def test_bilingual_ternary_name_and_nested_config_options(self) -> None:
        path = self.root / "bilingual_mod"
        path.mkdir()
        (path / "modinfo.lua").write_text(
            'local is_zh = (locale == "zh" or locale == "zhr")\n'
            'name = is_zh and "极简双语模组" or "Minimal Bilingual Mod"\n'
            'client_only_mod = true\n'
            'all_clients_require_mod = false\n'
            'configuration_options = {\n'
            '    { name = "enabled", label = "Enabled", default = true },\n'
            '}\n',
            encoding="utf-8",
        )
        result = radar.scan_mods([path])
        self.assertEqual("极简双语模组", result["scanned_mods"][0]["name"])
        self.assertTrue(result["scanned_mods"][0]["client_only_mod"])
        self.assertFalse(result["scanned_mods"][0]["all_clients_require_mod"])


if __name__ == "__main__":
    unittest.main()
