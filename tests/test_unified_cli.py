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
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=90,
        )

    def test_help_lists_eight_commands(self) -> None:
        result = self.run_cli("--help")
        self.assertEqual(0, result.returncode, result.stderr)
        for command in ("create", "lint", "doctor", "radar", "test", "pack", "studio", "bench"):
            self.assertIn(command, result.stdout)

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
