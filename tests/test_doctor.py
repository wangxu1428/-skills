#!/usr/bin/env python3
"""Unit tests for scripts/dst_doctor.py."""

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


SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import dst_doctor  # noqa: E402


def _run_cli(args: list[str]) -> tuple[int, str, str]:
    stdout_buf = io.StringIO()
    stderr_buf = io.StringIO()
    with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
        rc = dst_doctor.main(args)
    return rc, stdout_buf.getvalue(), stderr_buf.getvalue()


class TestDstDoctorRulesAndDiscovery(unittest.TestCase):
    def test_rule_library_has_at_least_25_valid_rules(self) -> None:
        self.assertGreaterEqual(len(dst_doctor.RULES), 25)
        seen_ids: set[str] = set()
        for rule in dst_doctor.RULES:
            self.assertTrue(rule.rule_id)
            self.assertNotIn(rule.rule_id, seen_ids)
            seen_ids.add(rule.rule_id)
            self.assertTrue(rule.plain_cause.strip())
            self.assertTrue(rule.root_cause.strip())
            self.assertTrue(rule.repair_file.strip())
            self.assertTrue(rule.repair_template.strip())

    def test_auto_discovery_selects_client_and_latest_cluster_master_caves(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dst_user = root / "Documents" / "Klei" / "DoNotStarveTogether"
            dst_user.mkdir(parents=True)

            client_log = dst_user / "client_log.txt"
            client_log.write_text("[00:00:01]: Sim paused\n", encoding="utf-8")

            c1_master = dst_user / "Cluster_1" / "Master" / "server_log.txt"
            c1_master.parent.mkdir(parents=True)
            c1_master.write_text("[00:00:01]: old cluster\n", encoding="utf-8")
            os.utime(c1_master, (1_700_000_000, 1_700_000_000))

            c2_master = dst_user / "Cluster_2" / "Master" / "server_log.txt"
            c2_caves = dst_user / "Cluster_2" / "Caves" / "server_log.txt"
            c2_master.parent.mkdir(parents=True)
            c2_caves.parent.mkdir(parents=True)
            c2_master.write_text("[00:00:01]: master ok\n", encoding="utf-8")
            c2_caves.write_text("[00:00:02]: caves ok\n", encoding="utf-8")
            os.utime(c2_master, (1_750_000_000, 1_750_000_000))
            os.utime(c2_caves, (1_750_000_100, 1_750_000_100))

            with mock.patch.dict(os.environ, {"DST_KLEI_DIR": str(root / "Documents" / "Klei")}):
                sources, _notes = dst_doctor.discover_log_sources()

            kinds = {s.kind: Path(s.path).resolve() for s in sources}
            self.assertEqual(kinds.get("client"), client_log.resolve())
            self.assertEqual(kinds.get("server_master"), c2_master.resolve())
            self.assertEqual(kinds.get("server_caves"), c2_caves.resolve())
            self.assertNotIn(c1_master.resolve(), kinds.values())

    def test_xdg_user_dirs_discovery_on_linux(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            custom_docs = root / "MyDocs"
            dst_dir = custom_docs / "Klei" / "DoNotStarveTogether"
            dst_dir.mkdir(parents=True)
            clog = dst_dir / "client_log.txt"
            clog.write_text("[00:00:01]: Sim paused\n", encoding="utf-8")

            cfg_dir = root / ".config"
            cfg_dir.mkdir(parents=True)
            (cfg_dir / "user-dirs.dirs").write_text(
                f'XDG_DOCUMENTS_DIR="{custom_docs}"\n',
                encoding="utf-8",
            )

            with (
                mock.patch.object(sys, "platform", "linux"),
                mock.patch.dict(
                    os.environ,
                    {"XDG_CONFIG_HOME": str(cfg_dir), "XDG_DOCUMENTS_DIR": "", "DST_KLEI_DIR": ""},
                ),
                mock.patch.object(Path, "home", return_value=root),
            ):
                docs, _ = dst_doctor.discover_documents_dirs()
                self.assertTrue(any(p.resolve() == custom_docs.resolve() for p, _ in docs))

    def test_explicit_log_overrides_auto_and_missing_explicit_returns_error_code_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            klei = root / "Klei" / "DoNotStarveTogether"
            klei.mkdir(parents=True)
            auto_log = klei / "client_log.txt"
            auto_log.write_text("[00:00:01]: Sim paused\n", encoding="utf-8")

            explicit_log = root / "manual.txt"
            explicit_log.write_text("[00:00:01]: Sim paused\n", encoding="utf-8")

            with mock.patch.dict(os.environ, {"DST_KLEI_DIR": str(klei)}):
                sources_explicit, _ = dst_doctor.discover_log_sources(logs=[str(explicit_log)])
                self.assertEqual(len(sources_explicit), 1)
                self.assertEqual(Path(sources_explicit[0].path).resolve(), explicit_log.resolve())

                missing_path = root / "does_not_exist.txt"
                rc, stdout, _stderr = _run_cli(["--log", str(missing_path), "--json"])
                self.assertEqual(rc, 2)
                payload = json.loads(stdout)
                self.assertFalse(payload["ok"])
                self.assertEqual(payload["status"], "error")
                self.assertTrue(payload["errors"])


class TestFirstErrorExtractionAndEncoding(unittest.TestCase):
    def test_extracts_first_error_skips_noise_and_separates_engine_vs_mod_location(self) -> None:
        log_content = """
[00:00:01]: Klei Initialize
[00:00:02]: ModIndex: Error loading mod: workshop-123456
[00:00:03]: Could not load mod: workshop-123456
[00:00:04]: LUA ERROR stack traceback:
[00:00:05]: [string "scripts/recipes.lua"]:412: bad argument #1 to 'AddRecipe2' (table expected, got nil)
[00:00:05]: LUA ERROR stack traceback:
\t[C]:-1 in (upvalue) assert (C) <-1--1>
\tscripts/recipes.lua:412 in (global) AddRecipe2 (Lua) <400-430>
\t../mods/workshop-123456/modmain.lua:27 in () ? (Lua) <1-50>
[00:00:06]: [string "scripts/mainfunctions.lua"]:999: attempt to index field 'components' (a nil value)
LUA ERROR stack traceback:
\tscripts/mainfunctions.lua:999 in () ? (Lua) <990-1000>
"""
        src = dst_doctor.LogSource(
            kind="text",
            path="<inline-text>",
            discovered_by="test",
            selection_reason="test",
            inline_text=log_content,
        )
        lt = dst_doctor.read_log(src)
        events = dst_doctor.parse_error_events(lt)
        first, follow_ups = dst_doctor.extract_first_lua_error(events)

        self.assertIsNotNone(first)
        assert first is not None
        self.assertIn("AddRecipe2", first.headline)
        self.assertEqual(first.error_location.file, "scripts/recipes.lua")
        self.assertEqual(first.error_location.line, 412)
        self.assertIsNotNone(first.mod_location)
        assert first.mod_location is not None
        self.assertEqual(first.mod_location.file, "modmain.lua")
        self.assertEqual(first.mod_location.line, 27)
        self.assertEqual(first.mod_location.mod_id, "workshop-123456")
        self.assertTrue(first.has_mod_frame)
        self.assertEqual(len(first.stack_trace), 3)
        self.assertEqual(len(follow_ups), 1)
        self.assertIn("components", follow_ups[0].headline)

    def test_engine_only_error_without_mod_frame_keeps_mod_location_none(self) -> None:
        snippet = """
[00:00:10]: [string "scripts/prefabs/wilson.lua"]:88: attempt to index field 'components' (a nil value)
LUA ERROR stack traceback:
\tscripts/prefabs/wilson.lua:88 in (local) fn (Lua) <80-95>
\tscripts/mainfunctions.lua:120 in (global) SpawnPrefab (Lua) <110-130>
"""
        report = dst_doctor.analyze(inline_text=snippet)
        self.assertEqual(report["status"], "diagnosed")
        first = report["analyses"][0]["first_error"]
        self.assertFalse(first["has_mod_frame"])
        self.assertIsNone(first["mod_location"])
        diag = report["analyses"][0]["diagnoses"][0]
        self.assertEqual(diag["rule_id"], "COMPONENTS_NIL")
        self.assertEqual(diag["confidence"], "medium")

    def test_unknown_lua_error_returns_unknown_status_and_exit_1(self) -> None:
        snippet = """
[00:00:10]: [string "../mods/my_mod/modmain.lua"]:9: custom assertion failed XYZ_999
LUA ERROR stack traceback:
\t../mods/my_mod/modmain.lua:9 in () ? (Lua) <1-12>
"""
        rc, stdout, _ = _run_cli(["--text", snippet, "--json"])
        self.assertEqual(rc, 1)
        payload = json.loads(stdout)
        self.assertEqual(payload["status"], "unknown")
        self.assertEqual(payload["analyses"][0]["diagnoses"], [])

    def test_bom_and_invalid_utf8_log_reading(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bom_log = root / "bom.txt"
            bom_log.write_bytes(
                b'\xef\xbb\xbf[00:00:01]: [string "../mods/m/modmain.lua"]:1: variable \'FOO\' is not declared\n'
            )
            report = dst_doctor.analyze(logs=[str(bom_log)])
            self.assertEqual(report["status"], "diagnosed")
            self.assertEqual(report["analyses"][0]["diagnoses"][0]["rule_id"], "STRICT_GLOBAL_READ")

            bad_utf8_log = root / "gbk.txt"
            bad_utf8_log.write_bytes(
                b'[00:00:01]: \xd6\xd0\xce\xc4 [string "../mods/m/modmain.lua"]:3: attempt to index global \'ThePlayer\' (a nil value)\n'
            )
            report2 = dst_doctor.analyze(logs=[str(bad_utf8_log)])
            self.assertIsNotNone(report2["analyses"][0]["decoding_warning"])
            self.assertEqual(report2["analyses"][0]["diagnoses"][0]["rule_id"], "THEPLAYER_NIL")


class TestRuleHitsStaticChecksAndOutputs(unittest.TestCase):
    def test_representative_runtime_rules_hit_accurately(self) -> None:
        cases: list[tuple[str, str, tuple[str, ...]]] = [
            (
                "STRICT_GLOBAL_READ",
                '[00:00:01]: [string "../mods/m/modmain.lua"]:5: variable \'OptionalAPI\' is not declared',
                ("NIL_FIELD_ACCESS",),
            ),
            (
                "COMPONENTS_NIL",
                '[00:00:01]: [string "../mods/m/scripts/prefabs/x.lua"]:12: attempt to index field \'components\' (a nil value)',
                ("NIL_FIELD_ACCESS",),
            ),
            (
                "THEPLAYER_NIL",
                '[00:00:01]: [string "../mods/m/modmain.lua"]:8: attempt to index global \'ThePlayer\' (a nil value)',
                ("NIL_FIELD_ACCESS",),
            ),
            (
                "THEWORLD_WRONG_CONTEXT",
                '[00:00:01]: [string "../mods/m/modmain.lua"]:2: attempt to index global \'TheWorld\' (a nil value)',
                ("NIL_FIELD_ACCESS",),
            ),
            (
                "MODINFO_SANDBOX",
                '[00:00:01]: [string "../mods/m/modinfo.lua"]:4: attempt to call global \'pairs\' (a nil value)',
                (),
            ),
            (
                "UTF8_BOM",
                '[00:00:01]: [string "../mods/m/modmain.lua"]:1: unexpected symbol near \'ï»¿\'',
                ("LUA_SYNTAX",),
            ),
            (
                "LUA_SYNTAX",
                '[00:00:01]: [string "../mods/m/modmain.lua"]:18: \'end\' expected (to close \'function\' at line 3) near \'<eof>\'',
                (),
            ),
            (
                "ADDRECIPE2_ARGUMENT",
                '[00:00:01]: [string "scripts/recipes.lua"]:110: bad argument #2 to \'AddRecipe2\' (table expected, got nil)\nLUA ERROR stack traceback:\n\t../mods/m/modmain.lua:10 in () ?',
                (),
            ),
            (
                "TECH_OR_PROTOTYPER_INVALID",
                '[00:00:01]: [string "../mods/m/modmain.lua"]:15: attempt to index global \'TECH\' (a nil value)',
                ("NIL_FIELD_ACCESS",),
            ),
            (
                "ATLAS_NOT_REGISTERED",
                '[00:00:01]: RegisterInventoryItemAtlas: images/inventoryimages/my_item.xml failed or returned nil',
                (),
            ),
            (
                "COOKBOOK_ATLAS_MISSING",
                '[00:00:01]: cookbook atlas icon missing for my_food.tex',
                (),
            ),
            (
                "ASSET_FILE_MISSING",
                '[00:00:01]: Could not load texture images/inventoryimages/my_item.tex',
                ("NON_ASCII_PATH",),
            ),
            (
                "NON_ASCII_PATH",
                '[00:00:01]: cannot open ../mods/我的模组/modmain.lua: No such file or directory',
                (),
            ),
            (
                "PREFABFILES_MISSING",
                '[00:00:01]: [string "../mods/m/modmain.lua"]:9: PrefabFiles entry my_item missing',
                (),
            ),
            (
                "PREFAB_NAME_MISMATCH",
                '[00:00:01]: [string "../mods/m/modmain.lua"]:11: Could not find prefab "my_sword"',
                (),
            ),
            (
                "MODULE_NOT_FOUND",
                '[00:00:01]: [string "../mods/m/modmain.lua"]:3: module \'scripts/helper\' not found',
                (),
            ),
            (
                "NETVAR_ORDER_MISMATCH",
                '[00:00:01]: netvar mismatch detected during entity deserialize',
                (),
            ),
            (
                "CAVES_SHARD_CONFIG",
                '[00:00:01]: Caves shard failed to start: Failed to connect to master',
                (),
            ),
            (
                "MOD_RPC_INVALID",
                '[00:00:01]: [string "../mods/m/modmain.lua"]:22: SendModRPCToServer Invalid RPC handler',
                (),
            ),
            (
                "PERSISTENCE_LOAD_ERROR",
                '[00:00:01]: [string "../mods/m/scripts/prefabs/box.lua"]:44: OnLoad attempt to index local \'data\' (a nil value)',
                ("NIL_FIELD_ACCESS",),
            ),
            (
                "COMPONENT_METHOD_MISSING",
                '[00:00:01]: [string "../mods/m/modmain.lua"]:33: attempt to call method \'DoMagic\' (a nil value)',
                (),
            ),
            (
                "MOD_CONFLICT",
                '[00:00:01]: Mod conflict: memoizedFilePaths already hooked by another mod',
                (),
            ),
        ]

        for expected_id, snippet, forbidden_ids in cases:
            with self.subTest(rule_id=expected_id):
                report = dst_doctor.analyze(inline_text=snippet)
                self.assertEqual(report["status"], "diagnosed", msg=f"Failed to diagnose {expected_id}")
                diags = report["analyses"][0]["diagnoses"]
                matched_ids = [d["rule_id"] for d in diags]
                self.assertIn(expected_id, matched_ids, msg=f"Got {matched_ids} for {expected_id}")
                for fid in forbidden_ids:
                    self.assertNotIn(fid, matched_ids, msg=f"Rule {expected_id} should suppress {fid}")

    def test_mod_dir_static_evidence_and_symptom_diagnosis(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mod = Path(tmp) / "broken_mod"
            (mod / "scripts" / "prefabs").mkdir(parents=True)
            (mod / "images" / "inventoryimages").mkdir(parents=True)

            # modinfo with sandbox call + missing api_version + conflicting flags
            (mod / "modinfo.lua").write_text(
                """
name = "BrokenMod"
all_clients_require_mod = false
client_only_mod = false
local t = pairs({})
""",
                encoding="utf-8",
            )
            # modmain with UTF-8 BOM, missing PrefabFiles entry, AddRecipe2 in ismastersim, missing asset
            (mod / "modmain.lua").write_bytes(
                b"\xef\xbb\xbf"
                + (
                    'PrefabFiles = {}\n'
                    'Assets = { Asset("IMAGE", "images/inventoryimages/missing.tex") }\n'
                    'if TheWorld.ismastersim then\n'
                    '    AddRecipe2("my_item", {}, TECH.NONE, {})\n'
                    'end\n'
                ).encode("utf-8")
            )
            # prefab missing SetPristine and registering net_bool late
            (mod / "scripts" / "prefabs" / "my_item.lua").write_text(
                """
local function fn()
    local inst = CreateEntity()
    inst.entity:AddTransform()
    inst.entity:AddNetwork()
    inst:AddComponent("inventoryitem")
    return inst
end
return Prefab("wrong_name", fn)
""",
                encoding="utf-8",
            )

            report = dst_doctor.analyze(mod_dir=mod, symptoms=["white-icon"])
            self.assertEqual(report["status"], "diagnosed")
            all_ids = {
                d["rule_id"]
                for a in report["analyses"]
                for d in a["diagnoses"]
            }
            self.assertIn("MODINFO_SANDBOX", all_ids)
            self.assertIn("MODINFO_FIELDS", all_ids)
            self.assertIn("UTF8_BOM", all_ids)
            self.assertIn("PREFABFILES_MISSING", all_ids)
            self.assertIn("PREFAB_NAME_MISMATCH", all_ids)
            self.assertIn("SETPRISTINE_MISSING", all_ids)
            self.assertIn("RECIPE_SERVER_ONLY", all_ids)
            self.assertIn("ASSET_FILE_MISSING", all_ids)
            self.assertIn("ATLAS_NOT_REGISTERED", all_ids)
            self.assertIn("MOD_NOT_ALL_CLIENTS", all_ids)

    def test_cli_json_and_cards_output_contract(self) -> None:
        snippet = '[00:00:05]: [string "../mods/demo/scripts/prefabs/axe.lua"]:47: attempt to index field \'components\' (a nil value)'
        rc_json, out_json, err_json = _run_cli(["--text", snippet, "--json"])
        self.assertEqual(rc_json, 1)
        self.assertEqual(err_json, "")
        parsed = json.loads(out_json)
        self.assertEqual(parsed["schema_version"], 1)
        self.assertEqual(parsed["tool"], "dst_doctor")
        self.assertTrue(parsed["ok"])
        self.assertEqual(parsed["status"], "diagnosed")
        self.assertGreaterEqual(parsed["rule_count"], 25)
        diag = parsed["analyses"][0]["diagnoses"][0]
        self.assertEqual(diag["rule_id"], "COMPONENTS_NIL")
        self.assertEqual(diag["repair_file"], "scripts/prefabs/axe.lua")
        self.assertIn("SetPristine", diag["repair_template"])

        rc_cards, out_cards, _ = _run_cli(["--text", snippet, "--format", "cards", "--no-color"])
        self.assertEqual(rc_cards, 1)
        self.assertIn("【最先修的错误】COMPONENTS_NIL", out_cards)
        self.assertIn("你看到的是：", out_cards)
        self.assertIn("为什么会这样：", out_cards)
        self.assertIn("照着改：", out_cards)
        self.assertIn("修完后：", out_cards)

        # Clean log via CLI -> exit code 0
        clean_rc, clean_json, _ = _run_cli(["--text", "[00:00:01]: Sim paused\n", "--json"])
        self.assertEqual(clean_rc, 0)
        self.assertEqual(json.loads(clean_json)["status"], "clean")


if __name__ == "__main__":
    unittest.main()
