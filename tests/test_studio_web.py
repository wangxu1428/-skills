#!/usr/bin/env python3
"""Integration and security tests for scripts/dst_studio_web.py."""

from __future__ import annotations

import base64
import json
from pathlib import Path
import re
import struct
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zlib


REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import dst_locator  # noqa: E402
import dst_studio_web  # noqa: E402


def _make_fake_game_home(root: Path) -> Path:
    fake_home = root / "dst_game"
    (fake_home / "data").mkdir(parents=True, exist_ok=True)
    (fake_home / "mods").mkdir(parents=True, exist_ok=True)
    (fake_home / "version.txt").write_text("642000\n", encoding="utf-8")
    server_exe = dst_locator._candidate_dedicated_servers(fake_home)[0]
    server_exe.parent.mkdir(parents=True, exist_ok=True)
    server_exe.write_text("", encoding="utf-8")
    return fake_home


def _make_rgba_png_bytes(width: int = 4, height: int = 4) -> bytes:
    def chunk(kind: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)

    row = bytes((245, 158, 11, 255)) * width
    raw = b"".join(b"\x00" + row for _ in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


class TestDstStudioWeb(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.game_home = _make_fake_game_home(self.base)

        # Sample mod in fake mods/ for lint + remix tests
        self.sample_mod = self.game_home / "mods" / "sample_en_mod"
        (self.sample_mod / "scripts" / "prefabs").mkdir(parents=True)
        (self.sample_mod / "modinfo.lua").write_text(
            'name = "Sample English Mod"\n'
            'description = "Test mod"\n'
            'author = "Tester"\n'
            'version = "1.0.0"\n'
            "api_version = 10\n"
            "dst_compatible = true\n"
            "all_clients_require_mod = false\n"
            "client_only_mod = false\n",
            encoding="utf-8",
        )
        (self.sample_mod / "modmain.lua").write_text(
            "PrefabFiles = {}\nAssets = {}\n",
            encoding="utf-8",
        )
        (self.sample_mod / "scripts" / "strings.lua").write_text(
            'STRINGS.NAMES.SAMPLE_MAGIC_WAND = "Magic Wand"\n'
            'STRINGS.RECIPE_DESC.SAMPLE_MAGIC_WAND = "Sparkles nicely"\n',
            encoding="utf-8",
        )

        self.server = dst_studio_web.create_server(
            port=0,
            game_home=str(self.game_home),
            output_root=self.base / "studio_output",
            backup_root=self.base / "studio_backups",
            llm_config_dir=self.base / "llm_config",
            quiet=True,
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"
        self.token = self.server.studio_state.session_token

    def _stop_server(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def _request(
        self,
        method: str,
        path: str,
        *,
        body: bytes | dict | None = None,
        headers: dict[str, str] | None = None,
        include_token: bool = True,
    ) -> tuple[int, dict[str, str], bytes]:
        req_headers = dict(headers or {})
        if include_token:
            req_headers.setdefault("X-Studio-Token", self.token)
        data: bytes | None = None
        if isinstance(body, dict):
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json")
        elif isinstance(body, bytes):
            data = body
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            headers=req_headers,
            method=method,
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
        except urllib.error.HTTPError as err:
            return err.code, {k.lower(): v for k, v in err.headers.items()}, err.read()

    def test_v3_llm_slot_test_and_package_pipeline(self) -> None:
        st, _, raw = self._request("GET", "/api/llm/presets")
        self.assertEqual(st, 200)
        self.assertTrue(any(p["id"] == "deepseek" for p in json.loads(raw)["presets"]))

        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from unittest.mock import patch

        class MockHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                payload = json.dumps({"data": []}).encode()
                self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(payload))); self.end_headers(); self.wfile.write(payload)
            def do_POST(self):
                request = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
                prompt = request["messages"][-1]["content"]
                slots_json = prompt.rsplit("Slots: ", 1)[1]
                slots = json.loads(slots_json)
                patches = [{"slot_id": item["slot_id"], "code": item["code"]} for item in slots]
                content = json.dumps({"patches": patches})
                payload = json.dumps({"choices": [{"message": {"content": content}}]}).encode()
                self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(payload))); self.end_headers(); self.wfile.write(payload)
            def log_message(self, *_args): pass

        mock = ThreadingHTTPServer(("127.0.0.1", 0), MockHandler)
        mock_thread = threading.Thread(target=mock.serve_forever, daemon=True); mock_thread.start()
        self.addCleanup(lambda: (mock.shutdown(), mock.server_close(), mock_thread.join(timeout=3)))
        secret = "test-secret-key-never-echo"
        profile = {"id": "local-mock", "name": "Mock", "provider": "custom", "mode": "openai", "base_url": f"http://127.0.0.1:{mock.server_port}/v1", "model": "mock", "api_key": secret}
        st, _, raw = self._request("POST", "/api/llm/profiles", body=profile)
        self.assertEqual(st, 200, raw.decode())
        self.assertNotIn(secret.encode(), raw)
        self.assertNotEqual(json.loads(raw)["profile"]["api_key_masked"], secret)
        self.assertTrue(json.loads(raw)["profile"]["has_api_key"])
        self.assertNotIn("api_key", json.loads(raw)["profile"])
        st, _, raw = self._request("GET", "/api/llm/profiles")
        self.assertEqual(st, 200); self.assertNotIn(secret.encode(), raw)
        self.assertEqual(json.loads(raw)["profiles"][0]["has_api_key"], True)
        st, _, raw = self._request("POST", "/api/llm/ping", body={"profile_id": "local-mock"})
        self.assertEqual(st, 200, raw.decode()); self.assertTrue(json.loads(raw)["ping"]["ok"])

        spec = {"schema_version": 1, "template": "weapon", "mod_id": "pipeline_blade", "name": {"zh": "测试刃", "en": "Pipeline Blade"}, "author": "Tester", "version": "1.0.0", "asset_profile": "spear", "options": {"kind": "melee", "damage": 45, "durability": 200, "range": 1.5}, "recipe": {"tech": "SCIENCE_ONE", "ingredients": [{"item": "log", "count": 4}]}}
        st, _, raw = self._request("POST", "/api/slot-agent", body={"spec": spec, "instruction": "提升伤害", "profile_id": "local-mock"})
        self.assertEqual(st, 200, raw.decode()); slot = json.loads(raw)
        self.assertTrue(slot["agent"]["ok"]); self.assertTrue(slot["rounds_log"]); self.assertIn("modmain.lua", slot["files"])
        target = Path(slot["out_dir"])

        st, _, raw = self._request("POST", "/api/test-server", body={"mod_dir": str(self.base / "outside")})
        self.assertEqual(st, 403)
        with patch.object(dst_studio_web.dst_test_runner, "run_dedicated_test", return_value={"ok": True, "status": "PASS", "ready_marker": "mock", "elapsed_sec": 0.1, "log_tail": "ready"}):
            st, _, raw = self._request("POST", "/api/test-server", body={"mod_dir": str(target), "timeout": 10})
        self.assertEqual(st, 200); self.assertEqual(json.loads(raw)["test"]["status"], "PASS")
        self.assertIn(str(target.resolve()), self.server.studio_state.last_server_tests)
        st, _, raw = self._request("POST", "/api/slot-agent", body={"mod_dir": str(target), "instruction": "保留当前效果", "profile_id": "local-mock"})
        self.assertEqual(st, 200, raw.decode())
        self.assertNotIn(str(target.resolve()), self.server.studio_state.last_server_tests)
        with patch.object(dst_studio_web.dst_test_runner, "run_dedicated_test", return_value={"ok": True, "status": "PASS", "ready_marker": "mock", "elapsed_sec": 0.1, "log_tail": "ready"}):
            st, _, raw = self._request("POST", "/api/test-server", body={"mod_dir": str(target), "timeout": 10})
        self.assertEqual(st, 200)
        st, _, raw = self._request("POST", "/api/package", body={"mod_dir": str(target)})
        self.assertEqual(st, 200, raw.decode()); package = json.loads(raw)
        self.assertTrue(Path(package["zip_path"]).is_file()); self.assertEqual(len(package["sha256"]), 64); self.assertTrue(package["guide_text"])
        st, headers, raw = self._request("GET", "/api/package/download?id=" + package["package_id"])
        self.assertEqual(st, 200); self.assertEqual(headers["content-type"], "application/zip"); self.assertTrue(raw.startswith(b"PK"))
        st, _, _ = self._request("GET", "/api/package/download?id=../../secret")
        self.assertEqual(st, 404)
        st, _, raw = self._request("POST", "/api/llm/profiles/delete", body={"profile_id": "local-mock"})
        self.assertEqual(st, 200); self.assertTrue(json.loads(raw)["deleted"]["ok"])

    def test_index_html_and_security_headers(self) -> None:
        status, headers, raw = self._request("GET", "/", include_token=False)
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("content-type", ""))
        self.assertEqual(headers.get("cache-control"), "no-store")
        self.assertEqual(headers.get("x-content-type-options"), "nosniff")
        csp = headers.get("content-security-policy", "")
        self.assertIn("script-src 'nonce-", csp)
        html_text = raw.decode("utf-8")
        self.assertIn("饥荒联机版", html_text)
        self.assertNotIn("https://cdn", html_text)
        self.assertIn('id="icon-slot-canvas"', html_text)
        self.assertIn('id="enable-smoke-check"', html_text)
        self.assertIn('id="conflict-radar-panel"', html_text)
        self.assertIn("/api/conflict-radar", html_text)
        self.assertIn('role="tablist"', html_text)
        self.assertIn('id="tab-bricks"', html_text)
        self.assertIn('id="bricks-composer-panel"', html_text)
        self.assertIn('id="client-test-panel"', html_text)
        self.assertIn('id="publish-dryrun-panel"', html_text)
        self.assertIn("/api/bricks", html_text)
        self.assertIn("/api/client-test", html_text)
        self.assertIn("/api/publish/dry-run", html_text)
        m = re.search(r'<meta name="studio-token" content="([^"]+)"', html_text)
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1), self.token)

    def test_security_rejects_missing_token_bad_origin_and_malformed_json(self) -> None:
        status, _, body = self._request("GET", "/api/status", include_token=False)
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(body)["error"]["code"], "forbidden_token")

        status, _, body = self._request(
            "POST",
            "/api/parse-recipe",
            body={"text": "木头:4"},
            include_token=False,
        )
        self.assertEqual(status, 403)

        status, _, body = self._request(
            "POST",
            "/api/parse-recipe",
            body={"text": "木头:4"},
            headers={"Origin": "http://evil.example"},
        )
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(body)["error"]["code"], "forbidden_origin")

        status, _, body = self._request(
            "POST",
            "/api/parse-recipe",
            body=b'{"text": "a", "text": "b"}',
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 400)
        self.assertNotIn("Traceback", body.decode("utf-8"))

        status, _, _ = self._request(
            "POST",
            "/api/parse-recipe",
            body=b'{"text": NaN}',
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 400)

    def test_status_templates_and_prompt(self) -> None:
        st, _, raw = self._request("GET", "/api/status")
        self.assertEqual(st, 200)
        data = json.loads(raw)
        self.assertTrue(data["ok"])
        self.assertTrue(data["game_found"])
        self.assertEqual(data["game_build"], "642000")
        self.assertTrue(all(data["capabilities"].values()))

        st, _, raw = self._request("GET", "/api/templates")
        self.assertEqual(st, 200)
        tpls = json.loads(raw)
        ids = {t["id"] for t in tpls["templates"]}
        self.assertEqual(
            ids,
            {"tweak", "weapon", "armor", "food", "structure", "buff", "follower", "character", "client_hud", "native_hybrid"},
        )

        st, _, raw = self._request("GET", "/api/prompt")
        self.assertEqual(st, 200)
        prompt_data = json.loads(raw)
        self.assertIn("Don't Starve Together", prompt_data["prompt_text"])
        self.assertIn("第一步", prompt_data["prompt_text"])

    def test_parse_recipe_pack_tex_preview_and_generate_conflict_flow(self) -> None:
        # 1. Parse Chinese recipe
        st, _, raw = self._request(
            "POST",
            "/api/parse-recipe",
            body={"text": "木头:4,金块:2", "template": "weapon", "tech": "SCIENCE_ONE"},
        )
        self.assertEqual(st, 200, raw.decode("utf-8"))
        parsed = json.loads(raw)
        self.assertEqual(
            parsed["recipe"]["ingredients"],
            [{"item": "log", "count": 4}, {"item": "goldnugget", "count": 2}],
        )

        # 2. Pack Base64 PNG -> KTEX
        png_b64 = base64.b64encode(_make_rgba_png_bytes(4, 4)).decode("ascii")
        st, _, raw = self._request(
            "POST",
            "/api/pack-tex",
            body={"png_base64": f"data:image/png;base64,{png_b64}", "name": "moon_spear_icon", "size": 64},
        )
        self.assertEqual(st, 200, raw.decode("utf-8"))
        tex_res = json.loads(raw)
        self.assertEqual(tex_res["ktex_magic"], "KTEX")
        asset_id = tex_res["asset_id"]

        # 3. Preview with custom icon
        spec = {
            "schema_version": 1,
            "template": "weapon",
            "mod_id": "moon_spear",
            "name": {"zh": "月光长矛", "en": "Moon Spear"},
            "author": "Tester",
            "version": "1.0.0",
            "asset_profile": "spear",
            "options": {"kind": "melee", "damage": 45, "durability": 200, "range": 1.5},
            "recipe": parsed["recipe"],
        }
        st, _, raw = self._request("POST", "/api/preview", body={"spec": spec, "icon_asset_id": asset_id})
        self.assertEqual(st, 200, raw.decode("utf-8"))
        prev = json.loads(raw)
        self.assertTrue(prev["contract"]["ok"])
        self.assertIn("RegisterInventoryItemAtlas", prev["files"]["modmain.lua"])
        self.assertIn("images/inventoryimages/moon_spear_icon.tex", prev["binary_assets"])

        # 4. Generate & install cleanly
        st, _, raw = self._request(
            "POST",
            "/api/generate",
            body={"spec": spec, "icon_asset_id": asset_id, "install": True, "replace_confirmed": False},
        )
        self.assertEqual(st, 200, raw.decode("utf-8"))
        gen1 = json.loads(raw)
        self.assertEqual(gen1["mode"], "installed")
        self.assertTrue(gen1["lint"]["ok"])
        self.assertTrue(gen1["asset_audit"]["ok"])
        self.assertTrue((self.game_home / "mods" / "moon_spear" / "images" / "inventoryimages" / "moon_spear_icon.tex").is_file())

        # 5. Re-installing same mod without confirmation returns 409 conflict
        st, _, raw = self._request(
            "POST",
            "/api/generate",
            body={"spec": spec, "install": True, "replace_confirmed": False},
        )
        self.assertEqual(st, 409)
        self.assertEqual(json.loads(raw)["error"]["code"], "install_conflict")

        # 6. Confirming replacement backs up previous version and succeeds
        st, _, raw = self._request(
            "POST",
            "/api/generate",
            body={"spec": spec, "install": True, "replace_confirmed": True},
        )
        self.assertEqual(st, 200, raw.decode("utf-8"))
        gen2 = json.loads(raw)
        self.assertIsNotNone(gen2["backup_dir"])
        self.assertTrue(Path(gen2["backup_dir"]).is_dir())

    def test_doctor_paste_diagnosis(self) -> None:
        sample_log = (
            '[00:01:23]: [string "../mods/sample_mod/modmain.lua"]:18: variable \'MY_GLOBAL\' is not declared\n'
            "LUA ERROR stack traceback:\n"
            "\t=[C]:-1 in (field) error\n"
            "\t../mods/sample_mod/modmain.lua:18 in (chunk) main\n"
        )
        st, _, raw = self._request("POST", "/api/doctor", body={"mode": "paste", "text": sample_log})
        self.assertEqual(st, 200, raw.decode("utf-8"))
        doc = json.loads(raw)
        self.assertEqual(doc["status"], "diagnosed")
        self.assertGreaterEqual(len(doc["cards"]), 1)
        self.assertTrue(doc["cards"][0]["repair_template"])

    def test_conflict_radar_scans_registered_mods_and_rejects_invalid_keys(self) -> None:
        from unittest.mock import patch

        for folder, name in (("radar_alpha", r"Radar Alpha prefixC:\Users\Alice\Private prefix/home/alice/private"), ("radar_beta", "Radar Beta")):
            mod = self.game_home / "mods" / folder
            mod.mkdir()
            (mod / "modinfo.lua").write_text(f'name = "{name}"\nPrefabFiles = {{ "shared_prefab" }}\n', encoding="utf-8")
            (mod / "modmain.lua").write_text("PrefabFiles = {}\n", encoding="utf-8")

        status, _, raw = self._request("GET", "/api/mods")
        self.assertEqual(status, 200)
        keys = [m["mod_key"] for m in json.loads(raw)["mods"] if m["dir_name"].startswith("radar_")]
        self.assertEqual(len(keys), 2)
        status, _, raw = self._request("POST", "/api/conflict-radar", body={"mod_keys": keys, "timeout_ms": 5000})
        self.assertEqual(status, 200, raw.decode())
        result = json.loads(raw)
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["scanned_mods"]), 2)
        self.assertTrue(result["conflicts"])
        self.assertTrue(result["conflict_matrix"])
        conflict = next(c for c in result["conflicts"] if c["category"] == "duplicate_prefab")
        self.assertEqual(conflict["target"], "shared_prefab")
        self.assertTrue(all(not Path(loc["file"]).is_absolute() and ".." not in Path(loc["file"]).parts for loc in conflict["locations"]))
        for serialized in (json.dumps(result["conflicts"]), json.dumps(result["scanned_mods"])):
            self.assertNotIn(str(self.game_home), serialized)
            self.assertNotIn(r"C:\\Users\\Alice\\Private", serialized)
            self.assertNotIn("home/alice/private", serialized)

        for bad_key in ("not-a-key", "../../outside", "a" * 16):
            status, _, raw = self._request("POST", "/api/conflict-radar", body={"mod_keys": [bad_key]})
            self.assertEqual(status, 400 if bad_key in ("not-a-key", "../../outside") else 404, raw.decode())

    def test_pipeline_smoke_and_runtime_repair_options_are_forwarded(self) -> None:
        from unittest.mock import patch

        with patch.object(dst_studio_web.dst_test_runner, "run_dedicated_test", return_value={"ok": True, "status": "PASS", "smoke_report": {"steps": [{"step": "runtime", "status": "PASS"}]}}) as runner:
            status, _, raw = self._request("POST", "/api/test-server", body={"mod_dir": str(self.sample_mod), "timeout": 10, "smoke": True})
        self.assertEqual(status, 200, raw.decode())
        runner.assert_called_once()
        self.assertIs(runner.call_args.kwargs["smoke"], True)
        self.assertIn("smoke_report", json.loads(raw)["test"])

        with patch.object(dst_studio_web.dst_slot_agent, "run_slot_agent", return_value={"ok": True, "rounds_log": []}) as agent:
            status, _, raw = self._request("POST", "/api/slot-agent", body={"mod_dir": str(self.sample_mod), "instruction": "保留当前效果", "profile_id": "mock-profile", "runtime_smoke": True, "auto_repair": True, "max_runtime_repairs": 8})
        self.assertEqual(status, 200, raw.decode())
        kwargs = agent.call_args.kwargs
        self.assertEqual(kwargs["max_runtime_repairs"], 2)
        self.assertEqual(len(kwargs["verifiers"]), 3)
        self.assertEqual(kwargs["verifiers"][:2], [dst_studio_web.dst_slot_agent._verify_static_lint, dst_studio_web.dst_slot_agent._verify_asset_audit])

        spec = {"schema_version": 1, "template": "weapon", "mod_id": "no_side_effect", "name": {"zh": "测试刃", "en": "Test Blade"}, "author": "Tester", "version": "1.0.0", "asset_profile": "spear", "options": {"kind": "melee", "damage": 45, "durability": 200, "range": 1.5}, "recipe": {"tech": "SCIENCE_ONE", "ingredients": [{"item": "log", "count": 4}]}}
        output_root = self.server.studio_state.output_root
        before = {path.name for path in output_root.iterdir()} if output_root.exists() else set()
        status, _, raw = self._request("POST", "/api/slot-agent", body={"spec": spec, "instruction": "保留当前效果", "runtime_smoke": "yes"})
        self.assertEqual(status, 422, raw.decode())
        after = {path.name for path in output_root.iterdir()} if output_root.exists() else set()
        self.assertEqual(after, before)

    def test_mods_lint_and_remix_flow(self) -> None:
        st, _, raw = self._request("GET", "/api/mods")
        self.assertEqual(st, 200)
        mods = json.loads(raw)["mods"]
        target = next((m for m in mods if m["dir_name"] == "sample_en_mod"), None)
        self.assertIsNotNone(target)
        mod_key = target["mod_key"]
        self.assertRegex(mod_key, r"^[a-f0-9]{16}$")

        st, _, raw = self._request("POST", "/api/lint", body={"mod_key": mod_key})
        self.assertEqual(st, 200, raw.decode("utf-8"))
        self.assertTrue(json.loads(raw)["lint_ok"])

        st, _, raw = self._request("POST", "/api/remix/export", body={"mod_key": mod_key})
        self.assertEqual(st, 200, raw.decode("utf-8"))
        exported = json.loads(raw)
        self.assertEqual(exported["summary"]["total_strings"], 2)

        entries = exported["entries"]
        entries[0]["zh"] = "魔法魔杖"
        entries[1]["zh"] = "闪闪发光"

        # Dry-run preview first
        st, _, raw = self._request(
            "POST",
            "/api/remix/apply",
            body={"mod_key": mod_key, "translations": entries, "confirmed": False},
        )
        self.assertEqual(st, 200, raw.decode("utf-8"))
        dry = json.loads(raw)
        self.assertTrue(dry["preview"])
        self.assertFalse((self.sample_mod / "scripts" / "dst_studio_i18n_zh.lua").exists())

        # Confirmed apply
        st, _, raw = self._request(
            "POST",
            "/api/remix/apply",
            body={"mod_key": mod_key, "translations": entries, "confirmed": True},
        )
        self.assertEqual(st, 200, raw.decode("utf-8"))
        applied = json.loads(raw)
        self.assertTrue(applied["applied"])
        self.assertTrue(applied["lint"]["ok"])
        self.assertTrue((self.sample_mod / "scripts" / "dst_studio_i18n_zh.lua").is_file())
        self.assertTrue((self.sample_mod / "modmain.lua.bak").is_file())

    def test_v4_bricks_client_test_and_publish_dry_run_flow(self) -> None:
        # 1. GET /api/bricks returns all 25+ bricks with zero _root leakage
        st, _, raw = self._request("GET", "/api/bricks")
        self.assertEqual(st, 200, raw.decode("utf-8"))
        bricks_res = json.loads(raw)
        self.assertTrue(bricks_res["ok"])
        self.assertGreaterEqual(bricks_res["count"], 25)
        brick_ids = {b["id"] for b in bricks_res["bricks"]}
        self.assertEqual(bricks_res["count"], len(brick_ids))
        self.assertTrue({"hook_chain", "custom_recipe_station", "buff_hud_sync", "equip_slot_box", "farming_cooking"}.issubset(brick_ids))
        self.assertTrue(all("_root" not in b for b in bricks_res["bricks"]))

        # 2. POST /api/bricks/plan recommends bricks and base template
        st, _, raw = self._request(
            "POST",
            "/api/bricks/plan",
            body={"prompt": "右上角小地图 快捷键开关 拖拽记忆"},
        )
        self.assertEqual(st, 200, raw.decode("utf-8"))
        plan_res = json.loads(raw)
        self.assertTrue(plan_res["plan"]["ok"])
        self.assertTrue(len(plan_res["plan"]["brick_ids"]) >= 1)

        # 3. POST /api/bricks/add creates client_hud draft, composes bricks, passes strict lint
        st, _, raw = self._request(
            "POST",
            "/api/bricks/add",
            body={
                "create_draft": True,
                "template": "client_hud",
                "mod_id": "web_hud_demo",
                "mod_name": "工坊积木小地图",
                "brick_ids": ["hud_widget", "hotkey_guard", "draggable_persist"],
                "lint": True,
            },
        )
        self.assertEqual(st, 200, raw.decode("utf-8"))
        add_res = json.loads(raw)
        self.assertTrue(add_res["ok"])
        self.assertTrue(add_res["created_draft"])
        self.assertIn("hud_widget", add_res["installed_bricks"])
        self.assertIn("hotkey_guard", add_res["installed_bricks"])
        self.assertIn("draggable_persist", add_res["installed_bricks"])
        self.assertTrue(add_res["lint"]["ok"], add_res["lint"])
        self.assertTrue(all(not Path(p).is_absolute() for p in add_res["files_written"]))
        draft_dir = Path(add_res["out_dir"])
        self.assertTrue(draft_dir.is_dir())

        # 4. Client-only safety guard blocks worldgen_tile without force=True
        st, _, raw = self._request(
            "POST",
            "/api/bricks/add",
            body={"mod_dir": str(draft_dir), "brick_ids": ["worldgen_tile"], "force": False},
        )
        self.assertEqual(st, 422, raw.decode("utf-8"))
        self.assertEqual(json.loads(raw)["error"]["code"], "brick_error")

        # 5. POST /api/client-test verifies zh & en locales on the composed draft
        for locale in ("zh", "en"):
            st, _, raw = self._request(
                "POST",
                "/api/client-test",
                body={"mod_dir": str(draft_dir), "locale": locale},
            )
            self.assertEqual(st, 200, raw.decode("utf-8"))
            ct_res = json.loads(raw)
            report = ct_res["report"]
            self.assertIn(report["status"], {"PASS", "UNKNOWN"}, report)
            self.assertFalse(Path(report["mod_dir"]).is_absolute())
            if report["status"] == "PASS":
                self.assertEqual(report["phases"]["modinfo"], "PASS")
                self.assertEqual(report["phases"]["lifecycle"], "PASS")
                self.assertEqual(report.get("active_key_handlers_after_cleanup"), 0)

        # 6. POST /api/publish/dry-run validates exclusions and cleans temp staging
        (draft_dir / "modicon.xml").write_text(
            '<Atlas><Texture filename="modicon.tex" /><Elements><Element name="modicon.tex" u1="0" u2="1" v1="0" v2="1" /></Elements></Atlas>\n',
            encoding="utf-8",
        )
        (draft_dir / "modicon.tex").write_bytes(b"KTEX" + b"\x00" * 32)
        modinfo_path = draft_dir / "modinfo.lua"
        modinfo_txt = modinfo_path.read_text(encoding="utf-8")
        if "icon_atlas" not in modinfo_txt:
            modinfo_path.write_text(
                modinfo_txt + '\nicon_atlas = "modicon.xml"\nicon = "modicon.tex"\n',
                encoding="utf-8",
            )
        st, _, raw = self._request(
            "POST",
            "/api/publish/dry-run",
            body={"mod_dir": str(draft_dir), "visibility": "hidden", "auto_preview": True},
        )
        self.assertEqual(st, 200, raw.decode("utf-8"))
        pub_res = json.loads(raw)
        self.assertTrue(pub_res["dry_run"])
        self.assertTrue(pub_res["publish"]["ok"], pub_res["publish"])
        self.assertIn("dst_bricks_manifest.json", pub_res["publish"]["excluded_junk"])
        self.assertIn("modmain.lua", pub_res["publish"]["files"])
        self.assertNotIn("dst_bricks_manifest.json", pub_res["publish"]["files"])

        # 7. Security boundaries reject out-of-bounds mod_dir and invalid mod_key
        outside = self.game_home.parent / "outside_mod"
        outside.mkdir(exist_ok=True)
        (outside / "modinfo.lua").write_text('name = "Outside"\n', encoding="utf-8")
        for endpoint, extra in (
            ("/api/bricks/add", {"brick_ids": ["hotkey_guard"]}),
            ("/api/client-test", {"locale": "zh"}),
            ("/api/publish/dry-run", {"visibility": "hidden"}),
        ):
            st_dir, _, _ = self._request("POST", endpoint, body={"mod_dir": str(outside), **extra})
            self.assertEqual(st_dir, 403, endpoint)
            st_key, _, _ = self._request("POST", endpoint, body={"mod_key": "../bad", **extra})
            self.assertIn(st_key, (400, 403), endpoint)


if __name__ == "__main__":
    unittest.main(verbosity=2)
