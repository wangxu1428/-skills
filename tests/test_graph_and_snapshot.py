"""Unit tests for dst_locator, dst_graph, and dst_snapshot using synthetic zips."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = PLUGIN_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import dst_graph  # noqa: E402
import dst_locator  # noqa: E402
import dst_snapshot  # noqa: E402

SAMPLE_HEALTH_LUA = """\
local function onmaxhealth(self, maxhealth)
    self.inst.replica.health:SetMax(maxhealth)
end

local Health = Class(function(self, inst)
    self.inst = inst
    self.maxhealth = 100
    self.currenthealth = 100
end,
nil,
{
    maxhealth = onmaxhealth,
})

--[[
function Health:CommentedOutGhost()
    return true
end
]]

function Health:DoDelta(amount, overtime)
    self.currenthealth = self.currenthealth + amount
    self.inst:PushEvent("healthdelta", { amount = amount })
end

function Health:OldHeal(val)
    self:DoDelta(val, false)
end

return Health
"""

SAMPLE_HEALTH_REPLICA_LUA = """\
local Health = Class(function(self, inst)
    self.inst = inst
    self._is_shielded = net_bool(inst.GUID, "health._is_shielded", "shielddirty")
    self._oldflag = net_tinybyte(inst.GUID, "health._oldflag")
end)

--[[function Health:OnRemoveFromEntity()
    self.classified = nil
end]]

function Health:SetCurrent(current)
    if self.classified ~= nil then
        self.classified:SetValue("currenthealth", current)
    end
end

function Health:GetPercent()
    if self.classified ~= nil then
        return self.classified.currenthealth:value() / self.classified.maxhealth:value()
    end
    return 1
end

return Health
"""

SAMPLE_PLAYER_CLASSIFIED_LUA = """\
local function RegisterNetListeners(inst)
end

local function fn()
    local inst = CreateEntity()
    inst.currenthealth = net_ushortint(inst.GUID, "health.currenthealth", "healthdirty")
    inst.maxhealth = net_ushortint(inst.GUID, "health.maxhealth", "maxhealthdirty")
    return inst
end

return Prefab("player_classified", fn)
"""

SAMPLE_COMBAT_LUA = """\
local Combat = Class(function(self, inst)
    self.inst = inst
    inst:ListenForEvent("death", function() end)
end)

function Combat:GetAttacked(attacker, damage)
    self.inst:PushEvent("attacked", { attacker = attacker, damage = damage })
    self.inst:PushEvent("old_event", {})
end

return Combat
"""

SAMPLE_AXE_LUA = """\
local function MakeAxe(name)
    local function fn()
        return CreateEntity()
    end
    return Prefab(name, fn)
end

return Prefab("axe_direct", function() end),
    MakeAxe("goldenaxe"),
    MakePlacer("axe_placer", "axe", "axe", "idle")
"""

SAMPLE_RELIC_LUA = """\
return Prefab("ancient_relic", function() end)
"""

SAMPLE_SG_PIG_LUA = """\
local events =
{
    EventHandler("attacked", function(inst)
        inst.sg:GoToState("hit")
    end),
}

local states =
{
    State{
        name = "idle",
        tags = { "idle", "canrotate" },
        onenter = function(inst)
        end,
    },
    State{
        name = "hit",
        tags = { "busy" },
        onenter = function(inst)
        end,
    },
}

return StateGraph("pig", states, events, "idle")
"""

SAMPLE_RPC_LUA = """\
local RPC_HANDLERS =
{
    AttackButton = function(player, target, forceattack)
    end,
}

local CLIENT_RPC_HANDLERS =
{
    ShowPopup = function(popupcode, show)
    end,
}

local SHARD_RPC_HANDLERS =
{
    ShardSync = function(shardid)
    end,
}

AddModRPCHandler("MyMod", "CustomPing", function(player) end)
"""

SAMPLE_ACTIONS_LUA = """\
ACTIONS =
{
    CHOP = Action({ distance=1.75, invalid_hold_action=true }),
    OLD_ACT = Action({ priority=1, mount_valid=true }),
}
"""


def _write_scripts_zip(zip_path: Path, files: dict[str, str]) -> None:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel_path, content in files.items():
            zf.writestr(rel_path, content.encode("utf-8"))
        # Non-lua file should be ignored by graph indexer
        zf.writestr("scripts/languages/chinese_s.po", 'msgid "hi"\nmsgstr "你好"\n')


def _make_mock_dst_home(root: Path, build: str, zip_files: dict[str, str]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "version.txt").write_text(f"{build}\n", encoding="utf-8")
    _write_scripts_zip(root / "data" / "databundles" / "scripts.zip", zip_files)
    if sys.platform == "win32":
        (root / "bin64").mkdir(exist_ok=True)
        (root / "bin64" / "dontstarve_dedicated_server_nullrenderer_x64.exe").write_bytes(b"")
        (root / "bin64" / "dontstarve_steam_x64.exe").write_bytes(b"")
    else:
        (root / "bin64").mkdir(exist_ok=True)
        (root / "bin64" / "dontstarve_dedicated_server_nullrenderer_x64").write_bytes(b"")
        (root / "bin64" / "dontstarve_steam_x64").write_bytes(b"")
    return root


def _base_v1_files() -> dict[str, str]:
    return {
        "scripts/components/health.lua": SAMPLE_HEALTH_LUA,
        "scripts/components/health_replica.lua": SAMPLE_HEALTH_REPLICA_LUA,
        "scripts/prefabs/player_classified.lua": SAMPLE_PLAYER_CLASSIFIED_LUA,
        "scripts/components/combat.lua": SAMPLE_COMBAT_LUA,
        "scripts/prefabs/axe.lua": SAMPLE_AXE_LUA,
        "scripts/prefabs/ancient_relic.lua": SAMPLE_RELIC_LUA,
        "scripts/stategraphs/SGpig.lua": SAMPLE_SG_PIG_LUA,
        "scripts/networkclientrpc.lua": SAMPLE_RPC_LUA,
        "scripts/actions.lua": SAMPLE_ACTIONS_LUA,
    }


def _run_cli(fn, argv: list[str]) -> dict:
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = fn(argv)
    if rc != 0:
        raise AssertionError(f"CLI exited with {rc}: {buf.getvalue()}")
    return json.loads(buf.getvalue())


class TestDstLocator(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_env = os.environ.copy()

    def tearDown(self) -> None:
        os.environ.clear()
        os.environ.update(self._orig_env)

    def test_explicit_vs_env_priority(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            env_home = _make_mock_dst_home(tmp / "env_dst", "100001", _base_v1_files())
            exp_home = _make_mock_dst_home(tmp / "exp_dst", "100002", _base_v1_files())
            os.environ["DST_GAME_HOME"] = str(env_home)

            self.assertEqual(dst_locator.locate_game_home(), env_home.resolve())
            self.assertEqual(dst_locator.get_game_build(), "100001")
            self.assertEqual(dst_locator.locate_game_home(exp_home), exp_home.resolve())
            self.assertEqual(dst_locator.get_game_build(exp_home), "100002")

            zip_exp = dst_locator.locate_scripts_zip(game_home=exp_home)
            self.assertEqual(zip_exp, (exp_home / "data" / "databundles" / "scripts.zip").resolve())
            self.assertIsNotNone(dst_locator.locate_dedicated_server(exp_home))
            self.assertIsNotNone(dst_locator.locate_client(exp_home))

            cli_data = _run_cli(dst_locator.main, ["--game-home", str(exp_home), "--json"])
            self.assertEqual(cli_data["build"], "100002")
            self.assertEqual(cli_data["source"], "explicit")
            self.assertEqual(Path(cli_data["game_home"]), exp_home.resolve())

    def test_cache_dir_override_and_vdf_parser(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            os.environ["DST_MOD_STUDIO_CACHE_DIR"] = td
            self.assertEqual(dst_locator.default_cache_dir(), Path(td))

        vdf = '''
        "libraryfolders"
        {
            "0"
            {
                "path"      "C:\\\\Program Files (x86)\\\\Steam"
            }
            "1"     "D:\\\\SteamLibrary"
        }
        '''
        libs = dst_locator.parse_steam_library_folders(vdf)
        self.assertEqual(len(libs), 2)
        self.assertIn(Path("C:\\Program Files (x86)\\Steam"), libs)
        self.assertIn(Path("D:\\SteamLibrary"), libs)


class TestDstGraph(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_env = os.environ.copy()

    def tearDown(self) -> None:
        os.environ.clear()
        os.environ.update(self._orig_env)

    def test_build_incremental_and_all_queries(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cache_dir = tmp / "cache"
            os.environ["DST_MOD_STUDIO_CACHE_DIR"] = str(cache_dir)
            home = _make_mock_dst_home(tmp / "dst", "765999", _base_v1_files())
            zip_path = home / "data" / "databundles" / "scripts.zip"

            # 1. Build fresh
            res1 = _run_cli(dst_graph.main, ["build", "--game-home", str(home), "--json"])
            self.assertFalse(res1["reused"])
            self.assertEqual(res1["build"], "765999")
            self.assertEqual(res1["counts"]["files"], 9)
            db_path = Path(res1["db_path"])
            self.assertTrue(db_path.is_file())
            self.assertIn("graph_765999_", db_path.name)

            # 2. Incremental reuse
            res2 = _run_cli(dst_graph.main, ["build", "--zip", str(zip_path), "--json"])
            self.assertTrue(res2["reused"])

            # 3. Force rebuild
            res3 = _run_cli(dst_graph.main, ["build", "--zip", str(zip_path), "--rebuild", "--json"])
            self.assertFalse(res3["reused"])

            # 4. Info & comment trap verification
            info = _run_cli(dst_graph.main, ["info", "--db", str(db_path), "--json"])
            self.assertEqual(info["meta"]["build"], "765999")
            self.assertGreaterEqual(info["counts"]["rpcs"], 4)
            self.assertGreaterEqual(info["counts"]["actions"], 2)
            self.assertGreaterEqual(info["counts"]["stategraphs"], 3)

            ghost = _run_cli(dst_graph.main, ["symbol", "CommentedOutGhost", "--db", str(db_path), "--json"])
            self.assertEqual(ghost["count"], 0)

            # 5. FTS5 Search with glob & limit
            srch = _run_cli(
                dst_graph.main,
                ["search", "healthdelta", "--glob", "scripts/components/*", "--limit", "5", "--db", str(db_path), "--json"],
            )
            self.assertEqual(srch["count"], 1)
            self.assertEqual(srch["results"][0]["file"], "scripts/components/health.lua")

            # 6. Symbol lookup
            sym = _run_cli(dst_graph.main, ["symbol", "DoDelta", "--kind", "method", "--db", str(db_path), "--json"])
            self.assertEqual(sym["count"], 1)
            self.assertEqual(sym["symbols"][0]["owner"], "Health")

            # 7. Component + Replica + Netvar lookup
            comp = _run_cli(dst_graph.main, ["component", "health", "--db", str(db_path), "--json"])
            self.assertTrue(comp["found"])
            method_names = {m["member"] for m in comp["methods"]}
            self.assertIn("DoDelta", method_names)
            self.assertIn("OldHeal", method_names)
            field_names = {f["member"] for f in comp["fields"]}
            self.assertIn("maxhealth", field_names)
            rep_methods = {m["member"] for m in comp["replica_methods"]}
            self.assertIn("SetCurrent", rep_methods)
            self.assertIn("GetPercent", rep_methods)
            self.assertNotIn("OnRemoveFromEntity", rep_methods)
            netvar_map = {nv["name"]: nv for nv in comp["netvars"]}
            self.assertEqual(netvar_map["_is_shielded"]["type"], "net_bool")
            self.assertEqual(netvar_map["currenthealth"]["type"], "net_ushortint")
            self.assertEqual(netvar_map["maxhealth"]["type"], "net_ushortint")

            # 8. Bidirectional event lookup
            evt = _run_cli(dst_graph.main, ["event", "attacked", "--db", str(db_path), "--json"])
            self.assertEqual(evt["push_count"], 1)
            self.assertEqual(evt["listen_count"], 1)
            self.assertEqual(evt["pushers"][0]["file"], "scripts/components/combat.lua")
            self.assertEqual(evt["listeners"][0]["file"], "scripts/stategraphs/SGpig.lua")
            self.assertEqual(evt["listeners"][0]["via"], "EventHandler")

            # 9. Prefab lookup (direct, helper, placer)
            for pf_name, expected_kind in (("axe_direct", "prefab"), ("goldenaxe", "prefab"), ("axe_placer", "placer")):
                pf = _run_cli(dst_graph.main, ["prefab", pf_name, "--db", str(db_path), "--json"])
                self.assertTrue(pf["found"], pf_name)
                self.assertEqual(pf["matches"][0]["kind"], expected_kind)

            # 10. Show file slice
            shown = _run_cli(
                dst_graph.main,
                ["show", "scripts/components/health.lua", "--lines", "5:8", "--db", str(db_path), "--json"],
            )
            self.assertEqual(shown["start_line"], 5)
            self.assertEqual(shown["end_line"], 8)
            self.assertIn("local Health = Class(function(self, inst)", shown["text"])


class TestDstSnapshot(unittest.TestCase):
    def test_capture_and_diff_with_mod_scan(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            v1_files = _base_v1_files()
            v2_files = dict(v1_files)
            # v2 modifies health.lua (removes OldHeal, changes DoDelta signature)
            v2_files["scripts/components/health.lua"] = SAMPLE_HEALTH_LUA.replace(
                "function Health:DoDelta(amount, overtime)",
                "function Health:DoDelta(amount, overtime, cause)",
            ).replace(
                "function Health:OldHeal(val)\n    self:DoDelta(val, false)\nend\n",
                "",
            )
            # v2 removes _oldflag from health_replica.lua
            v2_files["scripts/components/health_replica.lua"] = SAMPLE_HEALTH_REPLICA_LUA.replace(
                '    self._oldflag = net_tinybyte(inst.GUID, "health._oldflag")\n',
                "",
            )
            # v2 removes ancient_relic prefab
            del v2_files["scripts/prefabs/ancient_relic.lua"]
            # v2 removes old_event, adds new_event
            v2_files["scripts/components/combat.lua"] = SAMPLE_COMBAT_LUA.replace(
                'self.inst:PushEvent("old_event", {})',
                'self.inst:PushEvent("new_event", {})',
            )
            # v2 removes OLD_ACT, adds NEW_ACT
            v2_files["scripts/actions.lua"] = """\
ACTIONS =
{
    CHOP = Action({ distance=1.75, invalid_hold_action=true }),
    NEW_ACT = Action({ priority=2 }),
}
"""

            home_v1 = _make_mock_dst_home(tmp / "dst_v1", "700001", v1_files)
            home_v2 = _make_mock_dst_home(tmp / "dst_v2", "700002", v2_files)
            snap1_path = tmp / "snap_v1.json"
            snap2_path = tmp / "snap_v2.json"

            cap1 = _run_cli(dst_snapshot.main, ["capture", "--game-home", str(home_v1), "--out", str(snap1_path), "--json"])
            cap2 = _run_cli(dst_snapshot.main, ["capture", "--game-home", str(home_v2), "--out", str(snap2_path), "--json"])
            self.assertEqual(cap1["build"], "700001")
            self.assertEqual(cap2["build"], "700002")

            mod_dir = tmp / "sample_mod"
            mod_dir.mkdir()
            (mod_dir / "modmain.lua").write_text(
                "\n".join(
                    [
                        'AddPrefabPostInit("ancient_relic", function(inst)',
                        '    inst:ListenForEvent("old_event", function() end)',
                        "    inst.components.health:OldHeal(10)",
                        "    inst.components.health:DoDelta(5, false)",
                        "end)",
                        "local act = GLOBAL.ACTIONS.OLD_ACT",
                        "-- inst.components.health:OldHeal(999)",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )

            diff_res = _run_cli(
                dst_snapshot.main,
                ["diff", str(snap1_path), str(snap2_path), "--mod-dir", str(mod_dir), "--json"],
            )
            s = diff_res["summary"]
            self.assertEqual(s["component_methods_removed"], 1)
            self.assertEqual(s["component_methods_changed"], 1)
            self.assertEqual(s["replica_netvars_removed"], 1)
            self.assertEqual(s["prefabs_removed"], 1)
            self.assertEqual(s["events_removed"], 1)
            self.assertEqual(s["events_added"], 1)
            self.assertEqual(s["actions_removed"], 1)
            self.assertEqual(s["actions_added"], 1)

            impacts = diff_res["mod_impacts"]
            apis = {(i["category"], i["api"], i["line"]) for i in impacts}
            self.assertIn(("prefab", "ancient_relic", 1), apis)
            self.assertIn(("event", "old_event", 2), apis)
            self.assertIn(("component_method", "health:OldHeal", 3), apis)
            self.assertIn(("component_method", "health:DoDelta", 4), apis)
            self.assertIn(("action", "ACTIONS.OLD_ACT", 6), apis)
            # Commented-out line 7 must NOT be flagged
            self.assertFalse(any(i["line"] == 7 for i in impacts))


if __name__ == "__main__":
    unittest.main()
