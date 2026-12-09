from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "dst_cn_dict.py"

sys.path.insert(0, str(ROOT / "scripts"))
import dst_cn_dict  # noqa: E402


class ChineseDictionaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.data = json.loads((ROOT / "data" / "dst_quick_dict.json").read_text(encoding="utf-8"))

    def test_dictionary_has_required_offline_coverage(self) -> None:
        self.assertGreaterEqual(len(self.data["entries"]), 300)
        self.assertGreaterEqual(len(self.data["tech"]), 50)
        self.assertGreaterEqual(len(self.data["crafting_filters"]), 20)
        self.assertTrue(self.data["source"]["generated_from_local_game"])
        by_id = {row["prefab_id"]: row for row in self.data["entries"]}
        for prefab, alias in (("log", "木头"), ("goldnugget", "金块"),
                              ("nightmarefuel", "噩梦燃料"), ("gears", "齿轮")):
            self.assertIn(alias, by_id[prefab]["aliases"])

    def test_all_requested_cooking_tags_are_present(self) -> None:
        tags = {item["id"] for item in self.data["cooking_tags"]}
        self.assertEqual(tags, {"meat", "veggie", "fruit", "sweetener", "egg", "monster", "dairy", "fish", "inedible"})

    def test_lookup_supports_alias_and_prefab(self) -> None:
        self.assertEqual(dst_cn_dict.lookup("木头", self.data)[0]["prefab_id"], "log")
        self.assertEqual(dst_cn_dict.lookup("gears", self.data)[0]["prefab_id"], "gears")

    def test_tech_aliases_resolve_canonical_constants(self) -> None:
        self.assertEqual(dst_cn_dict.lookup_tech("二本", self.data)[0]["id"], "TECH.SCIENCE_TWO")
        self.assertEqual(dst_cn_dict.lookup_tech("魔法一本", self.data)[0]["id"], "TECH.MAGIC_TWO")
        self.assertEqual(dst_cn_dict.lookup_tech("远古", self.data)[0]["id"], "TECH.ANCIENT_FOUR")

    def test_recipe_conversion_and_unknown_suggestions(self) -> None:
        result = dst_cn_dict.parse_recipe("木头:4,金块:2,噩梦燃料:1", self.data)
        self.assertEqual([x["prefab_id"] for x in result["ingredients"]], ["log", "goldnugget", "nightmarefuel"])
        self.assertEqual(result["lua"], 'Ingredient("log", 4), Ingredient("goldnugget", 2), Ingredient("nightmarefuel", 1)')
        unknown = dst_cn_dict.parse_recipe("木头:1,未知材料:2", self.data)["unknown"]
        self.assertEqual(len(unknown), 1)
        self.assertTrue(unknown[0]["suggestions"])

    def test_cli_json_output(self) -> None:
        proc = subprocess.run([sys.executable, str(SCRIPT), "parse-recipe", "木头:2", "--json"],
                              cwd=ROOT, capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        value = json.loads(proc.stdout)
        self.assertEqual(value["ingredients"][0]["prefab_id"], "log")


if __name__ == "__main__":
    unittest.main()
