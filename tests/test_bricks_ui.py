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
BRICK_IDS = ("hud_widget", "hotkey_guard", "draggable_persist", "camera_smooth", "container_ui")
EXPECTED_BRICK_FILES = {
    "hud_widget": ("files/scripts/widgets/brick_hud_widget.lua", "scripts/widgets/{{mod_id}}_hud_widget.lua", ["AddClassPostConstruct", "SetScissor", "controls"]),
    "hotkey_guard": ("files/scripts/brick_hotkey_guard.lua", "scripts/{{mod_id}}_hotkey_guard.lua", ["TheInput:AddKeyDownHandler", "HasInputFocus"]),
    "draggable_persist": ("files/scripts/brick_draggable_persist.lua", "scripts/{{mod_id}}_draggable_persist.lua", ["SetPersistentString", "GetPersistentString", "GetHUDScale"]),
    "camera_smooth": ("files/scripts/brick_camera_smooth.lua", "scripts/{{mod_id}}_camera_smooth.lua", ["AddClassPostConstruct", "FollowCamera"]),
    "container_ui": ("files/scripts/brick_container_ui.lua", "scripts/{{mod_id}}_container_ui.lua", ["containers.params", "MAXITEMSLOTS"]),
}
REQUIRED_FIELDS = {
    "schema_version", "id", "domain", "side", "title_zh", "title_en",
    "summary_zh", "summary_en", "requires", "conflicts", "keywords",
    "vanilla_apis", "modinfo_flags", "modinfo_options", "files",
    "modmain_snippet", "worldgen_snippet", "assets", "prefab_files",
}


def load_manifest(brick_id: str) -> dict:
    path = BRICKS / brick_id / "brick.json"
    data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
    return data


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def validate_manifest(brick_id: str, data: dict) -> None:
    base = BRICKS / brick_id
    if set(data) != REQUIRED_FIELDS:
        raise AssertionError(f"{brick_id}: manifest keys differ: missing={REQUIRED_FIELDS - set(data)}, extra={set(data) - REQUIRED_FIELDS}")
    if data["schema_version"] != 1 or data["id"] != brick_id or data["domain"] != "client_ui":
        raise AssertionError(f"{brick_id}: invalid schema version, id, or domain")
    expected_side = "server_or_all" if brick_id == "container_ui" else "client_only"
    if data["side"] != expected_side:
        raise AssertionError(f"{brick_id}: invalid side {data['side']!r}")
    for field in ("title_zh", "title_en", "summary_zh", "summary_en"):
        if not isinstance(data[field], str) or not data[field].strip():
            raise AssertionError(f"{brick_id}: {field} must be a nonempty string")
    for field in ("requires", "conflicts", "keywords", "vanilla_apis", "assets", "prefab_files", "modinfo_options", "files"):
        if not isinstance(data[field], list):
            raise AssertionError(f"{brick_id}: {field} must be a list")
    string_arrays = ("requires", "conflicts", "keywords", "vanilla_apis", "assets", "prefab_files")
    if any(not all(isinstance(item, str) and item for item in data[key]) for key in string_arrays):
        raise AssertionError(f"{brick_id}: string arrays may only contain nonempty strings")
    if set(data["modinfo_flags"]) != {"client_only_mod", "all_clients_require_mod"} or not all(type(v) is bool for v in data["modinfo_flags"].values()):
        raise AssertionError(f"{brick_id}: invalid modinfo_flags")
    if data["modinfo_flags"]["client_only_mod"] != (expected_side == "client_only"):
        raise AssertionError(f"{brick_id}: client_only_mod does not match side")
    if data["modinfo_flags"]["all_clients_require_mod"] != (expected_side == "server_or_all"):
        raise AssertionError(f"{brick_id}: all_clients_require_mod does not match side")
    if data["modmain_snippet"] != "snippets/modmain.lua" or not (base / data["modmain_snippet"]).is_file():
        raise AssertionError(f"{brick_id}: modmain snippet is missing or invalid")
    if data["worldgen_snippet"] is not None:
        if not isinstance(data["worldgen_snippet"], str) or not (base / data["worldgen_snippet"]).is_file():
            raise AssertionError(f"{brick_id}: worldgen snippet reference is invalid")
    if not data["files"]:
        raise AssertionError(f"{brick_id}: at least one file mapping is required")
    expected_source, expected_dest, expected_apis = EXPECTED_BRICK_FILES[brick_id]
    if data["files"] != [{"source": expected_source, "dest": expected_dest}]:
        raise AssertionError(f"{brick_id}: file mapping does not match the locked contract")
    if data["vanilla_apis"] != expected_apis:
        raise AssertionError(f"{brick_id}: vanilla_apis does not match the locked contract")
    for mapping in data["files"]:
        if set(mapping) != {"source", "dest"} or not isinstance(mapping["source"], str) or not isinstance(mapping["dest"], str):
            raise AssertionError(f"{brick_id}: malformed file mapping")
        source = base / mapping["source"]
        if not source.is_file() or "{{mod_id}}" not in mapping["dest"]:
            raise AssertionError(f"{brick_id}: missing source or untemplated destination: {mapping}")
    for option in data["modinfo_options"]:
        if set(option) != {"name", "label_zh", "label_en", "options", "default"} or not isinstance(option["options"], list):
            raise AssertionError(f"{brick_id}: malformed modinfo option")
        if not any(set(choice) == {"description", "data"} and choice["data"] == option["default"] for choice in option["options"]):
            raise AssertionError(f"{brick_id}: option default is not one of its choices")


def materialize(brick_id: str, target: Path) -> dict:
    manifest = load_manifest(brick_id)
    validate_manifest(brick_id, manifest)
    replacements = {"{{mod_id}}": "testmod", "{{MOD_ID_UPPER}}": "TESTMOD", "{{brick_id}}": brick_id}
    for mapping in manifest["files"]:
        destination = mapping["dest"]
        for token, value in replacements.items():
            destination = destination.replace(token, value)
        output = target / destination
        output.parent.mkdir(parents=True, exist_ok=True)
        text = (BRICKS / brick_id / mapping["source"]).read_text(encoding="utf-8")
        for token, value in replacements.items():
            text = text.replace(token, value)
        output.write_text(text, encoding="utf-8")
    snippet = (BRICKS / brick_id / manifest["modmain_snippet"]).read_text(encoding="utf-8")
    for token, value in replacements.items():
        snippet = snippet.replace(token, value)
    (target / "modmain.lua").write_text(snippet, encoding="utf-8")

    flags = manifest["modinfo_flags"]
    def lua_value(value: object) -> str:
        if isinstance(value, bool):
            return str(value).lower()
        if isinstance(value, str):
            return json.dumps(value)
        if isinstance(value, (int, float)):
            return repr(value)
        raise TypeError(f"unsupported configuration value: {value!r}")

    option_entries = []
    for option in manifest["modinfo_options"]:
        choices = ", ".join(
            "{description = %s, data = %s}" % (lua_value(choice["description"]), lua_value(choice["data"]))
            for choice in option["options"]
        )
        option_entries.append(
            "{name = %s, label = %s, options = {%s}, default = %s}"
            % (lua_value(option["name"]), lua_value(option["label_en"]), choices, lua_value(option["default"]))
        )
    options_lua = "configuration_options = {" + ", ".join(option_entries) + "}"
    modinfo = (
        'name = "testmod"\n'
        'description = "Isolated brick verification"\n'
        'author = "DST Mod Studio"\n'
        'version = "1.0.0"\n'
        'api_version = 10\n'
        'dst_compatible = true\n'
        f'client_only_mod = {str(flags["client_only_mod"]).lower()}\n'
        f'all_clients_require_mod = {str(flags["all_clients_require_mod"]).lower()}\n'
        f'{options_lua}\n'
    )
    (target / "modinfo.lua").write_text(modinfo, encoding="utf-8")
    return manifest


class BrickSchemaTests(unittest.TestCase):
    def test_every_brick_matches_schema_and_references_exist(self) -> None:
        for brick_id in BRICK_IDS:
            with self.subTest(brick=brick_id):
                validate_manifest(brick_id, load_manifest(brick_id))


class BrickToolVerificationTests(unittest.TestCase):
    def verify_brick(self, brick_id: str) -> None:
        with tempfile.TemporaryDirectory(prefix=f"dst_{brick_id}_") as temp:
            mod = Path(temp) / "testmod"
            mod.mkdir()
            manifest = materialize(brick_id, mod)
            lint_run = subprocess.run(
                [sys.executable, str(LINT), str(mod), "--strict", "--json"],
                cwd=ROOT, capture_output=True, text=True, check=False,
            )
            self.assertEqual(lint_run.returncode, 0, lint_run.stderr or lint_run.stdout)
            lint = json.loads(lint_run.stdout)
            self.assertTrue(lint["ok"], lint["issues"])
            self.assertEqual(0, lint["counts"]["error"], lint["issues"])
            self.assertEqual(0, lint["counts"]["warning"], lint["issues"])

            radar_run = subprocess.run(
                [sys.executable, str(RADAR), "--mods", str(mod), "--json"],
                cwd=ROOT, capture_output=True, text=True, check=False,
            )
            self.assertEqual(radar_run.returncode, 0, radar_run.stderr or radar_run.stdout)
            radar = json.loads(radar_run.stdout)
            self.assertTrue(radar["complete"])
            self.assertEqual([], radar["conflicts"], radar["conflicts"])
            self.assertEqual(manifest["modinfo_flags"]["client_only_mod"], radar["scanned_mods"][0]["client_only_mod"])

    def test_hud_widget(self) -> None:
        self.verify_brick("hud_widget")

    def test_hotkey_guard(self) -> None:
        self.verify_brick("hotkey_guard")

    def test_draggable_persist(self) -> None:
        self.verify_brick("draggable_persist")

    def test_camera_smooth(self) -> None:
        self.verify_brick("camera_smooth")

    def test_container_ui(self) -> None:
        self.verify_brick("container_ui")


if __name__ == "__main__":
    unittest.main()
