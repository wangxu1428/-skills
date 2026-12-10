from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
import unittest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import dst_autofix
import dst_content_pack
import dst_envelope
import dst_lint


class TestEnvelope(unittest.TestCase):
    def test_workspace_revision_is_deterministic_and_skips_generated_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "b.txt").write_bytes(b"b")
            (root / "a").mkdir()
            (root / "a" / "one.lua").write_bytes(b"one")
            first = dst_envelope.compute_workspace_revision(root)
            self.assertEqual(first, dst_envelope.compute_workspace_revision(root))
            self.assertTrue(first.startswith("sha256:"))
            for name in (".dst_studio_runs", ".git", "__pycache__", ".tmp-cache"):
                (root / name).mkdir()
                (root / name / "ignored").write_bytes(b"ignore")
            self.assertEqual(first, dst_envelope.compute_workspace_revision(root))
            (root / "b.txt").write_bytes(b"changed")
            self.assertNotEqual(first, dst_envelope.compute_workspace_revision(root))

    def test_run_store_evidence_envelope_idempotency_and_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = dst_envelope.RunStore(tmp)
            run_id = store.create_run_id()
            saved = store.save_evidence(run_id, "long-log", "0123456789" * 1000)
            self.assertTrue(Path(saved).is_file())
            part = store.read_evidence(run_id, "long-log", offset=7, max_chars=24)
            self.assertTrue(part["ok"])
            self.assertEqual("789012345678901234567890", part["content"])
            self.assertTrue(part["truncated"])
            self.assertEqual(10000, part["total_chars"])
            store.save_evidence(run_id, "detail", {"answer": 42})
            self.assertIn('"answer": 42', store.read_evidence(run_id, "detail")["content"])
            envelope = dst_envelope.make_envelope(tool="unit", status="PASS", code="OK", summary="ok")
            store.save_envelope(run_id, envelope)
            self.assertEqual(envelope, store.load_envelope(run_id))
            self.assertIsNone(store.check_idempotency("op-1"))
            store.record_idempotency("op-1", envelope)
            self.assertEqual(envelope, store.check_idempotency("op-1"))
            self.assertIsNone(store.get_cache("key-1"))
            store.set_cache("key-1", {"result": "cached"})
            self.assertEqual({"result": "cached"}, store.get_cache("key-1"))

    def test_file_mutex_excludes_threads_and_times_out_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "run.lock"
            with dst_envelope.FileMutex(path):
                self.assertGreaterEqual(path.stat().st_size, 1)
                with self.assertRaises(TimeoutError):
                    with dst_envelope.FileMutex(path, timeout_s=0.04):
                        self.fail("nested mutex unexpectedly acquired")
            with dst_envelope.FileMutex(path, timeout_s=0.1):
                self.assertTrue(path.is_file())

    def test_concurrent_idempotency_claims_and_revision_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runs = Path(tmp) / "runs"
            store = dst_envelope.RunStore(tmp, runs_root=runs)
            status, existing = store.claim_or_replay_idempotency("new-op", "rev-a", base_revision="rev-old")
            self.assertEqual(("REVISION_MISMATCH", None), (status, existing))
            self.assertIsNone(store.check_idempotency("new-op"))

            def claim(_: int) -> str:
                return store.claim_or_replay_idempotency("shared-op", "rev-a", base_revision="rev-a")[0]

            with ThreadPoolExecutor(max_workers=12) as pool:
                statuses = list(pool.map(claim, range(24)))
            self.assertEqual(1, statuses.count("CLAIMED"))
            self.assertEqual(23, statuses.count("REPLAY"))
            status, prior = store.claim_or_replay_idempotency("shared-op", "rev-b", base_revision="rev-a")
            self.assertEqual("REVISION_MISMATCH", status)
            self.assertEqual("CLAIMED", prior["state"])
            store.record_idempotency("shared-op", {"status": "PASS", "code": "OK"})
            status, prior = store.claim_or_replay_idempotency("shared-op", "rev-b", base_revision="rev-a")
            self.assertEqual("REPLAY", status)
            self.assertEqual("COMPLETED", prior["state"])
            self.assertEqual("REVISION_MISMATCH", store.claim_or_replay_idempotency(
                "shared-op", "rev-b", base_revision="rev-b")[0])

            def record(index: int) -> None:
                store.record_idempotency(f"op-{index}", {"index": index})

            with ThreadPoolExecutor(max_workers=12) as pool:
                list(pool.map(record, range(64)))
            ledger = json.loads((runs / "idempotency.json").read_text(encoding="utf-8"))
            self.assertEqual(65, len(ledger))
            self.assertEqual(set(range(64)), {ledger[f"op-{i}"]["index"] for i in range(64)})

    def test_udp_port_leases_prune_release_and_skip_active(self) -> None:
        self.assertTrue(dst_envelope.is_pid_alive(os.getpid()))
        self.assertFalse(dst_envelope.is_pid_alive(2_147_483_647))
        with tempfile.TemporaryDirectory() as tmp:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
            lease_file = Path(tmp) / "udp_port_leases.json"
            lease_file.write_text(json.dumps({str(port): {"pid": 2_147_483_647, "expires_at": time.time() + 60}}), encoding="utf-8")
            leased = dst_envelope.lease_udp_ports((port, port), lease_dir=tmp)
            self.assertEqual([port], leased)
            self.assertEqual([], dst_envelope.lease_udp_ports((port, port), lease_dir=tmp))
            dst_envelope.release_udp_ports(leased, lease_dir=tmp)
            self.assertEqual([port], dst_envelope.lease_udp_ports((port, port), lease_dir=tmp))
            dst_envelope.release_udp_ports([port], lease_dir=tmp)
            self.assertEqual({}, json.loads(lease_file.read_text(encoding="utf-8")))

    def test_telemetry_schema_and_compact_envelope_metrics(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = dst_envelope.RunStore(tmp, runs_root=Path(tmp) / "runs")
            path = store.save_telemetry("run-1", {
                "raw_log_bytes": 1000, "envelope_bytes": 125,
                "headless_server_boots": 2, "gui_client_boots": 1,
                "wall_time_ms": {"static_ms": 10, "server_ms": 20, "client_live_ms": 30, "total_ms": 60},
                "autofix_applied_codes": ["AF01_UTF8_BOM_STRIP"],
            })
            value = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(8.0, value["compression_ratio"])
            self.assertEqual(1000, value["raw_log_bytes"])
            self.assertEqual(60, value["wall_time_ms"]["total_ms"])
            self.assertEqual(["AF01_UTF8_BOM_STRIP"], value["autofix_applied_codes"])
            metrics = {"raw_log_bytes": 1000, "envelope_bytes": 125, "compression_ratio": 8.0}
            envelope = dst_envelope.make_envelope(tool="unit", status="PASS", code="OK", summary="ok", metrics=metrics)
            self.assertEqual(metrics, envelope["metrics"])

    def test_next_read_excerpt_and_candidates_are_bounded(self) -> None:
        result = dst_envelope.resolve_next_read(["STRICT_GLOBAL_READ"], Path(__file__).resolve().parent.parent)
        self.assertIsNotNone(result)
        self.assertEqual("skills/dst-mod-architecture/SKILL.md", result["path"])
        self.assertEqual("核心不变量", result["section"])
        self.assertGreater(len(result["excerpt"]), 0)
        self.assertLessEqual(len(result["excerpt"]), 350)
        with tempfile.TemporaryDirectory() as tmp:
            fallback = dst_envelope.resolve_next_read(["RPC_HANDLER_MISSING"], tmp)
            self.assertIsNotNone(fallback)
            self.assertLessEqual(len(fallback["excerpt"]), 350)
            self.assertIn("server", fallback["excerpt"])
        choices = dst_envelope.build_candidates({"code": "MISSING_ISMASTERSIM_GUARD"})
        self.assertGreater(len(choices), 0)
        self.assertLessEqual(len(choices), 3)


class AutofixTestCase(unittest.TestCase):
    def make_mod(self) -> Path:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        (root / "modinfo.lua").write_bytes(
            b'name = "Autofix Test"\nauthor = "Tests"\nversion = "1.0.0"\n'
            b'api_version = 10\ndst_compatible = true\n'
        )
        (root / "modmain.lua").write_bytes(b"PrefabFiles = {}\n")
        return root

    def lint_has_no_errors(self, root: Path) -> None:
        result = dst_lint.lint_target(root)
        errors = [item for item in result["issues"] if item["severity"] == "error"]
        self.assertEqual([], errors, msg=json.dumps(errors, ensure_ascii=False))

    def test_whitelist_contains_only_three_mechanical_rules(self) -> None:
        self.assertEqual([
            "AF01_UTF8_BOM_STRIP", "AF02_DETERMINISTIC_FORMAT_CLEAN", "AF03_REBUILD_GENERATED_MANIFEST",
        ], [item["id"] for item in dst_autofix.AUTOFIX_RULES])

    def test_af01_bom_strip_is_idempotent_and_records_metrics(self) -> None:
        root = self.make_mod()
        target = root / "scripts" / "bom.lua"
        target.parent.mkdir()
        target.write_bytes(b"\xef\xbb\xbfreturn true\n")
        first = dst_autofix.run_autofix(root, rules=["AF01_UTF8_BOM_STRIP"])
        self.assertEqual("PASS", first["status"], msg=json.dumps(first["findings"], ensure_ascii=False))
        self.assertEqual(["AF01_UTF8_BOM_STRIP"], first["metrics"]["autofix_applied_codes"])
        self.assertEqual(b"return true\n", target.read_bytes())
        second = dst_autofix.run_autofix(root, rules=["AF01_UTF8_BOM_STRIP"])
        self.assertEqual([], second["applied_fixes"])
        self.assertEqual([], second["metrics"]["autofix_applied_codes"])

    def test_af02_deterministic_format_cleanup_is_idempotent(self) -> None:
        root = self.make_mod()
        target = root / "scripts" / "format.lua"
        target.parent.mkdir()
        target.write_bytes(b"local text = [=[\r\nvalue  \r\n]=]\r\nreturn true  \r\n-- clean\t\r\n\r\n")
        result = dst_autofix.run_autofix(root, rules=["AF02_DETERMINISTIC_FORMAT_CLEAN"])
        self.assertEqual("PASS", result["status"], msg=json.dumps(result["findings"], ensure_ascii=False))
        self.assertEqual(b"local text = [=[\nvalue  \n]=]\nreturn true\n-- clean\n", target.read_bytes())
        self.assertEqual(["AF02_DETERMINISTIC_FORMAT_CLEAN"], result["metrics"]["autofix_applied_codes"])
        second = dst_autofix.run_autofix(root, rules=["AF02_DETERMINISTIC_FORMAT_CLEAN"])
        self.assertEqual([], second["applied_fixes"])

    def test_af03_rebuilds_only_from_a_valid_content_pack_and_is_idempotent(self) -> None:
        root = self.make_mod()
        pack = dst_content_pack.sample_pack(2)
        (root / "content_pack.json").write_text(json.dumps(pack, ensure_ascii=False, indent=2), encoding="utf-8")
        first = dst_autofix.run_autofix(root, rules=["AF03_REBUILD_GENERATED_MANIFEST"])
        self.assertEqual("PASS", first["status"], msg=json.dumps(first["findings"], ensure_ascii=False))
        self.assertIn("AF03_REBUILD_GENERATED_MANIFEST", first["metrics"]["autofix_applied_codes"])
        generated = root / "scripts" / f"{pack['mod_id']}_defs.lua"
        self.assertTrue(generated.is_file())
        self.lint_has_no_errors(root)
        second = dst_autofix.run_autofix(root, rules=["AF03_REBUILD_GENERATED_MANIFEST"])
        self.assertEqual([], second["applied_fixes"])

    def test_invalid_content_pack_is_review_only(self) -> None:
        root = self.make_mod()
        (root / "content_pack.json").write_text('{"schema_version": 1}', encoding="utf-8")
        result = dst_autofix.run_autofix(root, rules=["AF03_REBUILD_GENERATED_MANIFEST"])
        self.assertEqual("NEEDS_REVIEW", result["status"])
        self.assertTrue(any(item["code"].startswith("CONTENT_PACK_") for item in result["findings"]))
        self.assertTrue(all(len(item["safe_fix_candidates"]) <= 3 for item in result["findings"]))

    def test_dry_run_proposes_formatting_without_writing(self) -> None:
        root = self.make_mod()
        source = root / "modmain.lua"
        source.write_bytes(b"PrefabFiles = {}  ")
        before = source.read_bytes()
        result = dst_autofix.run_autofix(root, dry_run=True, rules=["AF02_DETERMINISTIC_FORMAT_CLEAN"])
        self.assertEqual(before, source.read_bytes())
        self.assertTrue(any(item["rule"] == "AF02_DETERMINISTIC_FORMAT_CLEAN" for item in result["applied_fixes"]))
        self.assertEqual([], result["metrics"]["autofix_applied_codes"])

    def test_semantic_and_identifier_findings_are_review_only(self) -> None:
        root = self.make_mod()
        (root / "modinfo.lua").write_bytes(b'name = "x"\nauthor = "y"\nversion = "1.0.0"\n')
        main = root / "modmain.lua"
        main.write_bytes(
            b'PrefabFiles = {}\n'
            b'RegisterInventoryItemAtlas("images/badge.xml", "badge.tex")\n'
            b'Assets = { Asset("ATLAS", "images/badge.xml"), }\n'
            b'AddRecipe2("thing", {}, TECH.NONE)\n'
            b'modimport("scripts/item_atlas.lua")\n'
        )
        (root / "images").mkdir()
        (root / "images" / "badge.xml").write_text("<Atlas />\n", encoding="utf-8")
        (root / "images" / "badge.tex").write_bytes(b"tex")
        prefab = root / "scripts" / "prefabs" / "sample.lua"
        prefab.parent.mkdir(parents=True)
        prefab.write_bytes(
            b'local function fn(inst)\n'
            b'    inst.AnimState:SetBank("backpack")\n'
            b'    inst.AnimState:SetBuild("backpack")\n'
            b'    inst.entity:SetPristine()\n'
            b'    return inst\nend\n'
            b'local assets = { Asset("ANIM", "anim/backpack.zip"), }\n'
            b'local tech = TECH.SCIENCE_ON\nreturn Prefab("sample", fn, assets)\n'
        )
        originals = {path: path.read_bytes() for path in (main, prefab, root / "modinfo.lua")}
        result = dst_autofix.run_autofix(root)
        self.assertEqual("NEEDS_REVIEW", result["status"])
        self.assertIn(result["code"], {"NEEDS_REVIEW", "STATIC_FAIL"})
        codes = {item["code"] for item in result["findings"]}
        self.assertIn("AUTO_REVIEW_ATLAS_RESOLVEFILEPATH", codes)
        self.assertIn("AUTO_REVIEW_ATLAS_IMPORT_ORDER", codes)
        self.assertIn("AUTO_REVIEW_ASSET_PAIR", codes)
        self.assertIn("AUTO_REVIEW_BACKPACK_ANIMATION", codes)
        self.assertIn("AUTO_REVIEW_TECH_IDENTIFIER", codes)
        self.assertTrue(all(len(item.get("safe_fix_candidates", [])) <= 3 for item in result["findings"]))
        self.assertEqual(originals, {path: path.read_bytes() for path in originals})
        self.assertLessEqual(set(result["metrics"]["autofix_applied_codes"]), {"AF02_DETERMINISTIC_FORMAT_CLEAN"})

    def test_removed_semantic_rule_ids_are_rejected(self) -> None:
        root = self.make_mod()
        source = root / "modmain.lua"
        original = source.read_bytes()
        result = dst_autofix.run_autofix(root, rules=["AF09_TECH_TYPO_FIX"])
        self.assertEqual("FAIL", result["status"])
        self.assertEqual("AUTOFIX_UNKNOWN_RULE", result["code"])
        self.assertEqual(original, source.read_bytes())


if __name__ == "__main__":
    unittest.main()
