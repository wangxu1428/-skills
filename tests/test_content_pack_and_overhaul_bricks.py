from __future__ import annotations

import contextlib
import copy
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import dst_composer  # noqa: E402
from scripts import dst_content_pack as cp  # noqa: E402

try:  # optional: executes the generated Lua in a real Lua 5.1 runtime
    from lupa import lua51 as _lupa  # type: ignore
except ImportError:  # pragma: no cover - depends on the local environment
    try:
        import lupa as _lupa  # type: ignore
    except ImportError:
        _lupa = None

LINT = ROOT / "scripts" / "dst_lint.py"
RADAR = ROOT / "scripts" / "dst_conflict_radar.py"
CLI = ROOT / "scripts" / "dst_content_pack.py"
NEW_BRICKS = ("hook_chain", "custom_recipe_station", "buff_hud_sync", "equip_slot_box", "farming_cooking")
EXPECTED = {
    "hook_chain": ("ops", "any"),
    "custom_recipe_station": ("gameplay", "server_or_all"),
    "buff_hud_sync": ("gameplay", "server_or_all"),
    "equip_slot_box": ("gameplay", "server_or_all"),
    "farming_cooking": ("gameplay", "server_or_all"),
}
FIXTURE_MODINFO = (
    'name = "Overhaul Fixture"\nauthor = "DST Mod Studio"\nversion = "1.0.0"\napi_version = 10\n'
    "dst_compatible = true\nall_clients_require_mod = true\nclient_only_mod = false\n"
)


def _run_json(script: Path, *args: str) -> tuple[int, dict]:
    done = subprocess.run([sys.executable, str(script), *args], cwd=ROOT, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", check=False)
    return done.returncode, json.loads(done.stdout)


def _lint(mod_dir: Path) -> dict:
    code, result = _run_json(LINT, str(mod_dir), "--strict", "--json")
    assert code == 0, result
    return result


def _radar(mod_dir: Path) -> dict:
    code, result = _run_json(RADAR, "--mods", str(mod_dir), "--json")
    assert code == 0, result
    return result


def _fixture_mod(root: Path) -> Path:
    mod = root / "mod"
    mod.mkdir()
    (mod / "modinfo.lua").write_text(FIXTURE_MODINFO, encoding="utf-8")
    (mod / "modmain.lua").write_text("", encoding="utf-8")
    return mod


class OverhaulBrickTests(unittest.TestCase):
    def test_manifests_load_and_match_contract(self) -> None:
        bricks = {b["id"]: b for b in dst_composer.load_bricks(ROOT / "bricks")}
        for brick_id in NEW_BRICKS:
            with self.subTest(brick=brick_id):
                self.assertIn(brick_id, bricks)
                brick = bricks[brick_id]
                self.assertEqual(1, brick["schema_version"])
                self.assertEqual(EXPECTED[brick_id], (brick["domain"], brick["side"]))
                self.assertEqual({"client_only_mod": False, "all_clients_require_mod": True}, brick["modinfo_flags"])
                self.assertTrue(brick["vanilla_apis"])
                self.assertTrue(brick["modmain_snippet"])
                brick_dir = Path(brick["_root"])
                self.assertTrue((brick_dir / brick["modmain_snippet"]).is_file())
                for item in brick["files"]:
                    self.assertTrue((brick_dir / item["source"]).is_file(), item)
                    target = Path(item["target"])
                    self.assertFalse(target.is_absolute() or ".." in target.parts)
                for key in ("title_zh", "title_en", "summary_zh", "summary_en"):
                    self.assertTrue(brick[key].strip())

    def test_each_brick_composes_lints_and_has_no_conflicts(self) -> None:
        for brick_id in NEW_BRICKS:
            with self.subTest(brick=brick_id), tempfile.TemporaryDirectory(prefix="dst-overhaul-") as temp:
                mod = _fixture_mod(Path(temp))
                result = dst_composer.add_bricks(mod, [brick_id], bricks_dir=ROOT / "bricks", mod_id="ovh", lint=True)
                self.assertEqual([brick_id], result["installed_bricks"])
                self.assertEqual(0, result["lint"]["counts"]["error"], result["lint"])
                self.assertEqual(0, result["lint"]["counts"]["warning"], result["lint"])
                lint = _lint(mod)
                self.assertEqual((0, 0), (lint["counts"]["error"], lint["counts"]["warning"]), lint)
                radar = _radar(mod)
                self.assertEqual([], radar["conflicts"], radar)
                for path in mod.rglob("*.lua"):
                    text = path.read_text(encoding="utf-8")
                    self.assertNotIn("{{", text, path)
                    self.assertNotIn("TODO_EDIT_HERE_UNRESOLVED", text)
                    self.assertNotRegex(text, r"GLOBAL\.[A-Za-z_]\w*\s*=(?!=)", path)

    def test_all_five_compose_together_and_idempotently(self) -> None:
        with tempfile.TemporaryDirectory(prefix="dst-overhaul-") as temp:
            mod = _fixture_mod(Path(temp))
            for _ in range(2):
                dst_composer.add_bricks(mod, list(NEW_BRICKS), bricks_dir=ROOT / "bricks", mod_id="ovh", lint=False)
            main = (mod / "modmain.lua").read_text(encoding="utf-8")
            for brick_id in NEW_BRICKS:
                self.assertEqual(1, main.count(f"DST_BRICK:{brick_id}:BEGIN"))
            lint = _lint(mod)
            self.assertEqual((0, 0), (lint["counts"]["error"], lint["counts"]["warning"]), lint)
            self.assertEqual([], _radar(mod)["conflicts"])

    def test_brick_snippets_keep_shared_side_effects_on_both_sides(self) -> None:
        station = (ROOT / "bricks/custom_recipe_station/files/scripts/brick_station_recipes.lua").read_text(encoding="utf-8")
        for api in ("AddRecipeFilter", "AddPrototyperDef", "AddRecipe2"):
            self.assertIn(api, station)
        self.assertNotIn("ismastersim", station)  # registered unconditionally => client and server
        equip = (ROOT / "bricks/equip_slot_box/files/scripts/brick_equip_box.lua").read_text(encoding="utf-8")
        self.assertIn("MAXITEMSLOTS", equip)
        self.assertIn("itemtestfn", equip)
        self.assertNotRegex(equip, r"EQUIPSLOTS\s*[.\[]\w*\s*=")
        hud = (ROOT / "bricks/buff_hud_sync/files/scripts/brick_buff_hud.lua").read_text(encoding="utf-8")
        self.assertIn("net_ushortint", hud)
        self.assertIn("debuffable", hud)
        badge = (ROOT / "bricks/buff_hud_sync/files/scripts/widgets/brick_buff_badge.lua").read_text(encoding="utf-8")
        for needle in ("OnHide", "StopUpdating", "function BuffBadge:Kill"):
            self.assertIn(needle, badge)
        cooking = (ROOT / "bricks/farming_cooking/snippets/modmain.lua").read_text(encoding="utf-8")
        for api in ("AddIngredientValues", "AddCookerRecipe"):
            self.assertIn(api, cooking)
        self.assertIn("WatchWorldState", (ROOT / "bricks/farming_cooking/files/scripts/prefabs/brick_herb.lua").read_text(encoding="utf-8"))

    @unittest.skipIf(_lupa is None, "lupa Lua 5.1 runtime unavailable")
    def test_hook_chain_runtime_behaviour(self) -> None:
        source = (ROOT / "bricks/hook_chain/files/scripts/brick_hook_chain.lua").read_text(encoding="utf-8")
        lua = _lupa.LuaRuntime(unpack_returned_tuples=True)
        check = lua.eval("""function(src)
            local chain = loadstring(src, "hook_chain")()
            local out = {}
            local target = { value = 1, label = "x" }
            function target.add(a, b) return a + b end
            out.first = chain.HookMethod(target, "add", function(old, a, b) return old(a, b) * 10 end)
            out.second = chain.HookMethod(target, "add", function(old, a, b) return -1 end)
            out.result = target.add(1, 2)
            out.missing = chain.HookMethod(target, "nope", function(old, ...) return old(...) == nil and "fresh" or "?" end)
            out.missing_result = target.nope()
            out.not_function = chain.HookMethod(target, "label", function() end)
            out.bad_args = chain.HookMethod(nil, "x", function() end)
            local seen = {}
            function target.ping(n) seen[#seen + 1] = "old" return n end
            chain.HookAfter(target, "ping", function(n) seen[#seen + 1] = "after" .. n end)
            out.ping = target.ping(7)
            out.order = table.concat(seen, ",")
            out.global_leak = rawget(_G, "HookChain") ~= nil or rawget(_G, "hooked") ~= nil
            return out
        end""")
        out = check(source)
        self.assertTrue(out["first"])
        self.assertFalse(out["second"])  # double hooking blocked
        self.assertEqual(30, out["result"])  # wrapper-of-old only, second wrapper never installed
        self.assertTrue(out["missing"])
        self.assertEqual("fresh", out["missing_result"])
        self.assertFalse(out["not_function"])
        self.assertFalse(out["bad_args"])
        self.assertEqual(7, out["ping"])
        self.assertEqual("old,after7", out["order"])
        self.assertFalse(out["global_leak"])


class ContentPackValidationTests(unittest.TestCase):
    def codes(self, pack) -> set[str]:
        errors, _ = cp.validate_pack(pack)
        return {e["code"] for e in errors}

    def mutate(self, fn):
        pack = cp.sample_pack(10)
        fn(pack)
        return pack

    def test_sample_is_valid_and_covers_every_kind(self) -> None:
        pack = cp.sample_pack(10)
        errors, warnings = cp.validate_pack(pack)
        self.assertEqual(([], []), (errors, warnings))
        self.assertEqual(10, len(pack["items"]))
        self.assertEqual({"item", "equippable", "weapon", "medal", "food", "structure"}, {i["kind"] for i in pack["items"]})
        self.assertTrue(pack["filters"] and pack["buffs"])
        self.assertEqual(3, len(cp.sample_pack(3)["items"]))
        self.assertEqual([], cp.validate_pack(cp.sample_pack(3))[0])
        self.assertEqual([], cp.validate_pack(cp.sample_pack(25))[0])

    def test_malformed_packs_are_rejected_with_structured_errors(self) -> None:
        cases = {
            "E_TYPE": lambda p: None,
            "E_SCHEMA_VERSION": lambda p: p.update(schema_version=2),
            "E_SCHEMA_VERSION_BOOL": lambda p: p.update(schema_version=True),
            "E_INVALID_ID_MOD": lambda p: p.update(mod_id="Bad Mod!"),
            "E_RESERVED_ID": lambda p: p.update(mod_id="modmain"),
            "E_MISSING_FIELD_NAME": lambda p: p["items"][0].pop("name_en"),
            "E_MISSING_FIELD_DESC": lambda p: p["items"][1].pop("desc_zh"),
            "E_MISSING_FIELD_RECIPE_DESC": lambda p: p["items"][1].pop("recipe_desc_en"),
            "E_INVALID_TEXT": lambda p: p["items"][0].update(name_zh="   "),
            "E_INVALID_ID_ITEM": lambda p: p["items"][0].update(id="Bad-Id"),
            "E_DUPLICATE_ID": lambda p: p["items"][1].update(id=p["items"][0]["id"]),
            "E_INVALID_KIND": lambda p: p["items"][0].update(kind="spaceship"),
            "E_INVALID_RECIPE_COUNT": lambda p: p["items"][1]["recipe"]["ingredients"][0].update(count=0),
            "E_INVALID_RECIPE_ITEM": lambda p: p["items"][1]["recipe"]["ingredients"][0].update(item="../evil"),
            "E_INVALID_RECIPE_EMPTY": lambda p: p["items"][1]["recipe"].update(ingredients=[]),
            "E_RECIPE_SELF_REFERENCE": lambda p: p["items"][1]["recipe"]["ingredients"].append({"item": p["items"][1]["id"], "count": 1}),
            "E_RECIPE_CYCLE": lambda p: p["items"][0]["recipe"]["ingredients"].append({"item": p["items"][1]["id"], "count": 1}),
            "E_UNKNOWN_REFERENCE_FILTER": lambda p: p["items"][1]["recipe"].update(filter="NOPE_FILTER"),
            "E_UNKNOWN_REFERENCE_BUFF": lambda p: p["items"][7].update(buff="ghost_buff"),
            "E_INVALID_VALUE_TECH": lambda p: p["items"][1]["recipe"].update(tech="GOD_MODE"),
            "E_UNSAFE_PATH_DOTDOT": lambda p: p["items"][0].update(atlas="../../outside/evil.xml"),
            "E_UNSAFE_PATH_ABS": lambda p: p["items"][0].update(atlas="/etc/evil.xml"),
            "E_UNSAFE_PATH_WIN": lambda p: p["items"][0].update(atlas="C:\\evil.xml"),
            "E_UNSAFE_PATH_FILTER": lambda p: p["filters"][0].update(atlas="../x.xml", image="x.tex"),
            "E_INVALID_ASSET": lambda p: p["items"][0].update(image="sub/dir.tex"),
            "E_MISSING_FIELD_DAMAGE": lambda p: p["items"][4].pop("damage"),
            "E_FIELD_NOT_ALLOWED": lambda p: p["items"][7].update(damage=5),
            "E_INVALID_NUMBER": lambda p: p["items"][4].update(damage=-3),
            "E_INVALID_NUMBER_NAN": lambda p: p["items"][4].update(damage=float("nan")),
            "E_INVALID_TAG": lambda p: p["items"][0].update(tags=["Bad Tag"]),
            "E_RESERVED_FILTER": lambda p: p["filters"][0].update(id="TOOLS"),
            "E_DUPLICATE_BUFF": lambda p: p["buffs"].append(dict(p["buffs"][0])),
        }
        expected = {
            "E_TYPE": "E_TYPE", "E_SCHEMA_VERSION_BOOL": "E_SCHEMA_VERSION", "E_INVALID_ID_MOD": "E_INVALID_ID",
            "E_MISSING_FIELD_NAME": "E_MISSING_FIELD", "E_MISSING_FIELD_DESC": "E_MISSING_FIELD",
            "E_MISSING_FIELD_RECIPE_DESC": "E_MISSING_FIELD", "E_INVALID_ID_ITEM": "E_INVALID_ID",
            "E_INVALID_RECIPE_COUNT": "E_INVALID_RECIPE", "E_INVALID_RECIPE_ITEM": "E_INVALID_RECIPE",
            "E_INVALID_RECIPE_EMPTY": "E_INVALID_RECIPE", "E_UNKNOWN_REFERENCE_FILTER": "E_UNKNOWN_REFERENCE",
            "E_UNKNOWN_REFERENCE_BUFF": "E_UNKNOWN_REFERENCE", "E_INVALID_VALUE_TECH": "E_INVALID_VALUE",
            "E_UNSAFE_PATH_DOTDOT": "E_UNSAFE_PATH", "E_UNSAFE_PATH_ABS": "E_UNSAFE_PATH", "E_UNSAFE_PATH_WIN": "E_UNSAFE_PATH",
            "E_UNSAFE_PATH_FILTER": "E_UNSAFE_PATH", "E_MISSING_FIELD_DAMAGE": "E_MISSING_FIELD",
            "E_INVALID_NUMBER_NAN": "E_INVALID_NUMBER", "E_DUPLICATE_BUFF": "E_DUPLICATE_ID", "E_RESERVED_FILTER": "E_RESERVED_ID",
        }
        for name, change in cases.items():
            with self.subTest(case=name):
                pack = [] if name == "E_TYPE" else self.mutate(change)
                self.assertIn(expected.get(name, name), self.codes(pack), name)
                for error in cp.validate_pack(pack)[0]:
                    self.assertEqual({"code", "path", "message"}, set(error))

    def test_unknown_fields_only_warn(self) -> None:
        pack = self.mutate(lambda p: p["items"][0].update(dmage=4))
        errors, warnings = cp.validate_pack(pack)
        self.assertEqual([], errors)
        self.assertEqual(["W_UNKNOWN_FIELD"], [w["code"] for w in warnings])

    def test_lua_literal_is_deterministic_and_escapes(self) -> None:
        value = {"b": [1, 2.5, "x"], "a": 'q"\\\n', "id": "z", "kind": True}
        text = cp.lua_literal(value)
        self.assertEqual(text, cp.lua_literal(copy.deepcopy(value)))
        self.assertIn('a = "q\\"\\\\\\n"', text)
        self.assertLess(text.index("id ="), text.index("kind ="))
        self.assertLess(text.index("kind ="), text.index("a ="))
        with self.assertRaises(TypeError):
            cp.lua_literal({"x": object()})


class ContentPackBuildTests(unittest.TestCase):
    def build_sample(self, out: Path, count: int = 10, **kwargs) -> dict:
        return cp.build_pack(cp.sample_pack(count), out, **kwargs)

    def test_ten_item_sample_builds_clean_and_idempotent(self) -> None:
        with tempfile.TemporaryDirectory(prefix="dst-pack-") as temp:
            out = Path(temp) / "relic_pack"
            first = self.build_sample(out, lint=True)
            self.assertTrue(first["ok"], first)
            self.assertEqual((0, 0), (first["lint"]["counts"]["error"], first["lint"]["counts"]["warning"]))
            self.assertTrue(all(f["status"] == "created" for f in first["files"]))
            for rel in ("modinfo.lua", "modmain.lua", "scripts/relic_pack_defs.lua",
                        "scripts/prefabs/relic_pack_pack_items.lua", "scripts/relic_pack_pack_recipes.lua",
                        "scripts/relic_pack_pack_strings.lua"):
                self.assertTrue((out / rel).is_file(), rel)

            lint = _lint(out)
            self.assertEqual((0, 0), (lint["counts"]["error"], lint["counts"]["warning"]), lint)
            self.assertEqual([], _radar(out)["conflicts"])

            snapshot = {p.relative_to(out).as_posix(): p.read_bytes() for p in out.rglob("*") if p.is_file()}
            second = self.build_sample(out)
            self.assertFalse(second["changed"])
            self.assertTrue(all(f["status"] == "unchanged" for f in second["files"]))
            self.assertEqual(snapshot, {p.relative_to(out).as_posix(): p.read_bytes() for p in out.rglob("*") if p.is_file()})
            self.assertFalse(list(out.rglob(".*.tmp")) or [p for p in out.rglob(".*") if p.is_file()])

            other = Path(temp) / "other_dir"
            self.build_sample(other)
            self.assertEqual(snapshot, {p.relative_to(other).as_posix(): p.read_bytes() for p in other.rglob("*") if p.is_file()})

    def test_generated_text_properties(self) -> None:
        with tempfile.TemporaryDirectory(prefix="dst-pack-") as temp:
            out = Path(temp) / "relic_pack"
            self.build_sample(out)
            info = (out / "modinfo.lua").read_text(encoding="utf-8")
            for needle in ("api_version = 10", "dst_compatible = true", "all_clients_require_mod = true", "client_only_mod = false"):
                self.assertIn(needle, info)
            self.assertIn("遗物勋章小包", info)
            self.assertIn("Relic and Medal Mini Pack", info)
            main = (out / "modmain.lua").read_text(encoding="utf-8")
            self.assertIn('modimport("scripts/relic_pack_pack_strings.lua")', main)
            self.assertIn('modimport("scripts/relic_pack_pack_recipes.lua")', main)
            self.assertIn("relic_pack_pack_items", main)
            self.assertNotRegex(main, r"GLOBAL\.[A-Za-z_]\w*\s*=(?!=)")
            prefabs = (out / "scripts/prefabs/relic_pack_pack_items.lua").read_text(encoding="utf-8")
            self.assertLess(prefabs.index("SetPristine()"), prefabs.index("if not TheWorld.ismastersim then"))
            self.assertLess(prefabs.index("if not TheWorld.ismastersim then"), prefabs.index('inst:AddComponent("inspectable")'))
            self.assertIn("OnSave", prefabs)
            self.assertIn("OnLoad", prefabs)
            recipes = (out / "scripts/relic_pack_pack_recipes.lua").read_text(encoding="utf-8")
            self.assertIn("AddRecipeFilter", recipes)
            self.assertIn("AddRecipe2", recipes)
            self.assertNotIn("ismastersim", recipes)
            strings = (out / "scripts/relic_pack_pack_strings.lua").read_text(encoding="utf-8")
            for needle in ("STRINGS.NAMES", "RECIPE_DESC", "DESCRIBE", "GetLocaleCode"):
                self.assertIn(needle, strings)

    def test_update_preserves_custom_code_and_files(self) -> None:
        with tempfile.TemporaryDirectory(prefix="dst-pack-") as temp:
            out = Path(temp) / "relic_pack"
            (out / "scripts").mkdir(parents=True)
            (out / "modmain.lua").write_text("-- my custom top\nlocal mine = 1\n", encoding="utf-8")
            (out / "modinfo.lua").write_text(FIXTURE_MODINFO + "-- keep me\n", encoding="utf-8")
            (out / "scripts" / "custom_user_file.lua").write_text("return 42\n", encoding="utf-8")
            self.build_sample(out)
            changed = cp.sample_pack(10)
            changed["version"] = "2.0.0"
            changed["items"][0]["name_en"] = "Renamed Shard"
            report = cp.build_pack(changed, out)
            self.assertTrue(report["changed"])
            main = (out / "modmain.lua").read_text(encoding="utf-8")
            self.assertTrue(main.startswith("-- my custom top\nlocal mine = 1\n"))
            self.assertEqual(1, main.count(cp.BEGIN_MARK))
            self.assertEqual(1, main.count(cp.END_MARK))
            info = (out / "modinfo.lua").read_text(encoding="utf-8")
            self.assertIn("-- keep me", info)
            self.assertIn('version = "2.0.0"', info)
            self.assertEqual("return 42\n", (out / "scripts" / "custom_user_file.lua").read_text(encoding="utf-8"))
            self.assertIn("Renamed Shard", (out / "scripts/relic_pack_pack_strings.lua").read_text(encoding="utf-8"))
            lint = _lint(out)
            self.assertEqual((0, 0), (lint["counts"]["error"], lint["counts"]["warning"]), lint)
            self.assertEqual([], _radar(out)["conflicts"])

    def test_brick_composer_and_content_pack_coexist(self) -> None:
        with tempfile.TemporaryDirectory(prefix="dst-pack-") as temp:
            out = Path(temp) / "relic_pack"
            self.build_sample(out)
            dst_composer.add_bricks(out, ["hook_chain", "buff_hud_sync"], bricks_dir=ROOT / "bricks", mod_id="relic_pack")
            self.build_sample(out)
            main = (out / "modmain.lua").read_text(encoding="utf-8")
            self.assertEqual(1, main.count(cp.BEGIN_MARK))
            self.assertEqual(1, main.count("DST_BRICK:hook_chain:BEGIN"))
            lint = _lint(out)
            self.assertEqual((0, 0), (lint["counts"]["error"], lint["counts"]["warning"]), lint)
            self.assertEqual([], _radar(out)["conflicts"])

    def test_foreign_file_conflict_blocks_whole_build(self) -> None:
        with tempfile.TemporaryDirectory(prefix="dst-pack-") as temp:
            out = Path(temp) / "relic_pack"
            (out / "scripts").mkdir(parents=True)
            mine = out / "scripts" / "relic_pack_defs.lua"
            mine.write_text("return { mine = true }\n", encoding="utf-8")
            with self.assertRaises(cp.PackError) as ctx:
                self.build_sample(out)
            self.assertEqual("E_FILE_CONFLICT", ctx.exception.errors[0]["code"])
            self.assertEqual("return { mine = true }\n", mine.read_text(encoding="utf-8"))
            self.assertFalse((out / "modmain.lua").exists())
            self.build_sample(out, force=True)
            self.assertIn("DST_CONTENT_PACK:GENERATED", mine.read_text(encoding="utf-8"))

    def test_failed_write_rolls_back(self) -> None:
        with tempfile.TemporaryDirectory(prefix="dst-pack-") as temp:
            out = Path(temp) / "relic_pack"
            out.mkdir()
            (out / "modmain.lua").write_text("-- original\n", encoding="utf-8")
            real = cp._atomic_write
            calls = {"n": 0}

            def flaky(path, text):
                calls["n"] += 1
                if calls["n"] == 5:
                    raise OSError("disk full")
                real(path, text)

            with mock.patch.object(cp, "_atomic_write", flaky), self.assertRaises(OSError):
                self.build_sample(out)
            self.assertEqual("-- original\n", (out / "modmain.lua").read_text(encoding="utf-8"))
            leftovers = [p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file() and p.name != "modmain.lua"]
            self.assertEqual([], leftovers)

    def test_invalid_pack_never_touches_disk(self) -> None:
        with tempfile.TemporaryDirectory(prefix="dst-pack-") as temp:
            out = Path(temp) / "bad"
            pack = cp.sample_pack(10)
            pack["items"][0]["atlas"] = "../../escape.xml"
            with self.assertRaises(cp.PackError) as ctx:
                cp.build_pack(pack, out)
            self.assertIn("E_UNSAFE_PATH", {e["code"] for e in ctx.exception.errors})
            self.assertFalse(out.exists())

    def test_custom_atlas_assets_are_registered(self) -> None:
        with tempfile.TemporaryDirectory(prefix="dst-pack-") as temp:
            out = Path(temp) / "relic_pack"
            pack = cp.sample_pack(4)
            pack["items"][1]["atlas"] = "images/inventoryimages/relic_pack_sun_medal.xml"
            report = cp.build_pack(pack, out, lint=True)
            self.assertTrue(report["ok"], report)
            self.assertIn("W_ASSET_MISSING", {w["code"] for w in report["warnings"]})
            main = (out / "modmain.lua").read_text(encoding="utf-8")
            self.assertIn('Asset("ATLAS", "images/inventoryimages/relic_pack_sun_medal.xml")', main)
            self.assertIn('Asset("IMAGE", "images/inventoryimages/relic_pack_sun_medal.tex")', main)
            self.assertIn("RegisterInventoryItemAtlas", main)
            self.assertEqual([], _radar(out)["conflicts"])


class ContentPackCliTests(unittest.TestCase):
    def test_sample_validate_build_via_cli(self) -> None:
        with tempfile.TemporaryDirectory(prefix="dst-pack-cli-") as temp:
            pack_path = Path(temp) / "content_pack.json"
            out = Path(temp) / "mod"
            code, sample = _run_json(CLI, "sample", "--out", str(pack_path), "--count", "10", "--json")
            self.assertEqual(0, code)
            self.assertTrue(sample["ok"])
            self.assertEqual(10, len(json.loads(pack_path.read_text(encoding="utf-8"))["items"]))

            code, valid = _run_json(CLI, "validate", str(pack_path), "--json")
            self.assertEqual((0, True, []), (code, valid["ok"], valid["errors"]))

            code, built = _run_json(CLI, "build", str(pack_path), "--out", str(out), "--lint", "--json")
            self.assertEqual(0, code, built)
            self.assertTrue(built["ok"])
            self.assertEqual((0, 0), (built["lint"]["counts"]["error"], built["lint"]["counts"]["warning"]))
            code, again = _run_json(CLI, "build", str(pack_path), "--out", str(out), "--json")
            self.assertEqual(0, code)
            self.assertFalse(again["changed"])

    def test_cli_rejects_bad_input_with_exit_code_one(self) -> None:
        with tempfile.TemporaryDirectory(prefix="dst-pack-cli-") as temp:
            bad = Path(temp) / "bad.json"
            pack = cp.sample_pack(10)
            pack["items"][2]["id"] = pack["items"][1]["id"]
            del pack["items"][0]["desc_en"]
            bad.write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")
            code, result = _run_json(CLI, "validate", str(bad), "--json")
            self.assertEqual(1, code)
            self.assertFalse(result["ok"])
            self.assertTrue({"E_DUPLICATE_ID", "E_MISSING_FIELD"} <= {e["code"] for e in result["errors"]})

            out = Path(temp) / "mod"
            code, result = _run_json(CLI, "build", str(bad), "--out", str(out), "--json")
            self.assertEqual((1, False), (code, result["ok"]))
            self.assertFalse(out.exists())

            broken = Path(temp) / "broken.json"
            broken.write_text("{not json", encoding="utf-8")
            code, result = _run_json(CLI, "validate", str(broken), "--json")
            self.assertEqual(1, code)
            self.assertEqual("E_JSON", result["errors"][0]["code"])
            code, result = _run_json(CLI, "validate", str(Path(temp) / "missing.json"), "--json")
            self.assertEqual("E_IO", result["errors"][0]["code"])

            code, result = _run_json(CLI, "sample", "--out", str(Path(temp) / "x.json"), "--count", "0", "--json")
            self.assertEqual(1, code)

    def test_main_in_process_human_output_and_utf8(self) -> None:
        with tempfile.TemporaryDirectory(prefix="dst-pack-cli-") as temp:
            pack_path = Path(temp) / "pack.json"
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                self.assertEqual(0, cp.main(["sample", "--out", str(pack_path), "--count", "12"]))
                self.assertEqual(0, cp.main(["validate", str(pack_path)]))
            self.assertIn("OK", buffer.getvalue())
            self.assertEqual(12, len(json.loads(pack_path.read_text(encoding="utf-8"))["items"]))


@unittest.skipIf(_lupa is None, "lupa Lua 5.1 runtime unavailable")
class ContentPackLuaRuntimeTests(unittest.TestCase):
    HARNESS = r'''
local mod_dir, mod_id = ...
package.path = mod_dir .. "/scripts/?.lua;" .. package.path
package.preload["prefabutil"] = function() return true end

local function proxy()
    local t = { _calls = {} }
    return setmetatable(t, { __index = function(self, k)
        if type(k) == "string" and k:sub(1, 1) ~= "_" then
            return function(_, ...) self._calls[#self._calls + 1] = { k, ... } end
        end
    end })
end

STRINGS = { NAMES = {}, RECIPE_DESC = {}, CHARACTERS = { GENERIC = { DESCRIBE = {} } }, UI = { CRAFTING_FILTERS = {} } }
TECH = setmetatable({}, { __index = function(_, k) return { name = k } end })
EQUIPSLOTS = { HANDS = "hands", HEAD = "head", BODY = "body" }
FOODTYPE = { GENERIC = "GENERIC", MEAT = "MEAT", VEGGIE = "VEGGIE" }
FUELTYPE = { USAGE = "USAGE" }
ACTIONS = { ATTACK = "ATTACK", HAMMER = "HAMMER" }
TUNING = { STACK_SIZE_SMALLITEM = 40 }
LOC = { GetLocaleCode = function() return LOCALE end }
Ingredient = function(item, count, atlas, deconstruct, image) return { item = item, count = count, atlas = atlas, image = image } end
Asset = function(kind, path) return { kind = kind, path = path } end
Prefab = function(name, fn, assets, prefabs) return { name = name, fn = fn, assets = assets, prefabs = prefabs } end
MakePlacer = function(name) return { name = name, placer = true } end
MakeInventoryPhysics = function() end
MakeObstaclePhysics = function() end
MakeInventoryFloatable = function() end
MakeHauntableLaunch = function() end
resolvefilepath = function(p) return p end
SpawnPrefab = function() return proxy() end
TheWorld = { ismastersim = true }

CreateEntity = function()
    local inst = proxy()
    inst.entity, inst.AnimState, inst.Transform, inst.components, inst.tags = proxy(), proxy(), proxy(), {}, {}
    inst.entity.SetPristine = function() inst.pristine = true end
    inst.AddComponent = function(self, name)
        assert(self.pristine, "AddComponent before SetPristine: " .. name)
        self.components[name] = proxy()
    end
    inst.AddTag = function(self, tag) self.tags[tag] = true end
    inst.HasTag = function(self, tag) return self.tags[tag] == true end
    inst.IsValid = function() return true end
    inst.DoTaskInTime = function(self, t, fn) return { fn = fn, Cancel = function(s) s.cancelled = true end } end
    return inst
end

local report = { recipes = {}, filters = {}, prefabs = {}, entities = {}, client_components = 0 }
local env = {
    GLOBAL = _G, require = require, ipairs = ipairs, pairs = pairs, type = type, string = string,
    table = table, math = math, tostring = tostring, print = print, Asset = Asset,
    PrefabFiles = {}, Assets = {},
    AddRecipe2 = function(name, ing, tech, cfg, filters) report.recipes[#report.recipes + 1] = { name = name, ing = ing, tech = tech, cfg = cfg, filters = filters } end,
    AddRecipeFilter = function(def) report.filters[#report.filters + 1] = def end,
    RegisterInventoryItemAtlas = function() end,
}
-- NOTE: no metatable on env, exactly like the real mod environment: bare globals must not be used.
env.modimport = function(path)
    local fn = assert(loadfile(mod_dir .. "/" .. path))
    setfenv(fn, env)
    fn()
end
setfenv(assert(loadfile(mod_dir .. "/modmain.lua")), env)()
report.prefab_files = env.PrefabFiles

local prefabs = { assert(loadfile(mod_dir .. "/scripts/prefabs/" .. mod_id .. "_pack_items.lua"))() }
local by_id = {}
for _, p in ipairs(prefabs) do by_id[p.name] = p end
local defs = require(mod_id .. "_defs")
for _, def in ipairs(defs.items) do
    local p = assert(by_id[def.id], "missing prefab " .. def.id)
    TheWorld.ismastersim = false
    local client = p.fn()
    assert(client.pristine, "client never reached SetPristine")
    for _ in pairs(client.components) do report.client_components = report.client_components + 1 end
    TheWorld.ismastersim = true
    local inst = p.fn()
    assert(inst.components.inspectable, def.id)
    if rawget(inst, "OnSave") then
        local data = {}
        inst.OnSave(inst, data)
        assert(data.pack_schema == 1)
        inst.OnLoad(inst, data)
        inst.OnLoad(inst, nil)
        inst.OnLoad(inst, { pack_schema = 99 })
    end
    report.entities[def.id] = inst
    report.prefabs[#report.prefabs + 1] = p.name
end
report.placers = 0
for _, p in ipairs(prefabs) do if p.placer then report.placers = report.placers + 1 end end
return report
'''

    CHECKS = r'''
function(report)
    local function mock_owner()
        local function recorder()
            return { _calls = {}, SetExternalSpeedMultiplier = function(s, ...) s._calls[#s._calls + 1] = { "set", ... } end,
                     RemoveExternalSpeedMultiplier = function(s, ...) s._calls[#s._calls + 1] = { "rm", ... } end,
                     SetModifier = function(s, ...) s._calls[#s._calls + 1] = { "set", ... } end,
                     RemoveModifier = function(s, ...) s._calls[#s._calls + 1] = { "rm", ... } end }
        end
        return { components = { locomotor = recorder(), combat = { externaldamagemultipliers = recorder() } },
                 AnimState = setmetatable({}, { __index = function() return function() end end }),
                 HasTag = function() return true end, IsValid = function() return true end }
    end
    local function find(entity, component, name)
        for _, call in ipairs(entity.components[component]._calls) do
            if call[1] == name then return call[2] end
        end
    end
    local owner = mock_owner()
    local medal = report.entities["relic_pack_guard_medal"]
    find(medal, "equippable", "SetOnEquip")(medal, owner)
    local equipped = { #owner.components.locomotor._calls, #owner.components.combat.externaldamagemultipliers._calls }
    find(medal, "equippable", "SetOnUnequip")(medal, owner)
    local unequipped = { #owner.components.locomotor._calls, #owner.components.combat.externaldamagemultipliers._calls }

    local food = report.entities["relic_pack_herb_tea"]
    local eater, task = mock_owner(), nil
    eater.DoTaskInTime = function(_, _, fn) task = { fn = fn, Cancel = function() end } return task end
    find(food, "edible", "SetOnEatenFn")(food, eater)
    local after_eat = #eater.components.locomotor._calls
    task.fn()
    local after_expire = #eater.components.locomotor._calls
    local weapon = report.entities["relic_pack_ember_blade"]
    return { equipped_loco = equipped[1], equipped_combat = equipped[2], unequipped_loco = unequipped[1],
             unequipped_combat = unequipped[2], after_eat = after_eat, after_expire = after_expire,
             damage = find(weapon, "weapon", "SetDamage") and weapon.components.weapon._calls[1][2],
             has_finiteuses = weapon.components.finiteuses ~= nil,
             medal_fueled = report.entities["relic_pack_sun_medal"].components.fueled ~= nil }
end
'''

    def run_harness(self, mod_dir: Path, locale: str):
        lua = _lupa.LuaRuntime(unpack_returned_tuples=True)
        lua.globals().LOCALE = locale
        runner = lua.eval("function(src, d, m) return loadstring(src, 'harness')(d, m) end")
        return lua, runner(self.HARNESS, str(mod_dir), "relic_pack")

    def test_generated_lua_executes_in_lua51(self) -> None:
        with tempfile.TemporaryDirectory(prefix="dst-pack-lua-") as temp:
            out = Path(temp) / "relic_pack"
            cp.build_pack(cp.sample_pack(10), out)
            lua, report = self.run_harness(out, "en")
            self.assertEqual(10, len(report.recipes))
            self.assertEqual(1, len(report.filters))
            self.assertEqual("RELIC_TAB", report.filters[1].name)
            self.assertEqual(0, report.client_components)  # clients never build server components
            self.assertEqual(1, report.placers)
            self.assertEqual("relic_pack_pack_items", report.prefab_files[1])
            names = lua.globals().STRINGS.NAMES
            self.assertEqual("Sun Medal", names["RELIC_PACK_SUN_MEDAL"])
            self.assertEqual("Relics", lua.globals().STRINGS.UI.CRAFTING_FILTERS["RELIC_TAB"])
            self.assertTrue(lua.globals().STRINGS.RECIPE_DESC["RELIC_PACK_SHARD"])
            self.assertTrue(lua.globals().STRINGS.CHARACTERS.GENERIC.DESCRIBE["RELIC_PACK_SHRINE"])
            outcome = lua.eval(self.CHECKS)(report)
            self.assertEqual((1, 1), (outcome.equipped_loco, outcome.equipped_combat))
            self.assertEqual((2, 2), (outcome.unequipped_loco, outcome.unequipped_combat))
            self.assertEqual(2, outcome.after_eat)  # remove stale + set the speed buff
            self.assertEqual(3, outcome.after_expire)  # timer end removes the buff
            self.assertEqual(42, outcome.damage)
            self.assertTrue(outcome.has_finiteuses)
            self.assertTrue(outcome.medal_fueled)

            fresh, _ = self.run_harness(out, "zh")  # globals are per runtime, so use a fresh one
            self.assertEqual("日辉勋章", fresh.globals().STRINGS.NAMES["RELIC_PACK_SUN_MEDAL"])
            self.assertEqual("遗物", fresh.globals().STRINGS.UI.CRAFTING_FILTERS["RELIC_TAB"])


if __name__ == "__main__":
    unittest.main()
