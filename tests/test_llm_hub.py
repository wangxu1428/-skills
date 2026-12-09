"""Tests for the standard-library LLM API hub."""
from __future__ import annotations

from contextlib import redirect_stdout, redirect_stderr
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import dst_llm_hub as hub  # noqa: E402


class MockHandler(BaseHTTPRequestHandler):
    openai_status = 200
    chat_content = "mock answer"
    seen_paths: list[str] = []
    seen_auth: list[str] = []

    def log_message(self, *_args: object) -> None:
        pass

    def _reply(self, status: int, data: dict[str, object]) -> None:
        raw = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        type(self).seen_paths.append(self.path)
        type(self).seen_auth.append(self.headers.get("Authorization", ""))
        if self.path.endswith("/models"):
            if type(self).openai_status != 200:
                self._reply(type(self).openai_status, {"error": "echo-secret-from-error-body"})
            else:
                self._reply(200, {"data": [{"id": "mock-model"}]})
        elif self.path == "/api/tags":
            self._reply(200, {"models": [{"name": "mock:latest"}]})
        else:
            self._reply(404, {"error": "missing"})

    def do_POST(self) -> None:
        type(self).seen_paths.append(self.path)
        type(self).seen_auth.append(self.headers.get("Authorization", ""))
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length) or b"{}")
        if self.path == "/api/chat":
            self._reply(200, {"message": {"content": "ollama native answer"}, "eval_count": 7})
        elif self.path.endswith("/chat/completions"):
            if type(self).openai_status != 200:
                self._reply(type(self).openai_status, {"error": "echo-secret-from-error-body"})
            else:
                self._reply(200, {"choices": [{"message": {"content": type(self).chat_content}}], "usage": {"total_tokens": 3}})
        else:
            self._reply(404, {"error": "missing"})


class TestLLMHub(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), MockHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.config_dir = Path(self.temp.name) / "config"
        self.base_url = f"http://127.0.0.1:{self.server.server_port}/v1"
        MockHandler.openai_status = 200
        MockHandler.chat_content = "mock answer"
        MockHandler.seen_paths = []
        MockHandler.seen_auth = []

    def test_all_eight_provider_presets(self) -> None:
        presets = {row["id"]: row for row in hub.list_presets()}
        self.assertEqual(set(presets), {"deepseek", "siliconflow", "moonshot", "volcengine", "dashscope", "openai", "ollama", "custom"})
        expected = {
            "deepseek": ("https://api.deepseek.com/v1", "deepseek-chat", "openai"),
            "siliconflow": ("https://api.siliconflow.cn/v1", "Qwen/Qwen2.5-7B-Instruct", "openai"),
            "moonshot": ("https://api.moonshot.cn/v1", "moonshot-v1-8k", "openai"),
            "volcengine": ("https://ark.cn-beijing.volces.com/api/v3", "doubao-1-5-pro-32k-250115", "openai"),
            "dashscope": ("https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-plus", "openai"),
            "openai": ("https://api.openai.com/v1", "gpt-4o-mini", "openai"),
            "ollama": ("http://127.0.0.1:11434/v1", "qwen2.5-coder:7b", "ollama"),
            "custom": ("", "", "openai"),
        }
        for provider, values in expected.items():
            self.assertEqual((presets[provider]["base_url"], presets[provider]["model"], presets[provider]["mode"]), values)
        self.assertFalse(presets["ollama"]["requires_key"])

    def _profile(self, provider: str = "custom") -> dict[str, object]:
        return {"id": "test-profile", "provider": provider, "base_url": self.base_url, "model": "mock-model", "mode": "ollama" if provider == "ollama" else "openai", "api_key": "sk-supersecret-1234"}

    def test_config_isolation_masking_and_key_retention(self) -> None:
        raw_key = "sk-supersecret-1234"
        saved = hub.save_profile(self._profile(), config_dir=self.config_dir)
        self.assertNotIn(raw_key, json.dumps(saved))
        self.assertIn("...", saved["api_key"])
        listed = hub.load_profiles(self.config_dir)
        self.assertNotIn(raw_key, json.dumps(listed))
        self.assertEqual(hub.load_profiles(Path(self.temp.name) / "other"), [])
        changed = self._profile()
        changed["model"] = "new-model"
        changed["api_key"] = ""
        hub.save_profile(changed, config_dir=self.config_dir)
        self.assertEqual(hub.resolve_runtime_profile("test-profile", config_dir=self.config_dir)["api_key"], raw_key)
        changed["api_key"] = "sk-...1234"
        hub.save_profile(changed, config_dir=self.config_dir)
        self.assertEqual(hub.resolve_runtime_profile("test-profile", config_dir=self.config_dir)["api_key"], raw_key)
        self.assertNotIn(raw_key, json.dumps(hub.load_profiles(self.config_dir)))

    def test_cli_json_never_emits_key(self) -> None:
        key = "sk-cli-secret-9988"
        out = io.StringIO()
        with redirect_stdout(out):
            code = hub.main(["save", json.dumps({**self._profile(), "api_key": key}), "--config-dir", str(self.config_dir), "--json"])
        self.assertEqual(code, 0)
        self.assertNotIn(key, out.getvalue())
        out = io.StringIO()
        with redirect_stdout(out):
            hub.main(["list", "--config-dir", str(self.config_dir), "--json"])
        self.assertNotIn(key, out.getvalue())

    def test_rejects_non_http_urls_and_control_chars(self) -> None:
        for url in ("file:///tmp/a", "ftp://example.com", "http://host\n/path"):
            with self.subTest(url=url):
                result = hub.ping_profile(overrides={"provider": "custom", "base_url": url, "model": "m"})
                self.assertFalse(result["ok"])
                self.assertNotIn("secret", json.dumps(result))

    def test_openai_ping_and_chat(self) -> None:
        profile = self._profile()
        ping = hub.ping_profile(overrides=profile, timeout=3)
        self.assertTrue(ping["ok"], ping)
        result = hub.chat_completion([{"role": "user", "content": "hello"}], overrides=profile, timeout=3)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["content"], "mock answer")
        self.assertEqual(result["usage"]["total_tokens"], 3)
        self.assertIn("/v1/models", MockHandler.seen_paths)
        self.assertIn("/v1/chat/completions", MockHandler.seen_paths)
        self.assertIn("Bearer sk-supersecret-1234", MockHandler.seen_auth)

    def test_chat_result_scrubs_key_even_if_server_echoes_it(self) -> None:
        profile = self._profile()
        MockHandler.chat_content = str(profile["api_key"])
        result = hub.chat_completion([{"role": "user", "content": "hello"}], overrides=profile, timeout=3)
        self.assertTrue(result["ok"], result)
        self.assertNotIn(str(profile["api_key"]), json.dumps(result))
        self.assertEqual(result["content"], "[REDACTED]")

    def test_http_401_and_500_errors_are_redacted(self) -> None:
        profile = self._profile()
        for status in (401, 500):
            with self.subTest(status=status):
                MockHandler.openai_status = status
                ping = hub.ping_profile(overrides=profile, timeout=3)
                chat = hub.chat_completion([{"role": "user", "content": "hi"}], overrides=profile, timeout=3)
                public = json.dumps([ping, chat])
                self.assertFalse(ping["ok"])
                self.assertFalse(chat["ok"])
                self.assertIn(str(status), public)
                self.assertNotIn("sk-supersecret-1234", public)
                self.assertNotIn("echo-secret-from-error-body", public)

    def test_ollama_404_falls_back_to_native_api_chat_and_ping_tags(self) -> None:
        profile = self._profile("ollama")
        MockHandler.openai_status = 404
        chat = hub.chat_completion([{"role": "user", "content": "hi"}], overrides=profile, timeout=3)
        self.assertTrue(chat["ok"], chat)
        self.assertEqual(chat["content"], "ollama native answer")
        self.assertIn("/v1/chat/completions", MockHandler.seen_paths)
        self.assertIn("/api/chat", MockHandler.seen_paths)
        ping = hub.ping_profile(overrides=profile, timeout=3)
        self.assertTrue(ping["ok"], ping)
        self.assertIn("/api/tags", MockHandler.seen_paths)

    def test_error_messages_and_environment_config(self) -> None:
        key = "do-not-echo-this-key"
        os.environ["DST_MOD_STUDIO_CONFIG_DIR"] = str(self.config_dir)
        self.addCleanup(os.environ.pop, "DST_MOD_STUDIO_CONFIG_DIR", None)
        hub.save_profile({**self._profile(), "api_key": key}, config_dir=None)
        self.assertNotIn(key, json.dumps(hub.load_profiles()))
        failure = hub.chat_completion([], profile_id="missing", config_dir=self.config_dir)
        self.assertNotIn(key, json.dumps(failure))


    def test_provider_capabilities_presets_and_custom_persistence(self) -> None:
        presets = {p["id"]: p for p in hub.list_presets()}
        self.assertIn("chat", presets["deepseek"]["capabilities"])
        self.assertIn("image_gen", presets["openai"]["capabilities"])
        saved = hub.save_profile(
            {**self._profile("ollama"), "capabilities": ["chat", "vision"]},
            config_dir=self.config_dir,
        )
        self.assertEqual(saved["capabilities"], ["chat", "vision"])
        reloaded = hub.load_profiles(self.config_dir)
        self.assertEqual(reloaded[0]["capabilities"], ["chat", "vision"])


if __name__ == "__main__":
    unittest.main()
