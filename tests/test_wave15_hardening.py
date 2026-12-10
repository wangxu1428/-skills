from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import dst_autofix
import dst_client_live
import dst_envelope


_SUBPROCESS_WORKER = """
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import dst_envelope

mod_dir = Path(sys.argv[2])
runs_root = Path(sys.argv[3])
worker = sys.argv[4]
rev = sys.argv[5]
store = dst_envelope.RunStore(mod_dir, runs_root=runs_root)
shared_state, _ = store.claim_or_replay_idempotency("shared-proc-op", rev, base_revision=rev)
for idx in range(3):
    op_id = f"proc-{worker}-{idx}"
    state, _ = store.claim_or_replay_idempotency(op_id, rev, base_revision=rev)
    assert state == "CLAIMED", f"unexpected state {state}"
    store.record_idempotency(op_id, {"status": "PASS", "worker": worker, "idx": idx})
print(json.dumps({"worker": worker, "shared_state": shared_state}))
""".strip()


class Wave15HardeningTests(unittest.TestCase):
    def test_idempotency_ledger_concurrent_threads_subprocesses_and_base_revision(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mod_dir = Path(tmp) / "mod"
            mod_dir.mkdir()
            (mod_dir / "modinfo.lua").write_text('name = "LockTest"\n', encoding="utf-8")
            runs_root = Path(tmp) / "runs"
            store = dst_envelope.RunStore(mod_dir, runs_root=runs_root)
            rev = dst_envelope.compute_workspace_revision(mod_dir)

            # 1) Multi-thread concurrent writes + shared op contention
            def thread_job(idx: int) -> str:
                shared_state, _ = store.claim_or_replay_idempotency("shared-thread-op", rev, base_revision=rev)
                op_id = f"thread-op-{idx}"
                state, _ = store.claim_or_replay_idempotency(op_id, rev, base_revision=rev)
                self.assertEqual(state, "CLAIMED")
                store.record_idempotency(op_id, {"status": "PASS", "idx": idx})
                return shared_state

            with ThreadPoolExecutor(max_workers=8) as pool:
                thread_shared_states = list(pool.map(thread_job, range(12)))
            self.assertEqual(thread_shared_states.count("CLAIMED"), 1)
            self.assertEqual(thread_shared_states.count("REPLAY"), 11)

            # 2) Multi-subprocess concurrent writes against the same FileMutex + idempotency.json
            procs = [
                subprocess.Popen(
                    [sys.executable, "-c", _SUBPROCESS_WORKER, str(SCRIPTS_DIR), str(mod_dir), str(runs_root), f"w{i}", rev],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                for i in range(4)
            ]
            proc_shared_states: list[str] = []
            for proc in procs:
                stdout, stderr = proc.communicate(timeout=30)
                self.assertEqual(proc.returncode, 0, msg=stderr)
                proc_shared_states.append(json.loads(stdout.strip())["shared_state"])
            self.assertEqual(proc_shared_states.count("CLAIMED"), 1)
            self.assertEqual(proc_shared_states.count("REPLAY"), 3)

            # 3) Zero lost writes and valid JSON on disk
            ledger = json.loads((runs_root / "idempotency.json").read_text(encoding="utf-8"))
            for idx in range(12):
                self.assertEqual(ledger[f"thread-op-{idx}"]["state"], "COMPLETED")
            for w in range(4):
                for idx in range(3):
                    self.assertEqual(ledger[f"proc-w{w}-{idx}"]["state"], "COMPLETED")

            # 4) base_revision mismatch deterministically rejected
            mismatch_new, existing_new = store.claim_or_replay_idempotency("fresh-op", rev, base_revision="stale-rev")
            self.assertEqual(mismatch_new, "REVISION_MISMATCH")
            self.assertIsNone(existing_new)
            mismatch_old, existing_old = store.claim_or_replay_idempotency("thread-op-0", rev, base_revision="stale-rev")
            self.assertEqual(mismatch_old, "REVISION_MISMATCH")
            self.assertIsNotNone(existing_old)

    def test_modsettings_dead_pid_self_heal_preserves_user_edits_and_rejects_live_lease(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mods_dir = Path(tmp) / "mods"
            mods_dir.mkdir()
            modsettings = mods_dir / "modsettings.lua"
            user_head = '-- User custom settings header\nForceEnableMod("workshop-123456789")\n'
            dirty_block = (
                "-- [DST_STUDIO_TEMP_BEGIN pid=999999 ts=1700000000]\n"
                'ForceEnableMod("__dst_qa_live_crashed_cli")\n'
                "-- [DST_STUDIO_TEMP_END]\n"
            )
            user_tail = '-- User custom settings footer\nEnableModDebugPrint()\n'
            modsettings.write_text(user_head + dirty_block + user_tail, encoding="utf-8", newline="")

            live_pid = os.getpid()
            healed = dst_client_live.inject_modsettings_fence(
                modsettings,
                ["__dst_qa_live_current_cli"],
                pid=live_pid,
                ts=1700000100,
                alive_fn=lambda pid: pid == live_pid,
            )
            self.assertEqual(healed, [999999])
            injected = modsettings.read_text(encoding="utf-8")
            self.assertIn(user_head, injected)
            self.assertIn(user_tail, injected)
            self.assertNotIn("__dst_qa_live_crashed_cli", injected)
            self.assertIn(f"-- [DST_STUDIO_TEMP_BEGIN pid={live_pid} ts=1700000100]", injected)

            dst_client_live.cleanup_modsettings_fence(
                modsettings,
                pid=live_pid,
                alive_fn=lambda pid: pid == live_pid,
            )
            self.assertEqual(modsettings.read_text(encoding="utf-8"), user_head + user_tail)

            # Active foreign PID lease must be rejected; dead foreign PID lease must be reclaimed.
            lease_file = mods_dir / ".dst_studio_client_live.lease"
            lease_file.write_text(json.dumps({"pid": 424242, "tag": "other", "ts": 1700000200}), encoding="utf-8")
            with mock.patch.object(dst_client_live, "_is_pid_alive", return_value=True):
                acquired, dead = dst_client_live._claim_client_lease(mods_dir, "mine")
            self.assertFalse(acquired)
            self.assertEqual(dead, [])

            with mock.patch.object(dst_client_live, "_is_pid_alive", return_value=False):
                acquired, dead = dst_client_live._claim_client_lease(mods_dir, "mine")
            self.assertTrue(acquired)
            self.assertEqual(dead, [424242])

    def test_autofix_leaves_semantic_lua_errors_untouched_and_returns_review_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mod_dir = Path(tmp) / "semantic_mod"
            (mod_dir / "scripts" / "prefabs").mkdir(parents=True)
            modinfo_src = (
                'name = "SemanticGuard"\n'
                'version = "1.0.0"\n'
                'api_version = 10\n'
                'dst_compatible = true\n'
                'all_clients_require_mod = true\n'
                'client_only_mod = false\n'
            )
            modmain_src = (
                'local TECH = GLOBAL.TECH\n'
                'PrefabFiles = { "bad_item" }\n'
                'RegisterInventoryItemAtlas("images/bad_item.xml", "bad_item.tex")\n'
                'AddRecipe2("bad_item", {}, TECH.SCIENCE_ON, {})\n'
                'TUNING.BAD_ITEM_UNBOUND = 1\n'
            )
            prefab_src = (
                'local assets = { Asset("ANIM", "anim/backpack.zip") }\n'
                'local function fn()\n'
                '    local inst = CreateEntity()\n'
                '    inst.entity:AddTransform()\n'
                '    inst.entity:AddAnimState()\n'
                '    inst.entity:AddNetwork()\n'
                '    inst.AnimState:SetBank("backpack")\n'
                '    inst.AnimState:SetBuild("backpack")\n'
                '    inst.entity:SetPristine()\n'
                '    if not TheWorld.ismastersim then return inst end\n'
                '    inst:AddComponent("inspectable")\n'
                '    return inst\n'
                'end\n'
                'return Prefab("bad_item", fn, assets)\n'
            )
            files = {
                mod_dir / "modinfo.lua": modinfo_src.encode("utf-8"),
                mod_dir / "modmain.lua": modmain_src.encode("utf-8"),
                mod_dir / "scripts" / "prefabs" / "bad_item.lua": prefab_src.encode("utf-8"),
            }
            for path, raw in files.items():
                path.write_bytes(raw)

            result = dst_autofix.run_autofix(mod_dir)
            self.assertEqual(result["status"], "NEEDS_REVIEW")
            self.assertIn(result["code"], {"NEEDS_REVIEW", "STATIC_FAIL"})
            self.assertEqual(result["applied_fixes"], [])
            for path, raw in files.items():
                self.assertEqual(path.read_bytes(), raw, msg=f"semantic file mutated: {path.name}")
            codes = {item.get("code") for item in result["findings"]}
            self.assertIn("AUTO_REVIEW_TECH_IDENTIFIER", codes)
            self.assertIn("AUTO_REVIEW_ATLAS_RESOLVEFILEPATH", codes)
            self.assertIn("AUTO_REVIEW_BACKPACK_ANIMATION", codes)
            self.assertTrue(
                any(item.get("safe_fix_candidates") for item in result["findings"]),
                msg=f"expected safe_fix_candidates in findings, got {result['findings']}",
            )

    def test_udp_port_lease_concurrency_and_telemetry_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lease_dir = Path(tmp) / "leases"

            def lease_one(_: int) -> list[int]:
                return dst_envelope.lease_udp_ports((11400, 11440), count=1, lease_dir=lease_dir, ttl_s=60.0)

            with ThreadPoolExecutor(max_workers=8) as pool:
                batches = list(pool.map(lease_one, range(8)))
            ports = [batch[0] for batch in batches]
            self.assertEqual(len(ports), 8)
            self.assertEqual(len(set(ports)), 8)
            dst_envelope.release_udp_ports(ports, lease_dir=lease_dir)

            mod_dir = Path(tmp) / "telemetry_mod"
            mod_dir.mkdir()
            store = dst_envelope.RunStore(mod_dir, runs_root=Path(tmp) / "runs")
            run_id = store.create_run_id()
            path = store.save_telemetry(
                run_id,
                {
                    "raw_log_bytes": 12000,
                    "envelope_bytes": 1500,
                    "headless_server_boots": 1,
                    "gui_client_boots": 0,
                    "wall_time_ms": {"static_ms": 120, "server_ms": 9800, "client_live_ms": 0, "total_ms": 9920},
                    "autofix_applied_codes": ["AF01_UTF8_BOM_STRIP"],
                },
            )
            payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(payload["compression_ratio"], 8.0)
            self.assertEqual(payload["headless_server_boots"], 1)
            self.assertEqual(payload["wall_time_ms"]["server_ms"], 9800)
            self.assertEqual(payload["autofix_applied_codes"], ["AF01_UTF8_BOM_STRIP"])


if __name__ == "__main__":
    unittest.main()
