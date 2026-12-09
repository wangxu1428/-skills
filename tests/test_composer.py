from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

from scripts.dst_composer import BrickError, add_bricks, load_bricks, main, plan_bricks, scan_mod_needs


BASE = {
    "schema_version": 1,
    "id": "base",
    "domain": "client_ui",
    "side": "client_only",
    "title_zh": "基础界面",
    "title_en": "Base UI",
    "summary_zh": "基础视觉界面",
    "summary_en": "base interface",
    "requires": [],
    "conflicts": [],
    "keywords": ["基础", "base"],
    "vanilla_apis": ["AddClassPostConstruct"],
    "modinfo_flags": {"client_only_mod": True, "all_clients_require_mod": False},
    "modinfo_options": [],
    "files": [],
    "modmain_snippet": None,
    "worldgen_snippet": None,
    "assets": [],
    "prefab_files": [],
}


def make_brick(brick_id: str, **changes):
    data = dict(BASE)
    data.update(changes)
    data["id"] = brick_id
    data["_root"] = changes.get("_root", "")
    return data


class ComposerTests(unittest.TestCase):
    def test_load_list_and_plan_bilingual_with_dependencies_and_conflict(self):
        with tempfile.TemporaryDirectory() as temp:
            catalog = Path(temp) / "bricks"
            catalog.mkdir()
            dependent = dict(BASE, id="hud_widget", domain="client_ui", requires=["base"], keywords=["小地图", "快捷键", "拖拽"], title_zh="小地图", title_en="Minimap", summary_zh="右上角地图", summary_en="draggable minimap")
            conflict = dict(BASE, id="other_widget", conflicts=["hud_widget"], keywords=["minimap"], title_en="Minimap alternative")
            for brick in (dependent, BASE, conflict):
                folder = catalog / brick["id"]
                folder.mkdir()
                (folder / "brick.json").write_text(json.dumps(brick), encoding="utf-8")
            bricks = load_bricks(catalog)
            self.assertEqual([b["id"] for b in bricks], ["base", "hud_widget", "other_widget"])
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(main(["list", "--bricks-dir", str(catalog), "--json"]), 0)
            listed = json.loads(output.getvalue())
            self.assertEqual([b["id"] for b in listed["bricks"]], ["base", "hud_widget", "other_widget"])
            self.assertNotIn("_root", output.getvalue())
            plan_output = StringIO()
            with redirect_stdout(plan_output):
                self.assertEqual(main(["plan", "右上角小地图 快捷键 拖拽", "--bricks-dir", str(catalog), "--json"]), 0)
            self.assertEqual(json.loads(plan_output.getvalue())["brick_ids"], ["base", "hud_widget"])
            zh = plan_bricks("右上角小地图 快捷键 拖拽", bricks)
            self.assertEqual(zh["brick_ids"], ["base", "hud_widget"])
            self.assertEqual(zh["base_template"], "client_hud")
            en = plan_bricks("minimap", bricks)
            self.assertFalse(en["ok"])
            self.assertTrue(en["conflicts"])
            self.assertEqual(plan_bricks("boss with custom turf and multiplayer rpc", [make_brick("rpc", domain="server", keywords=["rpc"])])["base_template"], "native_hybrid")

    def test_add_is_idempotent_and_emits_lint_result(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            brick_root = root / "brick"
            brick_root.mkdir()
            (brick_root / "code.lua").write_text("local key = '{{MOD_ID_UPPER}}_{{brick_id}}'\n", encoding="utf-8")
            (brick_root / "main.lua").write_text("AddClassPostConstruct('widgets/foo', function() end)\n", encoding="utf-8")
            option = {"name": "enabled", "label_en": "Enabled", "hover_en": "Toggle", "default": True,
                      "options": [{"description_en": "Yes", "data": True}, {"description_en": "No", "data": False}]}
            brick = make_brick("widget", _root=str(brick_root), files=[{"src": "code.lua", "dest": "scripts/{{mod_id}}_{{brick_id}}.lua"}],
                               modmain_snippet="main.lua", modinfo_options=[option], prefab_files=["widget_prefab"],
                               assets=[{"type": "ATLAS", "path": "images/{{mod_id}}.xml"}, "IMAGE:images/icon.tex"])
            mod = root / "sample-mod"
            mod.mkdir()
            (mod / "modinfo.lua").write_text("name = \"Sample\"\nauthor = \"Test\"\nversion = \"1.0\"\napi_version = 10\ndst_compatible = true\nclient_only_mod = true\n", encoding="utf-8")
            first = add_bricks(mod, ["widget"], [brick], mod_id="sample_mod", lint=True)
            second = add_bricks(mod, ["widget"], [brick], mod_id="sample_mod", lint=True)
            self.assertTrue(first["ok"] and second["ok"])
            self.assertIn("lint", first)
            self.assertTrue(first["lint"].get("ok"), first["lint"])
            main = (mod / "modmain.lua").read_text(encoding="utf-8")
            info = (mod / "modinfo.lua").read_text(encoding="utf-8")
            self.assertEqual(main.count("DST_BRICK:widget:BEGIN"), 1)
            self.assertEqual(info.count("DST_BRICK_OPT:widget:BEGIN"), 1)
            self.assertEqual(main.count('"widget_prefab"'), 1)
            self.assertEqual(main.count('Asset("ATLAS", "images/sample_mod.xml")'), 1)
            self.assertEqual((mod / "scripts/sample_mod_widget.lua").read_text(encoding="utf-8"), "local key = 'SAMPLE_MOD_widget'\n")
            self.assertEqual(json.loads((mod / "dst_bricks_manifest.json").read_text(encoding="utf-8"))["bricks"].keys(), {"widget"})

    def test_source_path_cannot_escape_brick_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            brick_root = root / "brick"
            brick_root.mkdir()
            (root / "outside.lua").write_text("private content", encoding="utf-8")
            mod = root / "mod"
            bad = make_brick("bad", _root=str(brick_root), files=[{"src": "../outside.lua", "dest": "scripts/copied.lua"}])
            with self.assertRaisesRegex(BrickError, "escapes brick directory"):
                add_bricks(mod, ["bad"], [bad])
            self.assertFalse((mod / "scripts/copied.lua").exists())

    def test_side_mismatch_guard_bilingual_and_force(self):
        with tempfile.TemporaryDirectory() as temp:
            mod = Path(temp) / "mod"
            mod.mkdir()
            (mod / "modinfo.lua").write_text("client_only_mod = true\n", encoding="utf-8")
            server = make_brick("server", side="server_or_all")
            with self.assertRaisesRegex(BrickError, "client_only_mod"):
                add_bricks(mod, ["server"], [server])
            result = add_bricks(mod, ["server"], [server], force=True)
            self.assertTrue(result["ok"])

    def test_scan_needs_counts_unique_mod_frequency_and_does_not_expose_content(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            first, second = root / "mod-one", root / "mod-two"
            first.mkdir(); second.mkdir()
            (first / "main.lua").write_text("-- AddRecipe2\nAddClassPostConstruct('x', fn)\nAddAction('a')\nlocal private = 'sensitive third-party text'\n", encoding="utf-8")
            (second / "main.lua").write_text("AddClassPostConstruct('y', fn)\nAddModRPCHandler('ns', 'x', fn)\n", encoding="utf-8")
            result = scan_mod_needs([first, second], [make_brick("ui", vanilla_apis=["AddClassPostConstruct"])])
            frequencies = {item["api"]: item["mod_count"] for item in result["api_frequency"]}
            self.assertEqual(frequencies, {"AddAction": 1, "AddClassPostConstruct": 2, "AddModRPCHandler": 1})
            self.assertEqual(result["covered_apis"], [{"api": "AddClassPostConstruct", "bricks": ["ui"]}])
            self.assertEqual({item["api"] for item in result["uncovered_apis"]}, {"AddAction", "AddModRPCHandler"})
            self.assertNotIn("sensitive third-party text", json.dumps(result))


if __name__ == "__main__":
    unittest.main()
