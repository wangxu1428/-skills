from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import dst_client_harness  # noqa: E402
import dst_client_live  # noqa: E402
import dst_lint  # noqa: E402
import dst_scenario_runner  # noqa: E402
import dst_test_runner  # noqa: E402
import dst_scml_gen  # noqa: E402


class ClientLiveTests(unittest.TestCase):
    def make_mod(self, root: Path) -> Path:
        mod = root / "sample_mod"
        (mod / "scripts" / "prefabs").mkdir(parents=True)
        (mod / "modinfo.lua").write_text('name = "Sample"\nclient_only_mod = false\n', encoding="utf-8")
        (mod / "modmain.lua").write_text(
            'PrefabFiles = {"live_blade"}\n'
            'AddUserCommand("inspectblade", {})\n'
            'AddRecipe2("live_blade", {}, {})\n', encoding="utf-8")
        (mod / "scripts" / "prefabs" / "live_blade.lua").write_text(
            'return Prefab("live_blade", fn, assets)\n', encoding="utf-8")
        return mod

    def test_udp_port_reservation_stays_inside_verified_lan_range(self) -> None:
        ports, sockets = dst_client_live.reserve_udp_ports()
        second, second_sockets = dst_client_live.reserve_udp_ports()
        leased = [ports["server_port"], second["server_port"]] if ports and second else []
        try:
            self.assertIsNotNone(ports); self.assertIsNotNone(second)
            assert ports is not None and second is not None
            self.assertGreaterEqual(ports["server_port"], 10999); self.assertLessEqual(ports["server_port"], 11018)
            self.assertNotEqual(ports["server_port"], second["server_port"])
            self.assertEqual(3, len(set(ports.values())))
        finally:
            for sock in sockets + second_sockets: sock.close()
            dst_test_runner.release_udp_ports(leased)

    def test_modsettings_fences_heal_dead_blocks_and_preserve_user_edits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "modsettings.lua"
            original = ("-- user before\r\n-- [DST_STUDIO_TEMP_BEGIN pid=77 ts=1]\r\n"
                        "ForceEnableMod(\"dead\")\r\n-- [DST_STUDIO_TEMP_END]\r\n"
                        "-- [DST_STUDIO_TEMP_BEGIN pid=55 ts=2]\r\nForceEnableMod(\"live\")\r\n"
                        "-- [DST_STUDIO_TEMP_END]\r\n")
            path.write_bytes(original.encode())
            healed = dst_client_live.inject_modsettings_fence(path, ["qa_mod", "qa_client"], pid=33, ts=3,
                                                               alive_fn=lambda pid: pid in {33, 55})
            self.assertEqual([77], healed)
            injected = path.read_bytes().decode()
            self.assertTrue(injected.startswith("-- user before\r\n"))
            self.assertIn("pid=55 ts=2", injected)
            self.assertIn('ForceEnableMod("qa_mod")', injected)
            self.assertIn('ForceEnableMod("qa_client")', injected)
            path.write_bytes((path.read_bytes() + b"-- user edited during run\r\n"))
            dst_client_live.cleanup_modsettings_fence(path, pid=33, alive_fn=lambda pid: pid == 55)
            cleaned = path.read_bytes().decode()
            self.assertNotIn("pid=33", cleaned)
            self.assertIn("pid=55 ts=2", cleaned)
            self.assertTrue(cleaned.endswith("-- user edited during run\r\n"))

    def test_concurrent_client_live_lease_is_not_overwritten(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mods = Path(tmp) / "mods"; mods.mkdir()
            lease = mods / ".dst_studio_client_live.lease"
            lease.write_text(json.dumps({"pid": os.getpid() + 1000, "tag": "active", "ts": 1}), encoding="utf-8")
            before = lease.read_text(encoding="utf-8")
            with mock.patch.object(dst_client_live, "_is_pid_alive", return_value=True):
                claimed, healed = dst_client_live._claim_client_lease(mods, "second")
            self.assertFalse(claimed); self.assertEqual([], healed)
            self.assertEqual(before, lease.read_text(encoding="utf-8"))

    def test_cluster_config_uses_lan_port_and_steam_section(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ports = {"server_port": 11005, "master_server_port": 42101, "authentication_port": 42102}
            cluster, _ = dst_client_live._cluster_files(Path(tmp), ["qa_mod"], ports)
            cluster_ini = (cluster / "cluster.ini").read_text(encoding="utf-8")
            server_ini = (cluster / "Master" / "server.ini").read_text(encoding="utf-8")
            overrides = (cluster / "Master" / "modoverrides.lua").read_text(encoding="utf-8")
            cluster_token = (cluster / "cluster_token.txt").read_text(encoding="utf-8")
        self.assertIn("lan_only_cluster = true", cluster_ini)
        self.assertIn("offline_cluster = true", cluster_ini)
        self.assertIn("[MISC]\nconsole_enabled = true", cluster_ini)
        self.assertEqual("pds-g^KU_QA^offline\n", cluster_token)
        self.assertIn("server_port = 11005", server_ini)
        self.assertIn("[STEAM]", server_ini)
        self.assertIn("master_server_port = 42101", server_ini)
        self.assertIn("authentication_port = 42102", server_ini)
        self.assertIn('["qa_mod"] = { enabled = true }', overrides)

    def test_prefab_command_recipe_discovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mod = self.make_mod(Path(tmp))
            found = dst_client_live.discover_mod_content(mod)
        self.assertIn("live_blade", found["prefabs"])
        self.assertEqual(["inspectblade"], found["commands"])
        self.assertEqual(["live_blade"], found["recipes"])

    def test_content_pack_and_dynamic_prefab_discovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mod = self.make_mod(Path(tmp))
            (mod / "content_pack.json").write_text(json.dumps({"items": [
                {"id": "pack_item", "kind": "item", "recipe": {"ingredients": []}},
                {"id": "pack_structure", "kind": "structure"},
                {"id": "pack_food", "kind": "food", "recipe": {"ingredients": []}},
                {"id": "pack_weapon", "kind": "weapon"},
            ]}), encoding="utf-8")
            (mod / "scripts" / "prefabs" / "astral_overhaul_pack_items.lua").write_text(
                "return unpack(defs.items)\n", encoding="utf-8")
            found = dst_client_live.discover_mod_content(mod)
        self.assertIn("pack_item", found["prefabs"])
        self.assertIn("pack_structure", found["prefabs"])
        self.assertIn("pack_food", found["prefabs"])
        self.assertIn("pack_weapon", found["prefabs"])
        self.assertIn("pack_item", found["recipes"])
        self.assertIn("pack_food", found["recipes"])
        self.assertNotIn("astral_overhaul_pack_items", found["prefabs"])

    def test_generated_probe_binds_strict_globals_and_visual_hooks(self) -> None:
        lua = dst_client_live.generate_probe_lua(["live_blade"], ["inspectblade"], ["live_blade"], 11002)
        for binding in (
            "local G = GLOBAL", "local pcall = G.pcall", "local pairs = G.pairs",
            "local ipairs = G.ipairs", "local tostring = G.tostring", "local type = G.type",
            "local string = G.string", "local table = G.table", "local rawget = G.rawget",
        ):
            self.assertIn(binding, lua)
        for check in (
            'screens/redux/popupdialog', 'screens/redux/mainscreen', 'screens/redux/multiplayermainscreen',
            'screens/redux/lobbyscreen', 'screens/playerhud', 'TheSim.AtlasContains',
            'local AddClassPostConstruct = AddClassPostConstruct or rawget(G, "AddClassPostConstruct")',
            'player.replica and player.replica.inventory', 'item.replica and item.replica.inventoryitem',
            'for _, item in pairs(items or {})', 'item.replica and item.replica.container',
            'G.TheNet.StartClient', '"127.0.0.1", CONFIG.port, -1, ""',
            '"/" .. command, false', 'self, self.profile, true, nil', 'button.cb or button.DoClick or button.onclick',
            'RequestScreenshot, ss, function() emit("SCREENSHOT ok=true") end', 'READY_FOR_SHOT',
            'later(owner, 2.0', 'CRAFTING_OPEN ok=', '[DST_CLIENT_LIVE]'
        ):
            self.assertIn(check, lua)
        self.assertNotIn('if title:find("mods enabled"', lua)
        check = dst_lint.LuaSyntaxChecker().check(lua, "dst_client_live_probe.lua")
        self.assertTrue(check.ok, check.error)

    def test_generated_client_probe_mod_is_client_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "probe"
            dst_client_live._create_helper(path, ["live_blade"], client=True, port=11004)
            modinfo = (path / "modinfo.lua").read_text(encoding="utf-8")
            source = (path / "modmain.lua").read_text(encoding="utf-8")
        self.assertIn("client_only_mod = true", modinfo)
        self.assertIn("server_only_mod = false", modinfo)
        self.assertIn("port = 11004", source)

    def test_generated_server_helper_is_strict_safe_and_places_overflow(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "server_helper"
            dst_client_live._create_helper(path, ["live_blade", "live_structure"])
            source = (path / "modmain.lua").read_text(encoding="utf-8")
        for binding in ("local G = GLOBAL", "local ipairs = G.ipairs", "local pcall = G.pcall", "local SpawnPrefab = G.SpawnPrefab"):
            self.assertIn(binding, source)
        self.assertIn("local inventoryitem = item.components and item.components.inventoryitem", source)
        self.assertIn("inv.GiveItem, inv, item", source)
        self.assertIn("given == false", source)
        self.assertIn("item.Transform:SetPosition(x + dx, 0, z + dz)", source)
        self.assertNotIn("for _, prefab in ipairs(prefabs)", source)

    def test_gpu_capture_cleanup_restores_request_and_removes_temp_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            capture_file = root / "bin64" / "hs_capture_ppm.txt"
            capture_file.parent.mkdir()
            original = b"previous request\n"
            capture_file.write_bytes(original)
            ppm = root / "shots" / "gpu.ppm"
            go = ppm.with_suffix(".go")
            ppm.parent.mkdir()
            ppm.write_bytes(b"P6\\n1 1\\n255\\n\\x00\\x00\\x00")
            go.write_text("done", encoding="utf-8")
            capture_file.write_text(str(ppm), encoding="utf-8")
            errors = dst_client_live._cleanup_gpu_capture(capture_file, (True, original), ppm, go)
            self.assertEqual([], errors)
            self.assertEqual(original, capture_file.read_bytes())
            self.assertFalse(ppm.exists())
            self.assertFalse(go.exists())

            capture_file.unlink()
            ppm.write_bytes(b"temporary")
            go.write_text("done", encoding="utf-8")
            errors = dst_client_live._cleanup_gpu_capture(capture_file, (False, None), ppm, go)
            self.assertEqual([], errors)
            self.assertFalse(capture_file.exists())
            self.assertFalse(ppm.exists())
            self.assertFalse(go.exists())

    def test_live_run_restores_gpu_capture_files_in_finally(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mod = self.make_mod(root)
            game = root / "game"
            mods = game / "mods"; mods.mkdir(parents=True)
            modsettings = mods / "modsettings.lua"
            modsettings.write_text('-- user before run\n-- [DST_STUDIO_TEMP_BEGIN pid=999999 ts=1]\nForceEnableMod("stale")\n-- [DST_STUDIO_TEMP_END]\n', encoding="utf-8")
            bin64 = game / "bin64"
            bin64.mkdir(parents=True)
            (bin64 / "dinput8.dll").write_bytes(b"stub")
            capture_file = bin64 / "hs_capture_ppm.txt"
            capture_original = b"saved prior capture command\n"
            capture_file.write_bytes(capture_original)
            shots = root / "shots"
            shots.mkdir()
            prior_contact = shots / "contact_sheet.jpg"
            prior_shot = shots / "shot_001.png"
            prior_contact.write_bytes(b"existing contact sheet")
            prior_shot.write_bytes(b"existing screenshot")
            env = {"game_home": str(game), "client_binary": str(game / "client.exe"),
                   "server_binary": str(game / "server.exe"), "steam_binary": str(root / "steam.exe")}
            ports = {"server_port": 11005, "master_server_port": 42101, "authentication_port": 42102}

            class FakeProcess:
                def poll(self): return None
                def terminate(self): pass
                def wait(self, timeout=None): return 0
                def kill(self): pass

            def fake_popen(command, **kwargs):
                persistent = Path(command[command.index("-persistent_storage_root") + 1])
                if "-shard" in command:
                    log = persistent / "DoNotStarveTogether" / "DST_ClientLive" / "Master" / "server_log.txt"
                    log.parent.mkdir(parents=True, exist_ok=True)
                    log.write_text("Sim paused\n", encoding="utf-8")
                else:
                    log = persistent / "DoNotStarveTogether" / "client_log.txt"
                    log.parent.mkdir(parents=True, exist_ok=True)
                    log.write_text("[DST_CLIENT_LIVE] READY_FOR_SHOT\n[DST_CLIENT_LIVE] PASS\n", encoding="utf-8")
                return FakeProcess()

            real_read_log = dst_client_live._read_log
            def fake_read_log(path, offset=0):
                text = real_read_log(path, offset)
                if capture_file.is_file():
                    requested = capture_file.read_text(encoding="utf-8").strip()
                    if requested != capture_original.decode("utf-8").strip():
                        ppm = Path(requested)
                        go = Path(str(ppm) + ".go")
                        if not ppm.exists() and go.exists():
                            ppm.write_bytes(b"P6\n1 1\n255\n" + (b"\x00" * 1024))
                            go.unlink()
                return text

            def convert_ppm(ppm, png):
                png.write_bytes(b"converted png")
                return png

            with mock.patch.object(dst_client_live, "discover_environment", return_value=env), \
                    mock.patch.object(dst_client_live, "is_steam_running", return_value=True), \
                    mock.patch.object(dst_client_live, "reserve_udp_ports", return_value=(ports, [])), \
                    mock.patch.object(dst_client_live, "_client_pids", return_value=set()), \
                    mock.patch.object(dst_client_live, "_kill_new_client", return_value=[]), \
                    mock.patch.object(dst_client_live, "_read_log", side_effect=fake_read_log), \
                    mock.patch.object(dst_client_live, "_convert_ppm_to_png", side_effect=convert_ppm), \
                    mock.patch.object(dst_client_live, "_contact_sheet", return_value=None), \
                    mock.patch.object(dst_client_live.subprocess, "Popen", side_effect=fake_popen):
                result = dst_client_live.run_client_live(mod, shots_dir=shots, timeout=5)

            self.assertEqual("PASS", result["status"], result)
            self.assertEqual({"headless_server": 1, "steam_client": 1}, result["processes"])
            self.assertGreaterEqual(result["wall_time_ms"], 0)
            self.assertEqual("-- user before run\n", (game / "mods" / "modsettings.lua").read_text(encoding="utf-8"))
            self.assertEqual([999999], result.get("healed_stale_pids"))
            self.assertFalse((game / "mods" / ".dst_studio_client_live.lease").exists())
            self.assertEqual(capture_original, capture_file.read_bytes())
            self.assertEqual(b"existing contact sheet", prior_contact.read_bytes())
            self.assertEqual(b"existing screenshot", prior_shot.read_bytes())
            run_dirs = list(shots.glob("DST_ClientLive_*"))
            self.assertEqual(1, len(run_dirs))
            self.assertEqual([], list(run_dirs[0].glob("*.ppm")))
            self.assertEqual([], list(run_dirs[0].glob("*.go")))
            self.assertEqual(1, len(list(run_dirs[0].glob("gpu_backbuffer_*.png"))))

    def test_runtime_log_scanning_and_status_gates(self) -> None:
        client = """[DST_CLIENT_LIVE] PASS
[DST_CLIENT_LIVE] ICON prefab=live_blade atlas_ok=false atlas=images/inventoryimages.xml image=live_blade
LUA ERROR: strict global failure
Could not load images/live_blade.tex
Could not load mod_config_data.xml
"""
        server = "Could not find anim build live_blade\nCould not find anim bank live_blade\n"
        scan = dst_client_live.parse_runtime_logs(client, server)
        self.assertEqual(1, len(scan["lua_errors"]))
        self.assertEqual(2, len(scan["missing_anims"]))
        self.assertEqual(["Could not load images/live_blade.tex"], scan["missing_textures"])
        self.assertEqual("live_blade", scan["broken_icons"][0]["prefab"])
        status, reasons = dst_client_live.evaluate_status(scan)
        self.assertEqual("FAIL", status)
        self.assertTrue(any(reason.startswith("BROKEN_ICON:") for reason in reasons))
        self.assertTrue(any(reason.startswith("MISSING_ANIM:") for reason in reasons))
        clean = {"passed": True, "lua_errors": [], "broken_icons": [], "missing_anims": ["Could not find anim bank unused"]}
        self.assertEqual("FAIL", dst_client_live.evaluate_status(clean)[0])
        self.assertEqual("PASS", dst_client_live.evaluate_status(clean, allow_missing_anim=True)[0])
        optional_crafting = dst_client_live.parse_runtime_logs(
            "[DST_CLIENT_LIVE] CRAFTING_OPEN ok=false required=false\\n[DST_CLIENT_LIVE] PASS", "")
        self.assertFalse(optional_crafting["crafting_open_failed"])
        required_crafting = dst_client_live.parse_runtime_logs(
            "[DST_CLIENT_LIVE] CRAFTING_OPEN ok=false required=true\\n[DST_CLIENT_LIVE] PASS", "")
        self.assertTrue(required_crafting["crafting_open_failed"])
        self.assertFalse(dst_client_live._probe_terminal_failure("[DST_CLIENT_LIVE] FAIL recipe=custom_item missing_from_AllRecipes"))
        self.assertTrue(dst_client_live._probe_terminal_failure("[DST_CLIENT_LIVE] FAIL checks_failed=true"))
        self.assertTrue(dst_client_live._probe_terminal_failure("[DST_CLIENT_LIVE] FAIL popup=connection error"))

    def test_dry_run_json_has_plan_and_never_launches_processes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mod = self.make_mod(Path(tmp))
            env = {"game_home": "C:/fake/DST", "client_binary": "C:/fake/client.exe",
                   "server_binary": "C:/fake/server.exe", "steam_binary": "C:/fake/steam.exe"}
            stdout = io.StringIO()
            with mock.patch.object(dst_client_live, "discover_environment", return_value=env), \
                    mock.patch.object(dst_client_live, "is_steam_running", return_value=True), \
                    mock.patch.object(dst_client_live.subprocess, "Popen", side_effect=AssertionError("dry-run launched a process")), \
                    contextlib.redirect_stdout(stdout):
                code = dst_client_live.main([str(mod), "--dry-run", "--prefabs", "override_one,override_two", "--commands", "ping", "--json"])
        self.assertEqual(0, code)
        payload = json.loads(stdout.getvalue())
        self.assertTrue(payload["plan"]["will_launch_processes"] is False)
        self.assertTrue(payload["plan"]["will_modify_game_install"] is False)
        self.assertEqual("UNKNOWN", payload["status"])
        self.assertEqual(["override_one", "override_two"], payload["prefabs"])
        self.assertEqual(["ping"], payload["commands"])
        self.assertEqual([10999, 11018], payload["plan"]["server_port_range"])
        self.assertTrue(payload["plan"]["cluster"]["lan_only_cluster"])
        self.assertIn("master_server_port", payload["plan"]["cluster"]["server_ini"])
        self.assertIn("ForceEnableMod", payload["plan"]["modsettings_append"][1])
        self.assertEqual(2, len(payload["plan"]["modsettings_append"]))
        self.assertIn("GLOBAL", payload["plan"]["probe_modmain"])

    def test_steam_not_running_has_required_unknown_reason(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mod = self.make_mod(Path(tmp))
            with mock.patch.object(dst_client_live, "discover_environment", return_value={}), \
                    mock.patch.object(dst_client_live, "is_steam_running", return_value=False):
                result = dst_client_live.run_client_live(mod)
        self.assertEqual("UNKNOWN", result["status"])
        self.assertEqual("STEAM_NOT_RUNNING", result["reason"])

    def test_scml_compiler_discovers_mod_tools_beside_located_game(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            common = root / "steamapps" / "common"
            game = common / "Don't Starve Together"
            game.mkdir(parents=True)
            exe = common / "Don't Starve Mod Tools" / "mod_tools" / "scml.exe"
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b"stub")
            with mock.patch.dict(os.environ, {}, clear=True), \
                    mock.patch.object(dst_scml_gen.dst_locator, "locate_game_home", return_value=game), \
                    mock.patch.object(dst_scml_gen.shutil, "which", return_value=None), \
                    mock.patch.object(Path, "home", return_value=root):
                self.assertEqual(exe, dst_scml_gen.find_scml_compiler())

    def test_scenario_probe_binds_assert_and_base_globals(self) -> None:
        lua = dst_scenario_runner.build_probe_lua("assert(true)")
        self.assertIn("local assert, error, ipairs, pairs, next = G.assert, G.error, G.ipairs, G.pairs, G.next", lua)
        self.assertIn("local pcall, xpcall, select = G.pcall, G.xpcall, G.select", lua)
        self.assertIn("local math, string, table, coroutine = G.math, G.string, G.table, G.coroutine", lua)

    def test_client_harness_declares_component_postinit_stub(self) -> None:
        harness_source = (SCRIPTS / "dst_client_harness.py").read_text(encoding="utf-8")
        self.assertIn("AddComponentPostInit=function(name, fn) record('component', name, fn) end", harness_source)


if __name__ == "__main__":
    unittest.main()
