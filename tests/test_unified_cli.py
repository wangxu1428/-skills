from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DST = ROOT / "dst.py"


class UnifiedCliTests(unittest.TestCase):
    def run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(DST), *args], cwd=ROOT, text=True,
            encoding="utf-8", errors="replace",
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=90,
        )

    def test_help_lists_all_commands(self) -> None:
        result = self.run_cli("--help")
        self.assertEqual(0, result.returncode, result.stderr)
        for command in (
            "create", "bricks", "add", "plan", "scan-needs", "graph", "assets",
            "tex", "native", "lint", "client-test", "doctor", "radar", "test",
            "pack", "publish", "studio", "bench",
            "pack-content", "cross-audit", "scenario", "atlas", "scml", "client-live",
        ):
            self.assertIn(command, result.stdout)

    def test_v5_commands_forward_help(self) -> None:
        for command in ("pack-content", "cross-audit", "scenario", "atlas", "scml", "client-live"):
            result = self.run_cli(command, "--help")
            self.assertEqual(0, result.returncode, f"{command}: {result.stderr}")

    def test_bricks_lists_catalog_json(self) -> None:
        result = self.run_cli("bricks", "--json")
        self.assertEqual(0, result.returncode, result.stderr + result.stdout)
        payload = json.loads(result.stdout)
        self.assertTrue(payload["ok"])
        self.assertGreaterEqual(len(payload["bricks"]), 25)

    def test_create_client_hud_template_passes_strict_lint(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            out_dir = Path(temp) / "my_hud"
            result = self.run_cli(
                "create", "--template", "client_hud",
                "--mod-id", "sample_hud",
                "--out", str(out_dir), "--lint", "--json",
            )
            self.assertEqual(0, result.returncode, result.stderr + result.stdout)
            payload = json.loads(result.stdout)
            self.assertTrue(payload["ok"])
            self.assertIn("client_only_mod = true", (out_dir / "modinfo.lua").read_text(encoding="utf-8"))
            self.assertTrue((out_dir / "scripts" / "widgets" / "sample_hud_widget.lua").is_file())

    def test_create_native_hybrid_template_passes_strict_lint(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            out_dir = Path(temp) / "sample_native"
            result = self.run_cli(
                "create", "--template", "native_hybrid",
                "--mod-id", "sample_native",
                "--out", str(out_dir), "--lint", "--json",
            )
            self.assertEqual(0, result.returncode, result.stderr + result.stdout)
            payload = json.loads(result.stdout)
            self.assertTrue(payload["ok"])
            self.assertIn("client_only_mod = true", (out_dir / "modinfo.lua").read_text(encoding="utf-8"))
            self.assertIn("all_clients_require_mod = false", (out_dir / "modinfo.lua").read_text(encoding="utf-8"))
            self.assertTrue((out_dir / "native" / "build.json").is_file())
            self.assertTrue((out_dir / "native" / "src" / "proxy_main.cpp").is_file())

    def test_lint_forwards_to_linter(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            mod = Path(temp) / "sample"
            mod.mkdir()
            (mod / "modinfo.lua").write_text(
                'name = "Sample"\nauthor = "Test"\nversion = "1.0.0"\n'
                "api_version = 10\ndst_compatible = true\n",
                encoding="utf-8",
            )
            result = self.run_cli("lint", str(mod), "--json")
        self.assertEqual(0, result.returncode, result.stderr + result.stdout)
        self.assertTrue(json.loads(result.stdout)["ok"])

    def test_radar_forwards_mod_paths_and_json(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            mod = Path(temp) / "sample"
            mod.mkdir()
            (mod / "modinfo.lua").write_text(
                'name = "Sample"\nauthor = "Test"\nversion = "1.0.0"\n'
                "api_version = 10\ndst_compatible = true\n",
                encoding="utf-8",
            )
            result = self.run_cli("radar", "--mods", str(mod), "--json")
        self.assertEqual(0, result.returncode, result.stderr + result.stdout)
        self.assertEqual(["Sample"], [item["name"] for item in json.loads(result.stdout)["scanned_mods"]])

    def test_test_forwards_dry_run_smoke_and_json(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            mod = root / "sample"
            mod.mkdir()
            (mod / "modinfo.lua").write_text(
                'name = "Sample"\nauthor = "Test"\nversion = "1.0.0"\n'
                "api_version = 10\ndst_compatible = true\n",
                encoding="utf-8",
            )
            home = root / "game"
            if sys.platform.startswith("win"):
                binary = home / "bin64" / "dontstarve_dedicated_server_nullrenderer_x64.exe"
            else:
                binary = home / "bin64" / "dontstarve_dedicated_server_nullrenderer_x64"
            binary.parent.mkdir(parents=True)
            binary.write_text("placeholder", encoding="utf-8")
            result = self.run_cli(
                "test", str(mod), "--game-home", str(home), "--dry-run", "--smoke", "--json"
            )
        self.assertEqual(0, result.returncode, result.stderr + result.stdout)
        self.assertTrue(json.loads(result.stdout)["ok"])

    def test_bench_forwards_mock_json(self) -> None:
        result = self.run_cli("bench", "--mock", "--json")
        self.assertEqual(0, result.returncode, result.stderr + result.stdout)
        payload = json.loads(result.stdout)
        self.assertEqual(24, payload["samples"])
        self.assertEqual([0, 24], [candidate["passed"] for candidate in payload["candidates"]])


if __name__ == "__main__":
    unittest.main()
