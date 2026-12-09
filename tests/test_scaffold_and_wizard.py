#!/usr/bin/env python3
"""Unit tests for dst_scaffold.py (all 8 templates + lint + install) and dst_wizard.py."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import dst_lint  # noqa: E402
import dst_locator  # noqa: E402
import dst_scaffold  # noqa: E402
import dst_wizard  # noqa: E402


def _make_fake_game_home(root: Path) -> Path:
    """Create a minimal valid DST game_home directory recognized by dst_locator."""
    fake_home = root / "dst_game"
    (fake_home / "data").mkdir(parents=True, exist_ok=True)
    (fake_home / "mods").mkdir(parents=True, exist_ok=True)
    server_exe = dst_locator._candidate_dedicated_servers(fake_home)[0]
    server_exe.parent.mkdir(parents=True, exist_ok=True)
    server_exe.write_text("", encoding="utf-8")
    return fake_home


TEMPLATE_SPECS: dict[str, dict] = {
    "tweak": {
        "schema_version": 1,
        "template": "tweak",
        "mod_id": "test_tweak_spear",
        "name": {"en": "Stronger Spear", "zh": "强化长矛"},
        "author": "Tester",
        "options": {"target": "spear", "damage_multiplier": 1.5, "infinite_durability": True},
    },
    "weapon": {
        "schema_version": 1,
        "template": "weapon",
        "mod_id": "test_planar_spear",
        "name": {"en": "Planar Spear", "zh": "位面长矛"},
        "author": "Tester",
        "asset_profile": "spear",
        "options": {"kind": "planar", "damage": 45, "durability": 200, "planar_damage": 20},
        "recipe": {
            "tech": "SCIENCE_ONE",
            "ingredients": [{"item": "twigs", "count": 2}, {"item": "flint", "count": 2}],
        },
    },
    "armor": {
        "schema_version": 1,
        "template": "armor",
        "mod_id": "test_iron_helm",
        "name": {"en": "Iron Helm", "zh": "铁盔"},
        "author": "Tester",
        "asset_profile": "footballhat",
        "options": {"slot": "head", "absorb_percent": 0.85, "durability": 600, "planar_defense": 10},
        "recipe": {
            "tech": "SCIENCE_ONE",
            "ingredients": [{"item": "pigskin", "count": 1}, {"item": "rope", "count": 1}],
        },
    },
    "food": {
        "schema_version": 1,
        "template": "food",
        "mod_id": "test_star_stew",
        "name": {"en": "Starlight Stew", "zh": "星光炖菜"},
        "author": "Tester",
        "asset_profile": "meatballs",
        "options": {
            "health": 25,
            "hunger": 75,
            "sanity": 15,
            "cook_time": 1.0,
            "priority": 5,
            "perish_days": 12,
            "foodtype": "MEAT",
            "crockpot_ingredients": [{"tag": "meat", "min": 1}],
        },
    },
    "structure": {
        "schema_version": 1,
        "template": "structure",
        "mod_id": "test_magic_chest",
        "name": {"en": "Magic Chest", "zh": "魔导箱"},
        "author": "Tester",
        "asset_profile": "treasurechest",
        "options": {"kind": "container_workstation", "slots": 12, "tech_tier": "SCIENCEMACHINE"},
        "recipe": {
            "tech": "SCIENCE_ONE",
            "ingredients": [{"item": "boards", "count": 3}, {"item": "cutstone", "count": 2}],
        },
    },
    "buff": {
        "schema_version": 1,
        "template": "buff",
        "mod_id": "test_swift_elixir",
        "name": {"en": "Swift Elixir", "zh": "疾风药剂"},
        "author": "Tester",
        "asset_profile": "taffy",
        "options": {
            "trigger": "on_use",
            "duration": 60,
            "modifiers": {"walkspeed": 1.25, "health_regen": 2, "sanity_regen": 1},
        },
        "recipe": {
            "tech": "MAGIC_TWO",
            "ingredients": [{"item": "nightmarefuel", "count": 1}, {"item": "cutgrass", "count": 2}],
        },
    },
    "follower": {
        "schema_version": 1,
        "template": "follower",
        "mod_id": "test_guard_pig",
        "name": {"en": "Guard Buddy", "zh": "护卫小猪"},
        "author": "Tester",
        "asset_profile": "pigman",
        "options": {"health": 400, "damage": 30, "follow_distance": 8, "behavior": "defend_owner"},
        "recipe": {
            "tech": "MAGIC_TWO",
            "ingredients": [{"item": "papyrus", "count": 1}, {"item": "goldnugget", "count": 2}],
        },
    },
    "character": {
        "schema_version": 1,
        "template": "character",
        "mod_id": "test_hero_kiki",
        "name": {"en": "Kiki", "zh": "琪琪"},
        "author": "Tester",
        "asset_profile": "wilson",
        "options": {
            "gender": "FEMALE",
            "base_character": "wilson",
            "health": 150,
            "hunger": 150,
            "sanity": 200,
            "starting_items": ["torch", "axe"],
        },
    },
}


class TestScaffoldAllTemplates(unittest.TestCase):
    def test_all_eight_templates_generate_and_pass_strict_lint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            for tpl_name, raw_spec in TEMPLATE_SPECS.items():
                with self.subTest(template=tpl_name):
                    norm = dst_scaffold.validate_and_normalize_spec(raw_spec)
                    out_dir = tmp_path / norm["mod_id"]
                    code, result = dst_scaffold.generate_mod(norm, out_dir, run_lint=True)
                    self.assertEqual(code, 0, msg=f"{tpl_name} failed: {result}")
                    self.assertTrue(result["ok"], msg=result)
                    self.assertTrue((out_dir / "modinfo.lua").is_file())
                    self.assertTrue((out_dir / "modmain.lua").is_file())

                    lint_res = dst_lint.lint_target(out_dir, strict=True)
                    self.assertTrue(lint_res["ok"], msg=f"dst_lint issues: {lint_res['issues']}")
                    self.assertEqual(lint_res["counts"]["error"], 0)
                    self.assertEqual(lint_res["counts"]["warning"], 0)

                    # Verify deterministic output (identical byte hash on re-render)
                    files_second = dst_scaffold.render_mod_files(norm)
                    self.assertEqual(
                        dst_scaffold._compute_files_sha256(files_second),
                        result["content_sha256"],
                    )

    def test_spec_validation_rejects_bad_inputs(self) -> None:
        bad_cases = [
            # Unknown field
            {**TEMPLATE_SPECS["weapon"], "unknown_extra": 123},
            # Lua injection in mod_id
            {**TEMPLATE_SPECS["weapon"], "mod_id": "bad;os.execute('x')"},
            # Incompatible tweak option
            {
                "schema_version": 1,
                "template": "tweak",
                "mod_id": "bad_tweak",
                "name": {"en": "Bad", "zh": "坏"},
                "author": "Tester",
                "options": {"target": "spear", "max_stack_size": 99},
            },
            # Out of range armor absorption
            {
                **TEMPLATE_SPECS["armor"],
                "options": {"slot": "head", "absorb_percent": 1.5, "durability": 100},
            },
            # Unknown asset profile
            {**TEMPLATE_SPECS["weapon"], "asset_profile": "paid_skin_override"},
        ]
        for idx, bad in enumerate(bad_cases):
            with self.subTest(case=idx):
                with self.assertRaises(dst_scaffold.SpecValidationError):
                    dst_scaffold.validate_and_normalize_spec(bad)

    def test_install_protection_and_force_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_game_home = _make_fake_game_home(tmp_path)
            out_dir = tmp_path / "build" / "test_planar_spear"

            spec = dst_scaffold.validate_and_normalize_spec(TEMPLATE_SPECS["weapon"])
            code1, res1 = dst_scaffold.generate_mod(
                spec, out_dir, install=True, force=False, game_home=str(fake_game_home)
            )
            self.assertEqual(code1, 0, msg=res1)
            installed_dir = fake_game_home / "mods" / "test_planar_spear"
            self.assertTrue((installed_dir / "modinfo.lua").is_file())

            # Second install without --force must refuse with EXIT_INSTALL_CONFLICT (3)
            marker = installed_dir / "user_marker.txt"
            marker.write_text("keep_me", encoding="utf-8")
            code2, res2 = dst_scaffold.generate_mod(
                spec, out_dir, install=True, force=False, game_home=str(fake_game_home)
            )
            self.assertEqual(code2, dst_scaffold.EXIT_INSTALL_CONFLICT)
            self.assertFalse(res2["ok"])
            self.assertTrue(marker.is_file())

            # With --force, clean replacement succeeds
            code3, res3 = dst_scaffold.generate_mod(
                spec, out_dir, install=True, force=True, game_home=str(fake_game_home)
            )
            self.assertEqual(code3, 0, msg=res3)
            self.assertTrue(res3["ok"])
            self.assertFalse(marker.exists())

    def test_character_install_blocked_when_ui_assets_incomplete(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_game_home = _make_fake_game_home(tmp_path)
            out_dir = tmp_path / "build" / "test_hero_kiki"

            spec = dst_scaffold.validate_and_normalize_spec(TEMPLATE_SPECS["character"])
            code, res = dst_scaffold.generate_mod(
                spec, out_dir, install=True, force=False, game_home=str(fake_game_home)
            )
            self.assertEqual(code, dst_scaffold.EXIT_INSTALL_CONFLICT)
            self.assertFalse((fake_game_home / "mods" / "test_hero_kiki").exists())


class TestWizardNonInteractive(unittest.TestCase):
    def test_wizard_answers_json_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_game_home = _make_fake_game_home(tmp_path)
            out_dir = tmp_path / "wizard_out"

            answers_path = tmp_path / "answers.json"
            answers_payload = {
                "template": "weapon",
                "name_zh": "月光长矛",
                "name_en": "Moonlight Spear",
                "mod_id": "wizard_moon_spear",
                "author": "ZeroCodePlayer",
                "options": {"kind": "ranged", "damage": 38, "durability": 120, "projectile_profile": "blowdart_pipe"},
                "recipe": {
                    "tech": "SCIENCE_ONE",
                    "ingredients": [{"item": "twigs", "count": 2}, {"item": "goldnugget", "count": 1}],
                },
                "install": True,
                "game_home": str(fake_game_home),
            }
            answers_path.write_text(json.dumps(answers_payload, ensure_ascii=False), encoding="utf-8")

            proc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "dst_wizard.py"),
                    "--answers-json",
                    str(answers_path),
                    "--out",
                    str(out_dir),
                    "--json",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
            res = json.loads(proc.stdout)
            self.assertTrue(res["ok"], msg=res)
            self.assertTrue(res["lint"]["ok"])
            self.assertEqual(res["lint"]["counts"]["error"], 0)
            self.assertEqual(res["lint"]["counts"]["warning"], 0)
            installed = fake_game_home / "mods" / "wizard_moon_spear"
            self.assertTrue((installed / "modinfo.lua").is_file())
            self.assertTrue((installed / "modmain.lua").is_file())

    def test_wizard_interactive_module_slugify(self) -> None:
        self.assertEqual(dst_wizard._slugify_mod_id("Moon Tea!", "food"), "moon_tea")


if __name__ == "__main__":
    unittest.main()
