from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BRICKS = ROOT / "bricks"
LINT = ROOT / "scripts" / "dst_lint.py"
RADAR = ROOT / "scripts" / "dst_conflict_radar.py"
BRICK_IDS = (
    "replica_netvar",
    "mod_rpc",
    "shard_sync",
    "user_command",
    "action_sg_predict",
    "boss_brain_sg",
    "skilltree",
    "worldgen_tile",
)
EXPECTED_CONTRACTS = {
    "replica_netvar": ("networking", "server_or_all", [], ["AddReplicableComponent", "net_ushortint"], [
        ("files/scripts/components/{{mod_id}}_meter.lua", "scripts/components/{{mod_id}}_meter.lua"),
        ("files/scripts/components/{{mod_id}}_meter_replica.lua", "scripts/components/{{mod_id}}_meter_replica.lua"),
    ]),
    "mod_rpc": ("networking", "server_or_all", [], ["AddModRPCHandler", "AddClientModRPCHandler", "AddShardModRPCHandler"], [
        ("files/scripts/brick_mod_rpc.lua", "scripts/{{mod_id}}_rpc.lua"),
    ]),
    "shard_sync": ("networking", "server_or_all", ["mod_rpc"], ["AddPrefabPostInit", "AddShardModRPCHandler"], [
        ("files/scripts/brick_shard_sync.lua", "scripts/{{mod_id}}_shard_sync.lua"),
    ]),
    "user_command": ("networking", "server_or_all", [], ["AddUserCommand"], [
        ("files/scripts/brick_user_command.lua", "scripts/{{mod_id}}_commands.lua"),
    ]),
    "action_sg_predict": ("gameplay", "server_or_all", [], ["AddAction", "AddComponentAction", "AddStategraphActionHandler"], [
        ("files/scripts/actions/brick_pulse.lua", "scripts/actions/{{mod_id}}_pulse.lua"),
    ]),
    "boss_brain_sg": ("gameplay", "server_or_all", [], ["AddBrainPostInit", "AddStategraphPostInit"], [
        ("files/scripts/brains/brick_boss_brain.lua", "scripts/brains/{{mod_id}}_boss_brain.lua"),
        ("files/scripts/stategraphs/SGbrick_boss.lua", "scripts/stategraphs/SG{{mod_id}}_boss.lua"),
    ]),
    "skilltree": ("gameplay", "server_or_all", [], ["CreateSkillTreeFor"], [
        ("files/scripts/prefabs/brick_skilltree_defs.lua", "scripts/prefabs/{{mod_id}}_skilltree_defs.lua"),
    ]),
    "worldgen_tile": ("worldgen", "worldgen", [], ["RegisterTileRange", "AddTile", "AddLevelPreInitAny", "AddMinimapAtlas"], []),
}
REQUIRED_FIELDS = {
    "schema_version", "id", "domain", "side", "title_zh", "title_en",
    "summary_zh", "summary_en", "requires", "conflicts", "keywords",
    "vanilla_apis", "modinfo_flags", "modinfo_options", "files",
    "modmain_snippet", "worldgen_snippet", "assets", "prefab_files",
}


def _substitute(text: str, brick_id: str) -> str:
    return text.replace("{{mod_id}}", "testmod").replace(
        "{{MOD_ID_UPPER}}", "TESTMOD"
    ).replace("{{brick_id}}", brick_id)


def _manifest(brick_id: str) -> tuple[dict, Path]:
    brick_dir = BRICKS / brick_id
    data = json.loads((brick_dir / "brick.json").read_text(encoding="utf-8"))
    missing = REQUIRED_FIELDS - data.keys()
    extra = data.keys() - REQUIRED_FIELDS
    if missing or extra:
        raise AssertionError(f"{brick_id}: missing fields={sorted(missing)}, extra fields={sorted(extra)}")
    if data["schema_version"] != 1 or isinstance(data["schema_version"], bool):
        raise AssertionError(f"{brick_id}: schema_version must be integer 1")
    if data["id"] != brick_id:
        raise AssertionError(f"{brick_id}: manifest id mismatch")
    if data["domain"] not in {"networking", "gameplay", "worldgen"}:
        raise AssertionError(f"{brick_id}: invalid domain")
    if data["side"] not in {"server_or_all", "worldgen"}:
        raise AssertionError(f"{brick_id}: invalid side")
    for key in ("title_zh", "title_en", "summary_zh", "summary_en"):
        if not isinstance(data[key], str) or not data[key].strip():
            raise AssertionError(f"{brick_id}: {key} must be a non-empty string")
    list_fields = ("requires", "conflicts", "keywords", "vanilla_apis", "modinfo_options", "files", "assets", "prefab_files")
    for key in list_fields:
        if not isinstance(data[key], list):
            raise AssertionError(f"{brick_id}: {key} must be a list")
    for key in ("requires", "conflicts", "keywords", "vanilla_apis"):
        if any(not isinstance(value, str) or not value for value in data[key]):
            raise AssertionError(f"{brick_id}: {key} must contain non-empty strings")
    if not isinstance(data["modinfo_flags"], dict):
        raise AssertionError(f"{brick_id}: modinfo_flags must be an object")
    for field in ("modmain_snippet", "worldgen_snippet"):
        reference = data[field]
        if reference is not None and (not isinstance(reference, str) or not (brick_dir / reference).is_file()):
            raise AssertionError(f"{brick_id}: missing or invalid {field} reference {reference!r}")
    for item in data["files"]:
        if not isinstance(item, dict) or set(item) != {"source", "target"}:
            raise AssertionError(f"{brick_id}: each files item must have source and target")
        if not (brick_dir / item["source"]).is_file():
            raise AssertionError(f"{brick_id}: missing template {item['source']}")
        target = Path(item["target"])
        if target.is_absolute() or ".." in target.parts:
            raise AssertionError(f"{brick_id}: unsafe target path {item['target']!r}")
    if data["modmain_snippet"] is None:
        raise AssertionError(f"{brick_id}: modmain_snippet is required")
    return data, brick_dir


def _materialize(brick_id: str, data: dict, brick_dir: Path, mod_dir: Path) -> None:
    for item in data["files"]:
        source = (brick_dir / item["source"]).read_text(encoding="utf-8")
        target = mod_dir / _substitute(item["target"], brick_id)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(_substitute(source, brick_id), encoding="utf-8")
    main_path = brick_dir / data["modmain_snippet"]
    (mod_dir / "modmain.lua").write_text(
        _substitute(main_path.read_text(encoding="utf-8"), brick_id), encoding="utf-8"
    )
    if data["worldgen_snippet"] is not None:
        worldgen_path = brick_dir / data["worldgen_snippet"]
        (mod_dir / "modworldgenmain.lua").write_text(
            _substitute(worldgen_path.read_text(encoding="utf-8"), brick_id), encoding="utf-8"
        )
    flags = data["modinfo_flags"]
    lines = [
        'name = "Brick Verification Fixture"',
        'author = "DST Mod Studio"',
        'version = "1.0.0"',
        "api_version = 10",
        "dst_compatible = true",
    ]
    for key in ("client_only_mod", "all_clients_require_mod", "server_only_mod"):
        value = flags.get(key)
        if value is not None:
            lines.append(f"{key} = {'true' if value else 'false'}")
    if data["prefab_files"]:
        names = [json.dumps(_substitute(name, brick_id)) for name in data["prefab_files"]]
        lines.append("PrefabFiles = { " + ", ".join(names) + " }")
    (mod_dir / "modinfo.lua").write_text("\n".join(lines) + "\n", encoding="utf-8")


class GameplayBrickTests(unittest.TestCase):
    def test_all_eight_manifests_and_references(self) -> None:
        self.assertEqual(8, len(BRICK_IDS))
        for brick_id in BRICK_IDS:
            with self.subTest(brick=brick_id):
                data, _ = _manifest(brick_id)
                if brick_id == "shard_sync":
                    self.assertIn("mod_rpc", data["requires"])

    def test_each_brick_passes_strict_lint_and_conflict_radar(self) -> None:
        for brick_id in BRICK_IDS:
            with self.subTest(brick=brick_id), tempfile.TemporaryDirectory(prefix="dst-brick-") as temp:
                data, brick_dir = _manifest(brick_id)
                mod_dir = Path(temp) / "mod"
                mod_dir.mkdir()
                _materialize(brick_id, data, brick_dir, mod_dir)
                lint = subprocess.run(
                    [sys.executable, str(LINT), str(mod_dir), "--strict", "--json"],
                    cwd=ROOT, capture_output=True, text=True, check=False,
                )
                self.assertEqual(0, lint.returncode, lint.stderr or lint.stdout)
                lint_result = json.loads(lint.stdout)
                self.assertTrue(lint_result["ok"], lint_result)
                self.assertEqual(0, lint_result["counts"]["error"], lint_result)
                self.assertEqual(0, lint_result["counts"]["warning"], lint_result)
                radar = subprocess.run(
                    [sys.executable, str(RADAR), "--mods", str(mod_dir), "--json"],
                    cwd=ROOT, capture_output=True, text=True, check=False,
                )
                self.assertEqual(0, radar.returncode, radar.stderr or radar.stdout)
                radar_result = json.loads(radar.stdout)
                self.assertTrue(radar_result["ok"], radar_result)
                self.assertEqual([], radar_result["conflicts"], radar_result)


if __name__ == "__main__":
    unittest.main()
