#!/usr/bin/env python3
"""Unit tests for dst_lint.py, dst_test_runner.py, and dst_asset_audit.py."""

from __future__ import annotations

import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import zipfile
import zlib


SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import dst_asset_audit  # noqa: E402
import dst_lint  # noqa: E402
import dst_test_runner  # noqa: E402


def _make_png(
    path: Path,
    width: int,
    height: int,
    *,
    bit_depth: int = 8,
    color_type: int = 6,
) -> None:
    """Create a minimal valid PNG using Python stdlib only."""
    path.parent.mkdir(parents=True, exist_ok=True)

    def _chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, bit_depth, color_type, 0, 0, 0)
    # 1x1 tiny scanline or compressed empty dummy payload (IHDR parser inspects chunks only)
    idat_payload = zlib.compress(b"\x00" + b"\x00" * 4)
    raw = (
        dst_asset_audit.PNG_SIGNATURE
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", idat_payload)
        + _chunk(b"IEND", b"")
    )
    path.write_bytes(raw)


def _write_clean_modinfo(mod_dir: Path, name: str = "CleanTestMod") -> None:
    (mod_dir / "modinfo.lua").write_text(
        f"""
name = "{name}"
description = "Clean DST test mod"
author = "QA"
version = "1.0.0"
api_version = 10
dst_compatible = true
all_clients_require_mod = true
client_only_mod = false
""",
        encoding="utf-8",
    )


def _create_mock_scripts_zip(zip_path: Path) -> None:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr(
            "scripts/components/health.lua",
            """
local Health = Class(function(self, inst)
    self.inst = inst
end)
function Health:SetMaxHealth(amount)
    self.maxhealth = amount
end
function Health:DoDelta(amount)
end
return Health
""",
        )
        zf.writestr(
            "scripts/components/health_replica.lua",
            """
local Health = Class(function(self, inst)
    self.inst = inst
end)
function Health:Max()
    return 100
end
return Health
""",
        )


class TestDstLint(unittest.TestCase):
    def test_clean_mod_passes_with_mod_dep_and_zip_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mock_zip = root / "scripts.zip"
            _create_mock_scripts_zip(mock_zip)

            dep_mod = root / "dep_mod"
            (dep_mod / "scripts/components").mkdir(parents=True)
            (dep_mod / "scripts/components/dephelper.lua").write_text(
                """
local DepHelper = Class(function(self, inst)
    self.inst = inst
end)
function DepHelper:Assist()
end
return DepHelper
""",
                encoding="utf-8",
            )

            mod = root / "clean_mod"
            (mod / "scripts/components").mkdir(parents=True)
            (mod / "scripts/prefabs").mkdir(parents=True)
            _write_clean_modinfo(mod)

            (mod / "scripts/components/mycomp.lua").write_text(
                """
local MyComp = Class(function(self, inst)
    self.inst = inst
end)
function MyComp:Ping()
    return true
end
return MyComp
""",
                encoding="utf-8",
            )
            (mod / "scripts/components/mycomp_replica.lua").write_text(
                """
local MyComp = Class(function(self, inst)
    self.inst = inst
end)
function MyComp:IsReady()
    return true
end
return MyComp
""",
                encoding="utf-8",
            )
            (mod / "scripts/prefabs/my_item.lua").write_text(
                """
local function fn()
    local inst = CreateEntity()
    inst.entity:AddTransform()
    inst.entity:AddNetwork()
    inst:AddTag("my_item")

    inst.entity:SetPristine()
    if not TheWorld.ismastersim then
        return inst
    end

    inst:AddComponent("mycomp")
    inst.components.mycomp:Ping()
    inst.components.health:SetMaxHealth(150)
    inst.components.dephelper:Assist()
    if inst.replica.mycomp:IsReady() and inst.replica.health:Max() > 0 then
        local task = inst:DoPeriodicTask(1, function() end)
        inst:ListenForEvent("onremove", function()
            task:Cancel()
        end)
    end
    return inst
end
return Prefab("my_item", fn)
""",
                encoding="utf-8",
            )

            res = dst_lint.lint_target(
                mod,
                zip_path=mock_zip,
                with_mods=[dep_mod],
                strict=True,
            )
            self.assertTrue(res["ok"], f"Expected clean mod to pass, got issues: {res['issues']}")
            self.assertEqual(res["counts"]["error"], 0)
            self.assertEqual(res["counts"]["warning"], 0)

    def test_syntax_error_active_and_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad_lua = Path(tmp) / "broken.lua"
            bad_lua.write_text(
                """
local function broken(a)
    if a then
        return 1
-- missing end for if and function
""",
                encoding="utf-8",
            )

            res_default = dst_lint.lint_target(bad_lua)
            self.assertFalse(res_default["ok"])
            codes_default = {i["code"] for i in res_default["issues"]}
            self.assertIn("LUA_SYNTAX_ERROR", codes_default)

            res_fb = dst_lint.lint_target(bad_lua, force_syntax_backend="fallback")
            self.assertFalse(res_fb["ok"])
            self.assertEqual(res_fb["syntax_backend"], "builtin-lexer-fallback")
            self.assertEqual(res_fb["syntax_check_level"], "lexical-and-block-balance")
            self.assertIn("LUA_SYNTAX_ERROR", {i["code"] for i in res_fb["issues"]})

            # Repeat closed with end must also be caught by fallback
            bad_repeat = Path(tmp) / "bad_repeat.lua"
            bad_repeat.write_text("repeat local x = 1 end", encoding="utf-8")
            res_rep = dst_lint.lint_target(bad_repeat, force_syntax_backend="fallback")
            self.assertFalse(res_rep["ok"])
            self.assertIn("LUA_SYNTAX_ERROR", {i["code"] for i in res_rep["issues"]})

    def test_missing_component_and_replica_methods(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mock_zip = root / "scripts.zip"
            _create_mock_scripts_zip(mock_zip)

            mod = root / "mod_missing_methods"
            (mod / "scripts/components").mkdir(parents=True)
            _write_clean_modinfo(mod)
            (mod / "scripts/components/customcomp.lua").write_text(
                """
local CustomComp = Class(function(self, inst) self.inst = inst end)
function CustomComp:ValidMethod() end
return CustomComp
""",
                encoding="utf-8",
            )
            (mod / "modmain.lua").write_text(
                """
GLOBAL.AddPrefabPostInit("wilson", function(inst)
    if not GLOBAL.TheWorld.ismastersim then return end
    inst.components.customcomp:NoSuchMethod()
    inst.replica.health:NonExistentReplicaFn()
end)
""",
                encoding="utf-8",
            )

            res = dst_lint.lint_target(mod, zip_path=mock_zip)
            self.assertFalse(res["ok"])
            codes = {i["code"] for i in res["issues"]}
            self.assertIn("MISSING_COMPONENT_METHOD", codes)
            self.assertIn("MISSING_REPLICA_METHOD", codes)

    def test_sync_antipatterns_and_compliance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mod = Path(tmp) / "risky_mod"
            (mod / "scripts/prefabs").mkdir(parents=True)
            _write_clean_modinfo(mod)
            (mod / "scripts/prefabs/unsafe.lua").write_text(
                """
local function fn()
    local inst = CreateEntity()
    -- Missing ismastersim guard before component access:
    inst:AddComponent("inspectable")
    inst.components.health:SetMaxHealth(100)

    -- Bare GLOBAL read/assign triggering __STRICT:
    local flag = GLOBAL.MY_UNDECLARED_FLAG
    if GLOBAL.TheWorld then
        GLOBAL.NEW_UNDECLARED = flag
    end

    -- Unpaired DoPeriodicTask & cross-entity ListenForEvent:
    inst:DoPeriodicTask(1, function() end)
    TheWorld:ListenForEvent("cycleschanged", function() end)

    -- Compliance violation:
    InventoryProxy.CheckOwnership = function() return true end
    return inst
end
return Prefab("unsafe", fn)
""",
                encoding="utf-8",
            )

            res = dst_lint.lint_target(mod)
            self.assertFalse(res["ok"])
            codes = {i["code"] for i in res["issues"]}
            self.assertIn("MISSING_ISMASTERSIM_GUARD", codes)
            self.assertIn("STRICT_GLOBAL_READ", codes)
            self.assertIn("STRICT_GLOBAL_ASSIGN", codes)
            self.assertIn("UNPAIRED_PERIODIC_TASK", codes)
            self.assertIn("UNPAIRED_CROSS_LISTEN", codes)
            self.assertIn("COMPLIANCE_SKIN_BYPASS", codes)

    def test_modinfo_conflicts_and_missing_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mod = Path(tmp) / "bad_modinfo"
            mod.mkdir(parents=True)
            (mod / "modinfo.lua").write_text(
                """
name = "ConflictMod"
dst_compatible = false
all_clients_require_mod = true
client_only_mod = true
""",
                encoding="utf-8",
            )

            res = dst_lint.lint_target(mod)
            self.assertFalse(res["ok"])
            codes = {i["code"] for i in res["issues"]}
            self.assertIn("MODINFO_MISSING_API_VERSION", codes)
            self.assertIn("MODINFO_DST_INCOMPATIBLE", codes)
            self.assertIn("MODINFO_CONFLICT_CLIENT_FLAGS", codes)


class TestDstTestRunner(unittest.TestCase):
    def test_extract_first_lua_error_with_full_stack(self) -> None:
        sample_log = """
[00:00:01]: Klei Initialize
[00:00:02]: Loading mods...
[00:00:03]: [string "../mods/my_mod/modmain.lua"]:14: attempt to index global 'bad_tbl' (a nil value)
LUA ERROR stack traceback:
\t../mods/my_mod/modmain.lua:14 in () ? (Lua) <10-16>
\t[C]:-1 in (upvalue) fn (C) <-1--1>
\tscripts/mods.lua:182 in (method) InitializeModMain (Lua) <170-195>
[00:00:04]: [string "scripts/mainfunctions.lua"]:999: cascading secondary error should be ignored
LUA ERROR stack traceback:
\tscripts/mainfunctions.lua:999 in () ?
"""
        err = dst_test_runner.extract_first_lua_error(sample_log)
        self.assertIsNotNone(err)
        assert err is not None
        self.assertEqual(err.file, "../mods/my_mod/modmain.lua")
        self.assertEqual(err.line, 14)
        self.assertIn("attempt to index global 'bad_tbl'", err.headline)
        self.assertIn("InitializeModMain", err.stack_traceback)
        self.assertNotIn("cascading secondary error", err.stack_traceback)

        clean_log = "[00:00:01]: Sim paused\n[00:00:02]: Server registered\n"
        self.assertIsNone(dst_test_runner.extract_first_lua_error(clean_log))

    def test_dry_run_and_isolated_cluster_generation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mod = root / "sample_mod"
            mod.mkdir(parents=True)
            _write_clean_modinfo(mod, name="SampleRunnerMod")

            # Synthetic game_home with platform-appropriate dummy server binary
            fake_home = root / "dst_home"
            rel_bin = dst_test_runner._server_binary_relpaths()[0]
            fake_bin = fake_home / rel_bin
            fake_bin.parent.mkdir(parents=True, exist_ok=True)
            fake_bin.write_text("dummy", encoding="utf-8")

            res = dst_test_runner.run_dedicated_test(
                mod,
                game_home=fake_home,
                dry_run=True,
            )
            self.assertTrue(res["ok"], f"Dry-run failed: {res}")
            self.assertEqual(res["status"], "PASS")
            self.assertTrue(res["isolated_cluster_validated"])
            self.assertIn("cluster.ini", res["generated_files"])
            self.assertIn("dedicated_server_mods_setup.lua", res["generated_files"])
            self.assertIn("Master/server.ini", res["generated_files"])
            self.assertIn("Master/modoverrides.lua", res["generated_files"])
            self.assertIn('["sample_mod"] = { enabled = true }', res["modoverrides_preview"])

            # Verify prepare_isolated_cluster file contents directly
            cluster_tmp = root / "cluster_check"
            paths = dst_test_runner.prepare_isolated_cluster(cluster_tmp, "workshop-123456")
            self.assertIn("offline_cluster = true", paths["cluster_ini"].read_text(encoding="utf-8"))
            self.assertIn(
                'ServerModSetup("123456")',
                paths["dedicated_server_mods_setup"].read_text(encoding="utf-8"),
            )


class TestDstAssetAudit(unittest.TestCase):
    def test_clean_assets_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mod = Path(tmp)
            _make_png(mod / "images/ui_atlas.png", 512, 512, color_type=6)
            (mod / "images/ui_atlas.tex").write_bytes(b"KTEX")
            (mod / "images/ui_atlas.xml").write_text(
                """<Atlas>
  <Texture filename="ui_atlas.tex" />
  <Elements>
    <Element name="icon.tex" u1="0.0" u2="0.5" v1="0.0" v2="0.5" />
  </Elements>
</Atlas>
""",
                encoding="utf-8",
            )
            _make_png(mod / "exported/hero/arm.png", 128, 128, color_type=6)
            (mod / "exported/hero/hero.scml").write_text(
                """<?xml version="1.0" encoding="UTF-8"?>
<spriter_data scml_version="1.0">
  <folder id="0">
    <file id="0" name="arm.png" width="128" height="128" pivot_x="0.5" pivot_y="0.5"/>
  </folder>
  <entity id="0" name="hero">
    <animation id="0" name="idle_loop" length="1000">
      <timeline id="0" name="arm">
        <key id="0" time="0">
          <object folder="0" file="0" x="0" y="0" scale_x="1" scale_y="1" angle="0"/>
        </key>
      </timeline>
    </animation>
  </entity>
</spriter_data>
""",
                encoding="utf-8",
            )

            res = dst_asset_audit.audit_mod_assets(mod)
            self.assertTrue(res["ok"], f"Expected clean assets to pass: {res['issues']}")
            self.assertEqual(res["counts"]["error"], 0)
            self.assertEqual(res["counts"]["warning"], 0)

    def test_missing_tex_and_bad_uv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mod = Path(tmp)
            (mod / "images").mkdir(parents=True)
            (mod / "images/bad.xml").write_text(
                """<Atlas>
  <Texture filename="missing_file.tex" />
  <Elements>
    <Element name="bad_uv" u1="0.8" u2="1.2" v1="0.5" v2="0.2" />
  </Elements>
</Atlas>
""",
                encoding="utf-8",
            )
            res = dst_asset_audit.audit_mod_assets(mod)
            self.assertFalse(res["ok"])
            codes = {i["code"] for i in res["issues"]}
            self.assertIn("ATLAS_MISSING_TEX_FILE", codes)
            self.assertIn("ATLAS_UV_OUT_OF_RANGE", codes)
            self.assertIn("ATLAS_DEGENERATE_UV", codes)

    def test_bad_scml_caught(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mod = Path(tmp)
            (mod / "exported").mkdir(parents=True)
            (mod / "exported/bad.scml").write_text(
                """<spriter_data scml_version="1.0">
  <folder id="0">
    <file id="0" name="ghost_part.png" width="64" height="64" pivot_x="NaN" pivot_y="0.5"/>
  </folder>
  <entity id="0" name="bad_ent">
    <animation id="0" name="bad anim name" length="-100">
      <timeline id="0" name="part">
        <key id="0" time="-10">
          <object folder="0" file="99" x="0" y="0"/>
        </key>
      </timeline>
    </animation>
  </entity>
</spriter_data>
""",
                encoding="utf-8",
            )
            res = dst_asset_audit.audit_mod_assets(mod)
            self.assertFalse(res["ok"])
            codes = {i["code"] for i in res["issues"]}
            self.assertIn("SCML_MISSING_IMAGE", codes)
            self.assertIn("SCML_INVALID_NUMBER", codes)
            self.assertIn("SCML_INVALID_ANIM_NAME", codes)
            self.assertIn("SCML_NEGATIVE_DURATION", codes)
            self.assertIn("SCML_NEGATIVE_TIME", codes)
            self.assertIn("SCML_BROKEN_FILE_REF", codes)

    def test_bad_and_non_rgba_png_detected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mod = Path(tmp)
            (mod / "images").mkdir(parents=True)
            (mod / "images/corrupt.png").write_bytes(b"NOT_A_PNG_FILE")
            # Non-RGBA (RGB color_type=2), non-POT, >2048px
            _make_png(mod / "images/large_rgb.png", 3000, 1000, color_type=2)

            res = dst_asset_audit.audit_mod_assets(mod)
            self.assertFalse(res["ok"])
            codes = {i["code"] for i in res["issues"]}
            self.assertIn("PNG_CORRUPT_OR_INVALID", codes)
            self.assertIn("PNG_NO_ALPHA_CHANNEL", codes)
            self.assertIn("PNG_NON_POWER_OF_TWO", codes)
            self.assertIn("PNG_LARGE_TEXTURE_WARNING", codes)


if __name__ == "__main__":
    unittest.main()
