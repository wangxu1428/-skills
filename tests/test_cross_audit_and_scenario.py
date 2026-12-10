from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import dst_cross_audit  # noqa: E402
import dst_lint  # noqa: E402
import dst_scenario_runner  # noqa: E402
import dst_test_runner  # noqa: E402


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _make_mod(root: Path, files: dict[str, str]) -> Path:
    mod = root / "sample_mod"
    mod.mkdir()
    _write(mod, "modinfo.lua", 'name = "Sample"\ndescription = "d"\nauthor = "DST QA"\nversion = "1"\n')
    for rel, text in files.items():
        _write(mod, rel, text)
    return mod


def _codes(result: dict, audit: str | None = None) -> list[tuple[str, str]]:
    return [(i["code"], i["severity"]) for i in result["issues"] if audit is None or i["audit"] == audit]


class EventAuditTests(unittest.TestCase):
    def test_typo_pair_is_error_with_close_match_suggestion(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod = _make_mod(Path(tmp), {
                "modmain.lua": 'PrefabFiles = {}\nlocal function f(inst) inst:PushEvent("medal_upgraded") end\n',
                "scripts/listener.lua": 'return function(inst) inst:ListenForEvent("medal_upgrade", function() end) end\n',
            })
            result = dst_cross_audit.audit_mod(mod)
            events = [i for i in result["issues"] if i["audit"] == "event_mismatch"]
            self.assertEqual({"error"}, {i["severity"] for i in events})
            self.assertEqual(2, len(events))
            joined = " ".join(i["message"] + " " + i.get("suggestion", "") for i in events)
            self.assertIn("medal_upgrade'", joined)
            self.assertIn("medal_upgraded", joined)
            self.assertFalse(result["ok"])

    def test_unmatched_custom_events_are_warnings(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod = _make_mod(Path(tmp), {
                "modmain.lua": 'inst:PushEvent("zzz_alpha")\ninst:ListenForEvent("qqq_omega", fn)\n',
            })
            result = dst_cross_audit.audit_mod(mod)
            self.assertEqual(
                {("CROSS_EVENT_NO_LISTENER", "warning"), ("CROSS_EVENT_NO_PUSHER", "warning")},
                set(_codes(result, "event_mismatch")),
            )
            self.assertTrue(result["ok"])

    def test_vanilla_events_comments_and_strings_never_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod = _make_mod(Path(tmp), {
                "modmain.lua": (
                    'inst:PushEvent("death")\ninst:ListenForEvent("equip", fn)\n'
                    'inst:ListenForEvent("onremove", fn)\ninst:PushEvent("ms_playerjoined")\n'
                    'inst:ListenForEvent("healthdelta", fn)\ninst:ListenForEvent("foodlevel_dirty", fn)\n'
                    '-- inst:PushEvent("commented_out")\nlocal s = "inst:ListenForEvent(\\"in_string\\")"\n'
                    '--[[ inst:ListenForEvent("long_comment") ]]\n'
                ),
            })
            result = dst_cross_audit.audit_mod(mod)
            self.assertEqual([], _codes(result, "event_mismatch"))
            self.assertEqual({}, result["graph"]["events_listened"].get("commented_out", {}) or {})
            self.assertNotIn("commented_out", result["graph"]["events_pushed"])
            self.assertNotIn("in_string", result["graph"]["events_listened"])


class RpcAuditTests(unittest.TestCase):
    def test_missing_handler_and_arity_mismatch_with_vararg_exemption(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod = _make_mod(Path(tmp), {
                "modmain.lua": (
                    'AddModRPCHandler("ns", "two", function(player, a, b) end)\n'
                    'AddModRPCHandler("ns", "many", function(player, ...) end)\n'
                    'AddModRPCHandler("ns", "named", on_named)\n'
                    'function on_named(player, a) end\n'
                    'AddClientModRPCHandler("ns", "cli", function(a, b) end)\n'
                    'AddShardModRPCHandler("ns", "sh", function(shard_id, a) end)\n'
                    'AddModRPCHandler("ns", "idle", function(player) end)\n'
                    'SendModRPCToServer(GetModRPC("ns", "two"), 1)\n'             # 1 != 2 -> error
                    'SendModRPCToServer(GetModRPC("ns", "many"), 1, 2, 3)\n'     # vararg ok
                    'SendModRPCToServer(GetModRPC("ns", "named"), 1)\n'           # ok
                    'SendModRPCToServer(GetModRPC("ns", "named"), 1, 2)\n'        # mismatch
                    'SendModRPCToClient(GetClientModRPC("ns", "cli"), userid, 1, 2)\n'  # ok
                    'SendModRPCToShard(GetShardModRPC("ns", "sh"), nil, 7)\n'     # ok
                    'SendModRPCToServer(GetModRPC("ns", "ghost"), 1)\n'           # missing handler
                    '-- SendModRPCToServer(GetModRPC("ns", "commented"))\n'
                ),
            })
            result = dst_cross_audit.audit_mod(mod)
            rpc = [i for i in result["issues"] if i["audit"] == "rpc_contract_mismatch"]
            by_code: dict[str, list[dict]] = {}
            for item in rpc:
                by_code.setdefault(item["code"], []).append(item)
            self.assertEqual(1, len(by_code["CROSS_RPC_NO_HANDLER"]))
            self.assertIn("ghost", by_code["CROSS_RPC_NO_HANDLER"][0]["message"])
            self.assertEqual("error", by_code["CROSS_RPC_NO_HANDLER"][0]["severity"])
            self.assertEqual(2, len(by_code["CROSS_RPC_ARITY"]))
            self.assertTrue(all(i["severity"] == "error" for i in by_code["CROSS_RPC_ARITY"]))
            self.assertEqual(1, len(by_code["CROSS_RPC_UNUSED_HANDLER"]))
            self.assertEqual("info", by_code["CROSS_RPC_UNUSED_HANDLER"][0]["severity"])
            self.assertIn("idle", by_code["CROSS_RPC_UNUSED_HANDLER"][0]["message"])
            graph = result["graph"]
            self.assertEqual(2, graph["rpcs_defined"]["server:ns.two"]["payload_args"])
            self.assertIsNone(graph["rpcs_defined"]["server:ns.many"]["payload_args"])
            self.assertEqual(2, graph["rpcs_defined"]["client:ns.cli"]["payload_args"])
            self.assertEqual(1, graph["rpcs_defined"]["shard:ns.sh"]["payload_args"])

    def test_dynamic_senders_suppress_unused_and_unknown_arity_skips_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod = _make_mod(Path(tmp), {
                "modmain.lua": (
                    'AddModRPCHandler("ns", "a", function(player, x) end)\n'
                    'SendModRPCToServer(rpc_var, 1)\n'
                    'SendModRPCToServer(GetModRPC("ns", "a"), unpack(args))\n'
                ),
            })
            result = dst_cross_audit.audit_mod(mod)
            self.assertEqual([], _codes(result, "rpc_contract_mismatch"))


class PrefabAssetStringsTests(unittest.TestCase):
    def test_prefabfiles_vs_disk(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod = _make_mod(Path(tmp), {
                "modmain.lua": 'PrefabFiles = { "present", "ghost_item" }\n',
                "scripts/prefabs/present.lua": "return {}\n",
                "scripts/prefabs/orphan.lua": "return {}\n",
            })
            result = dst_cross_audit.audit_mod(mod)
            issues = {(i["code"], i["severity"]): i for i in result["issues"] if i["audit"] == "prefab_file_mismatch"}
            self.assertIn("ghost_item", issues[("CROSS_PREFAB_FILE_MISSING", "error")]["message"])
            self.assertIn("orphan.lua", issues[("CROSS_PREFAB_FILE_UNREGISTERED", "warning")]["message"])
            self.assertEqual(2, len(issues))

    def test_missing_local_asset_and_missing_strings_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod = _make_mod(Path(tmp), {
                "modmain.lua": (
                    'PrefabFiles = { "medal_sword" }\n'
                    'Assets = {\n'
                    '  Asset("ATLAS", "images/inventoryimages/medal_sword.xml"),\n'
                    '  Asset("IMAGE", "images/inventoryimages/present.tex"),\n'
                    '  Asset("ANIM", "anim/player_basic.zip"),\n'
                    '}\n'
                    'AddRecipe2("medal_sword", {}, TECH.NONE, {})\n'
                ),
                "images/inventoryimages/present.tex": "x",
                "scripts/prefabs/medal_sword.lua": 'return Prefab("medal_sword", function() end, {})\n',
            })
            result = dst_cross_audit.audit_mod(mod)
            assets = [i for i in result["issues"] if i["audit"] == "asset_file_mismatch"]
            self.assertEqual(1, len(assets))
            self.assertEqual("error", assets[0]["severity"])
            self.assertIn("medal_sword.xml", assets[0]["message"])
            strings = {(i["code"], i["severity"]) for i in result["issues"] if i["audit"] == "strings_coverage"}
            self.assertEqual(
                {("CROSS_STRINGS_NAME_MISSING", "warning"), ("CROSS_STRINGS_RECIPE_DESC_MISSING", "info")}, strings
            )

    def test_vanilla_looking_anim_is_info_and_owned_anim_is_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod = _make_mod(Path(tmp), {
                "modmain.lua": "PrefabFiles = { \"medal_axe\" }\n",
                "scripts/prefabs/medal_axe.lua": (
                    "local assets = {\n"
                    "  Asset(\"ANIM\", \"anim/spear.zip\"),\n"
                    "  Asset(\"ANIM\", \"anim/swap_medal_axe.zip\"),\n"
                    "  Asset(\"SCRIPT\", \"scripts/prefabs/player_common.lua\"),\n}\n"
                    "return Prefab(\"medal_axe\", function() end, assets)\n"
                ),
            })
            result = dst_cross_audit.audit_mod(mod)
            sev = {i["message"].split("\x27")[1]: i["severity"] for i in result["issues"]
                   if i["audit"] == "asset_file_mismatch"}
            self.assertEqual({"anim/spear.zip": "info", "anim/swap_medal_axe.zip": "error"}, sev)

    def test_strings_alias_table_and_fx_exemptions(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod = _make_mod(Path(tmp), {
                "modmain.lua": (
                    'PrefabFiles = { "medal_a", "medal_b", "medal_spark_fx" }\n'
                    'local N = GLOBAL.STRINGS.NAMES\nN.MEDAL_A = "A"\n'
                    'STRINGS.NAMES.MEDAL_B = "B"\n'
                    'STRINGS.RECIPE_DESC.MEDAL_A = "d"\n'
                    'AddRecipe2("medal_a", {}, TECH.NONE, {})\n'
                ),
                "scripts/prefabs/medal_a.lua": 'return Prefab("medal_a", function() end)\n',
                "scripts/prefabs/medal_b.lua": 'return Prefab("medal_b", function() end)\n',
                "scripts/prefabs/medal_spark_fx.lua": 'return Prefab("medal_spark_fx", function() end)\n',
            })
            result = dst_cross_audit.audit_mod(mod)
            self.assertEqual([], _codes(result, "strings_coverage"))


class CleanModAndCliTests(unittest.TestCase):
    def _clean_mod(self, root: Path) -> Path:
        return _make_mod(root, {
            "modmain.lua": (
                'PrefabFiles = { "medal_sword" }\n'
                'Assets = { Asset("ATLAS", "images/inventoryimages/medal_sword.xml") }\n'
                'modimport("scripts/medal_strings.lua")\n'
                'local util = require("medal_util")\n'
                'AddPrefabPostInit("wilson", function(inst) inst:ListenForEvent("medal_upgraded", fn) end)\n'
                'AddModRPCHandler("medal", "upgrade", function(player, slot) end)\n'
                'AddSimPostInit(function() end)\n'
            ),
            "scripts/medal_strings.lua": 'STRINGS.NAMES.MEDAL_SWORD = "Sword"\nSTRINGS.RECIPE_DESC.MEDAL_SWORD = "d"\n',
            "scripts/medal_util.lua": 'return {}\n',
            "scripts/prefabs/medal_sword.lua": (
                'local function fn()\n  local inst = CreateEntity()\n'
                '  inst:AddComponent("medal_upgrader")\n'
                '  inst:PushEvent("medal_upgraded")\n  inst:PushEvent("death")\n'
                '  SendModRPCToServer(GetModRPC("medal", "upgrade"), 3)\n  return inst\nend\n'
                'return Prefab("medal_sword", fn, {})\n'
            ),
            "scripts/components/medal_upgrader.lua": 'return Class(function(self, inst) end)\n',
            "images/inventoryimages/medal_sword.xml": "<Atlas/>",
            "tests/ignored.lua": 'inst:PushEvent("excluded_dir_event")\n',
        })

    def test_clean_mod_passes_and_graph_is_accurate(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod = self._clean_mod(Path(tmp))
            result = dst_cross_audit.audit_mod(mod)
            self.assertEqual([], result["issues"], result["issues"])
            self.assertEqual({"error": 0, "warning": 0, "info": 0}, result["counts"])
            g = result["graph"]
            self.assertEqual(
                ["modinfo.lua", "modmain.lua", "scripts/components/medal_upgrader.lua", "scripts/medal_strings.lua",
                 "scripts/medal_util.lua", "scripts/prefabs/medal_sword.lua"],
                g["files"],
            )
            self.assertEqual({"modmain.lua": {"modimport": ["scripts/medal_strings.lua"], "require": ["medal_util"]}},
                             g["imports"])
            self.assertEqual("scripts/prefabs/medal_sword.lua", g["prefabs"]["medal_sword"]["file"])
            self.assertTrue(g["prefabs"]["medal_sword"]["registered"])
            self.assertEqual(["medal_upgrader"], g["components"]["defined"])
            self.assertEqual(["scripts/prefabs/medal_sword.lua"], g["components"]["added"]["medal_upgrader"])
            self.assertEqual(["AddPrefabPostInit", "AddSimPostInit"], sorted(g["hooks"]))
            self.assertEqual("wilson", g["hooks"]["AddPrefabPostInit"][0]["target"])
            self.assertEqual(["scripts/prefabs/medal_sword.lua:4"], g["events_pushed"]["medal_upgraded"])
            self.assertEqual(["modmain.lua:5"], g["events_listened"]["medal_upgraded"])
            self.assertEqual(1, g["rpcs_defined"]["server:medal.upgrade"]["payload_args"])
            self.assertEqual(1, g["rpcs_called"]["server:medal.upgrade"][0]["payload_args"])
            self.assertNotIn("excluded_dir_event", g["events_pushed"])
            self.assertEqual(json.dumps(g), json.dumps(dst_cross_audit.audit_mod(mod)["graph"]))

    def _run_cli(self, argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
            code = dst_cross_audit.main(argv)
        return code, buf.getvalue()

    def test_cli_graph_json_and_exit_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod = self._clean_mod(Path(tmp))
            code, out = self._run_cli([str(mod), "--json", "--graph", "--strict"])
            self.assertEqual(0, code)
            data = json.loads(out)
            self.assertTrue(data["ok"])
            self.assertIn("graph", data)
            code, out = self._run_cli([str(mod), "--json"])
            self.assertNotIn("graph", json.loads(out))
            _write(mod, "scripts/extra.lua", 'inst:PushEvent("lonely_event")\n')
            self.assertEqual(0, self._run_cli([str(mod), "--json"])[0])
            self.assertEqual(1, self._run_cli([str(mod), "--json", "--strict"])[0])
            _write(mod, "scripts/extra.lua", 'SendModRPCToServer(GetModRPC("medal", "nope"))\n')
            self.assertEqual(1, self._run_cli([str(mod)])[0])
            self.assertEqual(2, self._run_cli([str(mod / "missing_dir")])[0])


SCENARIO_LUA = """\
SCENARIO.step("spawn_sword", function()
    local sword = SCENARIO.spawn("medal_sword")
    SCENARIO.assert(sword ~= nil, "sword should exist")
    SCENARIO.assert_eq(sword.prefab, "medal_sword", "prefab name")
end)
SCENARIO.step("save_reload", function()
    local sword = SCENARIO.spawn("medal_sword")
    local copy = SCENARIO.save_reload(sword)
    SCENARIO.assert_eq(copy.prefab, sword.prefab)
end)
"""


class _FakeProcess:
    pid = 424243
    returncode = 0
    output = ""

    def __init__(self, *_args, **_kwargs):
        self.stdout = io.StringIO(type(self).output)

    def poll(self):
        return 0

    def wait(self, timeout=None):
        return 0


class _InlineThread:
    def __init__(self, target, **_kwargs): self.target = target
    def start(self): self.target()
    def join(self, timeout=None): pass


class ScenarioRunnerTests(unittest.TestCase):
    def setUp(self):
        discovery = patch.object(dst_test_runner, "discover_dedicated_server", return_value=(None, None, "none"))
        discovery.start(); self.addCleanup(discovery.stop)

    def _mod(self, root: Path, scenario: str = SCENARIO_LUA) -> Path:
        return _make_mod(root, {
            "modmain.lua": "PrefabFiles = {}\n",
            "tests/server_scenario.lua": scenario,
        })

    def _fake_home(self, root: Path) -> tuple[Path, Path]:
        home = root / "game_home"
        binary = home / dst_test_runner._server_binary_relpaths()[0]
        binary.parent.mkdir(parents=True)
        binary.write_text("fake", encoding="utf-8")
        return home, binary

    @staticmethod
    def _temp_residue() -> set[str]:
        return {p.name for p in Path(tempfile.gettempdir()).glob("dst_qa_scenario_*")}

    def test_dry_run_wraps_validates_and_leaves_no_residue(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod = self._mod(Path(tmp))
            before_files = {p.relative_to(mod): p.read_bytes() for p in mod.rglob("*") if p.is_file()}
            before_tmp = self._temp_residue()
            result = dst_scenario_runner.run_scenario(mod, dry_run=True)
            self.assertEqual("DRY_RUN", result["status"])
            self.assertTrue(result["syntax_ok"], result)
            self.assertTrue(result["ok"])
            self.assertGreater(result["wrapped_lua_lines"], len(SCENARIO_LUA.splitlines()))
            self.assertTrue(result["scenario_path"].endswith("server_scenario.lua"))
            self.assertEqual(before_tmp, self._temp_residue())
            self.assertEqual(before_files, {p.relative_to(mod): p.read_bytes() for p in mod.rglob("*") if p.is_file()})

    def test_generated_probe_contains_helpers_and_markers(self):
        lua = dst_scenario_runner.build_probe_lua(SCENARIO_LUA)
        self.assertIn("local assert, error, ipairs, pairs, next = G.assert, G.error, G.ipairs, G.pairs, G.next", lua)
        self.assertIn("local tonumber, tostring, type, unpack = G.tonumber, G.tostring, G.type, G.unpack", lua)
        for needle in ("SCENARIO.step", "SCENARIO.assert_eq", "SCENARIO.spawn", "SCENARIO.save_reload",
                       "GetSaveRecord", "SpawnSaveRecord", "[DST_SCENARIO_STEP]", "[DST_SCENARIO_PASS]",
                       "[DST_SCENARIO_FAIL]", "c_shutdown", "AddSimPostInit", "xpcall"):
            self.assertIn(needle, lua)
        self.assertTrue(dst_lint.LuaSyntaxChecker().check(lua, "probe.lua").ok)

    def test_dry_run_detects_broken_scenario_syntax(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod = self._mod(Path(tmp), 'SCENARIO.step("x", function()\n')
            result = dst_scenario_runner.run_scenario(mod, dry_run=True)
            self.assertFalse(result["syntax_ok"])
            self.assertFalse(result["ok"])

    def test_custom_scenario_path_and_missing_scenario(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod = self._mod(Path(tmp))
            custom = Path(tmp) / "other.lua"
            custom.write_text('SCENARIO.step("a", function() end)\n', encoding="utf-8")
            result = dst_scenario_runner.run_scenario(mod, custom, dry_run=True)
            self.assertTrue(result["syntax_ok"])
            self.assertEqual(str(custom.resolve()), str(Path(result["scenario_path"]).resolve()))
            missing = dst_scenario_runner.run_scenario(mod, Path(tmp) / "nope.lua", dry_run=True)
            self.assertEqual("FAIL", missing["status"])

    def test_generated_merged_probe_smokes_before_scenario_with_global_safety(self):
        lua = dst_scenario_runner.build_probe_lua(
            SCENARIO_LUA, with_smoke=True, smoke_prefabs=["medal_sword", "medal_other"]
        )
        check = dst_lint.LuaSyntaxChecker().check(lua, "merged_probe.lua")
        self.assertTrue(check.ok, check.error)
        smoke_start = lua.index("local function __dst_run_smoke()")
        scenario_start = lua.index('SCENARIO.step("spawn_sword"')
        smoke_source = lua[smoke_start:scenario_start]
        self.assertLess(smoke_start, scenario_start)
        self.assertIn("GLOBAL.pcall(GLOBAL.SpawnPrefab, __dst_name)", smoke_source)
        self.assertIn("GLOBAL.pcall(function()", smoke_source)
        self.assertIn("__dst_ent:IsValid()", smoke_source)
        self.assertIn("__dst_ent:Remove()", smoke_source)
        self.assertIn('[DST_SMOKE_PREFAB] ok ', smoke_source)
        self.assertIn('[DST_SMOKE_PREFAB] fail ', smoke_source)
        self.assertIn('[DST_SMOKE_PASS]', smoke_source)
        self.assertIn('[DST_SMOKE_FAIL]', smoke_source)
        self.assertNotRegex(smoke_source, r"(?<![\w.])pcall\s*\(")
        self.assertNotRegex(smoke_source, r"(?<![\w.])SpawnPrefab\s*\(")

    def test_prefab_discovery_uses_declarations_manifest_and_content_pack(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod = self._mod(Path(tmp))
            _write(mod, "modmain.lua", 'PrefabFiles = { "fallback", "factory_pack_items" }\n')
            _write(mod, "scripts/prefabs/declared.lua", (
                'return { Prefab("declared_a", fn), Prefab("declared_b", fn) }\n'
            ))
            _write(mod, "scripts/prefabs/fallback.lua", "return {}\n")
            _write(mod, "scripts/prefabs/factory_pack_items.lua", 'return Prefab("factory_item", fn)\n')
            _write(mod, "content_pack.json", json.dumps({"items": [{"id": "content_item"}, {"id": "declared_a"}]}))
            self.assertEqual(
                ["declared_a", "declared_b", "fallback", "content_item"],
                dst_scenario_runner._discover_mod_prefabs(mod),
            )

    def test_dry_run_smoke_only_has_launch_telemetry(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod = self._mod(Path(tmp))
            result = dst_scenario_runner.run_scenario(mod, with_smoke=True, dry_run=True)
            self.assertEqual("DRY_RUN", result["status"])
            self.assertTrue(result["syntax_ok"], result)
            self.assertIsNone(result["scenario_path"])
            self.assertEqual({"headless_server": 0, "steam_client": 0}, result["processes"])
            self.assertGreaterEqual(result["wall_time_ms"], 0)
            self.assertTrue(result["merged_smoke"])
            self.assertTrue(result["smoke"]["enabled"])
            self.assertFalse(result["smoke"]["executed"])

    def test_log_parser_pass_fail_and_steps(self):
        passed = dst_scenario_runner.parse_scenario_log(
            "[DST_SCENARIO_STEP] PASS spawn_sword\n[DST_SCENARIO_STEP] PASS spawn_sword\n"
            "[DST_SCENARIO_STEP] PASS save_reload\n[DST_SCENARIO_PASS]\n"
        )
        self.assertTrue(passed["passed"])
        self.assertEqual(["spawn_sword", "save_reload"], [s["name"] for s in passed["steps"]])
        self.assertEqual("PASS", dst_scenario_runner.evaluate_status(passed, lua_error=False, timed_out=False))

        failed = dst_scenario_runner.parse_scenario_log(
            "[00:00:05]: [DST_SCENARIO_STEP] PASS a\n"
            "[DST_SCENARIO_STEP] FAIL b expected 2, got 1\n"
            "[DST_SCENARIO_FAIL] b: expected 2, got 1\n"
        )
        self.assertFalse(failed["passed"])
        self.assertEqual("b", failed["failed_step"])
        self.assertEqual("expected 2, got 1", failed["steps"][1]["detail"])
        self.assertEqual("b: expected 2, got 1", failed["first_error"])
        self.assertEqual("FAIL", dst_scenario_runner.evaluate_status(failed, lua_error=False, timed_out=False))

        empty = dst_scenario_runner.parse_scenario_log("[DST_SCENARIO_PASS]\n")
        self.assertFalse(empty["passed"])  # vacuous PASS is never trusted
        timed = dst_scenario_runner.parse_scenario_log("[DST_SCENARIO_STEP] PASS a\n")
        self.assertEqual("UNKNOWN", dst_scenario_runner.evaluate_status(timed, lua_error=False, timed_out=True))

    def test_merged_smoke_scenario_parser_and_status(self):
        merged_pass = dst_scenario_runner.parse_scenario_log(
            "[DST_SMOKE_PREFAB] ok medal_sword\n[DST_SMOKE_PASS]\n"
            "[DST_SCENARIO_STEP] PASS gameplay\n[DST_SCENARIO_PASS]\n"
        )
        self.assertEqual(1, merged_pass["smoke_prefabs_ok"])
        self.assertEqual(0, merged_pass["smoke_prefabs_failed"])
        self.assertTrue(merged_pass["smoke_passed"])
        self.assertEqual((1, 0), (merged_pass["steps_passed"], merged_pass["steps_failed"]))
        self.assertEqual(
            "PASS", dst_scenario_runner.evaluate_status(
                merged_pass, lua_error=False, timed_out=False, with_smoke=True
            )
        )

        smoke_failed = dst_scenario_runner.parse_scenario_log(
            "[DST_SMOKE_PREFAB] fail medal_sword\n[DST_SMOKE_FAIL] prefab spawn verification failed\n"
            "[DST_SCENARIO_STEP] PASS gameplay\n[DST_SCENARIO_PASS]\n"
        )
        self.assertEqual(1, smoke_failed["smoke_prefabs_failed"])
        self.assertFalse(smoke_failed["smoke_passed"])
        self.assertTrue(smoke_failed["passed"])
        self.assertEqual(
            "FAIL", dst_scenario_runner.evaluate_status(
                smoke_failed, lua_error=False, timed_out=False, with_smoke=True
            )
        )

        missing_smoke_pass = dst_scenario_runner.parse_scenario_log(
            "[DST_SCENARIO_STEP] PASS gameplay\n[DST_SCENARIO_PASS]\n"
        )
        self.assertEqual(
            "FAIL", dst_scenario_runner.evaluate_status(
                missing_smoke_pass, lua_error=False, timed_out=False, with_smoke=True
            )
        )

    def test_smoke_only_log_passes_without_scenario_markers(self):
        report = dst_scenario_runner.parse_scenario_log(
            "[DST_SMOKE_PREFAB] ok medal_sword\n[DST_SMOKE_PASS]\n", scenario_enabled=False
        )
        self.assertEqual(0, report["steps_passed"])
        self.assertEqual(0, report["steps_failed"])
        self.assertEqual(
            "PASS", dst_scenario_runner.evaluate_status(
                report, lua_error=False, timed_out=False, with_smoke=True
            )
        )
        empty_targets = dst_scenario_runner.parse_scenario_log(
            "[DST_SMOKE_PASS]\n", scenario_enabled=False, expected_smoke_prefabs=[]
        )
        self.assertTrue(empty_targets["smoke_no_targets"])
        self.assertFalse(empty_targets["smoke_passed"])
        self.assertEqual(
            "UNKNOWN", dst_scenario_runner.evaluate_status(
                empty_targets, lua_error=False, timed_out=False, with_smoke=True
            )
        )

        missing_prefab_marker = dst_scenario_runner.parse_scenario_log(
            "[DST_SMOKE_PASS]\n", scenario_enabled=False, expected_smoke_prefabs=["medal_sword"]
        )
        self.assertEqual(["medal_sword"], missing_prefab_marker["smoke_prefabs_missing"])
        self.assertFalse(missing_prefab_marker["smoke_no_targets"])
        self.assertEqual(
            "UNKNOWN", dst_scenario_runner.evaluate_status(
                missing_prefab_marker, lua_error=False, timed_out=False, with_smoke=True
            )
        )

    def test_missing_server_binary_returns_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod = self._mod(Path(tmp))
            before_tmp = self._temp_residue()
            with patch.object(dst_test_runner, "discover_dedicated_server", return_value=(None, None, "none")):
                result = dst_scenario_runner.run_scenario(mod)
                smoke_result = dst_scenario_runner.run_scenario(mod, with_smoke=True)
            self.assertEqual("UNKNOWN", result["status"])
            self.assertFalse(result["ok"])
            self.assertEqual({"headless_server": 0, "steam_client": 0}, result["processes"])
            self.assertEqual("UNKNOWN", smoke_result["status"])
            self.assertFalse(smoke_result["ok"])
            self.assertTrue(smoke_result["merged_smoke"])
            self.assertEqual({"headless_server": 0, "steam_client": 0}, smoke_result["processes"])
            self.assertEqual(before_tmp, self._temp_residue())

    def test_udp_port_lease_randomizes_prunes_and_releases(self):
        import dst_envelope
        with tempfile.TemporaryDirectory() as tmp:
            lease_file = Path(tmp) / "udp_port_leases.json"
            lease_file.write_text(json.dumps({"10999": {"pid": 987654, "expires_at": 1}}), encoding="utf-8")

            class FakeSocket:
                def __enter__(self): return self
                def __exit__(self, *_args): return None
                def bind(self, _address): pass

            allocated = []
            with patch.object(dst_test_runner, "_udp_lease_path", return_value=lease_file), \
                    patch.object(dst_envelope.random, "randrange", return_value=100), \
                    patch.object(dst_envelope.socket, "socket", return_value=FakeSocket()), \
                    patch.object(dst_envelope, "is_pid_alive", side_effect=lambda pid: pid == os.getpid()):
                port = dst_test_runner._pick_free_udp_port(10999, lease_sink=allocated)
                self.assertEqual(11099, port)
                self.assertEqual([11099], allocated)
                records = json.loads(lease_file.read_text(encoding="utf-8"))
                self.assertEqual(["11099"], list(records.keys()))
                dst_test_runner.release_udp_ports(allocated)
                self.assertEqual({}, json.loads(lease_file.read_text(encoding="utf-8")))

    def test_dedicated_dry_run_reports_process_and_wall_time_and_releases_ports(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); mod = self._mod(root); home, binary = self._fake_home(root)
            lease_file = root / "udp_port_leases.json"
            with patch.object(dst_test_runner, "_udp_lease_path", return_value=lease_file), \
                    patch.object(dst_test_runner, "discover_dedicated_server", return_value=(binary, home, "test")):
                result = dst_test_runner.run_dedicated_test(mod, game_home=home, dry_run=True)
            self.assertEqual({"headless_server": 0, "steam_client": 0}, result["processes"])
            self.assertGreaterEqual(result["wall_time_ms"], 0)
            self.assertEqual({}, json.loads(lease_file.read_text(encoding="utf-8")) if lease_file.exists() else {})

    def _live(
        self, output: str, *, with_smoke: bool = False, smoke_only: bool = False, discover_prefabs: bool = True
    ):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mod = self._mod(root)
            if with_smoke and discover_prefabs:
                _write(mod, "modmain.lua", 'PrefabFiles = { "medal_sword" }\n')
                _write(mod, "scripts/prefabs/medal_sword.lua", 'return Prefab("medal_sword", fn)\n')
            home, binary = self._fake_home(root)
            _FakeProcess.output = output
            before = {p.relative_to(mod): p.read_bytes() for p in mod.rglob("*") if p.is_file()}
            scenario_path = None if not with_smoke or smoke_only else mod / "tests/server_scenario.lua"
            before_tmp = self._temp_residue()
            with patch.object(dst_test_runner, "discover_dedicated_server", return_value=(binary, home, "test")), \
                    patch.object(dst_test_runner.subprocess, "Popen", _FakeProcess), \
                    patch.object(dst_scenario_runner.threading, "Thread", _InlineThread):
                result = dst_scenario_runner.run_scenario(
                    mod, scenario_path, game_home=home, timeout=5, with_smoke=with_smoke
                )
            self.assertEqual([], list((home / "mods").glob("__dst_qa_*")))
            self.assertEqual(before_tmp, self._temp_residue())
            self.assertEqual(before, {p.relative_to(mod): p.read_bytes() for p in mod.rglob("*") if p.is_file()})
            return result

    def test_live_pass_with_fake_server_cleans_staged_mods(self):
        result = self._live(
            "[DST_SMOKE_PREFAB] ok injected\n[DST_SMOKE_PASS]\n"
            "[DST_SCENARIO_STEP] PASS spawn_sword\n[DST_SCENARIO_PASS]\n"
        )
        self.assertEqual("PASS", result["status"], result)
        self.assertTrue(result["ok"])
        self.assertEqual({"headless_server": 1, "steam_client": 0}, result["processes"])
        self.assertFalse(result["smoke"]["enabled"])
        self.assertFalse(result["smoke"]["executed"])
        self.assertIsNone(result["smoke"]["no_targets"])
        self.assertIsNone(result["smoke"]["passed"])
        self.assertEqual([], result["smoke"]["prefabs"])

    def test_live_merged_smoke_and_scenario_uses_one_server_process(self):
        with patch.object(dst_test_runner, "release_udp_ports", wraps=dst_test_runner.release_udp_ports) as release:
            result = self._live(
                "[DST_SMOKE_PREFAB] ok medal_sword\n[DST_SMOKE_PASS]\n"
                "[DST_SCENARIO_STEP] PASS spawn_sword\n[DST_SCENARIO_PASS]\n",
                with_smoke=True,
            )
        self.assertEqual("PASS", result["status"], result)
        self.assertTrue(result["merged_smoke"])
        self.assertEqual({"headless_server": 1, "steam_client": 0}, result["processes"])
        self.assertGreaterEqual(result["wall_time_ms"], 0)
        release.assert_called_once()
        self.assertEqual(3, len(release.call_args.args[0]))
        self.assertTrue(result["smoke"]["passed"])
        self.assertEqual(1, result["smoke"]["prefabs_ok"])

    def test_live_smoke_telemetry_requires_observed_markers(self):
        missing_output = self._live("server starting\n", with_smoke=True, smoke_only=True)
        self.assertEqual("FAIL", missing_output["status"])
        self.assertIsNone(missing_output["smoke"]["executed"])
        self.assertIsNone(missing_output["smoke"]["no_targets"])
        self.assertIsNone(missing_output["smoke"]["passed"])

        empty_output = self._live(
            "[DST_SMOKE_PASS]\n", with_smoke=True, smoke_only=True, discover_prefabs=False
        )
        self.assertEqual("UNKNOWN", empty_output["status"])
        self.assertTrue(empty_output["smoke"]["executed"])
        self.assertTrue(empty_output["smoke"]["no_targets"])
        self.assertFalse(empty_output["smoke"]["passed"])

    def test_live_fail_invokes_doctor(self):
        result = self._live(
            "[DST_SCENARIO_STEP] FAIL spawn_sword SpawnPrefab returned no valid entity: medal_sword\n"
            "[DST_SCENARIO_FAIL] spawn_sword: SpawnPrefab returned no valid entity: medal_sword\n"
        )
        self.assertEqual("FAIL", result["status"])
        self.assertEqual("spawn_sword", result["scenario_report"]["failed_step"])
        self.assertIn("doctor", result)

    def test_cli_dry_run_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod = self._mod(Path(tmp))
            buf = io.StringIO()
            with patch.object(dst_test_runner, "discover_dedicated_server", return_value=(None, None, "none")):
                with contextlib.redirect_stdout(buf):
                    code = dst_scenario_runner.main([str(mod), "--dry-run", "--json"])
            self.assertEqual(0, code)
            data = json.loads(buf.getvalue())
            self.assertEqual("DRY_RUN", data["status"])
            self.assertTrue(data["syntax_ok"])

            smoke_buf = io.StringIO()
            with patch.object(dst_test_runner, "discover_dedicated_server", return_value=(None, None, "none")):
                with contextlib.redirect_stdout(smoke_buf):
                    smoke_code = dst_scenario_runner.main([str(mod), "--dry-run", "--json", "--with-smoke"])
            self.assertEqual(0, smoke_code)
            smoke_data = json.loads(smoke_buf.getvalue())
            self.assertEqual("DRY_RUN", smoke_data["status"])
            self.assertIsNone(smoke_data["scenario_path"])
            self.assertTrue(smoke_data["merged_smoke"])


if __name__ == "__main__":
    unittest.main()
