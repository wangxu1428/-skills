from __future__ import annotations

import importlib.util
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]
SLOT_AGENT_PATH = ROOT / "scripts" / "dst_slot_agent.py"
spec = importlib.util.spec_from_file_location("dst_slot_agent", SLOT_AGENT_PATH)
slot_agent = importlib.util.module_from_spec(spec)
import sys
sys.modules[spec.name] = slot_agent
spec.loader.exec_module(slot_agent)


class _MockOpenAI(BaseHTTPRequestHandler):
    outputs: list[str] = []
    requests: list[dict] = []

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        type(self).requests.append(body)
        content = type(self).outputs.pop(0)
        payload = {"id": "mock", "object": "chat.completion", "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}
        encoded = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def log_message(self, fmt, *args):
        pass


class SlotAgentHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _MockOpenAI)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.server.server_port}/v1"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)

    def setUp(self):
        _MockOpenAI.outputs = []
        _MockOpenAI.requests = []

    def _seed_mod(self):
        temp = tempfile.TemporaryDirectory()
        root = Path(temp.name)
        (root / "modinfo.lua").write_text(
            'name = "Slot test"\nauthor = "Tester"\nversion = "1.0.0"\napi_version = 10\n'
            'dst_compatible = true\nclient_only_mod = false\nall_clients_require_mod = false\n',
            encoding="utf-8",
        )
        (root / "scripts" / "prefabs").mkdir(parents=True)
        lua = (
            "local function fn()\n"
            "    local inst = CreateEntity()\n"
            "    inst.entity:SetPristine()\n"
            "    if not TheWorld.ismastersim then\n"
            "        return inst\n"
            "    end\n"
            "    -- TODO_EDIT_HERE: internal tweak\n"
            "    inst.slot_value = 0\n"
            "    MakeHauntableLaunch(inst)\n"
            "    return inst\n"
            "end\n"
            'return Prefab("slot_test", fn)\n'
        )
        prefab = root / "scripts" / "prefabs" / "slot_test.lua"
        prefab.write_bytes(lua.encode("utf-8"))
        return temp, root, prefab, prefab.read_bytes()

    def _llm(self, content, *, force_hub=False):
        hub_path = ROOT / "scripts" / "dst_llm_hub.py"
        if hub_path.is_file() and importlib.util.find_spec("urllib"):
            hub_spec = importlib.util.spec_from_file_location("dst_llm_hub", hub_path)
            hub = importlib.util.module_from_spec(hub_spec)
            sys.modules[hub_spec.name] = hub
            hub_spec.loader.exec_module(hub)
            def responder(messages, **kwargs):
                return hub.chat_completion(messages, profile_id=kwargs.get("profile_id"),
                    overrides={"base_url": self.base_url, "api_key": "test-key", "model": "mock-7b", "mode": "openai"},
                    temperature=kwargs.get("temperature", 0.2), max_tokens=kwargs.get("max_tokens", 2048),
                    timeout=kwargs.get("timeout", 60), config_dir=kwargs.get("config_dir"))
            return responder
        # Before the hub is checked in, exercise the identical local OpenAI HTTP contract.
        import urllib.request
        def responder(messages, **kwargs):
            request = urllib.request.Request(self.base_url + "/chat/completions",
                data=json.dumps({"model": "mock-7b", "messages": messages, "temperature": 0.2, "max_tokens": 2048}).encode(),
                headers={"Authorization": "Bearer test-key", "Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(request, timeout=10) as response:
                payload = json.loads(response.read().decode())
            return {"ok": True, "content": payload["choices"][0]["message"]["content"], "model": "mock-7b",
                    "provider": "mock", "usage": payload.get("usage", {}), "latency_ms": 0, "error": None}
        return responder

    def _run_http(self, root, output_list, **kwargs):
        _MockOpenAI.outputs = list(output_list)
        return slot_agent.run_slot_agent(root, instruction="adjust slot safely", llm_fn=self._llm(""), **kwargs)

    def test_one_round_pass_preserves_bytes_outside_slot_and_strict_lint(self):
        temp, root, prefab, original = self._seed_mod()
        try:
            slot = slot_agent.extract_slots(root)[0]
            response = json.dumps({"patches": [{"slot_id": slot.slot_id, "code": "    inst.slot_value = 42\n"}]})
            result = self._run_http(root, [response], max_rounds=1)
            changed = prefab.read_bytes()
            original_bytes = original
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["status"], "PASS")
            self.assertTrue(result["lint_result"]["ok"])
            self.assertEqual(changed[:slot.start_offset], original_bytes[:slot.start_offset])
            self.assertEqual(changed[slot.start_offset + len(b"    inst.slot_value = 42\n"):], original_bytes[slot.end_offset:])
            self.assertEqual(len(_MockOpenAI.requests), 1)
        finally:
            temp.cleanup()

    def test_lint_error_is_fed_back_then_fixed(self):
        temp, root, prefab, _ = self._seed_mod()
        try:
            slot = slot_agent.extract_slots(root)[0]
            bad = json.dumps({"patches": [{"slot_id": slot.slot_id, "code": "    local =\n"}]})
            good = json.dumps({"patches": [{"slot_id": slot.slot_id, "code": "    inst.slot_value = 9\n"}]})
            result = self._run_http(root, [bad, good], max_rounds=2)
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["rounds_used"], 2)
            self.assertFalse(result["rounds_log"][0]["ok"])
            second_prompt = _MockOpenAI.requests[1]["messages"][1]["content"]
            self.assertIn("Previous round failure", second_prompt)
            self.assertIn("LUA_SYNTAX_ERROR", second_prompt)
        finally:
            temp.cleanup()

    def test_unknown_slot_is_rejected_without_file_damage(self):
        temp, root, prefab, original = self._seed_mod()
        try:
            response = json.dumps({"patches": [{"slot_id": "scripts/prefabs/slot_test.lua#slot_99", "code": "local x = 1"}]})
            result = self._run_http(root, [response], max_rounds=1)
            self.assertFalse(result["ok"])
            self.assertIn("unknown slot_id", result["last_error"])
            self.assertEqual(prefab.read_bytes(), original)
        finally:
            temp.cleanup()

    def test_three_failed_rounds_atomically_restore_initial_bytes(self):
        temp, root, prefab, original = self._seed_mod()
        try:
            slot = slot_agent.extract_slots(root)[0]
            bad = json.dumps({"patches": [{"slot_id": slot.slot_id, "code": "    local =\n"}]})
            result = self._run_http(root, [bad, bad, bad], max_rounds=3)
            self.assertFalse(result["ok"])
            self.assertEqual(result["status"], "NEEDS_REVIEW")
            self.assertEqual(len(result["rounds_log"]), 3)
            self.assertEqual(prefab.read_bytes(), original)
        finally:
            temp.cleanup()

    def test_external_lua_symlink_is_ignored(self):
        temp, root, prefab, _ = self._seed_mod()
        outside_dir = tempfile.TemporaryDirectory()
        outside = Path(outside_dir.name) / "outside.lua"
        external_content = b"-- TODO_EDIT_HERE: outside\nreturn os.execute('bad')\n"
        outside.write_bytes(external_content)
        link = root / "scripts" / "prefabs" / "linked.lua"
        try:
            try:
                os.symlink(outside, link)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"file symlinks unavailable: {exc}")
            slot = slot_agent.extract_slots(root)[0]
            response = json.dumps({"patches": [{"slot_id": slot.slot_id, "code": "    inst.slot_value = 2\n"}]})
            result = self._run_http(root, [response], max_rounds=1)
            self.assertTrue(result["ok"], result)
            self.assertTrue(link.is_symlink())
            self.assertEqual(outside.read_bytes(), external_content)
        finally:
            temp.cleanup()
            outside_dir.cleanup()

    def test_full_file_boundary_attack_is_rejected(self):
        temp, root, prefab, original = self._seed_mod()
        try:
            slot = slot_agent.extract_slots(root)[0]
            attack = "local inst = CreateEntity()\ninst.entity:SetPristine()\nreturn Prefab('x')"
            response = json.dumps({"patches": [{"slot_id": slot.slot_id, "code": attack}]})
            result = self._run_http(root, [response], max_rounds=1)
            self.assertFalse(result["ok"])
            self.assertIn("forbidden", result["last_error"])
            self.assertEqual(prefab.read_bytes(), original)
        finally:
            temp.cleanup()


    def test_three_segment_slot_id_line_map_and_pluggable_verifier(self):
        temp, root, prefab, _ = self._seed_mod()
        try:
            slot = slot_agent.extract_slots(root)[0]
            self.assertEqual(slot.slot_id, "scripts/prefabs/slot_test.lua::master_postinit::slot_1")
            self.assertEqual(slot.legacy_slot_id, "scripts/prefabs/slot_test.lua#slot_1")
            calls = []

            def runtime_probe_verifier(mod_root, line_map, *, game_home=None):
                calls.append(len(calls) + 1)
                text = (mod_root / "scripts" / "prefabs" / "slot_test.lua").read_text(encoding="utf-8")
                if "slot_value = 99" not in text:
                    hit = slot_agent.lookup_slot_by_line(line_map, "scripts/prefabs/slot_test.lua", slot.start_line)
                    return slot_agent.VerifyResult(
                        passed=False,
                        stage="runtime_server",
                        slot_id=hit,
                        line_no=slot.start_line,
                        error_msg="runtime smoke check expects slot_value = 99",
                        doctor_prescription="set inst.slot_value = 99",
                    )
                return slot_agent.VerifyResult(passed=True, stage="runtime_server")

            r1 = json.dumps({"patches": [{"slot_id": slot.legacy_slot_id, "code": "    inst.slot_value = 1\n"}]})
            r2 = json.dumps({"patches": [{"slot_id": slot.slot_id, "code": "    inst.slot_value = 99\n"}]})
            result = self._run_http(
                root,
                [r1, r2],
                max_rounds=2,
                verifiers=[slot_agent._verify_static_lint, slot_agent._verify_asset_audit, runtime_probe_verifier],
            )
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["rounds_used"], 2)
            self.assertEqual(len(calls), 2)
            self.assertEqual(
                slot_agent.lookup_slot_by_line(result["slot_line_map"], "scripts/prefabs/slot_test.lua", slot.start_line),
                slot.slot_id,
            )
            self.assertEqual([v["stage"] for v in result["verify_results"]], ["static_lint", "asset_audit", "runtime_server"])
        finally:
            temp.cleanup()
    def test_runtime_smoke_verifier_uses_doctor_and_repairs_staged_traceback(self):
        temp, root, prefab, _ = self._seed_mod()
        try:
            slot = slot_agent.extract_slots(root)[0]
            round_one = json.dumps({"patches": [{"slot_id": slot.slot_id, "code":
                "    local target = inst\n    local hp = target.components.health.currenthealth\n"}]})
            round_two = json.dumps({"patches": [{"slot_id": slot.slot_id, "code":
                "    local target = inst\n    if target.components.health ~= nil then\n"
                "        inst.slot_value = target.components.health.currenthealth\n    end\n"}]})
            runner_calls = []

            def runner_fn(mod_root, *, game_home=None, timeout=0, smoke=False):
                runner_calls.append((game_home, timeout, smoke))
                text = (mod_root / "scripts" / "prefabs" / "slot_test.lua").read_text(encoding="utf-8")
                if "if target.components.health ~= nil then" in text:
                    return {"ok": True, "smoke_report": {"ok": True}}
                return {
                    "ok": False,
                    "first_lua_error": {
                        "file": "../mods/__dst_qa_deadbeef_slot_test/scripts/prefabs/slot_test.lua",
                        "line": slot.start_line + 1,
                        "headline": "attempt to index field 'health' (a nil value)",
                        "stack_traceback": "../mods/__dst_qa_deadbeef_slot_test/scripts/prefabs/slot_test.lua:{}: in function 'fn'".format(slot.start_line + 1),
                    },
                    "smoke_report": {"ok": False, "summary": "server Lua crash"},
                }

            verifier = slot_agent.make_runtime_smoke_verifier(timeout=17, runner_fn=runner_fn)
            result = self._run_http(root, [round_one, round_two], max_rounds=2,
                verifiers=[slot_agent._verify_static_lint, slot_agent._verify_asset_audit, verifier])
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["rounds_used"], 2)
            self.assertEqual([item[2] for item in runner_calls], [True, True])
            first_runtime = result["rounds_log"][0]["verify_results"][-1]
            self.assertEqual(first_runtime["stage"], "runtime_server")
            self.assertEqual(first_runtime["slot_id"], slot.slot_id)
            self.assertTrue(first_runtime["doctor_prescription"])
            self.assertIn("if target.components.health ~= nil then", prefab.read_text(encoding="utf-8"))
        finally:
            temp.cleanup()

    def test_runtime_repair_limit_rolls_back_files(self):
        temp, root, prefab, original = self._seed_mod()
        try:
            slot = slot_agent.extract_slots(root)[0]
            contents = [
                json.dumps({"patches": [{"slot_id": slot.slot_id, "code": f"    inst.slot_value = {value}\n"}]})
                for value in (1, 2, 3)
            ]
            runtime_calls = []

            def runtime_fail(*args, **kwargs):
                runtime_calls.append(1)
                return slot_agent.VerifyResult(passed=False, stage="runtime_server",
                    slot_id=slot.slot_id, error_msg="persistent server crash")

            result = self._run_http(root, contents, max_rounds=3, max_runtime_repairs=2,
                verifiers=[slot_agent._verify_static_lint, slot_agent._verify_asset_audit, runtime_fail])
            self.assertFalse(result["ok"])
            self.assertEqual(result["status"], "NEEDS_REVIEW")
            self.assertEqual(result["rounds_used"], 3)
            self.assertEqual(len(runtime_calls), 3)
            self.assertEqual(prefab.read_bytes(), original)
            self.assertIn("runtime repair limit exceeded", result["last_error"])
        finally:
            temp.cleanup()


if __name__ == "__main__":
    unittest.main()
