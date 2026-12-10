from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import dst as root_dst
import dst_envelope
import dst_graph
import dst_lint
import dst_slot_agent
import dst_spec_compiler
import dst_transact


class Wave2CompilerAndSlotsTests(unittest.TestCase):
    def test_invalid_spec_reports_field_errors_and_staging_failure_preserves_target_hash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "existing_mod"
            out_dir.mkdir()
            (out_dir / "modinfo.lua").write_text('name = "Untouched"\n', encoding="utf-8")
            before_rev = dst_envelope.compute_workspace_revision(out_dir)

            # 1) Invalid schema fields must fail cleanly with field paths and 0 server boots
            bad_spec = {
                "mod_id": "Invalid-Mod-ID!",
                "name": "",
                "version": "",
                "unexpected_root_key": True,
                "containers": [{"id": "bad_box", "columns": 3, "rows": 3, "allowed_tags": ["inst.components.health"]}],
            }
            res_bad = dst_spec_compiler.compile_spec(bad_spec, out_dir)
            self.assertEqual(res_bad["status"], "FAIL")
            self.assertEqual(res_bad["code"], "SPEC_INVALID")
            self.assertEqual(res_bad["metrics"]["headless_server_boots"], 0)
            self.assertEqual(dst_envelope.compute_workspace_revision(out_dir), before_rev)
            paths = {item.get("file") for item in res_bad["findings"]}
            self.assertTrue(any("mod_id" in str(p) for p in paths), msg=f"missing mod_id path in {paths}")

            # 2) Staging failure (broken Lua in feature module) must roll back cleanly without mutating out_dir
            broken_lua_spec = dst_spec_compiler.sample_benchmark_spec()
            broken_lua_spec["features"][0]["body_lua"] = "local x = (((( broken lua syntax"
            res_stage = dst_spec_compiler.compile_spec(broken_lua_spec, out_dir, base_revision=before_rev)
            self.assertEqual(res_stage["status"], "FAIL")
            self.assertEqual(res_stage["code"], "STAGING_VERIFY_FAILED")
            self.assertEqual(res_stage["metrics"]["headless_server_boots"], 0)
            self.assertEqual(dst_envelope.compute_workspace_revision(out_dir), before_rev)

    def test_compiled_sample_has_dual_side_barriers_and_itemtestfn_lint_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "bench_mod"
            spec = dst_spec_compiler.sample_benchmark_spec()
            res = dst_spec_compiler.compile_spec(spec, out_dir)
            self.assertEqual(res["status"], "PASS", msg=res)
            self.assertEqual(res["metrics"]["headless_server_boots"], 0)
            self.assertLess(res["metrics"]["envelope_bytes"], res["metrics"]["raw_log_bytes"])

            # Verify generated station and container prefabs hard-weld SetPristine + ismastersim barrier
            # and NO island CLASSIFIED feature prefab file is generated
            self.assertFalse((out_dir / "scripts" / "prefabs" / "dst_studio_benchmark_features.lua").exists())
            self.assertTrue((out_dir / "scripts" / "dst_studio_benchmark_features.lua").is_file())
            rpc_src = (out_dir / "scripts" / "modules" / "dst_studio_benchmark_rpc_handlers.lua").read_text(encoding="utf-8")
            self.assertIn("BuffHud.Apply", rpc_src)
            self.assertIn("mod.OnRPC", rpc_src)
            for prefab_file in sorted((out_dir / "scripts" / "prefabs").glob("*.lua")):
                src = prefab_file.read_text(encoding="utf-8")
                self.assertIn("SetPristine()", src, msg=f"missing SetPristine in {prefab_file.name}")
                self.assertIn("if not TheWorld.ismastersim then", src, msg=f"missing ismastersim guard in {prefab_file.name}")

            # Verify dst_lint flags direct .components access inside itemtestfn and client widgets
            bad_dir = Path(tmp) / "bad_itemtestfn"
            (bad_dir / "scripts" / "widgets").mkdir(parents=True)
            (bad_dir / "modinfo.lua").write_text(
                'name = "BadItemTest"\nversion = "1.0.0"\napi_version = 10\ndst_compatible = true\nall_clients_require_mod = true\nclient_only_mod = false\n',
                encoding="utf-8",
            )
            (bad_dir / "modmain.lua").write_text('modimport("scripts/box.lua")\n', encoding="utf-8")
            (bad_dir / "scripts" / "box.lua").write_text(
                'local containers = require("containers")\n'
                'containers.params.my_box = {\n'
                '    itemtestfn = function(container, item, slot)\n'
                '        return item ~= nil and item.components.edible ~= nil\n'
                '    end,\n'
                '}\n',
                encoding="utf-8",
            )
            (bad_dir / "scripts" / "widgets" / "bad_hud.lua").write_text(
                'local function update(self)\n'
                '    return self.owner.components.health ~= nil\n'
                'end\n'
                'return update\n',
                encoding="utf-8",
            )
            lint_rep = dst_lint.lint_target(bad_dir, strict=True)
            codes = {item["code"] for item in lint_rep["issues"]}
            self.assertIn("ITEMTESTFN_COMPONENTS_ACCESS", codes)

    def test_single_feature_slot_isolated_retry_and_honest_locator_header(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mod_dir = Path(tmp) / "slot_mod"
            modules_dir = mod_dir / "scripts" / "modules"
            modules_dir.mkdir(parents=True)
            (mod_dir / "modinfo.lua").write_text(
                'name = "SlotMod"\nversion = "1.0.0"\napi_version = 10\ndst_compatible = true\nall_clients_require_mod = true\nclient_only_mod = false\n',
                encoding="utf-8",
            )
            (mod_dir / "modmain.lua").write_text("-- skeleton\n", encoding="utf-8")

            # Honest locator header without local DB must explicitly tag dynamic/unknown (never guess)
            header = dst_graph.build_honest_locator_header(
                components=("health", "player_classified"),
                events=("attacked",),
                dynamic_refs=("__index",),
                db_path=Path(tmp) / "nonexistent.sqlite",
            )
            self.assertIn("[DST_HONEST_LOCATOR_BEGIN]", header)
            self.assertIn("[dynamic/unknown:", header)
            self.assertIn("PushEvent", header)
            self.assertIn("player_classified", header)

            # 3 feature modules; ONLY feature_b has a bug
            (modules_dir / "feature_a.lua").write_text(
                header + "\n-- UNIQUE_PASSING_SENTINEL_A\nlocal M = {}\nfunction M.AttachServer(inst) end\nreturn M\n",
                encoding="utf-8",
            )
            (modules_dir / "feature_b.lua").write_text(
                header + "\n-- TARGET_FAILING_MODULE_B\nlocal M = {}\nfunction M.AttachServer(inst)\n    local broken = (\nend\nreturn M\n",
                encoding="utf-8",
            )
            (modules_dir / "feature_c.lua").write_text(
                header + "\n-- UNIQUE_PASSING_SENTINEL_C\nlocal M = {}\nfunction M.AttachServer(inst) end\nreturn M\n",
                encoding="utf-8",
            )

            seen_prompts: list[str] = []

            def fake_llm(messages, **_kwargs):
                user_msg = messages[-1]["content"]
                seen_prompts.append(user_msg)
                fixed_lua = (
                    header
                    + "\n-- TARGET_FAILING_MODULE_B\nlocal M = {}\nfunction M.AttachServer(inst)\n    return inst ~= nil\nend\nreturn M\n"
                )
                return {"ok": True, "content": json.dumps({"code": fixed_lua})}

            store = dst_envelope.RunStore(mod_dir, runs_root=Path(tmp) / "runs")
            run_id = store.create_run_id()
            findings = [
                {
                    "code": "LUA_SYNTAX_ERROR",
                    "severity": "error",
                    "file": "scripts/modules/feature_b.lua",
                    "line": 12,
                    "message": "unexpected symbol near 'end'",
                }
            ]
            result = dst_slot_agent.run_feature_slot_repairs(
                mod_dir,
                findings,
                llm_fn=fake_llm,
                max_retries_per_slot=2,
                run_store=store,
                run_id=run_id,
            )
            self.assertEqual(result["status"], "PASS", msg=result)
            self.assertEqual(len(seen_prompts), 1)
            self.assertIn("TARGET_FAILING_MODULE_B", seen_prompts[0])
            self.assertNotIn("UNIQUE_PASSING_SENTINEL_A", seen_prompts[0])
            self.assertNotIn("UNIQUE_PASSING_SENTINEL_C", seen_prompts[0])

            metrics = result["metrics"]
            self.assertEqual(metrics["slots_total"], 3)
            self.assertEqual(metrics["slots_filled"], 0)
            self.assertEqual(metrics["slots_retried"], 1)
            self.assertIn("feature_b", metrics["per_slot_prompt_bytes"])
            self.assertLess(metrics["per_slot_prompt_bytes"]["feature_b"], metrics["whole_pack_prompt_bytes"])

            tele = json.loads((Path(tmp) / "runs" / run_id / "telemetry.json").read_text(encoding="utf-8"))
            self.assertEqual(tele["slots_total"], 3)
            self.assertEqual(tele["slots_filled"], 0)
            self.assertEqual(tele["slots_retried"], 1)
            self.assertEqual(tele["per_slot_prompt_bytes"]["feature_b"], metrics["per_slot_prompt_bytes"]["feature_b"])

    def test_zero_process_static_fuse_and_dst_cli_backwards_compatibility(self) -> None:
        # 1) All 24 original commands plus new Wave 2 transaction commands exist in dst.py
        for cmd in ("create", "bricks", "add", "plan", "lint", "cross-audit", "scenario", "client-live",
                    "compile-spec", "transact", "verify-gate"):
            self.assertIn(cmd, root_dst.COMMANDS)
        self.assertGreaterEqual(len(root_dst.COMMANDS), 27)

        # 2) Failing static gate MUST fuse before launching any server/client process
        with tempfile.TemporaryDirectory() as tmp:
            bad_mod = Path(tmp) / "broken_mod"
            bad_mod.mkdir()
            (bad_mod / "modinfo.lua").write_text('name = "Broken"\nversion = "1.0"\napi_version = 10\n', encoding="utf-8")
            (bad_mod / "modmain.lua").write_text("local broken = (((\n", encoding="utf-8")
            with mock.patch("dst_scenario_runner.run_scenario", side_effect=AssertionError("must not boot server")):
                res = dst_transact.run_verify_gate(bad_mod, verify_profile="server", runs_root=Path(tmp) / "runs")
            self.assertEqual(res["status"], "FAIL")
            self.assertEqual(res["code"], "STATIC_FUSE_TRIPPED")
            self.assertEqual(res["metrics"]["headless_server_boots"], 0)
            self.assertEqual(res["metrics"]["gui_client_boots"], 0)


if __name__ == "__main__":
    unittest.main()
