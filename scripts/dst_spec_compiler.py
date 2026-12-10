#!/usr/bin/env python3
"""Compile a strict declarative DST spec into an audited mod skeleton."""
from __future__ import annotations

import argparse
import copy
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sys
import time
import uuid
import zlib
from typing import Any, Sequence

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
import dst_asset_audit, dst_autofix, dst_composer, dst_content_pack, dst_cross_audit, dst_envelope, dst_lint

MOD_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,40}$"); IDENT_RE = re.compile(r"^[a-z][a-z0-9_]{1,47}$"); TAG_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
TOP_FIELDS = {
    "mod_id", "name", "version", "author", "description", "items", "stations",
    "containers", "buff_huds", "features", "rpcs", "replicables", "escape_modules",
    "all_clients_require_mod", "client_only_mod", "generate_scenario", "scenario_lua",
}
ITEM_FIELDS = set(dst_content_pack.ITEM_FIELDS) | {"name", "description", "recipe_description"}
STATION_FIELDS = {"id", "title", "title_zh", "title_en", "tech", "description"}
CONTAINER_FIELDS = {"id", "title", "allowed_tags", "disallowed_tags", "allowed_prefabs", "columns", "rows"}
BUFF_FIELDS = {"id", "title", "duration", "position"}
FEATURE_FIELDS = {"id", "title", "attach_to", "attach_target", "components", "events", "dynamic_refs", "description", "body_lua"}
RPC_FIELDS = {"namespace", "name", "scope", "id", "handler_feature", "buff_trigger"}

class SpecError(ValueError):
    """Structured file loading failure."""
    def __init__(self, code: str, path: str, message: str):
        super().__init__(message)
        self.code, self.path, self.message = code, path, message

def load_spec(path_or_dict: str | Path | dict[str, Any]) -> dict[str, Any]:
    """Load a mapping, JSON file, or safe YAML file."""
    if isinstance(path_or_dict, dict):
        return copy.deepcopy(path_or_dict)
    path = Path(path_or_dict)
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise SpecError("SPEC_READ_ERROR", str(path), f"cannot read spec: {exc}") from exc
    try:
        if path.suffix.lower() == ".json":
            value = json.loads(text)
        elif path.suffix.lower() in {".yaml", ".yml"}:
            try:
                import yaml
            except ImportError as exc:
                raise SpecError("YAML_UNAVAILABLE", str(path), "YAML requires PyYAML; use JSON when it is unavailable") from exc
            value = yaml.safe_load(text)
        else:
            raise SpecError("SPEC_FORMAT_UNSUPPORTED", str(path), "spec extension must be .json, .yaml, or .yml")
    except SpecError:
        raise
    except (json.JSONDecodeError, ValueError) as exc:
        raise SpecError("SPEC_PARSE_ERROR", str(path), f"invalid spec syntax: {exc}") from exc
    if not isinstance(value, dict):
        raise SpecError("SPEC_TYPE", "$", "spec root must be an object")
    return value
def _issue(code: str, path: str, message: str) -> dict[str, str]:
    return {"code": code, "path": path, "message": message}
def _unknown(obj: dict[str, Any], allowed: set[str], path: str, errors: list[dict[str, str]]) -> None:
    errors.extend(_issue("UNKNOWN_FIELD", f"{path}.{key}", f"unknown field '{key}'") for key in sorted(set(obj) - allowed))
def _array(spec: dict[str, Any], key: str, errors: list[dict[str, str]]) -> list[Any]:
    value = spec.get(key, [])
    if not isinstance(value, list):
        errors.append(_issue("FIELD_TYPE", f"$.{key}", f"{key} must be a list"))
        return []
    return value
def _strings(value: Any, path: str, errors: list[dict[str, str]], pattern: re.Pattern[str] | None = None) -> None:
    if not isinstance(value, list):
        errors.append(_issue("FIELD_TYPE", path, "must be a list of strings"))
        return
    for i, item in enumerate(value):
        if not isinstance(item, str) or not item.strip() or (pattern is not None and not pattern.fullmatch(item)):
            errors.append(_issue("FIELD_VALUE", f"{path}[{i}]", "must contain valid non-empty strings"))
def _components_expression(value: Any) -> bool:
    if isinstance(value, str):
        return bool(re.search(r"\.\s*components\s*\.|\bcomponents\s*\[", value, re.I))
    if isinstance(value, dict):
        return any(_components_expression(k) or _components_expression(v) for k, v in value.items())
    return isinstance(value, list) and any(_components_expression(v) for v in value)
def _records(spec: dict[str, Any], key: str, allowed: set[str], errors: list[dict[str, str]]) -> list[dict[str, Any]]:
    result, seen = [], set()
    for i, unit in enumerate(_array(spec, key, errors)):
        path = f"$.{key}[{i}]"
        if not isinstance(unit, dict):
            errors.append(_issue("FIELD_TYPE", path, f"{key[:-1]} must be an object")); continue
        result.append(unit); _unknown(unit, allowed, path, errors)
        ident = unit.get("id")
        if not isinstance(ident, str) or not IDENT_RE.fullmatch(ident):
            errors.append(_issue("UNIT_ID", f"{path}.id", "id must be a lowercase identifier"))
        elif ident in seen:
            errors.append(_issue("DUPLICATE_ID", f"{path}.id", f"duplicate id '{ident}'"))
        else:
            seen.add(ident)
    return result
def _validate_items(spec: dict[str, Any], errors: list[dict[str, str]]) -> None:
    items = _array(spec, "items", errors)
    valid = []
    for i, item in enumerate(items):
        path = f"$.items[{i}]"
        if not isinstance(item, dict):
            errors.append(_issue("FIELD_TYPE", path, "item must be an object")); continue
        _unknown(item, ITEM_FIELDS, path, errors)
        valid.append(item)
    if not valid or not all(isinstance(spec.get(k), str) for k in ("mod_id", "name", "version")):
        return
    try:
        pack_errors, _ = dst_content_pack.validate_pack(_content_pack({**spec, "items": valid}))
        errors.extend(_issue(e["code"], "$" + e["path"] if e["path"].startswith("items") else e["path"], e["message"]) for e in pack_errors)
    except (KeyError, TypeError, ValueError):
        errors.append(_issue("ITEM_PACK_INVALID", "$.items", "items cannot be transformed into a valid content pack"))

def validate_spec(spec: Any) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Return strict field-path validation errors and manual-review warnings."""
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    if not isinstance(spec, dict):
        return [_issue("SPEC_TYPE", "$", "spec root must be an object")], warnings
    _unknown(spec, TOP_FIELDS, "$", errors)
    if not isinstance(spec.get("mod_id"), str) or not MOD_ID_RE.fullmatch(spec["mod_id"]):
        errors.append(_issue("MOD_ID", "$.mod_id", "mod_id must match ^[a-z][a-z0-9_]{1,40}$"))
    for key in ("name", "version"):
        if not isinstance(spec.get(key), str) or not spec[key].strip():
            errors.append(_issue("REQUIRED_FIELD", f"$.{key}", f"{key} is required and must be a non-empty string"))
    for key in ("author", "description", "scenario_lua"):
        if key in spec and not isinstance(spec[key], str):
            errors.append(_issue("FIELD_TYPE", f"$.{key}", f"{key} must be a string"))
    for key in ("all_clients_require_mod", "client_only_mod", "generate_scenario"):
        if key in spec and not isinstance(spec[key], bool):
            errors.append(_issue("FIELD_TYPE", f"$.{key}", f"{key} must be boolean"))
    if spec.get("all_clients_require_mod") is True and spec.get("client_only_mod") is True:
        errors.append(_issue("MODINFO_FLAGS", "$", "all_clients_require_mod and client_only_mod cannot both be true"))
    _validate_items(spec, errors)
    stations = _records(spec, "stations", STATION_FIELDS, errors)
    for i, unit in enumerate(stations):
        if not any(isinstance(unit.get(k), str) and unit[k].strip() for k in ("title", "title_en", "title_zh")):
            errors.append(_issue("STATION_TITLE", f"$.stations[{i}].title", "station needs a title"))
        if "tech" in unit and (not isinstance(unit["tech"], str) or unit["tech"] not in {"SCIENCE_ONE", "SCIENCE_TWO", "MAGIC_TWO", "MAGIC_THREE"}):
            errors.append(_issue("STATION_TECH", f"$.stations[{i}].tech", "tech must be a supported vanilla prototyper tree"))
    containers = _records(spec, "containers", CONTAINER_FIELDS, errors)
    for i, unit in enumerate(containers):
        path = f"$.containers[{i}]"
        if _components_expression(unit):
            errors.append(_issue("CONTAINER_COMPONENTS_FORBIDDEN", path, "container specs cannot contain raw .components expressions"))
        for key in ("allowed_tags", "disallowed_tags"):
            if key in unit:
                _strings(unit[key], f"{path}.{key}", errors, TAG_RE)
        if "allowed_prefabs" in unit:
            _strings(unit["allowed_prefabs"], f"{path}.allowed_prefabs", errors, IDENT_RE)
        for key, default in (("columns", 4), ("rows", 3)):
            size = unit.get(key, default)
            if isinstance(size, bool) or not isinstance(size, int) or not 1 <= size <= 12:
                errors.append(_issue("GRID_SIZE", f"{path}.{key}", f"{key} must be an integer from 1 to 12"))
    buffs = _records(spec, "buff_huds", BUFF_FIELDS, errors)
    for i, unit in enumerate(buffs):
        if not isinstance(unit.get("title"), str):
            errors.append(_issue("UNIT_TITLE", f"$.buff_huds[{i}].title", "title must be a string"))
        if "duration" in unit and (isinstance(unit["duration"], bool) or not isinstance(unit["duration"], (int, float)) or unit["duration"] <= 0):
            errors.append(_issue("BUFF_DURATION", f"$.buff_huds[{i}].duration", "duration must be a positive number"))
        if "position" in unit and (not isinstance(unit["position"], list) or len(unit["position"]) != 2 or any(not isinstance(v, (int, float)) for v in unit["position"])):
            errors.append(_issue("BUFF_POSITION", f"$.buff_huds[{i}].position", "position must be a two-number list"))
    features = _records(spec, "features", FEATURE_FIELDS, errors)
    for i, unit in enumerate(features):
        if not isinstance(unit.get("title"), str):
            errors.append(_issue("UNIT_TITLE", f"$.features[{i}].title", "title must be a string"))
        for key in ("components", "events", "dynamic_refs"):
            if key in unit:
                _strings(unit[key], f"$.features[{i}].{key}", errors)
        for key in ("attach_to", "attach_target", "description", "body_lua"):
            if key in unit and not isinstance(unit[key], str):
                errors.append(_issue("FIELD_TYPE", f"$.features[{i}].{key}", f"{key} must be a string"))
        target = unit.get("attach_target")
        if isinstance(target, str) and not (target in {"player", "station", "container", "world"} or (target.startswith("item:") and IDENT_RE.fullmatch(target[5:]))):
            errors.append(_issue("FEATURE_TARGET", f"$.features[{i}].attach_target", "attach_target must be player, station, container, or item:<item_id>"))
    rpc_keys: set[tuple[str, str, str]] = set()
    for i, rpc in enumerate(_array(spec, "rpcs", errors)):
        path = f"$.rpcs[{i}]"
        if not isinstance(rpc, dict):
            errors.append(_issue("FIELD_TYPE", path, "RPC must be an object"))
            continue
        _unknown(rpc, RPC_FIELDS, path, errors)
        ns, name, scope = rpc.get("namespace"), rpc.get("name"), rpc.get("scope", "server")
        if not isinstance(ns, str) or not IDENT_RE.fullmatch(ns):
            errors.append(_issue("RPC_NAMESPACE", f"{path}.namespace", "namespace must be a lowercase identifier"))
        if not isinstance(name, str) or not IDENT_RE.fullmatch(name):
            errors.append(_issue("RPC_NAME", f"{path}.name", "name must be a lowercase identifier"))
        if not isinstance(scope, str) or scope not in {"server", "client", "shard"}:
            errors.append(_issue("RPC_SCOPE", f"{path}.scope", "scope must be server, client, or shard"))
        key = (str(ns), str(name), str(scope))
        if key in rpc_keys:
            errors.append(_issue("DUPLICATE_RPC", path, "duplicate RPC registration"))
        rpc_keys.add(key)
    replicables = _array(spec, "replicables", errors)
    _strings(replicables, "$.replicables", errors, IDENT_RE)
    escapes = _array(spec, "escape_modules", errors)
    for i, module in enumerate(escapes):
        if not isinstance(module, str) or not module.strip():
            errors.append(_issue("ESCAPE_MODULE", f"$.escape_modules[{i}]", "escape module must be a non-empty module name"))
    if escapes:
        warnings.append(_issue("ESCAPE_REVIEW", "$.escape_modules", "escape modules require manual source review; no logic will be fabricated"))
    return errors, warnings

def _lua(value: Any) -> str:
    return json.dumps(str(value), ensure_ascii=False)
def _prefab_id(mod_id: str, ident: str) -> str:
    return ident if ident.startswith(mod_id + "_") else f"{mod_id}_{ident}"
def _title(unit: dict[str, Any], fallback: str) -> tuple[str, str]:
    value = unit.get("title", fallback)
    return str(unit.get("title_zh", value)), str(unit.get("title_en", value))
def _content_pack(spec: dict[str, Any]) -> dict[str, Any]:
    items = []
    for source in spec.get("items", []):
        item = dict(source)
        for alias, fields in {"name": ("name_zh", "name_en"), "description": ("desc_zh", "desc_en"), "recipe_description": ("recipe_desc_zh", "recipe_desc_en")}.items():
            value = item.pop(alias, None)
            if value is not None:
                for field in fields: item.setdefault(field, value)
        item.setdefault("kind", "item")
        item.setdefault("name_zh", item.get("name_en", item.get("id", "Item")))
        item.setdefault("name_en", item.get("name_zh", item.get("id", "Item")))
        item.setdefault("desc_zh", item.get("desc_en", item["name_zh"]))
        item.setdefault("desc_en", item.get("desc_zh", item["name_en"]))
        if item.get("recipe") is not None:
            item.setdefault("recipe_desc_zh", item["name_zh"]); item.setdefault("recipe_desc_en", item["name_en"])
        items.append(item)
    filters, buffs = {}, {}
    for item in items:
        recipe = item.get("recipe", {}); fid = recipe.get("filter") if isinstance(recipe, dict) else None
        if isinstance(fid, str) and fid.upper() not in dst_content_pack.VANILLA_FILTERS:
            filters.setdefault(fid.upper(), {"id": fid, "title_zh": fid, "title_en": fid})
        if isinstance(item.get("buff"), str):
            buff = item["buff"]; buffs.setdefault(buff, {"id": buff, "duration": 60, "title_zh": buff, "title_en": buff})
    name = spec["name"]
    return {"schema_version": dst_content_pack.SCHEMA_VERSION, "mod_id": spec["mod_id"] if 3 <= len(spec["mod_id"]) <= 32 and spec["mod_id"] not in dst_content_pack.RESERVED_MOD_IDS else "dst_" + spec["mod_id"][:28],
        "mod_name_zh": name, "mod_name_en": name, "author": spec.get("author", "DST Mod Studio"),
        "version": spec["version"], "description_zh": spec.get("description", name),
        "description_en": spec.get("description", name), "items": items,
        "filters": list(filters.values()), "buffs": list(buffs.values())}
def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.rstrip() + "\n", encoding="utf-8", newline="\n")
def _brick_file(brick_id: str, target_match: str, mod_id: str) -> str:
    catalog = {row["id"]: row for row in dst_composer.load_bricks()}
    brick = catalog.get(brick_id)
    if brick is None:
        raise RuntimeError(f"required brick '{brick_id}' is not installed")
    entry = next((row for row in brick.get("files", []) if target_match in row.get("dest", row.get("target", ""))), None)
    if entry is None:
        raise RuntimeError(f"brick '{brick_id}' has no matching source file")
    source = dst_composer._brick_source(brick, entry.get("src", entry.get("source")))
    return dst_composer._substitute(source.read_text(encoding="utf-8"), mod_id, brick_id)

def _target_of(unit: dict[str, Any]) -> str:
    return str(unit.get("attach_target") or unit.get("attach_to") or "player")
def _attach_lines(feature_ids: list[str], side: str) -> str:
    fn = "AttachClient" if side == "client" else "AttachServer"
    return "".join(f'    local _f_{fid} = require("modules/{fid}"); if _f_{fid}.{fn} then _f_{fid}.{fn}(inst) end\n' for fid in feature_ids)
def _station_prefab(mod_id: str, unit: dict[str, Any], features: list[str] | None = None) -> tuple[str, str, str]:
    prefab = _prefab_id(mod_id, unit["id"]); placer = prefab + "_placer"
    tech = unit.get("tech", "SCIENCE_TWO"); fids = list(features or [])
    source = f'''local assets = {{ Asset("ANIM", "anim/treasure_chest.zip") }}
local function fn()
    local inst = CreateEntity()
    inst.entity:AddTransform()
    inst.entity:AddAnimState()
    inst.entity:AddNetwork()
    inst.AnimState:SetBank("chest")
    inst.AnimState:SetBuild("treasure_chest")
    inst.AnimState:PlayAnimation("closed")
    inst:AddTag("structure")
{_attach_lines(fids, "client")}    inst.entity:SetPristine()
    if not TheWorld.ismastersim then return inst end
    inst:AddComponent("inspectable")
    inst:AddComponent("prototyper")
    inst.components.prototyper.trees = TUNING.PROTOTYPER_TREES.{tech}
    inst:AddComponent("workable")
    inst.components.workable:SetWorkAction(ACTIONS.HAMMER)
    inst.components.workable:SetWorkLeft(4)
    inst.components.workable:SetOnFinishCallback(function() inst:Remove() end)
{_attach_lines(fids, "server")}    return inst
end
return Prefab({_lua(prefab)}, fn, assets), MakePlacer({_lua(placer)}, "chest", "treasure_chest", "closed")
'''
    return prefab, placer, source
def _container_prefab(mod_id: str, unit: dict[str, Any], features: list[str] | None = None) -> tuple[str, str]:
    prefab = _prefab_id(mod_id, unit["id"]); fids = list(features or [])
    source = f'''local assets = {{ Asset("ANIM", "anim/treasure_chest.zip") }}
local function fn()
    local inst = CreateEntity()
    inst.entity:AddTransform()
    inst.entity:AddAnimState()
    inst.entity:AddNetwork()
    inst.AnimState:SetBank("chest")
    inst.AnimState:SetBuild("treasure_chest")
    inst.AnimState:PlayAnimation("closed")
    inst:AddTag("structure")
{_attach_lines(fids, "client")}    inst.entity:SetPristine()
    if not TheWorld.ismastersim then return inst end
    inst:AddComponent("inspectable")
    inst:AddComponent("container")
    inst.components.container:WidgetSetup({_lua(prefab)})
    inst.OnSave = function(entity, data)
        if entity.components.container ~= nil then return entity.components.container:OnSave() end
    end
    inst.OnLoad = function(entity, data)
        if entity.components.container ~= nil then entity.components.container:OnLoad(data) end
    end
{_attach_lines(fids, "server")}    return inst
end
return Prefab({_lua(prefab)}, fn, assets)
'''
    return prefab, source
def _station_lua(mod_id: str, stations: list[dict[str, Any]]) -> str:
    rows = ["local G = GLOBAL", "local STRINGS = G.STRINGS"]
    for unit in stations:
        prefab = _prefab_id(mod_id, unit["id"])
        filt = f"{mod_id}_{unit['id']}_tab".upper()
        zh, en = _title(unit, unit["id"])
        rows += [
            f"local filter_{unit['id']} = {_lua(filt)}",
            f'AddRecipeFilter({{ name = filter_{unit["id"]}, atlas = "images/crafting_menu_icons.xml", image = "filter_modded.tex" }})',
            f"STRINGS.UI.CRAFTING_FILTERS[filter_{unit['id']}] = {_lua(en)}",
            f'AddPrototyperDef({_lua(prefab)}, {{ icon_atlas = "images/crafting_menu_icons.xml", icon_image = "station_crafting_table.tex", is_crafting_station = false, action_str = "USE", filter_text = {_lua(en)} }})',
            f"STRINGS.NAMES[G.string.upper({_lua(prefab)})] = {_lua(zh)}",
            f"AddRecipe2({_lua(prefab)}, {{ G.Ingredient('boards', 2), G.Ingredient('cutstone', 2) }}, G.TECH.SCIENCE_ONE, {{ placer = {_lua(prefab + '_placer')}, min_spacing = 2, atlas = 'images/inventoryimages3.xml', image = 'researchlab.tex' }}, {{ 'STRUCTURES' }})",
            f"STRINGS.RECIPE_DESC[G.string.upper({_lua(prefab)})] = {_lua(en)}",
        ]
    return "\n".join(rows) + "\n"
def _container_lua(mod_id: str, units: list[dict[str, Any]]) -> str:
    rows = [f'local ContainerUI = GLOBAL.require("{mod_id}_container_ui")', 'local containers = GLOBAL.require("containers")']
    for unit in units:
        prefab = _prefab_id(mod_id, unit["id"])
        allowed = [f"item:HasTag({_lua(tag)})" for tag in unit.get("allowed_tags", [])]
        allowed += [f"item.prefab == {_lua(name)}" for name in unit.get("allowed_prefabs", [])]
        denied_tags = list(dict.fromkeys(["irreplaceable", *unit.get("disallowed_tags", [])]))
        denied = [f"not item:HasTag({_lua(tag)})" for tag in denied_tags]
        checks = (["(" + " or ".join(allowed) + ")"] if allowed else []) + denied
        rows += [
            f"ContainerUI.Register(containers, {_lua(prefab)}, {unit.get('columns', 4)}, {unit.get('rows', 3)}, function(container, item, slot)",
            f"    return item ~= nil and ({' and '.join(checks) if checks else 'true'})", "end)",
        ]
    return "\n".join(rows) + "\n"
def _buff_files(mod_id: str, units: list[dict[str, Any]]) -> tuple[str, str, str]:
    helper = _brick_file("buff_hud_sync", "_buff_hud.lua", mod_id); badge = _brick_file("buff_hud_sync", "_buff_badge.lua", mod_id)
    rows = ["local G = GLOBAL", f'local BuffHud = G.require("{mod_id}_buff_hud")', "AddPlayerPostInit(function(inst)", "    BuffHud.AttachNetvar(inst)", "end)", 'AddClassPostConstruct("widgets/controls", function(self)', "    local owner = self.owner or G.rawget(G, \"ThePlayer\")", "    if owner == nil then return end", f'    local Badge = G.require("widgets/{mod_id}_buff_badge")']
    for i, unit in enumerate(units):
        field = f"{mod_id}_{unit['id']}_badge"
        pos = unit.get("position", [0, -220 - 52 * i])
        rows += [f"    self.{field} = self:AddChild(Badge(owner))", f"    self.{field}:SetPosition({pos[0]}, {pos[1]}, 0)"]
    rows.append("end)")
    return helper, badge, "\n".join(rows) + "\n"

def _locator_header(unit: dict[str, Any], game_home: str | Path | None) -> str:
    try:
        import dst_graph
        build = getattr(dst_graph, "build_honest_locator_header", None)
        if callable(build):
            result = build(components=unit.get("components", []), events=unit.get("events", []),
                           dynamic_refs=unit.get("dynamic_refs", []), game_home=game_home)
            if isinstance(result, str) and result.strip():
                return result.rstrip()
    except Exception:
        pass
    refs = sorted(set(map(str, unit.get("components", []) + unit.get("events", []) + unit.get("dynamic_refs", []))))
    return "-- [dynamic/unknown: 须做 nil 判空或按行号核对源码]\n-- Honest locator inputs: " + (", ".join(refs) or "none declared")
def _feature_lua(unit: dict[str, Any], game_home: str | Path | None, mod_id: str = "", has_buff: bool = False) -> str:
    header = _locator_header(unit, game_home)
    meta = f'-- Bound attach_target: {_target_of(unit)}'
    if has_buff and mod_id:
        meta += f'\n-- Exposed BuffHud helper: require("{mod_id}_buff_hud") -> BuffHud.Apply(player, name, duration), BuffHud.GetRemaining(player)'
    if isinstance(unit.get("body_lua"), str) and unit["body_lua"].strip():
        return header + "\n" + meta + "\n" + unit["body_lua"].rstrip() + "\n"
    return header + "\n" + meta + '''
local M = {}
function M.AttachServer(inst)
    -- Implement only after verifying the listed APIs against local game source.
end
function M.AttachClient(inst)
    -- Implement only client-safe presentation behavior after source verification.
end
return M
'''
def _feature_hooks_lua(features: list[dict[str, Any]]) -> str:
    rows = ["local G = GLOBAL"]
    for unit in features:
        target, fid = _target_of(unit), unit["id"]
        if target in {"station", "container"}:
            continue
        hook = "AddPlayerPostInit(function(inst)" if target in {"player", "world"} else f"AddPrefabPostInit({_lua(target[5:])}, function(inst)"
        rows += [hook, f'    local mod = G.require("modules/{fid}")', "    if mod.AttachClient then mod.AttachClient(inst) end",
                 "    if G.TheWorld ~= nil and G.TheWorld.ismastersim and mod.AttachServer then mod.AttachServer(inst) end", "end)"]
    return "\n".join(rows) + "\n" if len(rows) > 1 else ""
def _rpc_files(mod_id: str, rpcs: list[dict[str, Any]], has_buff: bool, default_dur: float = 20.0) -> tuple[str, str]:
    handlers, calls = ["local handlers = {}"], [f'local handlers = G.require("modules/{mod_id}_rpc_handlers")']
    for i, rpc in enumerate(rpcs):
        key = rpc.get("id", f"handler_{i + 1}")
        key = key if isinstance(key, str) and IDENT_RE.fullmatch(key) else f"handler_{i + 1}"
        feat = rpc.get("handler_feature")
        bt = rpc.get("buff_trigger")
        body = ["    if player == nil or not player:IsValid() then return end"]
        if has_buff:
            body.append(f'    local BuffHud = require("{mod_id}_buff_hud"); BuffHud.AttachNetvar(player)')
        if isinstance(feat, str) and IDENT_RE.fullmatch(feat):
            body.append(f'    local mod = require("modules/{feat}"); if mod ~= nil and type(mod.OnRPC) == "function" then mod.OnRPC(player, ...) end')
        if has_buff and (bt or not feat):
            bname = bt.get("name", key) if isinstance(bt, dict) else (bt if isinstance(bt, str) and bt else key)
            bdur = float(bt.get("duration", default_dur)) if isinstance(bt, dict) else default_dur
            body.append(f'    if BuffHud.GetRemaining(player) <= 0 then BuffHud.Apply(player, {_lua(bname)}, {bdur}) end')
        elif not feat:
            body.append(f'    player[{_lua("_" + mod_id + "_rpc_hits")}] = (player[{_lua("_" + mod_id + "_rpc_hits")}] or 0) + 1')
        handlers += [f"handlers[{_lua(key)}] = function(player, ...)", *body, "end"]
        kind = {"server": "AddModRPCHandler", "client": "AddClientModRPCHandler", "shard": "AddShardModRPCHandler"}[rpc.get("scope", "server")]
        calls.append(f"{kind}({_lua(rpc['namespace'])}, {_lua(rpc['name'])}, handlers[{_lua(key)}])")
    return "\n".join(handlers + ["return handlers", ""]), "\n".join(calls)
def _modmain(spec: dict[str, Any], pack: dict[str, Any] | None, prefabs: list[str], rpc_calls: str, has_hooks: bool) -> str:
    mod_id = spec["mod_id"]
    rows = ["local G = GLOBAL", "local STRINGS = G.STRINGS", "PrefabFiles = {" + ", ".join(_lua(v) for v in sorted(set(prefabs))) + "}", "Assets = {}"]
    if pack:
        rows.extend(dst_content_pack._assets_for(pack))
        rows.extend(f'RegisterInventoryItemAtlas(G.resolvefilepath({_lua(item["atlas"])}), {_lua((dst_content_pack._image_base(item["image"]) if item.get("image") else item["id"]) + ".tex")})' for item in pack["items"] if item.get("atlas"))
        pack_id = pack["mod_id"]
        rows += [f'modimport("scripts/{pack_id}_pack_strings.lua")', f'modimport("scripts/{pack_id}_pack_recipes.lua")']
    for key, file in (("stations", "stations"), ("containers", "containers"), ("buff_huds", "buff_huds")):
        if spec.get(key):
            rows.append(f'modimport("scripts/{mod_id}_{file}.lua")')
    if has_hooks:
        rows.append(f'modimport("scripts/{mod_id}_features.lua")')
    if rpc_calls:
        rows.append(rpc_calls)
    rows.extend(f"AddReplicableComponent({_lua(name)})" for name in spec.get("replicables", []))
    return "\n".join(rows) + "\n"
def _modinfo(spec: dict[str, Any]) -> str:
    return "\n".join([
        f"name = {_lua(spec['name'])}", f"description = {_lua(spec.get('description', spec['name']))}",
        f"author = {_lua(spec.get('author', 'DST Mod Studio'))}", f"version = {_lua(spec['version'])}",
        "api_version = 10", "dst_compatible = true",
        f"all_clients_require_mod = {'true' if spec.get('all_clients_require_mod', True) else 'false'}",
        f"client_only_mod = {'true' if spec.get('client_only_mod', False) else 'false'}", "",
    ])
def _scenario(spec: dict[str, Any], prefabs: list[str]) -> str:
    if isinstance(spec.get("scenario_lua"), str):
        return spec["scenario_lua"].rstrip() + "\n"
    if not spec.get("generate_scenario"):
        return ""
    mod_id = spec["mod_id"]
    rows = ["-- Generated server scenario; executed by dst_scenario_runner.py."]
    for prefab in prefabs:
        rows += [f"SCENARIO.step({_lua('spawn ' + prefab)}, function()", f"    local inst = SCENARIO.spawn({_lua(prefab)})", "    SCENARIO.assert(inst ~= nil)", "    inst:Remove()", "end)"]
    for unit in spec.get("stations", []):
        prefab = _prefab_id(mod_id, unit["id"])
        rows += [f"SCENARIO.step({_lua('station prototyper ' + prefab)}, function()",
                 f"    local prefab, placer = {_lua(prefab)}, {_lua(prefab + '_placer')}; local all_recipes = GLOBAL.rawget(GLOBAL, 'AllRecipes')",
                 "    local inst = SCENARIO.spawn(prefab)",
                 '    SCENARIO.assert(inst.components.prototyper ~= nil and inst.components.workable ~= nil and all_recipes ~= nil and all_recipes[prefab] ~= nil and all_recipes[prefab].placer == placer)',
                 '    inst:PushEvent("onopen", {}); inst:PushEvent("onclose", nil)', "    inst:Remove()", "end)"]
    for unit in spec.get("containers", []):
        prefab = _prefab_id(mod_id, unit["id"])
        allow_p = (unit.get("allowed_prefabs") or ["cutgrass"])[0]
        allow_t = (unit.get("allowed_tags") or [""])[0]
        rows += [f"SCENARIO.step({_lua('container itemtestfn dual branch ' + prefab)}, function()",
                 f'    local params = GLOBAL.require("containers").params[{_lua(prefab)}]',
                 "    SCENARIO.assert(params ~= nil and #params.widget.slotpos == " + str(unit.get("columns", 4) * unit.get("rows", 3)) + ")",
                 f'    local ok_item = {{ prefab = {_lua(allow_p)}, HasTag = function(_, t) return t == {_lua(allow_t)} end }}',
                 '    local bad_item = { prefab = "forbidden_stub", HasTag = function(_, t) return t == "irreplaceable" end }',
                 '    SCENARIO.assert(params.itemtestfn(nil, ok_item, 1) == true)',
                 '    SCENARIO.assert(params.itemtestfn(nil, bad_item, 1) == false)', "end)"]
    if spec.get("buff_huds") and spec.get("rpcs"):
        rpc_key = spec["rpcs"][0].get("id", "handler_1")
        rows += ['SCENARIO.step("rpc triggers BuffHud.Apply and netvar jumps 0 -> >0", function()',
                 f'    local buff = GLOBAL.require("{mod_id}_buff_hud")',
                 f'    local handlers = GLOBAL.require("modules/{mod_id}_rpc_handlers")',
                 '    local ent = GLOBAL.CreateEntity(); ent.entity:AddTransform(); ent.entity:AddNetwork()',
                 '    ent:AddComponent("health"); ent:AddComponent("combat"); ent:AddComponent("inventory")',
                 '    buff.AttachNetvar(ent); local before = buff.GetRemaining(ent)',
                 f'    SCENARIO.assert(before == 0); handlers[{_lua(rpc_key)}](ent)',
                 '    local after = buff.GetRemaining(ent)',
                 f'    print(string.format("[DST_BUFF_SYNC_PROOF] rpc={rpc_key} before=%d after=%d", before, after))',
                 '    SCENARIO.assert(after > 0); buff.ClearAll(ent); ent:Remove()', "end)"]
    elif spec.get("buff_huds"):
        rows += ['SCENARIO.step("buff HUD Apply netvar jump", function()',
                 f'    local buff = GLOBAL.require("{mod_id}_buff_hud")',
                 '    local ent = GLOBAL.CreateEntity(); ent.entity:AddTransform(); ent.entity:AddNetwork()',
                 '    buff.AttachNetvar(ent); local before = buff.GetRemaining(ent); buff.Apply(ent, "smoke_buff", 15)',
                 '    local after = buff.GetRemaining(ent); print(string.format("[DST_BUFF_SYNC_PROOF] before=%d after=%d", before, after))',
                 '    SCENARIO.assert(before == 0 and after > 0); buff.ClearAll(ent); ent:Remove()', "end)"]
    return "\n".join(rows) + "\n"
def _append_name(path: Path, prefab: str, title: str) -> None:
    current = path.read_text(encoding="utf-8") if path.is_file() else ""
    _write(path, current + f"STRINGS.NAMES[G.string.upper({_lua(prefab)})] = {_lua(title)}")
def _generate(stage: Path, spec: dict[str, Any], game_home: str | Path | None) -> None:
    mod_id = spec["mod_id"]
    prefab_files, spawn_names = [], []
    features = spec.get("features", [])
    station_fids = [u["id"] for u in features if _target_of(u) == "station"]
    container_fids = [u["id"] for u in features if _target_of(u) == "container"]
    has_buff = bool(spec.get("buff_huds"))
    default_dur = float(spec["buff_huds"][0].get("duration", 20)) if has_buff else 20.0
    pack = _content_pack(spec) if spec.get("items") else None
    if pack:
        dst_content_pack.build_pack(pack, stage, force=True)
        prefab_files.append(f"{pack['mod_id']}_pack_items")
        spawn_names.extend(item["id"] for item in pack["items"])
    for unit in spec.get("stations", []):
        prefab, placer, source = _station_prefab(mod_id, unit, station_fids)
        path = stage / "scripts" / "prefabs" / f"{prefab}.lua"
        _write(path, source)
        prefab_files.append(path.stem)
        spawn_names.extend((prefab, placer))
    for unit in spec.get("containers", []):
        prefab, source = _container_prefab(mod_id, unit, container_fids)
        _write(stage / "scripts" / "prefabs" / f"{prefab}.lua", source)
        prefab_files.append(prefab)
        spawn_names.append(prefab)
    if spec.get("stations"):
        _write(stage / "scripts" / f"{mod_id}_stations.lua", _station_lua(mod_id, spec["stations"]))
    if spec.get("containers"):
        _write(stage / "scripts" / f"{mod_id}_container_ui.lua", _brick_file("container_ui", "_container_ui.lua", mod_id))
        _write(stage / "scripts" / f"{mod_id}_containers.lua", _container_lua(mod_id, spec["containers"]))
    if has_buff:
        helper, badge, runtime = _buff_files(mod_id, spec["buff_huds"])
        _write(stage / "scripts" / f"{mod_id}_buff_hud.lua", helper)
        _write(stage / "scripts" / "widgets" / f"{mod_id}_buff_badge.lua", badge)
        _write(stage / "scripts" / f"{mod_id}_buff_huds.lua", runtime)
    hooks_lua = ""
    if features:
        for unit in features:
            _write(stage / "scripts" / "modules" / f"{unit['id']}.lua", _feature_lua(unit, game_home, mod_id, has_buff))
        hooks_lua = _feature_hooks_lua(features)
        if hooks_lua:
            _write(stage / "scripts" / f"{mod_id}_features.lua", hooks_lua)
    calls = ""
    if spec.get("rpcs"):
        handlers, calls = _rpc_files(mod_id, spec["rpcs"], has_buff, default_dur)
        _write(stage / "scripts" / "modules" / f"{mod_id}_rpc_handlers.lua", handlers)
    _write(stage / "modmain.lua", _modmain(spec, pack, prefab_files, calls, bool(hooks_lua)))
    for unit in [*spec.get("stations", []), *spec.get("containers", [])]:
        _append_name(stage / "modmain.lua", _prefab_id(mod_id, unit["id"]), str(unit.get("title_zh", unit.get("title", unit["id"]))))
    _write(stage / "modinfo.lua", _modinfo(spec))
    scenario = _scenario(spec, spawn_names)
    if scenario:
        _write(stage / "tests" / "server_scenario.lua", scenario)

def _managed_files(root: Path) -> set[str]:
    try:
        data = json.loads((root / ".dst_spec_manifest.json").read_text(encoding="utf-8"))
        values = data.get("managed_files", []) if isinstance(data, dict) else []
        return {v for v in values if isinstance(v, str) and _safe_rel(v)}
    except (OSError, json.JSONDecodeError):
        return set()
def _safe_rel(value: str) -> bool:
    path = PurePosixPath(value)
    return bool(value) and not path.is_absolute() and all(part not in {"", ".", ".."} for part in path.parts)
def _manifest(stage: Path, spec: dict[str, Any]) -> None:
    files = sorted(p.relative_to(stage).as_posix() for p in stage.rglob("*") if p.is_file() and p.name != ".dst_spec_manifest.json")
    data = {"schema_version": 1, "compiler": "dst_spec_compiler", "mod_id": spec["mod_id"], "managed_files": files}
    (stage / ".dst_spec_manifest.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
def _promote(stage: Path, out: Path) -> None:
    managed = _managed_files(out) if out.is_dir() else set()
    files = sorted(p.relative_to(stage).as_posix() for p in stage.rglob("*") if p.is_file())
    if out.exists():
        conflicts = [name for name in files if (out / PurePosixPath(name)).exists() and name not in managed]
        if conflicts:
            raise FileExistsError("refusing to overwrite unmanaged output file: " + conflicts[0])
    merge, backup = (out.parent / f".dst_spec_merge_{uuid.uuid4().hex}", out.parent / f".dst_spec_backup_{uuid.uuid4().hex}")
    moved = False
    try:
        shutil.copytree(out, merge, symlinks=True) if out.exists() else merge.mkdir()
        for name in managed - set(files):
            parts = PurePosixPath(name).parts; old = merge / PurePosixPath(name)
            if _safe_rel(name) and not any(merge.joinpath(*parts[:i]).is_symlink() for i in range(1, len(parts))) and old.is_file() and not old.is_symlink(): old.unlink()
        for name in files:
            dest = merge / PurePosixPath(name)
            cursor = merge
            for part in PurePosixPath(name).parts[:-1]:
                cursor /= part
                if cursor.is_symlink():
                    raise FileExistsError(f"output path crosses symlink: {name}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists() or dest.is_symlink():
                dest.unlink()
            shutil.copy2(stage / PurePosixPath(name), dest)
        if out.exists():
            os.replace(out, backup)
            moved = True
        try:
            os.replace(merge, out)
        except BaseException:
            if moved and not out.exists():
                os.replace(backup, out)
                moved = False
            raise
        if moved:
            shutil.rmtree(backup, ignore_errors=True)
    finally:
        if merge.exists():
            shutil.rmtree(merge, ignore_errors=True)
        if backup.exists() and out.exists():
            shutil.rmtree(backup, ignore_errors=True)
def _finding(code: str, severity: str, file: str, line: int, message: str) -> dict[str, Any]:
    return {"code": code, "severity": severity, "file": file, "line": line, "message": message}
def _issues(report: dict[str, Any]) -> list[dict[str, Any]]:
    return [_finding(str(row.get("code", "AUDIT_ISSUE")), str(row.get("severity", "error")),
                     str(row.get("file", "")), int(row.get("line", 1) or 1), str(row.get("message", "audit issue")))
            for row in report.get("issues", report.get("findings", [])) if isinstance(row, dict)]
def _failed(report: dict[str, Any]) -> bool:
    return bool(report.get("error") or report.get("counts", {}).get("error", 0))
def _metrics(start: float, static_ms: float = 0, raw: bytes = b"", applied: list[str] | None = None) -> dict[str, Any]:
    return {
        "headless_server_boots": 0, "gui_client_boots": 0, "raw_log_bytes": len(raw), "envelope_bytes": 0,
        "compression_ratio": 0.0,
        "wall_time_ms": {"static_ms": round(static_ms, 3), "server_ms": 0, "client_live_ms": 0,
                          "total_ms": round((time.perf_counter() - start) * 1000, 3)},
        "autofix_applied_codes": sorted(set(applied or [])),
    }
def _report_summary(reports: dict[str, Any]) -> dict[str, Any]:
    return {name: {"ok": bool(rep.get("ok")), "counts": rep.get("counts", {})} for name, rep in reports.items() if isinstance(rep, dict)}
def _envelope(status: str, code: str, summary: str, out: Path, revision: str | None,
              findings: list[dict[str, Any]], metrics: dict[str, Any], artifacts: dict[str, Any]) -> dict[str, Any]:
    result = dst_envelope.make_envelope(tool="dst_spec_compiler", status=status, code=code, summary=summary,
        workspace=out, revision=revision, run_id=uuid.uuid4().hex, findings=findings, max_findings=10,
        applied_fixes=metrics.get("autofix_applied_codes", []), artifacts=artifacts, metrics=metrics)
    env_bytes = len(json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    raw_bytes = int(result["metrics"].get("raw_log_bytes", 0))
    result["metrics"]["envelope_bytes"] = env_bytes
    result["metrics"]["compression_ratio"] = round(raw_bytes / max(1, env_bytes), 2) if raw_bytes else 0.0
    return result

def compile_spec(spec_or_path: str | Path | dict[str, Any], out_dir: str | Path, *,
                 base_revision: str | None = None, op_id: str | None = None,
                 game_home: str | Path | None = None, run_autofix: bool = True,
                 dry_run: bool = False) -> dict[str, Any]:
    """Compile in same-volume staging, audit, then promote as one directory swap."""
    started = time.perf_counter()
    out = Path(out_dir).expanduser().resolve()
    findings: list[dict[str, Any]] = []
    metrics = _metrics(started)
    if base_revision is not None and out.is_dir():
        revision = dst_envelope.compute_workspace_revision(out)
        if revision != base_revision:
            findings.append(_finding("REVISION_MISMATCH", "error", str(out), 1, "output revision differs from base_revision"))
            return _envelope("FAIL", "REVISION_MISMATCH", "Output revision does not match base_revision.", out, revision, findings, metrics, {"op_id": op_id})
    try:
        spec = load_spec(spec_or_path)
    except SpecError as exc:
        findings.append(_finding(exc.code, "error", exc.path, 1, exc.message))
        return _envelope("FAIL", exc.code, "Spec could not be loaded.", out, None, findings, metrics, {"op_id": op_id})
    errors, warnings = validate_spec(spec)
    findings += [_finding(v["code"], "error", v["path"], 1, v["message"]) for v in errors]
    findings += [_finding(v["code"], "warning", v["path"], 1, v["message"]) for v in warnings]
    if errors:
        return _envelope("FAIL", "SPEC_INVALID", "Spec validation failed.", out, None, findings, metrics, {"op_id": op_id})
    out.parent.mkdir(parents=True, exist_ok=True)
    stage = out.parent / f".dst_spec_stage_{uuid.uuid4().hex}"
    stage.mkdir()
    reports: dict[str, Any] = {}
    applied: list[str] = []
    static_start = time.perf_counter()
    try:
        _generate(stage, spec, game_home)
        _manifest(stage, spec)
        if run_autofix:
            fixed = dst_autofix.run_autofix(stage, rules=("AF01_UTF8_BOM_STRIP", "AF02_DETERMINISTIC_FORMAT_CLEAN", "AF03_REBUILD_GENERATED_MANIFEST"))
            applied = fixed.get("metrics", {}).get("autofix_applied_codes", [])
            if fixed.get("status") == "FAIL":
                findings.extend(_issues(fixed))
        reports["lint"] = dst_lint.lint_target(stage, strict=True, game_home=game_home)
        reports["cross_audit"] = dst_cross_audit.audit_mod(stage)
        reports["asset_audit"] = dst_asset_audit.audit_mod_assets(stage)
        for report in reports.values():
            findings.extend(_issues(report))
        static_ms = (time.perf_counter() - static_start) * 1000
        raw = json.dumps(reports, ensure_ascii=False, default=str).encode("utf-8")
        metrics = _metrics(started, static_ms, raw, applied)
        gate_failed = (_failed(reports["lint"]) or _failed(reports["cross_audit"]) or _failed(reports["asset_audit"])
                       or any(f["severity"] == "error" for f in findings))
        if gate_failed:
            shutil.rmtree(stage, ignore_errors=True)
            revision = dst_envelope.compute_workspace_revision(out) if out.is_dir() else None
            return _envelope("FAIL", "STAGING_VERIFY_FAILED", "Staged output failed a static, cross-file, or asset gate.",
                             out, revision, findings, metrics, {"op_id": op_id, "gates": _report_summary(reports)})
        _manifest(stage, spec)
        if not dry_run:
            _promote(stage, out)
        revision = dst_envelope.compute_workspace_revision(out) if out.is_dir() and not dry_run else None
        review = bool(spec.get("escape_modules"))
        if review:
            findings.append(_finding("ESCAPE_MODULE_REVIEW", "warning", "", 1, "escape_modules need manual review; logic was not fabricated"))
        status = "NEEDS_REVIEW" if review else "PASS"
        code = "ESCAPE_MODULE_REVIEW" if review else ("DRY_RUN_PASS" if dry_run else "SPEC_COMPILED")
        shutil.rmtree(stage, ignore_errors=True)
        return _envelope(status, code, "Static gates passed; manual review is required." if review else "Spec compiled and passed static gates.",
                         out, revision, findings, metrics, {"op_id": op_id, "gates": _report_summary(reports)})
    except Exception as exc:
        static_ms = (time.perf_counter() - static_start) * 1000
        findings.append(_finding("STAGING_VERIFY_FAILED", "error", str(stage), 1, f"{type(exc).__name__}: {exc}"))
        shutil.rmtree(stage, ignore_errors=True)
        metrics = _metrics(started, static_ms, json.dumps(findings, ensure_ascii=False).encode("utf-8"), applied)
        revision = dst_envelope.compute_workspace_revision(out) if out.is_dir() else None
        return _envelope("FAIL", "STAGING_VERIFY_FAILED", "Staged compilation or verification failed.", out, revision,
                         findings, metrics, {"op_id": op_id, "gates": _report_summary(reports)})

def sample_benchmark_spec() -> dict[str, Any]:
    """Return the 15-item station, container, buff HUD, and module benchmark."""
    pack = dst_content_pack.sample_pack(15)
    return {
        "mod_id": "dst_studio_benchmark", "name": "DST Studio Benchmark", "version": "1.0.0",
        "author": "DST Mod Studio", "description": "Generated benchmark skeleton with reusable DST contracts.",
        "items": pack["items"],
        "stations": [{"id": "craft_station", "title": "Benchmark Station", "tech": "SCIENCE_TWO"}],
        "containers": [{"id": "safe_container", "title": "Benchmark Container", "columns": 4, "rows": 3,
                        "allowed_tags": ["relic_pack_material", "relic_pack_medal"],
                        "disallowed_tags": ["irreplaceable"], "allowed_prefabs": ["cutgrass", "twigs"]}],
        "buff_huds": [{"id": "buff", "title": "Benchmark Buff", "duration": 20, "position": [0, -220]}],
        "features": [
            {"id": "feature_a", "title": "Feature A", "attach_target": "player", "components": ["health"], "events": ["oneat"], "dynamic_refs": [], "description": "Player-wired aura module."},
            {"id": "feature_b", "title": "Feature B", "attach_target": "station", "components": ["prototyper"], "events": ["onopen", "onclose"], "dynamic_refs": [], "description": "Station-wired cycle module."},
            {"id": "feature_c", "title": "Feature C", "attach_target": "item:relic_pack_ember_blade", "components": ["combat", "health"], "events": ["onhitother"], "dynamic_refs": [], "description": "Weapon-wired combat module."},
        ],
        "rpcs": [{"namespace": "dst_studio_benchmark", "name": "request", "scope": "server", "id": "request",
                  "handler_feature": "feature_a", "buff_trigger": {"name": "benchmark_ward", "duration": 20}}],
        "replicables": [], "escape_modules": [], "generate_scenario": True,
    }

def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spec", nargs="?", help="JSON or YAML mod spec")
    parser.add_argument("--out", help="output mod directory")
    parser.add_argument("--base-revision")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-autofix", action="store_true")
    parser.add_argument("--game-home")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--emit-sample", metavar="PATH")
    args = parser.parse_args(argv)
    if args.emit_sample:
        path = Path(args.emit_sample)
        path.parent.mkdir(parents=True, exist_ok=True)
        spec = sample_benchmark_spec()
        path.write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"ok": True, "path": str(path.resolve()), "items": len(spec["items"])}, ensure_ascii=False) if args.json else f"Wrote sample spec: {path}")
        return 0
    if not args.spec or not args.out:
        parser.error("spec and --out are required unless --emit-sample is used")
    result = compile_spec(args.spec, args.out, base_revision=args.base_revision, game_home=args.game_home,
                          run_autofix=not args.no_autofix, dry_run=args.dry_run)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"{result['status']}: {result['summary']}")
        for finding in result["findings"]:
            print(f"  [{finding.get('severity')}] {finding.get('code')} {finding.get('file')}:{finding.get('line')} {finding.get('message')}")
    return 0 if result["status"] in {"PASS", "NEEDS_REVIEW"} else 1
if __name__ == "__main__":
    raise SystemExit(main())
