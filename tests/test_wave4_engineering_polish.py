#!/usr/bin/env python3
"""Wave 4 engineering polish regression tests (fail-closed lint, UNKNOWN CLI exits, golden publish path, zero BOM)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import dst_lint  # noqa: E402
import dst_slot_agent  # noqa: E402
import dst_workshop_publish  # noqa: E402


def _make_no_lupa_env(tmp_dir: Path) -> dict[str, str]:
    """Create a subprocess environment where importing lupa and locating luac both fail."""
    hook = tmp_dir / "sitecustomize.py"
    hook.write_text(
        "import importlib.abc, sys\n"
        "class _BlockLupa(importlib.abc.MetaPathFinder):\n"
        "    def find_spec(self, fullname, path=None, target=None):\n"
        "        if fullname == 'lupa' or fullname.startswith('lupa.'):\n"
        "            raise ModuleNotFoundError(\"No module named 'lupa'\")\n"
        "        return None\n"
        "sys.meta_path.insert(0, _BlockLupa())\n",
        encoding="utf-8",
    )
    env = os.environ.copy()
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{tmp_dir}{os.pathsep}{existing_pp}" if existing_pp else str(tmp_dir)
    env["PATH"] = ""
    return env


class Wave4EngineeringPolishTests(unittest.TestCase):
    def test_subprocess_no_lupa_lint_is_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            env = _make_no_lupa_env(tmp_path)
            bad_lua = tmp_path / "broken.lua"
            good_lua = tmp_path / "clean.lua"
            bad_lua.write_text("local =\n", encoding="utf-8")
            good_lua.write_text("local value = 1\nreturn value\n", encoding="utf-8")

            bad_proc = subprocess.run(
                [sys.executable, str(REPO_ROOT / "dst.py"), "lint", str(bad_lua), "--strict", "--json"],
                cwd=REPO_ROOT,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
            self.assertNotEqual(bad_proc.returncode, 0, bad_proc.stdout + bad_proc.stderr)
            bad_payload = json.loads(bad_proc.stdout)
            self.assertFalse(bad_payload["ok"])
            self.assertEqual(bad_payload["status"], "FAIL")
            self.assertEqual(bad_payload["syntax_backend"], "builtin-lexer-fallback")
            self.assertIn("LUA_SYNTAX_ERROR", {item["code"] for item in bad_payload["issues"]})

            good_proc = subprocess.run(
                [sys.executable, str(REPO_ROOT / "dst.py"), "lint", str(good_lua), "--strict", "--json"],
                cwd=REPO_ROOT,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
            self.assertNotEqual(good_proc.returncode, 0, good_proc.stdout + good_proc.stderr)
            good_payload = json.loads(good_proc.stdout)
            self.assertFalse(good_payload["ok"])
            self.assertEqual(good_payload["status"], "UNKNOWN")
            self.assertEqual(good_payload["code"], "SYNTAX_BACKEND_UNAVAILABLE")
            self.assertEqual(good_payload["syntax_backend"], "builtin-lexer-fallback")
            self.assertIn("lupa or luac", good_payload.get("hint", ""))

    def test_graph_search_without_game_files_returns_unknown_without_traceback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing_home = Path(tmp) / "missing_dst_root"
            missing_db = Path(tmp) / "missing_graph.sqlite"
            proc = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "dst.py"),
                    "graph",
                    "search",
                    "health",
                    "--game-home",
                    str(missing_home),
                    "--db",
                    str(missing_db),
                    "--json",
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
        self.assertNotEqual(proc.returncode, 0)
        combined = proc.stdout + "\n" + proc.stderr
        self.assertNotIn("Traceback", combined)
        payload = json.loads(proc.stdout)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["status"], "UNKNOWN")
        self.assertEqual(payload["code"], "ENV_MISSING_GAME_FILES")

    def test_create_to_publish_dry_run_golden_path_and_no_lupa_sandbox(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            env = _make_no_lupa_env(tmp_path)
            mod_dir = tmp_path / "golden_hud"

            create_proc = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "dst.py"),
                    "create",
                    "--template",
                    "client_hud",
                    "--mod-id",
                    "golden_hud",
                    "--out",
                    str(mod_dir),
                    "--json",
                ],
                cwd=REPO_ROOT,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
            self.assertEqual(create_proc.returncode, 0, create_proc.stdout + create_proc.stderr)

            publish_proc = subprocess.run(
                [sys.executable, str(REPO_ROOT / "dst.py"), "publish", str(mod_dir), "--dry-run", "--json"],
                cwd=REPO_ROOT,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
            self.assertEqual(publish_proc.returncode, 0, publish_proc.stdout + publish_proc.stderr)
            pub_payload = json.loads(publish_proc.stdout)
            try:
                self.assertTrue(pub_payload["ok"], pub_payload)
                self.assertTrue(pub_payload["dry_run"])
            finally:
                staging_dir = pub_payload.get("staging_dir")
                if staging_dir:
                    shutil.rmtree(staging_dir, ignore_errors=True)

            # Verify fallback parser handles both localized ternary and Lua long-bracket strings
            sample = (
                'local is_zh = locale == "zh"\n'
                'name = is_zh and "中文名称" or "English Name"\n'
                "description = [[\nLine 1\nLine 2\n]]\n"
                'author = "Author"\n'
                'version = "1.0.0"\n'
                "api_version = 10\n"
                "dst_compatible = true\n"
            )
            with mock.patch.dict(sys.modules, {"lupa": None}):
                parsed_lint, _ = dst_lint.parse_modinfo_fields(sample)
            parsed_pub = dst_workshop_publish._regex_lua_info(sample)
            self.assertEqual(parsed_lint["name"], "English Name")
            self.assertIn("Line 1", parsed_lint["description"])
            self.assertEqual(parsed_pub["name"], "English Name")
            self.assertIn("Line 1", parsed_pub["description"])

    def test_slot_agent_no_lupa_feeds_back_local_eq_then_stops_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mod_dir = Path(tmp) / "slot_mod"
            prefabs = mod_dir / "scripts" / "prefabs"
            prefabs.mkdir(parents=True)
            (mod_dir / "modinfo.lua").write_text(
                'name = "Slot Test"\nauthor = "Tester"\nversion = "1.0.0"\napi_version = 10\n'
                'dst_compatible = true\nclient_only_mod = false\nall_clients_require_mod = false\n',
                encoding="utf-8",
            )
            prefab = prefabs / "slot_item.lua"
            prefab.write_text(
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
                'return Prefab("slot_item", fn)\n',
                encoding="utf-8",
            )
            slot = dst_slot_agent.extract_slots(mod_dir)[0]
            prompts: list[str] = []
            responses = [
                json.dumps({"patches": [{"slot_id": slot.slot_id, "code": "    local =\n"}]}),
                json.dumps({"patches": [{"slot_id": slot.slot_id, "code": "    inst.slot_value = 2\n"}]}),
            ]

            def fake_llm(messages, **_kwargs):
                prompts.append(messages[-1]["content"])
                return {"ok": True, "content": responses[len(prompts) - 1]}

            with mock.patch.dict(sys.modules, {"lupa": None}), mock.patch("shutil.which", return_value=None):
                res = dst_slot_agent.run_slot_agent(mod_dir, instruction="update slot", max_rounds=2, llm_fn=fake_llm)

            self.assertFalse(res["ok"])
            self.assertEqual(res["status"], "UNKNOWN")
            self.assertEqual(res["code"], "SYNTAX_BACKEND_UNAVAILABLE")
            self.assertIn("LUA_SYNTAX_ERROR", prompts[1])

    def test_no_python_file_contains_utf8_bom(self) -> None:
        offenders = [
            str(path.relative_to(REPO_ROOT))
            for path in REPO_ROOT.rglob("*.py")
            if ".git" not in path.parts and path.read_bytes().startswith(b"\xef\xbb\xbf")
        ]
        self.assertEqual(offenders, [], f"UTF-8 BOM detected in Python files: {offenders}")


if __name__ == "__main__":
    unittest.main()
