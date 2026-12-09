from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "dst_mod_remix.py"
LINTER = ROOT / "scripts" / "dst_lint.py"


class TestModRemix(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.mod = self.base / "sample_mod"
        (self.mod / "prefabs").mkdir(parents=True)
        (self.mod / "components").mkdir()
        (self.mod / "modinfo.lua").write_text(
            '''name = "Sample Mod"
description = "A sample"
author = "QA"
version = "1.0.0"
api_version = 10
configuration_options = {
    { name = "damage", label = "Damage", default = 10, options = {{description = "Low", data = 5}} },
}
''', encoding="utf-8"
        )
        (self.mod / "prefabs" / "sample.lua").write_text(
            '''local damage = 25
local hunger = 150
STRINGS.NAMES.SAMPLE_ITEM = "Sample Item"
STRINGS.RECIPE_DESC.SAMPLE_ITEM = "A useful item"
STRINGS.CHARACTERS.GENERIC.DESCRIBE.SAMPLE_ITEM = "Looks good"
''', encoding="utf-8"
        )
        (self.mod / "components" / "sample_component.lua").write_text(
            "local uses = 8\n", encoding="utf-8"
        )
        self.modmain_original = 'Assets = {}\nprint("original code")\n'
        (self.mod / "modmain.lua").write_text(self.modmain_original, encoding="utf-8")

    def run_script(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    def test_inspect_reports_mod_data_and_locations(self) -> None:
        result = self.run_script("inspect", str(self.mod), "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["modinfo"]["name"], '"Sample Mod"')
        self.assertEqual(report["configuration_options"][0]["name"], "damage")
        self.assertEqual(report["prefabs"], ["sample"])
        self.assertEqual(report["components"], ["sample_component"])
        self.assertTrue(any(x["name"] == "damage" and x["file"] == "prefabs/sample.lua" and x["line"] == 1
                            for x in report["tunable_constants"]))
        self.assertEqual(report["untranslated_strings"]["count"], 3)

    def test_extract_i18n_exports_keys_source_lines_and_empty_chinese(self) -> None:
        output = self.base / "translations.json"
        result = self.run_script("extract-i18n", str(self.mod), "--out", str(output))
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual([x["key"] for x in data], [
            "NAMES.SAMPLE_ITEM", "RECIPE_DESC.SAMPLE_ITEM", "CHARACTERS.GENERIC.DESCRIBE.SAMPLE_ITEM"
        ])
        self.assertEqual(data[0]["en"], "Sample Item")
        self.assertEqual(data[0]["zh"], "")
        self.assertEqual(data[0]["source"], {"file": "prefabs/sample.lua", "line": 3})

    def test_apply_is_idempotent_backs_up_original_and_lints(self) -> None:
        input_path = self.base / "filled.json"
        translations = [{"key": "NAMES.SAMPLE_ITEM", "en": "Sample Item", "zh": "样品物品",
                         "source": {"file": "prefabs/sample.lua", "line": 3}}]
        input_path.write_text(json.dumps(translations, ensure_ascii=False), encoding="utf-8")
        first = self.run_script("apply-i18n", str(self.mod), "--in", str(input_path))
        self.assertEqual(first.returncode, 0, first.stderr)
        main_path = self.mod / "modmain.lua"
        backup_path = self.mod / "modmain.lua.bak"
        self.assertEqual(backup_path.read_text(encoding="utf-8"), self.modmain_original)
        first_main = main_path.read_text(encoding="utf-8")
        self.assertIn(self.modmain_original.rstrip(), first_main)
        self.assertEqual(first_main.count('modimport("scripts/dst_studio_i18n_zh.lua")'), 1)
        self.assertIn('STRINGS.NAMES.SAMPLE_ITEM = "样品物品"',
                      (self.mod / "scripts" / "dst_studio_i18n_zh.lua").read_text(encoding="utf-8"))

        translations[0]["zh"] = "样品道具"
        input_path.write_text(json.dumps(translations, ensure_ascii=False), encoding="utf-8")
        second = self.run_script("apply-i18n", str(self.mod), "--in", str(input_path))
        self.assertEqual(second.returncode, 0, second.stderr)
        second_main = main_path.read_text(encoding="utf-8")
        self.assertEqual(second_main.count('modimport("scripts/dst_studio_i18n_zh.lua")'), 1)
        self.assertEqual(second_main, first_main)
        self.assertEqual(backup_path.read_text(encoding="utf-8"), self.modmain_original)
        generated = self.mod / "scripts" / "dst_studio_i18n_zh.lua"
        self.assertIn('STRINGS.NAMES.SAMPLE_ITEM = "样品道具"', generated.read_text(encoding="utf-8"))

        lint = subprocess.run(
            [sys.executable, str(LINTER), str(self.mod), "--json"],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(lint.returncode, 0, lint.stdout + lint.stderr)
        lint_result = json.loads(lint.stdout)
        self.assertEqual(lint_result["counts"]["error"], 0, lint_result["issues"])

    def test_apply_dry_run_does_not_write(self) -> None:
        input_path = self.base / "empty.json"
        input_path.write_text("[]", encoding="utf-8")
        result = self.run_script("apply-i18n", str(self.mod), "--in", str(input_path), "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.mod / "modmain.lua").read_text(encoding="utf-8"), self.modmain_original)
        self.assertFalse((self.mod / "modmain.lua.bak").exists())
        self.assertFalse((self.mod / "scripts" / "dst_studio_i18n_zh.lua").exists())


if __name__ == "__main__":
    unittest.main()
