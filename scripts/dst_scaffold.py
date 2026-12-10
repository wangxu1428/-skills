#!/usr/bin/env python3
"""Deterministic DST Mod scaffold generator with strict schema and asset whitelists.

Pure Python 3 standard library implementation. Generates Lua 5.1-compatible,
multiplayer-safe Don't Starve Together mod skeletons across 8 common templates,
verifies structural contracts and ``dst_lint.py --strict``, and safely installs
validated mods via ``dst_locator.py``.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
from typing import Any, Sequence
import uuid


SCHEMA_VERSION = 1
GENERATOR_VERSION = "1.0.0"

EXIT_OK = 0
EXIT_VALIDATION_OR_LINT = 1
EXIT_CLI_OR_IO = 2
EXIT_INSTALL_CONFLICT = 3

IDENTIFIER_RE = re.compile(r"^[a-z][a-z0-9_]{1,47}$")
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")

LUA_RESERVED_WORDS: frozenset[str] = frozenset(
    {
        "and",
        "break",
        "do",
        "else",
        "elseif",
        "end",
        "false",
        "for",
        "function",
        "if",
        "in",
        "local",
        "nil",
        "not",
        "or",
        "repeat",
        "return",
        "then",
        "true",
        "until",
        "while",
    }
)

VALID_TEMPLATES: dict[str, dict[str, str]] = {
    "tweak": {
        "zh": "数值与机制调整（修改原版物品/玩家属性）",
        "en": "Modify vanilla item or player stats safely via PostInit.",
    },
    "weapon": {
        "zh": "原创武器（近战 / 远程 / 位面伤害）",
        "en": "Craftable custom weapon (melee, ranged, or planar).",
    },
    "armor": {
        "zh": "原创护甲（头部 / 身体护甲与位面防御）",
        "en": "Craftable custom armor (head or body slot, optional planar defense).",
    },
    "food": {
        "zh": "原创料理（烹饪锅配方与食谱属性）",
        "en": "Custom crockpot food with AddCookerRecipe and edible stats.",
    },
    "structure": {
        "zh": "原创建筑（箱子容器 / 科技制作站）",
        "en": "Buildable structure (container, workstation, or both).",
    },
    "buff": {
        "zh": "原创药水与增益 Buff（定时效果修饰）",
        "en": "Timed debuff/buff effect with a consumable trigger item.",
    },
    "follower": {
        "zh": "原创随从伙伴（忠诚跟随与护主战斗）",
        "en": "Custom follower creature with safe Brain/SG and loyalty persistence.",
    },
    "character": {
        "zh": "原创人物模板（三维属性、出生道具与双语台词）",
        "en": "Playable character skeleton with custom stats and asset TODO slots.",
    },
    "client_hud": {
        "zh": "纯客户端 HUD 界面（屏幕悬浮控件，进任意联机服可用）",
        "en": "Pure client-side HUD widget (no server install required).",
    },
    "native_hybrid": {
        "zh": "纯客户端原生混合扩展（Lua 配置桥接 + C++ x64 代理 DLL 骨架）",
        "en": "Pure client Lua + C++ x64 proxy DLL hybrid skeleton (no server install required).",
    },
}


@dataclass(frozen=True, slots=True)
class AssetProfile:
    """Verified vanilla free base-asset bundle (no paid skin builds)."""

    profile_id: str
    templates: tuple[str, ...]
    assets: tuple[tuple[str, str], ...]
    bank: str
    build: str
    anim: str
    inv_image: str
    swap_build: str | None = None
    swap_symbol: str | None = None
    extra: tuple[tuple[str, str], ...] = ()


# Only verified vanilla free assets from base DST scripts.zip.
ASSET_PROFILES: dict[str, AssetProfile] = {
    "vanilla_postinit": AssetProfile(
        profile_id="vanilla_postinit",
        templates=("tweak",),
        assets=(),
        bank="spear",
        build="swap_spear",
        anim="idle",
        inv_image="spear",
    ),
    "vanilla_client_hud": AssetProfile(
        profile_id="vanilla_client_hud",
        templates=("client_hud",),
        assets=(),
        bank="hud",
        build="hud",
        anim="idle",
        inv_image="compass",
    ),
    "vanilla_native_hybrid": AssetProfile(
        profile_id="vanilla_native_hybrid",
        templates=("native_hybrid",),
        assets=(),
        bank="hud",
        build="hud",
        anim="idle",
        inv_image="compass",
    ),
    "spear": AssetProfile(
        profile_id="spear",
        templates=("tweak", "weapon"),
        assets=(
            ("ANIM", "anim/spear.zip"),
            ("ANIM", "anim/swap_spear.zip"),
        ),
        bank="spear",
        build="swap_spear",
        anim="idle",
        inv_image="spear",
        swap_build="swap_spear",
        swap_symbol="swap_spear",
    ),
    "hambat": AssetProfile(
        profile_id="hambat",
        templates=("weapon",),
        assets=(
            ("ANIM", "anim/ham_bat.zip"),
            ("ANIM", "anim/swap_ham_bat.zip"),
        ),
        bank="ham_bat",
        build="ham_bat",
        anim="idle",
        inv_image="hambat",
        swap_build="swap_ham_bat",
        swap_symbol="swap_ham_bat",
    ),
    "blowdart_pipe": AssetProfile(
        profile_id="blowdart_pipe",
        templates=("weapon",),
        assets=(
            ("ANIM", "anim/blow_dart.zip"),
            ("ANIM", "anim/swap_blowdart.zip"),
        ),
        bank="blow_dart",
        build="blow_dart",
        anim="idle_pipe",
        inv_image="blowdart_pipe",
        swap_build="swap_blowdart",
        swap_symbol="swap_blowdart",
        extra=(("projectile_prefab", "blowdart_pipe"),),
    ),
    "footballhat": AssetProfile(
        profile_id="footballhat",
        templates=("armor",),
        assets=(("ANIM", "anim/hat_football.zip"),),
        bank="footballhat",
        build="hat_football",
        anim="anim",
        inv_image="footballhat",
        swap_build="hat_football",
        swap_symbol="swap_hat",
    ),
    "armorwood": AssetProfile(
        profile_id="armorwood",
        templates=("armor",),
        assets=(("ANIM", "anim/armor_wood.zip"),),
        bank="armor_wood",
        build="armor_wood",
        anim="anim",
        inv_image="armorwood",
        swap_build="armor_wood",
        swap_symbol="swap_body",
    ),
    "meatballs": AssetProfile(
        profile_id="meatballs",
        templates=("food",),
        assets=(("ANIM", "anim/cook_pot_food.zip"),),
        bank="cook_pot_food",
        build="cook_pot_food",
        anim="idle",
        inv_image="meatballs",
        extra=(("overridebuild", "cook_pot_food"), ("overridesymbolname", "meatballs")),
    ),
    "butterflymuffin": AssetProfile(
        profile_id="butterflymuffin",
        templates=("food",),
        assets=(("ANIM", "anim/cook_pot_food.zip"),),
        bank="cook_pot_food",
        build="cook_pot_food",
        anim="idle",
        inv_image="butterflymuffin",
        extra=(("overridebuild", "cook_pot_food"), ("overridesymbolname", "butterflymuffin")),
    ),
    "taffy": AssetProfile(
        profile_id="taffy",
        templates=("food", "buff"),
        assets=(("ANIM", "anim/cook_pot_food.zip"),),
        bank="cook_pot_food",
        build="cook_pot_food",
        anim="idle",
        inv_image="taffy",
        extra=(("overridebuild", "cook_pot_food"), ("overridesymbolname", "taffy")),
    ),
    "papyrus": AssetProfile(
        profile_id="papyrus",
        templates=("buff", "follower"),
        assets=(("ANIM", "anim/papyrus.zip"),),
        bank="papyrus",
        build="papyrus",
        anim="idle",
        inv_image="papyrus",
    ),
    "treasurechest": AssetProfile(
        profile_id="treasurechest",
        templates=("structure",),
        assets=(
            ("ANIM", "anim/treasure_chest.zip"),
            ("ANIM", "anim/ui_chest_3x3.zip"),
        ),
        bank="chest",
        build="treasure_chest",
        anim="closed",
        inv_image="treasurechest",
        extra=(("placer_bank", "chest"), ("placer_build", "treasure_chest"), ("placer_anim", "closed")),
    ),
    "researchlab": AssetProfile(
        profile_id="researchlab",
        templates=("structure",),
        assets=(("ANIM", "anim/researchlab.zip"),),
        bank="researchlab",
        build="researchlab",
        anim="idle",
        inv_image="researchlab",
        extra=(("placer_bank", "researchlab"), ("placer_build", "researchlab"), ("placer_anim", "idle")),
    ),
    "pigman": AssetProfile(
        profile_id="pigman",
        templates=("follower",),
        assets=(
            ("ANIM", "anim/ds_pig_basic.zip"),
            ("ANIM", "anim/ds_pig_actions.zip"),
            ("ANIM", "anim/ds_pig_attacks.zip"),
            ("ANIM", "anim/pig_build.zip"),
        ),
        bank="pigman",
        build="pig_build",
        anim="idle_loop",
        inv_image="papyrus",
        extra=(("stategraph", "SGpig"), ("brain", "brains/pigbrain")),
    ),
    "wilson": AssetProfile(
        profile_id="wilson",
        templates=("character",),
        assets=(("SCRIPT", "scripts/prefabs/player_common.lua"),),
        bank="wilson",
        build="wilson",
        anim="idle",
        inv_image="wilson",
        extra=(("ui_assets_complete", "false"),),
    ),
}

DEFAULT_PROFILE_BY_TEMPLATE: dict[str, str] = {
    "tweak": "vanilla_postinit",
    "weapon": "spear",
    "armor": "footballhat",
    "food": "meatballs",
    "structure": "treasurechest",
    "buff": "taffy",
    "follower": "pigman",
    "character": "wilson",
    "client_hud": "vanilla_client_hud",
    "native_hybrid": "vanilla_native_hybrid",
}

TWEAK_TARGET_CAPABILITIES: dict[str, frozenset[str]] = {
    "spear": frozenset({"damage_multiplier", "infinite_durability"}),
    "axe": frozenset({"damage_multiplier", "infinite_durability"}),
    "pickaxe": frozenset({"damage_multiplier", "infinite_durability"}),
    "hammer": frozenset({"damage_multiplier", "infinite_durability"}),
    "shovel": frozenset({"damage_multiplier", "infinite_durability"}),
    "footballhat": frozenset({"infinite_durability"}),
    "armorwood": frozenset({"infinite_durability"}),
    "torch": frozenset({"infinite_durability"}),
    "cutgrass": frozenset({"max_stack_size"}),
    "twigs": frozenset({"max_stack_size"}),
    "flint": frozenset({"max_stack_size"}),
    "log": frozenset({"max_stack_size"}),
    "rocks": frozenset({"max_stack_size"}),
    "player": frozenset({"player_speed_multiplier"}),
}

PROJECTILE_PROFILES: frozenset[str] = frozenset({"blowdart_pipe", "fire_projectile", "ice_projectile"})

CROCKPOT_TAGS: frozenset[str] = frozenset(
    {"meat", "veggie", "fruit", "egg", "fish", "sweetener", "monster", "dairy", "inedible", "fat"}
)

RECIPE_TECHS: dict[str, str] = {
    "NONE": "TECH.NONE",
    "SCIENCE_ONE": "TECH.SCIENCE_ONE",
    "SCIENCE_TWO": "TECH.SCIENCE_TWO",
    "MAGIC_TWO": "TECH.MAGIC_TWO",
    "MAGIC_THREE": "TECH.MAGIC_THREE",
}

RECIPE_INGREDIENTS: frozenset[str] = frozenset(
    {
        "twigs",
        "flint",
        "cutgrass",
        "log",
        "boards",
        "rocks",
        "cutstone",
        "goldnugget",
        "silk",
        "pigskin",
        "nightmarefuel",
        "cutreeds",
        "rope",
        "papyrus",
        "charcoal",
        "nitre",
        "redgem",
        "bluegem",
        "purplegem",
        "moonrocknugget",
    }
)

RECIPE_FILTER_BY_TEMPLATE: dict[str, str] = {
    "weapon": "WEAPONS",
    "armor": "ARMOUR",
    "structure": "STRUCTURES",
    "buff": "MAGIC",
    "follower": "MAGIC",
}

VANILLA_STARTING_ITEMS: frozenset[str] = frozenset(
    {"torch", "axe", "pickaxe", "spear", "flint", "twigs", "cutgrass", "berries", "carrot", "armorgrass"}
)


class SpecValidationError(ValueError):
    """Raised when a mod specification fails strict schema or safety checks."""


def _lua_str(value: str) -> str:
    """Safely encode a Python string into a double-quoted Lua string literal."""
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


def _check_safe_text(value: Any, field_name: str, *, max_len: int = 120) -> str:
    if not isinstance(value, str):
        raise SpecValidationError(f"Field '{field_name}' must be a string.")
    cleaned = value.strip()
    if not cleaned:
        raise SpecValidationError(f"Field '{field_name}' cannot be empty.")
    if len(cleaned) > max_len:
        raise SpecValidationError(f"Field '{field_name}' exceeds max length {max_len}.")
    for ch in cleaned:
        if ord(ch) < 32 and ch not in ("\n", "\t"):
            raise SpecValidationError(f"Field '{field_name}' contains disallowed control characters.")
    return cleaned


def _check_identifier(value: Any, field_name: str) -> str:
    if not isinstance(value, str):
        raise SpecValidationError(f"Field '{field_name}' must be a string.")
    if not IDENTIFIER_RE.fullmatch(value) or value in LUA_RESERVED_WORDS:
        raise SpecValidationError(
            f"Field '{field_name}' must match {IDENTIFIER_RE.pattern} and not be a Lua keyword (got {value!r})."
        )
    return value


def _check_number(
    value: Any,
    field_name: str,
    *,
    min_val: float,
    max_val: float,
    exclusive_min: bool = False,
    integer_only: bool = False,
) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SpecValidationError(f"Field '{field_name}' must be a numeric value.")
    fval = float(value)
    if not math.isfinite(fval):
        raise SpecValidationError(f"Field '{field_name}' must be finite (no NaN/Infinity).")
    if integer_only and not isinstance(value, int):
        if not fval.is_integer():
            raise SpecValidationError(f"Field '{field_name}' must be an integer.")
        value = int(fval)
    if (fval <= min_val if exclusive_min else fval < min_val) or fval > max_val:
        op = ">" if exclusive_min else ">="
        raise SpecValidationError(f"Field '{field_name}' must be {op} {min_val} and <= {max_val} (got {value}).")
    return int(value) if integer_only else (int(value) if isinstance(value, int) else round(fval, 4))


def _check_bool(value: Any, field_name: str) -> bool:
    if not isinstance(value, bool):
        raise SpecValidationError(f"Field '{field_name}' must be a boolean.")
    return value


def _reject_unknown_keys(mapping: dict[str, Any], allowed: frozenset[str], context: str) -> None:
    unknown = sorted(set(mapping.keys()) - allowed)
    if unknown:
        raise SpecValidationError(f"Unknown key(s) in {context}: {', '.join(unknown)}.")


def _strict_json_object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, val in pairs:
        if key in result:
            raise SpecValidationError(f"Duplicate JSON key detected: {key!r}.")
        result[key] = val
    return result


def _strict_json_constant(const: str) -> Any:
    raise SpecValidationError(f"Invalid non-finite JSON constant: {const!r}.")


def load_spec_file(spec_path: Path) -> dict[str, Any]:
    """Load and parse a JSON spec strictly (rejecting duplicate keys and NaN/Infinity)."""
    try:
        raw_text = spec_path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise OSError(f"Failed to read spec file '{spec_path}': {exc}") from exc

    try:
        parsed = json.loads(
            raw_text,
            object_pairs_hook=_strict_json_object_pairs,
            parse_constant=_strict_json_constant,
        )
    except json.JSONDecodeError as exc:
        raise SpecValidationError(f"Invalid JSON in '{spec_path}': {exc}") from exc

    if not isinstance(parsed, dict):
        raise SpecValidationError("Spec root must be a JSON object.")
    return parsed


def _normalize_recipe(raw_recipe: Any, *, required: bool, default_tech: str = "SCIENCE_ONE") -> dict[str, Any] | None:
    if raw_recipe is None:
        if required:
            raise SpecValidationError("Missing required 'recipe' object for this template.")
        return None
    if not isinstance(raw_recipe, dict):
        raise SpecValidationError("Field 'recipe' must be a JSON object.")
    _reject_unknown_keys(raw_recipe, frozenset({"tech", "ingredients", "filter"}), "recipe")

    tech = raw_recipe.get("tech", default_tech)
    if not isinstance(tech, str) or tech not in RECIPE_TECHS:
        raise SpecValidationError(f"Invalid recipe.tech {tech!r}. Allowed: {sorted(RECIPE_TECHS)}.")

    raw_ings = raw_recipe.get("ingredients")
    if not isinstance(raw_ings, list) or not (1 <= len(raw_ings) <= 6):
        raise SpecValidationError("Field 'recipe.ingredients' must be a list of 1 to 6 ingredient entries.")

    ingredients: list[dict[str, Any]] = []
    for idx, entry in enumerate(raw_ings):
        if not isinstance(entry, dict):
            raise SpecValidationError(f"recipe.ingredients[{idx}] must be an object.")
        _reject_unknown_keys(entry, frozenset({"item", "count"}), f"recipe.ingredients[{idx}]")
        item = _check_identifier(entry.get("item"), f"recipe.ingredients[{idx}].item")
        if item not in RECIPE_INGREDIENTS:
            raise SpecValidationError(
                f"Unsupported recipe ingredient '{item}'. Allowed: {sorted(RECIPE_INGREDIENTS)}."
            )
        count = _check_number(entry.get("count"), f"recipe.ingredients[{idx}].count", min_val=1, max_val=99, integer_only=True)
        ingredients.append({"item": item, "count": count})

    out: dict[str, Any] = {"tech": tech, "ingredients": ingredients}
    if "filter" in raw_recipe and raw_recipe["filter"] is not None:
        flt = _check_safe_text(raw_recipe["filter"], "recipe.filter", max_len=32).upper()
        if not re.fullmatch(r"[A-Z0-9_]+", flt):
            raise SpecValidationError(f"Invalid recipe.filter {flt!r}.")
        out["filter"] = flt
    return out


def validate_and_normalize_spec(
    raw_spec: dict[str, Any],
    *,
    template_override: str | None = None,
) -> dict[str, Any]:
    """Validate and normalize a raw mod specification dictionary."""
    if not isinstance(raw_spec, dict):
        raise SpecValidationError("Spec must be a JSON object.")

    allowed_top = frozenset(
        {"schema_version", "template", "mod_id", "name", "author", "version", "description", "asset_profile", "options", "recipe"}
    )
    _reject_unknown_keys(raw_spec, allowed_top, "root")

    schema_ver = raw_spec.get("schema_version", SCHEMA_VERSION)
    if schema_ver != SCHEMA_VERSION or isinstance(schema_ver, bool):
        raise SpecValidationError(f"Unsupported schema_version: {schema_ver!r} (expected {SCHEMA_VERSION}).")

    template = raw_spec.get("template")
    if template_override is not None:
        if template is not None and template != template_override:
            raise SpecValidationError(
                f"CLI --template {template_override!r} conflicts with spec template {template!r}."
            )
        template = template_override

    if not isinstance(template, str) or template not in VALID_TEMPLATES:
        raise SpecValidationError(f"Invalid template {template!r}. Allowed: {sorted(VALID_TEMPLATES)}.")

    mod_id = _check_identifier(raw_spec.get("mod_id"), "mod_id")

    raw_name = raw_spec.get("name")
    if not isinstance(raw_name, dict):
        raise SpecValidationError("Field 'name' must be an object with 'en' and 'zh'.")
    _reject_unknown_keys(raw_name, frozenset({"en", "zh"}), "name")
    name = {
        "en": _check_safe_text(raw_name.get("en"), "name.en", max_len=64),
        "zh": _check_safe_text(raw_name.get("zh"), "name.zh", max_len=64),
    }

    author = _check_safe_text(raw_spec.get("author"), "author", max_len=48)
    version = raw_spec.get("version", "1.0.0")
    if not isinstance(version, str) or not VERSION_RE.fullmatch(version):
        raise SpecValidationError(f"Field 'version' must match X.Y.Z (got {version!r}).")

    description: dict[str, str] | None = None
    if "description" in raw_spec and raw_spec["description"] is not None:
        raw_desc = raw_spec["description"]
        if not isinstance(raw_desc, dict):
            raise SpecValidationError("Field 'description' must be an object with 'en' and 'zh'.")
        _reject_unknown_keys(raw_desc, frozenset({"en", "zh"}), "description")
        description = {
            "en": _check_safe_text(raw_desc.get("en"), "description.en", max_len=240),
            "zh": _check_safe_text(raw_desc.get("zh"), "description.zh", max_len=240),
        }

    profile_id = raw_spec.get("asset_profile") or DEFAULT_PROFILE_BY_TEMPLATE[template]
    if not isinstance(profile_id, str) or profile_id not in ASSET_PROFILES:
        raise SpecValidationError(f"Unknown asset_profile {profile_id!r}.")
    profile = ASSET_PROFILES[profile_id]
    if template not in profile.templates:
        raise SpecValidationError(
            f"asset_profile {profile_id!r} is not valid for template {template!r}."
        )

    raw_opts = raw_spec.get("options")
    if not isinstance(raw_opts, dict):
        raise SpecValidationError("Field 'options' must be a JSON object.")

    options: dict[str, Any]
    recipe: dict[str, Any] | None = None

    if template == "tweak":
        _reject_unknown_keys(
            raw_opts,
            frozenset({"target", "damage_multiplier", "infinite_durability", "max_stack_size", "player_speed_multiplier"}),
            "options(tweak)",
        )
        target = _check_identifier(raw_opts.get("target"), "options.target")
        if target not in TWEAK_TARGET_CAPABILITIES:
            raise SpecValidationError(
                f"Unsupported tweak target {target!r}. Allowed: {sorted(TWEAK_TARGET_CAPABILITIES)}."
            )
        caps = TWEAK_TARGET_CAPABILITIES[target]
        options = {"target": target}
        applied = 0
        if "damage_multiplier" in raw_opts and raw_opts["damage_multiplier"] is not None:
            if "damage_multiplier" not in caps:
                raise SpecValidationError(f"Target {target!r} does not support 'damage_multiplier'.")
            options["damage_multiplier"] = _check_number(
                raw_opts["damage_multiplier"], "options.damage_multiplier", min_val=0.1, max_val=10.0
            )
            applied += 1
        if "infinite_durability" in raw_opts and raw_opts["infinite_durability"] is not None:
            if "infinite_durability" not in caps:
                raise SpecValidationError(f"Target {target!r} does not support 'infinite_durability'.")
            options["infinite_durability"] = _check_bool(raw_opts["infinite_durability"], "options.infinite_durability")
            if options["infinite_durability"]:
                applied += 1
        if "max_stack_size" in raw_opts and raw_opts["max_stack_size"] is not None:
            if "max_stack_size" not in caps:
                raise SpecValidationError(f"Target {target!r} does not support 'max_stack_size'.")
            options["max_stack_size"] = _check_number(
                raw_opts["max_stack_size"], "options.max_stack_size", min_val=1, max_val=200, integer_only=True
            )
            applied += 1
        if "player_speed_multiplier" in raw_opts and raw_opts["player_speed_multiplier"] is not None:
            if "player_speed_multiplier" not in caps:
                raise SpecValidationError(f"Target {target!r} does not support 'player_speed_multiplier'.")
            options["player_speed_multiplier"] = _check_number(
                raw_opts["player_speed_multiplier"], "options.player_speed_multiplier", min_val=0.2, max_val=4.0
            )
            applied += 1
        if applied == 0:
            raise SpecValidationError("Template 'tweak' requires at least one active modification in options.")
        if raw_spec.get("recipe") is not None:
            raise SpecValidationError("Template 'tweak' does not accept a 'recipe' block.")

    elif template == "weapon":
        _reject_unknown_keys(
            raw_opts,
            frozenset({"kind", "damage", "durability", "range", "projectile_profile", "planar_damage"}),
            "options(weapon)",
        )
        kind = raw_opts.get("kind", "melee")
        if kind not in ("melee", "ranged", "planar"):
            raise SpecValidationError(f"Invalid weapon kind {kind!r}. Allowed: melee, ranged, planar.")
        options = {
            "kind": kind,
            "damage": _check_number(raw_opts.get("damage", 40), "options.damage", min_val=1, max_val=500),
            "durability": _check_number(
                raw_opts.get("durability", 150), "options.durability", min_val=1, max_val=2000, integer_only=True
            ),
        }
        if "range" in raw_opts and raw_opts["range"] is not None:
            options["range"] = _check_number(raw_opts["range"], "options.range", min_val=1.0, max_val=18.0)
        if kind == "ranged":
            proj = raw_opts.get("projectile_profile", "blowdart_pipe")
            if not isinstance(proj, str) or proj not in PROJECTILE_PROFILES:
                raise SpecValidationError(f"Invalid projectile_profile {proj!r}. Allowed: {sorted(PROJECTILE_PROFILES)}.")
            options["projectile_profile"] = proj
            options.setdefault("range", 8.0)
        elif "projectile_profile" in raw_opts and raw_opts["projectile_profile"] is not None:
            raise SpecValidationError("options.projectile_profile is only allowed when kind == 'ranged'.")
        if kind == "planar":
            pdmg = raw_opts.get("planar_damage")
            if pdmg is None:
                raise SpecValidationError("options.planar_damage is required when kind == 'planar'.")
            options["planar_damage"] = _check_number(pdmg, "options.planar_damage", min_val=1, max_val=300)
        elif "planar_damage" in raw_opts and raw_opts["planar_damage"] is not None:
            options["planar_damage"] = _check_number(raw_opts["planar_damage"], "options.planar_damage", min_val=0, max_val=300)
        recipe = _normalize_recipe(raw_spec.get("recipe"), required=True, default_tech="SCIENCE_ONE")

    elif template == "armor":
        _reject_unknown_keys(
            raw_opts,
            frozenset({"slot", "absorb_percent", "durability", "planar_defense"}),
            "options(armor)",
        )
        slot = raw_opts.get("slot", "head")
        if slot not in ("head", "body"):
            raise SpecValidationError(f"Invalid armor slot {slot!r}. Allowed: head, body.")
        if slot == "head" and profile_id == "armorwood":
            raise SpecValidationError("asset_profile 'armorwood' requires slot 'body'.")
        if slot == "body" and profile_id == "footballhat":
            raise SpecValidationError("asset_profile 'footballhat' requires slot 'head'.")
        options = {
            "slot": slot,
            "absorb_percent": _check_number(
                raw_opts.get("absorb_percent", 0.8), "options.absorb_percent", min_val=0.0, max_val=1.0
            ),
            "durability": _check_number(
                raw_opts.get("durability", 450), "options.durability", min_val=1, max_val=5000, integer_only=True
            ),
        }
        if "planar_defense" in raw_opts and raw_opts["planar_defense"] is not None:
            options["planar_defense"] = _check_number(
                raw_opts["planar_defense"], "options.planar_defense", min_val=0, max_val=100
            )
        recipe = _normalize_recipe(raw_spec.get("recipe"), required=True, default_tech="SCIENCE_ONE")

    elif template == "food":
        _reject_unknown_keys(
            raw_opts,
            frozenset({"health", "hunger", "sanity", "cook_time", "priority", "perish_days", "foodtype", "crockpot_ingredients"}),
            "options(food)",
        )
        foodtype = raw_opts.get("foodtype", "GOODIES")
        if foodtype not in ("MEAT", "VEGGIE", "GOODIES"):
            raise SpecValidationError(f"Invalid foodtype {foodtype!r}. Allowed: MEAT, VEGGIE, GOODIES.")
        raw_cing = raw_opts.get("crockpot_ingredients")
        if not isinstance(raw_cing, list) or not (1 <= len(raw_cing) <= 4):
            raise SpecValidationError("options.crockpot_ingredients must contain 1 to 4 tag rules.")
        cing: list[dict[str, Any]] = []
        for idx, rule in enumerate(raw_cing):
            if not isinstance(rule, dict):
                raise SpecValidationError(f"crockpot_ingredients[{idx}] must be an object.")
            _reject_unknown_keys(rule, frozenset({"tag", "min"}), f"crockpot_ingredients[{idx}]")
            tag = rule.get("tag")
            if not isinstance(tag, str) or tag not in CROCKPOT_TAGS:
                raise SpecValidationError(f"Invalid crockpot tag {tag!r}. Allowed: {sorted(CROCKPOT_TAGS)}.")
            min_amt = _check_number(rule.get("min", 1), f"crockpot_ingredients[{idx}].min", min_val=0.5, max_val=4.0)
            cing.append({"tag": tag, "min": min_amt})
        options = {
            "health": _check_number(raw_opts.get("health", 20), "options.health", min_val=-100, max_val=300),
            "hunger": _check_number(raw_opts.get("hunger", 62.5), "options.hunger", min_val=0, max_val=300),
            "sanity": _check_number(raw_opts.get("sanity", 10), "options.sanity", min_val=-100, max_val=300),
            "cook_time": _check_number(raw_opts.get("cook_time", 1.0), "options.cook_time", min_val=0.25, max_val=5.0),
            "priority": _check_number(raw_opts.get("priority", 1), "options.priority", min_val=-10, max_val=50, integer_only=True),
            "perish_days": _check_number(raw_opts.get("perish_days", 10), "options.perish_days", min_val=1, max_val=60),
            "foodtype": foodtype,
            "crockpot_ingredients": cing,
        }
        recipe = _normalize_recipe(raw_spec.get("recipe"), required=False)

    elif template == "structure":
        _reject_unknown_keys(raw_opts, frozenset({"kind", "slots", "tech_tier"}), "options(structure)")
        kind = raw_opts.get("kind", "container")
        if kind not in ("container", "workstation", "container_workstation"):
            raise SpecValidationError(
                f"Invalid structure kind {kind!r}. Allowed: container, workstation, container_workstation."
            )
        options = {"kind": kind}
        if kind in ("container", "container_workstation"):
            slots = _check_number(raw_opts.get("slots", 9), "options.slots", min_val=1, max_val=12, integer_only=True)
            if slots not in (3, 6, 9, 12):
                raise SpecValidationError("options.slots for chest widget must be one of 3, 6, 9, 12.")
            options["slots"] = slots
        if kind in ("workstation", "container_workstation"):
            tier = raw_opts.get("tech_tier", "SCIENCEMACHINE")
            if tier not in ("SCIENCEMACHINE", "ALCHEMYMACHINE", "PRESTIHATITATOR"):
                raise SpecValidationError(f"Invalid structure tech_tier {tier!r}.")
            options["tech_tier"] = tier
        recipe = _normalize_recipe(raw_spec.get("recipe"), required=True, default_tech="SCIENCE_ONE")

    elif template == "buff":
        _reject_unknown_keys(raw_opts, frozenset({"trigger", "duration", "modifiers"}), "options(buff)")
        trigger = raw_opts.get("trigger", "on_use")
        if trigger not in ("on_use", "on_eat"):
            raise SpecValidationError(f"Invalid buff trigger {trigger!r}. Allowed: on_use, on_eat.")
        duration = _check_number(raw_opts.get("duration", 60), "options.duration", min_val=5, max_val=480)
        raw_mods = raw_opts.get("modifiers")
        if not isinstance(raw_mods, dict) or not raw_mods:
            raise SpecValidationError("options.modifiers must be a non-empty object.")
        _reject_unknown_keys(raw_mods, frozenset({"walkspeed", "health_regen", "sanity_regen"}), "options.modifiers")
        mods: dict[str, Any] = {}
        if "walkspeed" in raw_mods and raw_mods["walkspeed"] is not None:
            mods["walkspeed"] = _check_number(raw_mods["walkspeed"], "options.modifiers.walkspeed", min_val=0.5, max_val=2.5)
        if "health_regen" in raw_mods and raw_mods["health_regen"] is not None:
            mods["health_regen"] = _check_number(
                raw_mods["health_regen"], "options.modifiers.health_regen", min_val=-20, max_val=50
            )
        if "sanity_regen" in raw_mods and raw_mods["sanity_regen"] is not None:
            mods["sanity_regen"] = _check_number(
                raw_mods["sanity_regen"], "options.modifiers.sanity_regen", min_val=-20, max_val=50
            )
        if not mods:
            raise SpecValidationError("options.modifiers must specify at least one valid modifier.")
        options = {"trigger": trigger, "duration": duration, "modifiers": mods}
        recipe = _normalize_recipe(raw_spec.get("recipe"), required=False, default_tech="MAGIC_TWO")

    elif template == "follower":
        _reject_unknown_keys(
            raw_opts,
            frozenset({"health", "damage", "follow_distance", "behavior"}),
            "options(follower)",
        )
        behavior = raw_opts.get("behavior", "defend_owner")
        if behavior not in ("defend_owner", "follow_only", "guard_area"):
            raise SpecValidationError(
                f"Invalid follower behavior {behavior!r}. Allowed: defend_owner, follow_only, guard_area."
            )
        options = {
            "health": _check_number(raw_opts.get("health", 300), "options.health", min_val=50, max_val=3000),
            "damage": _check_number(raw_opts.get("damage", 20), "options.damage", min_val=1, max_val=200),
            "follow_distance": _check_number(
                raw_opts.get("follow_distance", 8), "options.follow_distance", min_val=2, max_val=25
            ),
            "behavior": behavior,
        }
        recipe = _normalize_recipe(raw_spec.get("recipe"), required=False, default_tech="MAGIC_TWO")

    elif template == "character":
        _reject_unknown_keys(
            raw_opts,
            frozenset({"gender", "base_character", "health", "hunger", "sanity", "starting_items"}),
            "options(character)",
        )
        gender = raw_opts.get("gender", "NEUTRAL")
        if gender not in ("MALE", "FEMALE", "ROBOT", "NEUTRAL", "PLURAL"):
            raise SpecValidationError(f"Invalid character gender {gender!r}.")
        base_char = raw_opts.get("base_character", "wilson")
        if base_char != "wilson":
            raise SpecValidationError("Only 'wilson' is currently whitelisted as base_character.")
        raw_items = raw_opts.get("starting_items", [])
        if not isinstance(raw_items, list) or len(raw_items) > 6:
            raise SpecValidationError("options.starting_items must be a list of up to 6 vanilla item IDs.")
        items: list[str] = []
        for idx, item in enumerate(raw_items):
            item_id = _check_identifier(item, f"options.starting_items[{idx}]")
            if item_id not in VANILLA_STARTING_ITEMS:
                raise SpecValidationError(
                    f"Unsupported starting item {item_id!r}. Allowed: {sorted(VANILLA_STARTING_ITEMS)}."
                )
            items.append(item_id)
        options = {
            "gender": gender,
            "base_character": base_char,
            "health": _check_number(raw_opts.get("health", 150), "options.health", min_val=50, max_val=500),
            "hunger": _check_number(raw_opts.get("hunger", 150), "options.hunger", min_val=50, max_val=500),
            "sanity": _check_number(raw_opts.get("sanity", 200), "options.sanity", min_val=50, max_val=500),
            "starting_items": items,
        }
        if raw_spec.get("recipe") is not None:
            raise SpecValidationError("Template 'character' does not accept a top-level 'recipe' block.")

    elif template == "client_hud":
        _reject_unknown_keys(
            raw_opts,
            {"anchor", "offset_x", "offset_y", "width", "height", "toggle_key", "update_interval"},
            "options",
        )
        anchor = raw_opts.get("anchor", "topright")
        if anchor not in ("topright", "topleft", "top", "bottom"):
            raise SpecValidationError("options.anchor must be one of 'topright', 'topleft', 'top', 'bottom'.")
        toggle_key = raw_opts.get("toggle_key", "KEY_M")
        allowed_keys = {
            "KEY_M", "KEY_N", "KEY_H", "KEY_J", "KEY_K", "KEY_B",
            "KEY_F6", "KEY_F7", "KEY_F8", "KEY_F9", "KEY_F10",
        }
        if not isinstance(toggle_key, str) or toggle_key not in allowed_keys:
            raise SpecValidationError(f"options.toggle_key must be one of {sorted(allowed_keys)}.")
        options = {
            "anchor": anchor,
            "offset_x": _check_number(raw_opts.get("offset_x", -320), "options.offset_x", min_val=-1200, max_val=1200),
            "offset_y": _check_number(raw_opts.get("offset_y", -150), "options.offset_y", min_val=-800, max_val=800),
            "width": _check_number(raw_opts.get("width", 240), "options.width", min_val=80, max_val=640),
            "height": _check_number(raw_opts.get("height", 240), "options.height", min_val=80, max_val=640),
            "toggle_key": toggle_key,
            "update_interval": _check_number(raw_opts.get("update_interval", 0.2), "options.update_interval", min_val=0.05, max_val=2.0),
        }
        if raw_spec.get("recipe") is not None:
            raise SpecValidationError("Template 'client_hud' does not accept a top-level 'recipe' block.")

    elif template == "native_hybrid":
        _reject_unknown_keys(
            raw_opts,
            {"proxy_dll", "config_filename", "telemetry_filename", "target_fps"},
            "options(native_hybrid)",
        )
        proxy_dll = raw_opts.get("proxy_dll", "dinput8")
        if proxy_dll not in ("dinput8", "version"):
            raise SpecValidationError("options.proxy_dll must be 'dinput8' or 'version'.")
        filename_re = re.compile(r"^[a-z0-9_.-]{3,64}$")
        filenames: dict[str, str] = {}
        for key in ("config_filename", "telemetry_filename"):
            value = raw_opts.get(key, f"{mod_id}_{'config.ini' if key == 'config_filename' else 'status.txt'}")
            if not isinstance(value, str) or not filename_re.fullmatch(value) or value in (".", ".."):
                raise SpecValidationError(f"options.{key} must match ^[a-z0-9_.-]{{3,64}}$.")
            filenames[key] = value
        options = {
            "proxy_dll": proxy_dll,
            **filenames,
            "target_fps": _check_number(raw_opts.get("target_fps", 240), "options.target_fps", min_val=30, max_val=480),
        }
        if raw_spec.get("recipe") is not None:
            raise SpecValidationError("Template 'native_hybrid' does not accept a top-level 'recipe' block.")

    if description is None:
        description = {
            "en": f"{name['en']} - Generated by DST Mod Studio ({template}).",
            "zh": f"{name['zh']} - 由 DST Mod Studio 生成（{VALID_TEMPLATES[template]['zh']}）。",
        }

    normalized: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "template": template,
        "mod_id": mod_id,
        "name": name,
        "author": author,
        "version": version,
        "description": description,
        "asset_profile": profile_id,
        "options": options,
    }
    if recipe is not None:
        normalized["recipe"] = recipe
    return normalized


def _render_modinfo(spec: dict[str, Any]) -> str:
    mod_id = spec["mod_id"]
    name_en = _lua_str(spec["name"]["en"])
    name_zh = _lua_str(spec["name"]["zh"])
    desc_en = _lua_str(spec["description"]["en"])
    desc_zh = _lua_str(spec["description"]["zh"])
    author = _lua_str(spec["author"])
    version = _lua_str(spec["version"])
    template = spec["template"]

    # Tweak hooks server logic; client_hud is pure client-side; other templates define prefabs/recipes/assets
    client_only = "true" if template in ("client_hud", "native_hybrid") else "false"
    all_clients = "false" if template in ("tweak", "client_hud", "native_hybrid") else "true"
    server_only = "true" if template == "tweak" else "false"

    config_lines = [
        "configuration_options = {",
        "    -- TODO_EDIT_HERE: 模组开关选项（可保留默认或按需调整）",
        "    MakeOption(",
        '        "enabled",',
        '        "Enable Mod",',
        '        "启用模组功能",',
        '        "Toggle this mod behavior.",',
        '        "开启或关闭本模组效果。",',
        "        {",
        '            { description = is_zh and "开启" or "Enabled", data = true },',
        '            { description = is_zh and "关闭" or "Disabled", data = false },',
        "        },",
        "        true",
        "    ),",
        "}",
    ]

    lines = [
        "-- modinfo.lua 运行在无元表裸沙箱中：严禁调用 ipairs/pairs/table.*/math.*/tostring/require",
        'local is_zh = locale == "zh" or locale == "zhr" or locale == "zht"',
        "",
        f"-- TODO_EDIT_HERE: 可安全修改中英文名称、简介与版本号",
        f"name = is_zh and {name_zh} or {name_en}",
        f"description = is_zh and {desc_zh} or {desc_en}",
        f"author = {author}",
        f"version = {version}",
        "",
        'forumthread = ""',
        "api_version = 10",
        "dst_compatible = true",
        "dont_starve_compatible = false",
        "reign_of_giants_compatible = false",
        "shipwrecked_compatible = false",
        "",
        f"client_only_mod = {client_only}",
        f"all_clients_require_mod = {all_clients}",
    ]
    if template == "tweak":
        lines.append(f"server_only_mod = {server_only}")
    lines.extend(
        [
            "",
            "priority = 0",
            "",
            f'server_filter_tags = {{ {_lua_str(mod_id)} }}',
            "",
            "local function MakeOption(opt_name, label_en, label_zh, hover_en, hover_zh, options, default_val)",
            "    return {",
            "        name = opt_name,",
            "        label = is_zh and label_zh or label_en,",
            "        hover = is_zh and hover_zh or hover_en,",
            "        options = options,",
            "        default = default_val,",
            "    }",
            "end",
            "",
            *config_lines,
            "",
        ]
    )
    return "\n".join(lines)


def _render_strings(spec: dict[str, Any], primary_prefab: str) -> str:
    mod_id = spec["mod_id"]
    template = spec["template"]
    upper_key = primary_prefab.upper()
    name_en = _lua_str(spec["name"]["en"])
    name_zh = _lua_str(spec["name"]["zh"])
    desc_en = _lua_str(spec["description"]["en"])
    desc_zh = _lua_str(spec["description"]["zh"])

    lines = [
        "-- 双语本地化叶子键定义（严禁覆写 STRINGS.NAMES / STRINGS.CHARACTERS 整表）",
        "local STRINGS = GLOBAL.STRINGS",
        "local rawget = GLOBAL.rawget",
        'local loc = rawget(GLOBAL, "LOC")',
        'local lang = (loc and loc.GetLocaleCode and loc.GetLocaleCode()) or "en"',
        'local is_zh = (lang == "zh" or lang == "zhr" or lang == "zht")',
        "",
        f"local MOD_STRINGS_EN = {{",
        f"    NAME = {name_en},",
        f"    RECIPE_DESC = {desc_en},",
        f"    DESCRIBE = {desc_en},",
        "}",
        f"local MOD_STRINGS_ZH = {{",
        f"    NAME = {name_zh},",
        f"    RECIPE_DESC = {desc_zh},",
        f"    DESCRIBE = {desc_zh},",
        "}",
        "local ACTIVE = is_zh and MOD_STRINGS_ZH or MOD_STRINGS_EN",
        "",
    ]

    if template == "character":
        char_id = mod_id
        char_upper = char_id.upper()
        lines.extend(
            [
                "-- TODO_EDIT_HERE: 角色选人界面文字与台词（保持 EN/ZH 键一致）",
                f"STRINGS.CHARACTER_NAMES[{_lua_str(char_id)}] = ACTIVE.NAME",
                f"STRINGS.CHARACTER_TITLES[{_lua_str(char_id)}] = ACTIVE.NAME",
                f"STRINGS.CHARACTER_DESCRIPTIONS[{_lua_str(char_id)}] = ACTIVE.RECIPE_DESC",
                f'STRINGS.CHARACTER_QUOTES[{_lua_str(char_id)}] = is_zh and "\\"向着饥荒世界出发！\\"" or "\\"Ready for the Constant!\\""',
                f'STRINGS.CHARACTER_SURVIVABILITY[{_lua_str(char_id)}] = is_zh and "严峻" or "Grim"',
                f"STRINGS.NAMES[{char_upper!r}] = ACTIVE.NAME",
                f"STRINGS.CHARACTERS[{char_upper!r}] = {{",
                f"    DESCRIBE = {{ [{char_upper!r}] = ACTIVE.DESCRIBE }},",
                "}",
            ]
        )
    elif template not in ("tweak", "client_hud", "native_hybrid"):
        lines.extend(
            [
                "-- TODO_EDIT_HERE: 物品/建筑显示名、制作栏描述与检视文本",
                f"STRINGS.NAMES.{upper_key} = ACTIVE.NAME",
                f"STRINGS.RECIPE_DESC.{upper_key} = ACTIVE.RECIPE_DESC",
                "if STRINGS.CHARACTERS.GENERIC and STRINGS.CHARACTERS.GENERIC.DESCRIBE then",
                f"    STRINGS.CHARACTERS.GENERIC.DESCRIBE.{upper_key} = ACTIVE.DESCRIBE",
                "end",
            ]
        )
        if template == "buff":
            buff_upper = f"{mod_id}_buff".upper()
            lines.append(f"STRINGS.NAMES.{buff_upper} = ACTIVE.NAME")
        elif template == "follower" and spec.get("recipe") is not None:
            charm_upper = f"{mod_id}_charm".upper()
            lines.append(f"STRINGS.NAMES.{charm_upper} = ACTIVE.NAME")
            lines.append(f"STRINGS.RECIPE_DESC.{charm_upper} = ACTIVE.RECIPE_DESC")
    else:
        lines.append(f"-- {template} 模板按 {mod_id} 仅写入独立叶子键，不覆写原版命名表")
        lines.append(f"STRINGS.NAMES.{mod_id.upper()}_LABEL = ACTIVE.NAME")

    lines.append("")
    return "\n".join(lines)


def _lua_recipe_block(
    spec: dict[str, Any],
    product_prefab: str,
    filter_name: str,
    inv_image: str,
) -> list[str]:
    recipe = spec["recipe"]
    tech_expr = RECIPE_TECHS[recipe["tech"]]
    effective_filter = recipe.get("filter") or filter_name
    lines = [
        "-- 所有端顶层注册制作配方（严禁包在 ismastersim 内）",
        "-- TODO_EDIT_HERE: 可安全调整材料数量与科技等级",
        "AddRecipe2(",
        f"    {_lua_str(product_prefab)},",
        "    {",
    ]
    for ing in recipe["ingredients"]:
        lines.append(f"        Ingredient({_lua_str(ing['item'])}, {ing['count']}),")
    lines.extend(
        [
            "    },",
            f"    {tech_expr},",
            "    {",
        ]
    )
    if spec["template"] == "structure":
        lines.append(f"        placer = {_lua_str(product_prefab + '_placer')},")
    lines.extend(
        [
            f"        image = {_lua_str(inv_image + '.tex')},",
            "    },",
            f"    {{ {_lua_str(effective_filter)} }}",
            ")",
        ]
    )
    return lines


def _render_weapon_prefab(spec: dict[str, Any], prefab_name: str, profile: AssetProfile) -> str:
    opts = spec["options"]
    kind = opts["kind"]
    dmg = opts["damage"]
    uses = opts["durability"]
    atk_range = opts.get("range")
    proj = opts.get("projectile_profile")
    planar_dmg = opts.get("planar_damage")

    lines = [
        "-- 原创武器 Prefab（严格遵守双端 SetPristine -> 客户端早退 -> 主机组件边界）",
        "local assets = {",
    ]
    for kind_tag, path in profile.assets:
        lines.append(f'    Asset("{kind_tag}", "{path}"),')
    lines.extend(
        [
            "}",
            "",
            "local function onequip(inst, owner)",
            f'    owner.AnimState:OverrideSymbol("swap_object", {_lua_str(profile.swap_build or profile.build)}, {_lua_str(profile.swap_symbol or "swap_spear")})',
            '    owner.AnimState:Show("ARM_carry")',
            '    owner.AnimState:Hide("ARM_normal")',
            "end",
            "",
            "local function onunequip(inst, owner)",
            '    owner.AnimState:Hide("ARM_carry")',
            '    owner.AnimState:Show("ARM_normal")',
            "end",
            "",
            "local function fn()",
            "    local inst = CreateEntity()",
            "    inst.entity:AddTransform()",
            "    inst.entity:AddAnimState()",
            "    inst.entity:AddNetwork()",
            "",
            "    MakeInventoryPhysics(inst)",
            "",
            f"    inst.AnimState:SetBank({_lua_str(profile.bank)})",
            f"    inst.AnimState:SetBuild({_lua_str(profile.build)})",
            f"    inst.AnimState:PlayAnimation({_lua_str(profile.anim)})",
            "",
            '    inst:AddTag("weapon")',
        ]
    )
    if kind == "ranged":
        lines.append('    inst:AddTag("rangedweapon")')
    lines.extend(
        [
            '    MakeInventoryFloatable(inst, "med", 0.05, 0.8)',
            "",
            "    inst.entity:SetPristine()",
            "",
            "    if not TheWorld.ismastersim then",
            "        return inst",
            "    end",
            "",
            "    -- TODO_EDIT_HERE: 武器伤害、射程与耐久参数",
            '    inst:AddComponent("weapon")',
            f"    inst.components.weapon:SetDamage({dmg})",
        ]
    )
    if atk_range is not None:
        lines.append(f"    inst.components.weapon:SetRange({atk_range}, {round(float(atk_range) + 2.0, 2)})")
    if proj is not None:
        lines.append(f"    inst.components.weapon:SetProjectile({_lua_str(proj)})")
    if planar_dmg is not None and planar_dmg > 0:
        lines.append('    inst:AddComponent("planardamage")')
        lines.append(f"    inst.components.planardamage:SetBaseDamage({planar_dmg})")
    lines.extend(
        [
            "",
            '    inst:AddComponent("finiteuses")',
            f"    inst.components.finiteuses:SetMaxUses({uses})",
            f"    inst.components.finiteuses:SetUses({uses})",
            "    inst.components.finiteuses:SetOnFinished(inst.Remove)",
            "",
            '    inst:AddComponent("inspectable")',
            '    inst:AddComponent("inventoryitem")',
            f"    inst.components.inventoryitem:ChangeImageName({_lua_str(profile.inv_image)})",
            "",
            '    inst:AddComponent("equippable")',
            "    inst.components.equippable:SetOnEquip(onequip)",
            "    inst.components.equippable:SetOnUnequip(onunequip)",
            "",
            "    MakeHauntableLaunch(inst)",
            "    return inst",
            "end",
            "",
            f"return Prefab({_lua_str(prefab_name)}, fn, assets)",
            "",
        ]
    )
    return "\n".join(lines)


def _render_armor_prefab(spec: dict[str, Any], prefab_name: str, profile: AssetProfile) -> str:
    opts = spec["options"]
    slot = opts["slot"]
    absorb = opts["absorb_percent"]
    durability = opts["durability"]
    planar_def = opts.get("planar_defense")

    lines = [
        "-- 原创护甲 Prefab（严格遵守双端 SetPristine -> 客户端早退 -> 主机组件边界）",
        "local assets = {",
    ]
    for kind_tag, path in profile.assets:
        lines.append(f'    Asset("{kind_tag}", "{path}"),')
    lines.extend(["}", ""])

    if slot == "head":
        lines.extend(
            [
                "local function onequip(inst, owner)",
                f'    owner.AnimState:OverrideSymbol("swap_hat", {_lua_str(profile.swap_build or profile.build)}, {_lua_str(profile.swap_symbol or "swap_hat")})',
                '    owner.AnimState:Show("HAT")',
                '    owner.AnimState:Show("HAIR_HAT")',
                '    owner.AnimState:Hide("HAIR_NOHAT")',
                '    owner.AnimState:Hide("HAIR")',
                "end",
                "",
                "local function onunequip(inst, owner)",
                '    owner.AnimState:ClearOverrideSymbol("swap_hat")',
                '    owner.AnimState:Hide("HAT")',
                '    owner.AnimState:Hide("HAIR_HAT")',
                '    owner.AnimState:Show("HAIR_NOHAT")',
                '    owner.AnimState:Show("HAIR")',
                "end",
            ]
        )
    else:
        lines.extend(
            [
                "local function onequip(inst, owner)",
                f'    owner.AnimState:OverrideSymbol("swap_body", {_lua_str(profile.swap_build or profile.build)}, {_lua_str(profile.swap_symbol or "swap_body")})',
                "end",
                "",
                "local function onunequip(inst, owner)",
                '    owner.AnimState:ClearOverrideSymbol("swap_body")',
                "end",
            ]
        )

    lines.extend(
        [
            "",
            "local function fn()",
            "    local inst = CreateEntity()",
            "    inst.entity:AddTransform()",
            "    inst.entity:AddAnimState()",
            "    inst.entity:AddNetwork()",
            "",
            "    MakeInventoryPhysics(inst)",
            "",
            f"    inst.AnimState:SetBank({_lua_str(profile.bank)})",
            f"    inst.AnimState:SetBuild({_lua_str(profile.build)})",
            f"    inst.AnimState:PlayAnimation({_lua_str(profile.anim)})",
            '    inst:AddTag("hat")' if slot == "head" else '    inst:AddTag("armor")',
            '    MakeInventoryFloatable(inst, "small", 0.2, 0.8)',
            "",
            "    inst.entity:SetPristine()",
            "",
            "    if not TheWorld.ismastersim then",
            "        return inst",
            "    end",
            "",
            "    -- TODO_EDIT_HERE: 护甲耐久度与吸收比例",
            '    inst:AddComponent("inspectable")',
            '    inst:AddComponent("inventoryitem")',
            f"    inst.components.inventoryitem:ChangeImageName({_lua_str(profile.inv_image)})",
            "",
            '    inst:AddComponent("armor")',
            f"    inst.components.armor:InitCondition({durability}, {absorb})",
        ]
    )
    if planar_def is not None and planar_def > 0:
        lines.append('    inst:AddComponent("planardefense")')
        lines.append(f"    inst.components.planardefense:SetBaseDefense({planar_def})")
    equip_slot = "EQUIPSLOTS.HEAD" if slot == "head" else "EQUIPSLOTS.BODY"
    lines.extend(
        [
            "",
            '    inst:AddComponent("equippable")',
            f"    inst.components.equippable.equipslot = {equip_slot}",
            "    inst.components.equippable:SetOnEquip(onequip)",
            "    inst.components.equippable:SetOnUnequip(onunequip)",
            "",
            "    MakeHauntableLaunch(inst)",
            "    return inst",
            "end",
            "",
            f"return Prefab({_lua_str(prefab_name)}, fn, assets)",
            "",
        ]
    )
    return "\n".join(lines)


def _render_food_prefab(spec: dict[str, Any], prefab_name: str, profile: AssetProfile) -> str:
    opts = spec["options"]
    extra = dict(profile.extra)
    override_build = extra.get("overridebuild", "cook_pot_food")
    override_sym = extra.get("overridesymbolname", profile.inv_image)
    perish_seconds = round(float(opts["perish_days"]) * 480.0, 1)

    lines = [
        "-- 原创料理 Prefab（复用原版料理贴图防止烹饪锅与物品栏白块）",
        "local assets = {",
    ]
    for kind_tag, path in profile.assets:
        lines.append(f'    Asset("{kind_tag}", "{path}"),')
    lines.extend(
        [
            "}",
            "",
            "local function fn()",
            "    local inst = CreateEntity()",
            "    inst.entity:AddTransform()",
            "    inst.entity:AddAnimState()",
            "    inst.entity:AddNetwork()",
            "",
            "    MakeInventoryPhysics(inst)",
            "",
            f"    inst.AnimState:SetBank({_lua_str(profile.bank)})",
            f"    inst.AnimState:SetBuild({_lua_str(override_build)})",
            f"    inst.AnimState:PlayAnimation({_lua_str(profile.anim)})",
            f'    inst.AnimState:OverrideSymbol("swap_food", {_lua_str(override_build)}, {_lua_str(override_sym)})',
            "",
            '    inst:AddTag("preparedfood")',
            '    MakeInventoryFloatable(inst, "small", 0.05, 0.7)',
            "",
            "    inst.entity:SetPristine()",
            "",
            "    if not TheWorld.ismastersim then",
            "        return inst",
            "    end",
            "",
            f"    inst.food_symbol_build = {_lua_str(override_build)}",
            f"    inst.food_basename = {_lua_str(override_sym)}",
            "",
            "    -- TODO_EDIT_HERE: 食物回复属性与腐烂时间",
            '    inst:AddComponent("edible")',
            f"    inst.components.edible.healthvalue = {opts['health']}",
            f"    inst.components.edible.hungervalue = {opts['hunger']}",
            f"    inst.components.edible.sanityvalue = {opts['sanity']}",
            f"    inst.components.edible.foodtype = FOODTYPE.{opts['foodtype']}",
            "",
            '    inst:AddComponent("perishable")',
            f"    inst.components.perishable:SetPerishTime({perish_seconds})",
            "    inst.components.perishable:StartPerishing()",
            "    inst.components.perishable:SetOnPerishFn(inst.Remove)",
            "",
            '    inst:AddComponent("stackable")',
            "    inst.components.stackable.maxsize = TUNING.STACK_SIZE_SMALLITEM",
            "",
            '    inst:AddComponent("inspectable")',
            '    inst:AddComponent("inventoryitem")',
            f"    inst.components.inventoryitem:ChangeImageName({_lua_str(profile.inv_image)})",
            "",
            "    MakeHauntableLaunchAndPerish(inst)",
            "    return inst",
            "end",
            "",
            f"return Prefab({_lua_str(prefab_name)}, fn, assets)",
            "",
        ]
    )
    return "\n".join(lines)


def _render_structure_prefab(spec: dict[str, Any], prefab_name: str, profile: AssetProfile) -> str:
    opts = spec["options"]
    kind = opts["kind"]
    extra = dict(profile.extra)
    placer_bank = extra.get("placer_bank", profile.bank)
    placer_build = extra.get("placer_build", profile.build)
    placer_anim = extra.get("placer_anim", profile.anim)
    has_container = kind in ("container", "container_workstation")
    has_workstation = kind in ("workstation", "container_workstation")

    lines = [
        'require("prefabutil")',
        "",
        "local assets = {",
    ]
    for kind_tag, path in profile.assets:
        lines.append(f'    Asset("{kind_tag}", "{path}"),')
    lines.extend(
        [
            "}",
            "",
            "local function onhammered(inst, worker)",
            "    if not TheWorld.ismastersim then",
            "        return",
            "    end",
            "    if inst.components.container ~= nil then",
            "        inst.components.container:DropEverything()",
            "    end",
            "    inst.components.lootdropper:DropLoot()",
            '    local fx = SpawnPrefab("collapse_small")',
            "    if fx ~= nil then",
            "        fx.Transform:SetPosition(inst.Transform:GetWorldPosition())",
            "    end",
            "    inst:Remove()",
            "end",
            "",
            "local function onhit(inst, worker)",
            f"    inst.AnimState:PlayAnimation({_lua_str(profile.anim)})",
            "end",
            "",
            "local function onbuilt(inst)",
            f"    inst.AnimState:PlayAnimation({_lua_str(profile.anim)})",
            "end",
            "",
            "local function onsave(inst, data)",
            "    data.schema_version = 1",
            '    data.burnt = inst:HasTag("burnt") or nil',
            "end",
            "",
            "local function onload(inst, data)",
            "    if not TheWorld.ismastersim then",
            "        return",
            "    end",
            "    if type(data) ~= \"table\" then",
            "        return",
            "    end",
            "    local ver = data.schema_version or 0",
            "    if ver >= 0 and data.burnt and inst.components.burnable ~= nil then",
            "        inst.components.burnable.onburnt(inst)",
            "    end",
            "end",
            "",
            "local function fn()",
            "    local inst = CreateEntity()",
            "    inst.entity:AddTransform()",
            "    inst.entity:AddAnimState()",
            "    inst.entity:AddSoundEmitter()",
            "    inst.entity:AddMiniMapEntity()",
            "    inst.entity:AddNetwork()",
            "",
            "    MakeObstaclePhysics(inst, 0.5)",
            f"    inst.MiniMapEntity:SetIcon({_lua_str(profile.inv_image + '.png')})",
            "",
            '    inst:AddTag("structure")',
        ]
    )
    if has_container:
        lines.append('    inst:AddTag("chest")')
    if has_workstation:
        lines.append('    inst:AddTag("prototyper")')
    lines.extend(
        [
            f"    inst.AnimState:SetBank({_lua_str(profile.bank)})",
            f"    inst.AnimState:SetBuild({_lua_str(profile.build)})",
            f"    inst.AnimState:PlayAnimation({_lua_str(profile.anim)})",
            "    MakeSnowCoveredPristine(inst)",
            "",
            "    inst.entity:SetPristine()",
            "",
            "    if not TheWorld.ismastersim then",
            "        return inst",
            "    end",
            "",
            "    -- TODO_EDIT_HERE: 建筑容器与制作站配置",
            '    inst:AddComponent("inspectable")',
            '    inst:AddComponent("lootdropper")',
            '    inst:AddComponent("workable")',
            "    inst.components.workable:SetWorkAction(ACTIONS.HAMMER)",
            "    inst.components.workable:SetWorkLeft(4)",
            "    inst.components.workable:SetOnFinishCallback(onhammered)",
            "    inst.components.workable:SetOnWorkCallback(onhit)",
        ]
    )
    if has_container:
        lines.extend(
            [
                "",
                '    inst:AddComponent("container")',
                f"    inst.components.container:WidgetSetup({_lua_str(prefab_name)})",
            ]
        )
    if has_workstation:
        tier = opts.get("tech_tier", "SCIENCEMACHINE")
        lines.extend(
            [
                "",
                '    inst:AddComponent("prototyper")',
                f"    inst.components.prototyper.trees = TUNING.PROTOTYPER_TREES.{tier}",
            ]
        )
    lines.extend(
        [
            "",
            "    MakeSmallBurnable(inst, nil, nil, true)",
            "    MakeMediumPropagator(inst)",
            '    inst:ListenForEvent("onbuilt", onbuilt)',
            "    MakeSnowCovered(inst)",
            "    inst.OnSave = onsave",
            "    inst.OnLoad = onload",
            "    return inst",
            "end",
            "",
            f"return Prefab({_lua_str(prefab_name)}, fn, assets),",
            f"    MakePlacer({_lua_str(prefab_name + '_placer')}, {_lua_str(placer_bank)}, {_lua_str(placer_build)}, {_lua_str(placer_anim)})",
            "",
        ]
    )
    return "\n".join(lines)


def _render_buff_prefabs(spec: dict[str, Any], buff_prefab: str, item_prefab: str, profile: AssetProfile) -> tuple[str, str]:
    opts = spec["options"]
    duration = opts["duration"]
    mods = opts["modifiers"]
    mod_id = spec["mod_id"]
    source_key = f"{mod_id}_buff_source"

    # 1. Buff prefab
    buff_lines = [
        f"-- Buff 效果 Prefab（唯一 source key: {source_key}）",
        f"local BUFF_DURATION = {duration}",
        f"local SOURCE_KEY = {_lua_str(source_key)}",
        "",
        "local function OnTick(inst, target)",
        "    if not TheWorld.ismastersim then",
        "        return",
        "    end",
        "    if target == nil or not target:IsValid() or target:HasTag(\"playerghost\") then",
        "        inst.components.debuff:Stop()",
        "        return",
        "    end",
        "    if target.components.health ~= nil and target.components.health:IsDead() then",
        "        inst.components.debuff:Stop()",
        "        return",
        "    end",
    ]
    if mods.get("health_regen"):
        buff_lines.extend(
            [
                "    if target.components.health ~= nil then",
                f"        target.components.health:DoDelta({mods['health_regen']}, true, SOURCE_KEY)",
                "    end",
            ]
        )
    if mods.get("sanity_regen"):
        buff_lines.extend(
            [
                "    if target.components.sanity ~= nil then",
                f"        target.components.sanity:DoDelta({mods['sanity_regen']})",
                "    end",
            ]
        )
    buff_lines.extend(
        [
            "end",
            "",
            "local function CleanupBuff(inst, target)",
            "    if not TheWorld.ismastersim then",
            "        return",
            "    end",
            "    if inst._tick_task ~= nil then",
            "        inst._tick_task:Cancel()",
            "        inst._tick_task = nil",
            "    end",
            "    if inst._on_target_death ~= nil and target ~= nil and target:IsValid() then",
            '        inst:RemoveEventCallback("death", inst._on_target_death, target)',
            "        inst._on_target_death = nil",
            "    end",
        ]
    )
    if mods.get("walkspeed"):
        buff_lines.extend(
            [
                "    if target ~= nil and target:IsValid() and target.components.locomotor ~= nil then",
                "        target.components.locomotor:SetExternalSpeedMultiplier(target, SOURCE_KEY, 1)",
                "    end",
            ]
        )
    buff_lines.extend(
        [
            "end",
            "",
            "local function OnAttached(inst, target)",
            "    if not TheWorld.ismastersim then",
            "        return",
            "    end",
            "    inst.entity:SetParent(target.entity)",
            "    inst.Transform:SetPosition(0, 0, 0)",
            "    inst._target = target",
            '    inst.components.timer:StartTimer("buffover", BUFF_DURATION)',
            "    inst._on_target_death = function()",
            "        inst.components.debuff:Stop()",
            "    end",
            '    inst:ListenForEvent("death", inst._on_target_death, target)',
        ]
    )
    if mods.get("walkspeed"):
        buff_lines.extend(
            [
                "    if target.components.locomotor ~= nil then",
                f"        target.components.locomotor:SetExternalSpeedMultiplier(target, SOURCE_KEY, {mods['walkspeed']})",
                "    end",
            ]
        )
    if mods.get("health_regen") or mods.get("sanity_regen"):
        buff_lines.append("    inst._tick_task = inst:DoPeriodicTask(1, OnTick, nil, target)")
    buff_lines.extend(
        [
            "end",
            "",
            "local function OnExtended(inst, target)",
            "    if not TheWorld.ismastersim then",
            "        return",
            "    end",
            '    inst.components.timer:StopTimer("buffover")',
            '    inst.components.timer:StartTimer("buffover", BUFF_DURATION)',
            "end",
            "",
            "local function OnDetached(inst, target)",
            "    CleanupBuff(inst, target or inst._target)",
            "    inst:Remove()",
            "end",
            "",
            "local function OnTimerDone(inst, data)",
            "    if not TheWorld.ismastersim then",
            "        return",
            "    end",
            '    if data ~= nil and data.name == "buffover" then',
            "        inst.components.debuff:Stop()",
            "    end",
            "end",
            "",
            "local function OnRemoveEntity(inst)",
            "    CleanupBuff(inst, inst._target)",
            "end",
            "",
            "local function fn()",
            "    local inst = CreateEntity()",
            "    inst.entity:AddTransform()",
            "    inst.entity:Hide()",
            '    inst:AddTag("CLASSIFIED")',
            "    inst.entity:SetPristine()",
            "",
            "    if not TheWorld.ismastersim then",
            "        inst:DoTaskInTime(0, inst.Remove)",
            "        return inst",
            "    end",
            "",
            "    inst.persists = false",
            '    inst:AddComponent("debuff")',
            "    inst.components.debuff:SetAttachedFn(OnAttached)",
            "    inst.components.debuff:SetDetachedFn(OnDetached)",
            "    inst.components.debuff:SetExtendedFn(OnExtended)",
            "",
            '    inst:AddComponent("timer")',
            '    inst:ListenForEvent("timerdone", OnTimerDone)',
            "    inst.OnRemoveEntity = OnRemoveEntity",
            "    return inst",
            "end",
            "",
            f"return Prefab({_lua_str(buff_prefab)}, fn)",
            "",
        ]
    )

    # 2. Consumable trigger item prefab
    item_lines = [
        "-- Buff 触发消耗品 Prefab（食用后挂载持久 Buff）",
        "local assets = {",
    ]
    for kind_tag, path in profile.assets:
        item_lines.append(f'    Asset("{kind_tag}", "{path}"),')
    item_lines.extend(
        [
            "}",
            "",
            "local function OnEaten(inst, eater)",
            "    if eater ~= nil and eater:IsValid() then",
            f"        eater:AddDebuff({_lua_str(buff_prefab)}, {_lua_str(buff_prefab)})",
            "    end",
            "end",
            "",
            "local function fn()",
            "    local inst = CreateEntity()",
            "    inst.entity:AddTransform()",
            "    inst.entity:AddAnimState()",
            "    inst.entity:AddNetwork()",
            "",
            "    MakeInventoryPhysics(inst)",
            f"    inst.AnimState:SetBank({_lua_str(profile.bank)})",
            f"    inst.AnimState:SetBuild({_lua_str(profile.build)})",
            f"    inst.AnimState:PlayAnimation({_lua_str(profile.anim)})",
            '    MakeInventoryFloatable(inst, "small", 0.05, 0.7)',
            "",
            "    inst.entity:SetPristine()",
            "",
            "    if not TheWorld.ismastersim then",
            "        return inst",
            "    end",
            "",
            "    -- TODO_EDIT_HERE: 消耗品回复量与堆叠上限",
            '    inst:AddComponent("edible")',
            "    inst.components.edible.healthvalue = 5",
            "    inst.components.edible.hungervalue = 10",
            "    inst.components.edible.sanityvalue = 5",
            "    inst.components.edible.foodtype = FOODTYPE.GOODIES",
            "    inst.components.edible:SetOnEatenFn(OnEaten)",
            "",
            '    inst:AddComponent("stackable")',
            "    inst.components.stackable.maxsize = TUNING.STACK_SIZE_SMALLITEM",
            "",
            '    inst:AddComponent("inspectable")',
            '    inst:AddComponent("inventoryitem")',
            f"    inst.components.inventoryitem:ChangeImageName({_lua_str(profile.inv_image)})",
            "    return inst",
            "end",
            "",
            f"return Prefab({_lua_str(item_prefab)}, fn, assets)",
            "",
        ]
    )
    return "\n".join(buff_lines), "\n".join(item_lines)


def _render_follower_prefabs(spec: dict[str, Any], follower_prefab: str, profile: AssetProfile) -> tuple[str, str | None]:
    opts = spec["options"]
    hp = opts["health"]
    dmg = opts["damage"]
    follow_dist = opts["follow_distance"]
    behavior = opts["behavior"]
    extra = dict(profile.extra)
    sg_name = extra.get("stategraph", "SGpig")
    brain_path = extra.get("brain", "brains/pigbrain")

    lines = [
        f"local brain = require({_lua_str(brain_path)})",
        "",
        "local assets = {",
    ]
    for kind_tag, path in profile.assets:
        lines.append(f'    Asset("{kind_tag}", "{path}"),')
    lines.extend(
        [
            "}",
            "",
            f"local FOLLOW_DIST = {follow_dist}",
            "",
            "local function RetargetFn(inst)",
            "    if not TheWorld.ismastersim then",
            "        return nil",
            "    end",
        ]
    )
    if behavior == "follow_only":
        lines.append("    return nil")
    else:
        lines.extend(
            [
                "    local leader = inst.components.follower ~= nil and inst.components.follower:GetLeader() or nil",
                "    if leader ~= nil and leader.components.combat ~= nil and leader.components.combat.target ~= nil then",
                "        return leader.components.combat.target",
                "    end",
                "    return nil",
            ]
        )
    lines.extend(
        [
            "end",
            "",
            "local function KeepTargetFn(inst, target)",
            "    if target == nil or not target:IsValid() then",
            "        return false",
            "    end",
            "    return inst:IsNear(target, FOLLOW_DIST * 2)",
            "end",
            "",
            "local function OnAttacked(inst, data)",
            "    if not TheWorld.ismastersim then",
            "        return",
            "    end",
            "    if data ~= nil and data.attacker ~= nil and data.attacker ~= inst then",
            "        local leader = inst.components.follower ~= nil and inst.components.follower:GetLeader() or nil",
            "        if data.attacker ~= leader then",
            "            inst.components.combat:SetTarget(data.attacker)",
            "        end",
            "    end",
            "end",
            "",
            "local function OnSave(inst, data)",
            "    if not TheWorld.ismastersim then",
            "        return",
            "    end",
            "    data.schema_version = 1",
            "    local leader = inst.components.follower ~= nil and inst.components.follower:GetLeader() or nil",
            "    if leader ~= nil and leader:IsValid() then",
            "        data.leader_guid = leader.GUID",
            "        return { leader.GUID }",
            "    end",
            "end",
            "",
            "local function OnLoadPostPass(inst, newents, data)",
            "    if not TheWorld.ismastersim then",
            "        return",
            "    end",
            '    if type(data) ~= "table" or data.leader_guid == nil then',
            "        return",
            "    end",
            "    local entry = newents[data.leader_guid]",
            "    if entry ~= nil and entry.entity ~= nil and entry.entity:IsValid() and inst.components.follower ~= nil then",
            "        inst.components.follower:SetLeader(entry.entity)",
            "    end",
            "end",
            "",
            "local function fn()",
            "    local inst = CreateEntity()",
            "    inst.entity:AddTransform()",
            "    inst.entity:AddAnimState()",
            "    inst.entity:AddSoundEmitter()",
            "    inst.entity:AddDynamicShadow()",
            "    inst.entity:AddNetwork()",
            "",
            "    MakeCharacterPhysics(inst, 50, 0.5)",
            "    inst.DynamicShadow:SetSize(1.5, 0.75)",
            "    inst.Transform:SetFourFaced()",
            "",
            '    inst:AddTag("character")',
            '    inst:AddTag("companion")',
            f"    inst.AnimState:SetBank({_lua_str(profile.bank)})",
            f"    inst.AnimState:SetBuild({_lua_str(profile.build)})",
            f"    inst.AnimState:PlayAnimation({_lua_str(profile.anim)}, true)",
            "",
            "    inst.entity:SetPristine()",
            "",
            "    if not TheWorld.ismastersim then",
            "        return inst",
            "    end",
            "",
            "    -- TODO_EDIT_HERE: 随从血量、攻击力与移动速度",
            '    inst:AddComponent("locomotor")',
            "    inst.components.locomotor.walkspeed = 3",
            "    inst.components.locomotor.runspeed = 6",
            "",
            f"    inst:SetStateGraph({_lua_str(sg_name)})",
            "    inst:SetBrain(brain)",
            "",
            '    inst:AddComponent("health")',
            f"    inst.components.health:SetMaxHealth({hp})",
            "",
            '    inst:AddComponent("combat")',
            f"    inst.components.combat:SetDefaultDamage({dmg})",
            "    inst.components.combat:SetAttackPeriod(2)",
            "    inst.components.combat:SetRetargetFunction(2, RetargetFn)",
            "    inst.components.combat:SetKeepTargetFunction(KeepTargetFn)",
            "",
            '    inst:AddComponent("follower")',
            "    inst.components.follower.maxfollowtime = TUNING.TOTAL_DAY_TIME * 3",
            "    inst.components.follower:StartLeashing()",
            "",
            '    inst:AddComponent("knownlocations")',
            '    inst:AddComponent("inspectable")',
            '    inst:AddComponent("lootdropper")',
            "",
            '    inst:ListenForEvent("attacked", OnAttacked)',
            "    inst.OnSave = OnSave",
            "    inst.OnLoadPostPass = OnLoadPostPass",
            "    return inst",
            "end",
            "",
            f"return Prefab({_lua_str(follower_prefab)}, fn, assets)",
            "",
        ]
    )
    follower_lua = "\n".join(lines)

    charm_lua: str | None = None
    if spec.get("recipe") is not None:
        charm_prefab = f"{spec['mod_id']}_charm"
        charm_profile = ASSET_PROFILES["papyrus"]
        charm_lines = [
            "-- 随从召唤物品 Prefab",
            "local assets = {",
        ]
        for kind_tag, path in charm_profile.assets:
            charm_lines.append(f'    Asset("{kind_tag}", "{path}"),')
        charm_lines.extend(
            [
                "}",
                "",
                "local function OnSummon(inst, eater)",
                "    if eater ~= nil and eater:IsValid() then",
                "        local x, y, z = eater.Transform:GetWorldPosition()",
                f"        local pet = SpawnPrefab({_lua_str(follower_prefab)})",
                "        if pet ~= nil then",
                "            pet.Transform:SetPosition(x + 1.5, y, z)",
                "            if pet.components.follower ~= nil then",
                "                pet.components.follower:SetLeader(eater)",
                "            end",
                "        end",
                "    end",
                "end",
                "",
                "local function fn()",
                "    local inst = CreateEntity()",
                "    inst.entity:AddTransform()",
                "    inst.entity:AddAnimState()",
                "    inst.entity:AddNetwork()",
                "    MakeInventoryPhysics(inst)",
                f"    inst.AnimState:SetBank({_lua_str(charm_profile.bank)})",
                f"    inst.AnimState:SetBuild({_lua_str(charm_profile.build)})",
                f"    inst.AnimState:PlayAnimation({_lua_str(charm_profile.anim)})",
                "    inst.entity:SetPristine()",
                "",
                "    if not TheWorld.ismastersim then",
                "        return inst",
                "    end",
                "",
                '    inst:AddComponent("inspectable")',
                '    inst:AddComponent("inventoryitem")',
                f"    inst.components.inventoryitem:ChangeImageName({_lua_str(charm_profile.inv_image)})",
                '    inst:AddComponent("edible")',
                "    inst.components.edible.healthvalue = 0",
                "    inst.components.edible.hungervalue = 0",
                "    inst.components.edible.sanityvalue = 0",
                "    inst.components.edible.foodtype = FOODTYPE.GOODIES",
                "    inst.components.edible:SetOnEatenFn(OnSummon)",
                "    return inst",
                "end",
                "",
                f"return Prefab({_lua_str(charm_prefab)}, fn, assets)",
                "",
            ]
        )
        charm_lua = "\n".join(charm_lines)

    return follower_lua, charm_lua


def _render_character_prefab(spec: dict[str, Any], char_prefab: str, profile: AssetProfile) -> str:
    opts = spec["options"]
    start_items = ", ".join(_lua_str(item) for item in opts["starting_items"])
    lines = [
        'local MakePlayerCharacter = require("prefabs/player_common")',
        "",
        "local assets = {",
    ]
    for kind_tag, path in profile.assets:
        lines.append(f'    Asset("{kind_tag}", "{path}"),')
    lines.extend(
        [
            "    -- TODO_EDIT_HERE: 补充原创角色立绘与头像资源后取消下方注释并放置对应文件",
            f'    -- Asset("ATLAS", "bigportraits/{char_prefab}.xml"),',
            f'    -- Asset("ATLAS", "images/names_{char_prefab}.xml"),',
            f'    -- Asset("ATLAS", "images/avatars/avatar_{char_prefab}.xml"),',
            "}",
            "",
            f"local start_inv = {{ {start_items} }}",
            "",
            "local function common_postinit(inst)",
            f"    inst:AddTag({_lua_str(char_prefab)})",
            '    inst.MiniMapEntity:SetIcon("wilson.png")',
            "end",
            "",
            "local function master_postinit(inst)",
            "    if not TheWorld.ismastersim then",
            "        return",
            "    end",
            "",
            "    -- TODO_EDIT_HERE: 角色三维上限与初始背包",
            "    inst.starting_inventory = start_inv",
            f"    inst.components.health:SetMaxHealth({opts['health']})",
            f"    inst.components.hunger:SetMax({opts['hunger']})",
            f"    inst.components.sanity:SetMax({opts['sanity']})",
            "",
            "    inst.OnSave = function(ent, data)",
            "        data.schema_version = 1",
            "    end",
            "    inst.OnLoad = function(ent, data)",
            '        if type(data) == "table" and (data.schema_version or 0) >= 1 then',
            "            -- 旧档迁移扩展点",
            "        end",
            "    end",
            "end",
            "",
            f"return MakePlayerCharacter({_lua_str(char_prefab)}, {{}}, assets, common_postinit, master_postinit)",
            "",
        ]
    )
    return "\n".join(lines)


def _render_client_hud_widget(spec: dict[str, Any]) -> str:
    mod_id = spec["mod_id"]
    opts = spec["options"]
    width = opts["width"]
    height = opts["height"]
    interval = opts["update_interval"]
    widget_name = f"{mod_id}_hud_widget"
    return "\n".join(
        [
            'local Widget = require("widgets/widget")',
            'local Image = require("widgets/image")',
            'local Text = require("widgets/text")',
            "",
            f"local {mod_id.upper()}_WIDTH = {width}",
            f"local {mod_id.upper()}_HEIGHT = {height}",
            f"local UPDATE_INTERVAL = {interval}",
            "",
            "local ClientHudWidget = Class(Widget, function(self, owner, config)",
            f'    Widget._ctor(self, {_lua_str(widget_name)})',
            "    self.owner = owner",
            "    self.config = config or {}",
            "    self._elapsed = 0",
            "",
            f"    local w = self.config.width or {mod_id.upper()}_WIDTH",
            f"    local h = self.config.height or {mod_id.upper()}_HEIGHT",
            "",
            '    self.bg = self:AddChild(Image("images/global.xml", "square.tex"))',
            "    self.bg:SetSize(w, h)",
            "    self.bg:SetTint(0.06, 0.08, 0.11, 0.72)",
            "",
            "    -- TODO_EDIT_HERE: 替换为自定义客户端 HUD 内容（图标、文本或裁剪视口）",
            '    self.label = self:AddChild(Text(BODYTEXTFONT, 22, ""))',
            "    self.label:SetPosition(0, 0, 0)",
            "    self:Refresh()",
            "    self:StartUpdating()",
            "end)",
            "",
            "function ClientHudWidget:Refresh()",
            "    if self.owner == nil or not self.owner:IsValid() then",
            "        return",
            "    end",
            "    local x, _, z = self.owner.Transform:GetWorldPosition()",
            '    self.label:SetString(string.format("X: %.0f  Z: %.0f", x or 0, z or 0))',
            "end",
            "",
            "function ClientHudWidget:OnUpdate(dt)",
            "    if not self.shown then",
            "        return",
            "    end",
            "    self._elapsed = self._elapsed + (dt or 0)",
            "    if self._elapsed >= UPDATE_INTERVAL then",
            "        self._elapsed = 0",
            "        self:Refresh()",
            "    end",
            "end",
            "",
            "function ClientHudWidget:OnShow()",
            "    self._base.OnShow(self)",
            "    self:Refresh()",
            "    self:StartUpdating()",
            "end",
            "",
            "function ClientHudWidget:OnHide()",
            "    self:StopUpdating()",
            "    self._base.OnHide(self)",
            "end",
            "",
            "function ClientHudWidget:Kill()",
            "    self:StopUpdating()",
            "    self._base.Kill(self)",
            "end",
            "",
            "return ClientHudWidget",
            "",
        ]
    )


def _render_native_proxy_source(spec: dict[str, Any]) -> str:
    opts = spec["options"]
    source = r'''#define WIN32_LEAN_AND_MEAN
#include <windows.h>

static HMODULE g_system_dinput8 = nullptr;
static const wchar_t* kTelemetryFile = L"__TELEMETRY_FILENAME__";
static const wchar_t* kConfigFile = L"__CONFIG_FILENAME__";
static const DWORD kDefaultTargetFps = __TARGET_FPS__;

typedef HRESULT (WINAPI *DirectInput8CreateFn)(HINSTANCE, DWORD, REFIID, LPVOID*, LPUNKNOWN);

static void WriteTelemetry(const wchar_t* status) {
    HANDLE file = CreateFileW(kTelemetryFile, GENERIC_WRITE, FILE_SHARE_READ, nullptr,
                              CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (file == INVALID_HANDLE_VALUE) return;
    DWORD written = 0;
    WriteFile(file, status, static_cast<DWORD>(lstrlenW(status) * sizeof(wchar_t)), &written, nullptr);
    CloseHandle(file);
}

static HMODULE LoadSystemDInput8() {
    if (g_system_dinput8 != nullptr) return g_system_dinput8;
    wchar_t system_dir[MAX_PATH] = {};
    UINT length = GetSystemDirectoryW(system_dir, MAX_PATH);
    if (length == 0 || length >= MAX_PATH) return nullptr;
    const wchar_t suffix[] = L"\\dinput8.dll";
    if (length + (sizeof(suffix) / sizeof(suffix[0])) >= MAX_PATH) return nullptr;
    for (UINT i = 0; suffix[i] != L'\0'; ++i) system_dir[length + i] = suffix[i];
    system_dir[length + (sizeof(suffix) / sizeof(suffix[0])) - 1] = L'\0';
    g_system_dinput8 = LoadLibraryW(system_dir);
    return g_system_dinput8;
}

extern "C" HRESULT WINAPI DirectInput8Create(HINSTANCE instance, DWORD version,
                                               REFIID riid, LPVOID* out, LPUNKNOWN outer) {
    const UINT configured_fps = GetPrivateProfileIntW(L"native_hybrid", L"target_fps",
                                                       kDefaultTargetFps, kConfigFile);
    WriteTelemetry(L"native_hybrid proxy loaded; DirectInput8Create forwarded");
    (void)configured_fps;
    HMODULE system_dinput8 = LoadSystemDInput8();
    if (system_dinput8 == nullptr) return HRESULT_FROM_WIN32(GetLastError());
    auto create = reinterpret_cast<DirectInput8CreateFn>(
        GetProcAddress(system_dinput8, "DirectInput8Create"));
    if (create == nullptr) return HRESULT_FROM_WIN32(GetLastError());
    return create(instance, version, riid, out, outer);
}
'''
    return (
        source.replace("__TELEMETRY_FILENAME__", opts["telemetry_filename"])
        .replace("__CONFIG_FILENAME__", opts["config_filename"])
        .replace("__TARGET_FPS__", str(opts["target_fps"]))
    )


def _render_native_deploy_script(spec: dict[str, Any]) -> str:
    proxy_dll = spec["options"]["proxy_dll"]
    return "\n".join(
        [
            "param(",
            '    [string]$DllPath,',
            '    [Parameter(Mandatory = $true)][string]$GameHome,',
            "    [switch]$Restore",
            ")",
            "$ErrorActionPreference = 'Stop'",
            f"$proxyName = '{proxy_dll}.dll'",
            "$gameRoot = [System.IO.Path]::GetFullPath($GameHome)",
            "if (-not (Test-Path -LiteralPath $gameRoot -PathType Container)) { throw 'GameHome must be an existing directory.' }",
            "$modsRoot = [System.IO.Path]::GetFullPath((Join-Path $gameRoot 'bin64'))",
            "$target = [System.IO.Path]::GetFullPath((Join-Path $modsRoot $proxyName))",
            "if ([System.IO.Path]::GetDirectoryName($target) -ne $modsRoot) { throw 'Unsafe deployment target.' }",
            "if ((Test-Path -LiteralPath $modsRoot -PathType Container) -and ([System.IO.File]::GetAttributes($modsRoot) -band [System.IO.FileAttributes]::ReparsePoint)) { throw 'Refusing to deploy through a bin64 reparse point.' }",
            "if (Test-Path -LiteralPath $target -PathType Container) { throw 'Deployment target is a directory.' }",
            "if ((Test-Path -LiteralPath $target) -and ([System.IO.File]::GetAttributes($target) -band [System.IO.FileAttributes]::ReparsePoint)) { throw 'Refusing to replace a reparse point.' }",
            "if ($Restore) {",
            "    $backup = Get-ChildItem -LiteralPath $modsRoot -File | Where-Object { $_.Name -match ('^' + [regex]::Escape($proxyName) + '\\.\\d{8}_\\d{6}_\\d{3}\\.bak$') } | Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1",
            "    if ($null -eq $backup) { throw \"No backup found for $proxyName.\" }",
            "    if (Test-Path -LiteralPath $target) {",
            "        $stamp = Get-Date -Format 'yyyyMMdd_HHmmss_fff'",
            "        Copy-Item -LiteralPath $target -Destination (Join-Path $modsRoot \"$proxyName.$stamp.restore.bak\")",
            "    }",
            "    Copy-Item -LiteralPath $backup.FullName -Destination $target -Force",
            "    Write-Output \"Restored $proxyName from $($backup.Name)\"",
            "    exit 0",
            "}",
            "if (-not (Test-Path -LiteralPath $DllPath -PathType Leaf)) { throw 'DLL source does not exist.' }",
            "if (([System.IO.Path]::GetExtension($DllPath)) -ne '.dll') { throw 'DLL source must have a .dll extension.' }",
            "New-Item -ItemType Directory -Path $modsRoot -Force | Out-Null",
            "if (Test-Path -LiteralPath $target) {",
            "    $stamp = Get-Date -Format 'yyyyMMdd_HHmmss_fff'",
            "    Copy-Item -LiteralPath $target -Destination (Join-Path $modsRoot \"$proxyName.$stamp.bak\")",
            "}",
            "Copy-Item -LiteralPath $DllPath -Destination $target -Force",
            "Write-Output \"Deployed $proxyName to $target\"",
            "",
        ]
    )


def _render_modmain(spec: dict[str, Any], prefab_files: list[str], primary_prefab: str) -> str:
    mod_id = spec["mod_id"]
    template = spec["template"]
    profile = ASSET_PROFILES[spec["asset_profile"]]

    lines = [
        "-- modmain.lua：集中读取配置、加载本地化、注册 Prefab/Recipe（禁止绕过 __STRICT）",
        "local TUNING = GLOBAL.TUNING",
        "local EQUIPSLOTS = GLOBAL.EQUIPSLOTS",
        "local ACTIONS = GLOBAL.ACTIONS",
        "local TECH = GLOBAL.TECH",
        "local FOODTYPE = GLOBAL.FOODTYPE",
        "local Vector3 = GLOBAL.Vector3",
        "local TheWorld = GLOBAL.TheWorld",
        "local require = GLOBAL.require",
        "",
        "local MOD_ENABLED = GetModConfigData(\"enabled\") ~= false",
        f'modimport("scripts/{mod_id}_strings.lua")',
        "",
    ]

    if prefab_files:
        lines.append("PrefabFiles = {")
        for pf in prefab_files:
            lines.append(f"    {_lua_str(pf)},")
        lines.append("}")
    else:
        lines.append("PrefabFiles = {}")

    lines.extend(["", "Assets = {}"])
    lines.append("")

    if template == "tweak":
        opts = spec["options"]
        target = opts["target"]
        lines.extend(
            [
                "if MOD_ENABLED then",
                "    -- TODO_EDIT_HERE: 可安全微调原版参数倍率",
                f"    AddPrefabPostInit({_lua_str(target)}, function(inst)",
                "        if not TheWorld.ismastersim then",
                "            return",
                "        end",
            ]
        )
        if "damage_multiplier" in opts:
            mult = opts["damage_multiplier"]
            lines.extend(
                [
                    "        if inst.components.weapon ~= nil then",
                    f"            inst.components.weapon:SetDamage((inst.components.weapon.damage or 34) * {mult})",
                    "        end",
                ]
            )
        if opts.get("infinite_durability"):
            lines.extend(
                [
                    "        if inst.components.finiteuses ~= nil then",
                    "            inst.components.finiteuses:SetIgnoreCombatDurabilityLoss(true)",
                    "            inst.components.finiteuses:SetModifyUseConsumption(function() return 0 end)",
                    "        end",
                    "        if inst.components.armor ~= nil then",
                    "            inst.components.armor:InitIndestructible(inst.components.armor:GetAbsorption())",
                    "        end",
                    "        if inst.components.fueled ~= nil then",
                    "            inst.components.fueled.rate = 0",
                    "        end",
                ]
            )
        if "max_stack_size" in opts:
            sz = opts["max_stack_size"]
            lines.extend(
                [
                    "        if inst.components.stackable ~= nil then",
                    f"            inst.components.stackable.maxsize = {sz}",
                    "        end",
                ]
            )
        if "player_speed_multiplier" in opts:
            pmult = opts["player_speed_multiplier"]
            lines.extend(
                [
                    "        if inst.components.locomotor ~= nil then",
                    f"            inst.components.locomotor:SetExternalSpeedMultiplier(inst, {_lua_str(mod_id + '_speed')}, {pmult})",
                    "        end",
                ]
            )
        lines.extend(["    end)", "end", ""])

    elif template in ("weapon", "armor"):
        flt = RECIPE_FILTER_BY_TEMPLATE[template]
        lines.extend(_lua_recipe_block(spec, primary_prefab, flt, profile.inv_image))
        lines.append("")

    elif template == "food":
        opts = spec["options"]
        extra = dict(profile.extra)
        ob = extra.get("overridebuild", "cook_pot_food")
        osym = extra.get("overridesymbolname", profile.inv_image)
        conds = " and ".join(
            f"(tags.{rule['tag']} and tags.{rule['tag']} >= {rule['min']})" for rule in opts["crockpot_ingredients"]
        )
        perish_seconds = round(float(opts["perish_days"]) * 480.0, 1)
        lines.extend(
            [
                "-- 所有端注册烹饪锅料理配方（包含锅内显示贴图 overridebuild / overridesymbolname）",
                "local cook_recipe = {",
                f"    name = {_lua_str(primary_prefab)},",
                f"    test = function(cooker, names, tags) return {conds} end,",
                f"    priority = {opts['priority']},",
                "    weight = 1,",
                f"    foodtype = FOODTYPE.{opts['foodtype']},",
                f"    health = {opts['health']},",
                f"    hunger = {opts['hunger']},",
                f"    sanity = {opts['sanity']},",
                f"    perishtime = {perish_seconds},",
                f"    cooktime = {opts['cook_time']},",
                f"    overridebuild = {_lua_str(ob)},",
                f"    overridesymbolname = {_lua_str(osym)},",
                f"    cookbook_tex = {_lua_str(profile.inv_image + '.tex')},",
                "}",
                'AddCookerRecipe("cookpot", cook_recipe)',
                'AddCookerRecipe("portablecookpot", cook_recipe)',
                "",
            ]
        )

    elif template == "structure":
        opts = spec["options"]
        if opts["kind"] in ("container", "container_workstation"):
            slots = opts["slots"]
            cols = 3
            rows = max(1, slots // cols)
            lines.extend(
                [
                    "-- 所有端顶层注册容器布局并刷新 containers.MAXITEMSLOTS",
                    'local containers = require("containers")',
                    "local params = containers.params",
                    f"params[{_lua_str(primary_prefab)}] = {{",
                    "    widget = {",
                    "        slotpos = {},",
                    '        animbank = "ui_chest_3x3",',
                    '        animbuild = "ui_chest_3x3",',
                    "        pos = Vector3(0, 200, 0),",
                    "        side_align_tip = 160,",
                    "    },",
                    '    type = "chest",',
                    "}",
                    f"for y = {rows - 1}, 0, -1 do",
                    f"    for x = 0, {cols - 1} do",
                    f"        table.insert(params[{_lua_str(primary_prefab)}].widget.slotpos, Vector3(80 * x - 80, 80 * y - 80, 0))",
                    "    end",
                    "end",
                    f"containers.MAXITEMSLOTS = math.max(containers.MAXITEMSLOTS, #params[{_lua_str(primary_prefab)}].widget.slotpos)",
                    "",
                ]
            )
        lines.extend(_lua_recipe_block(spec, primary_prefab, "STRUCTURES", profile.inv_image))
        lines.append("")

    elif template == "buff":
        if spec.get("recipe") is not None:
            item_prefab = f"{mod_id}_potion"
            lines.extend(_lua_recipe_block(spec, item_prefab, "MAGIC", profile.inv_image))
            lines.append("")

    elif template == "follower":
        if spec.get("recipe") is not None:
            charm_prefab = f"{mod_id}_charm"
            charm_profile = ASSET_PROFILES["papyrus"]
            lines.extend(_lua_recipe_block(spec, charm_prefab, "MAGIC", charm_profile.inv_image))
            lines.append("")

    elif template == "character":
        gender = spec["options"]["gender"]
        lines.extend(
            [
                f"AddModCharacter({_lua_str(mod_id)}, {_lua_str(gender)})",
                "",
            ]
        )

    elif template == "client_hud":
        opts = spec["options"]
        anchor_map = {
            "topright": "topright_root",
            "topleft": "topleft_root",
            "top": "top_root",
            "bottom": "bottom_root",
        }
        root_field = anchor_map[opts["anchor"]]
        offset_x = opts["offset_x"]
        offset_y = opts["offset_y"]
        toggle_key = opts["toggle_key"]
        widget_field = f"{mod_id}_hud"
        lines.extend(
            [
                "local TheInput = GLOBAL.TheInput",
                f"local TOGGLE_KEY = GLOBAL.rawget(GLOBAL, {_lua_str(toggle_key)})",
                "",
                "local function IsBlockingScreenOpen(owner)",
                "    if owner == nil or owner.HUD == nil then",
                "        return true",
                "    end",
                "    if owner.HUD.HasInputFocus ~= nil and owner.HUD:HasInputFocus() then",
                "        return true",
                "    end",
                "    if owner.HUD.IsChatInputScreenOpen ~= nil and owner.HUD:IsChatInputScreenOpen() then",
                "        return true",
                "    end",
                "    if owner.HUD.IsConsoleScreenOpen ~= nil and owner.HUD:IsConsoleScreenOpen() then",
                "        return true",
                "    end",
                "    return false",
                "end",
                "",
                "if MOD_ENABLED then",
                '    AddClassPostConstruct("widgets/controls", function(self)',
                f"        if self.{widget_field} ~= nil then",
                "            return",
                "        end",
                f"        local parent_root = self.{root_field} or self.topright_root or self",
                f'        local ClientHudWidget = require("widgets/{mod_id}_widget")',
                f"        local hud = parent_root:AddChild(ClientHudWidget(self.owner, {{",
                f"            width = {opts['width']},",
                f"            height = {opts['height']},",
                "        }))",
                f"        hud:SetPosition({offset_x}, {offset_y}, 0)",
                f"        self.{widget_field} = hud",
                "",
                "        local key_handler = nil",
                "        if TheInput ~= nil and TOGGLE_KEY ~= nil then",
                "            key_handler = TheInput:AddKeyDownHandler(TOGGLE_KEY, function()",
                "                if not hud.inst:IsValid() or IsBlockingScreenOpen(self.owner) then",
                "                    return",
                "                end",
                "                if hud.shown then",
                "                    hud:Hide()",
                "                else",
                "                    hud:Show()",
                "                end",
                "            end)",
                "        end",
                "",
                "        local old_kill = hud.Kill",
                "        hud.Kill = function(w)",
                "            if key_handler ~= nil then",
                "                key_handler:Remove()",
                "                key_handler = nil",
                "            end",
                "            return old_kill(w)",
                "        end",
                "    end)",
                "end",
                "",
            ]
        )

    elif template == "native_hybrid":
        opts = spec["options"]
        lines.extend(
            [
                "-- Lua bridge settings mirrored by native/src/proxy_main.cpp and native/build.json.",
                "local NATIVE_HYBRID_CONFIG = {",
                f"    proxy_dll = {_lua_str(opts['proxy_dll'])},",
                f"    config_filename = {_lua_str(opts['config_filename'])},",
                f"    telemetry_filename = {_lua_str(opts['telemetry_filename'])},",
                f"    target_fps = {opts['target_fps']},",
                "}",
                "if MOD_ENABLED then",
                "    GLOBAL.TheSim:SetPersistentString(",
                "        NATIVE_HYBRID_CONFIG.config_filename,",
                '        "[native_hybrid]\\ntarget_fps=" .. NATIVE_HYBRID_CONFIG.target_fps .. "\\n",',
                "        false,",
                "        function() end",
                "    )",
                "end",
                "",
            ]
        )

    return "\n".join(lines)


def _render_readme(spec: dict[str, Any], prefab_files: list[str]) -> str:
    mod_id = spec["mod_id"]
    template = spec["template"]
    lines = [
        f"# {spec['name']['zh']} ({spec['name']['en']})",
        "",
        f"- **Mod ID**: `{mod_id}`",
        f"- **Template**: `{template}`",
        f"- **Author**: `{spec['author']}`",
        f"- **Asset Profile**: `{spec['asset_profile']}`",
        f"- **Prefab Files**: `{', '.join(prefab_files) if prefab_files else '(none - PostInit tweak)'}`",
        "",
        "## 安全编辑指南",
        "- 仅建议修改标有 `-- TODO_EDIT_HERE` 的显示文本、数值倍率与材料数量。",
        "- 修改任意 Lua 文件后，请重新运行静态验收：",
        "  ```powershell",
        f"  python scripts/dst_lint.py <本Mod目录> --strict --json",
        "  ```",
        "",
    ]
    if template == "character":
        lines.extend(
            [
                "## 原创人物美术待办（必需）",
                "- 当前已绑定 `wilson` 免费基础骨架与全套双语台词键防止崩溃。",
                "- 上线或安装前，请准备并取消注释选人大立绘 (`bigportraits/<mod_id>.xml`)、名字图 (`images/names_<mod_id>.xml`) 与头像文件。",
                "",
            ]
        )
    return "\n".join(lines)


def render_mod_files(spec: dict[str, Any]) -> dict[str, str]:
    """Deterministically render all files for a validated spec (UTF-8, LF)."""
    mod_id = spec["mod_id"]
    template = spec["template"]
    profile = ASSET_PROFILES[spec["asset_profile"]]

    files: dict[str, str] = {}
    prefab_files: list[str] = []
    primary_prefab = mod_id

    if template == "tweak":
        pass
    elif template == "weapon":
        primary_prefab = f"{mod_id}_weapon"
        prefab_files = [primary_prefab]
        files[f"scripts/prefabs/{primary_prefab}.lua"] = _render_weapon_prefab(spec, primary_prefab, profile)
    elif template == "armor":
        primary_prefab = f"{mod_id}_armor"
        prefab_files = [primary_prefab]
        files[f"scripts/prefabs/{primary_prefab}.lua"] = _render_armor_prefab(spec, primary_prefab, profile)
    elif template == "food":
        primary_prefab = f"{mod_id}_food"
        prefab_files = [primary_prefab]
        files[f"scripts/prefabs/{primary_prefab}.lua"] = _render_food_prefab(spec, primary_prefab, profile)
    elif template == "structure":
        primary_prefab = f"{mod_id}_structure"
        prefab_files = [primary_prefab]
        files[f"scripts/prefabs/{primary_prefab}.lua"] = _render_structure_prefab(spec, primary_prefab, profile)
    elif template == "buff":
        buff_prefab = f"{mod_id}_buff"
        item_prefab = f"{mod_id}_potion"
        primary_prefab = item_prefab
        prefab_files = [buff_prefab, item_prefab]
        buff_lua, item_lua = _render_buff_prefabs(spec, buff_prefab, item_prefab, profile)
        files[f"scripts/prefabs/{buff_prefab}.lua"] = buff_lua
        files[f"scripts/prefabs/{item_prefab}.lua"] = item_lua
    elif template == "follower":
        follower_prefab = f"{mod_id}_follower"
        primary_prefab = follower_prefab
        prefab_files = [follower_prefab]
        follower_lua, charm_lua = _render_follower_prefabs(spec, follower_prefab, profile)
        files[f"scripts/prefabs/{follower_prefab}.lua"] = follower_lua
        if charm_lua is not None:
            charm_prefab = f"{mod_id}_charm"
            prefab_files.append(charm_prefab)
            files[f"scripts/prefabs/{charm_prefab}.lua"] = charm_lua
    elif template == "character":
        primary_prefab = mod_id
        prefab_files = [mod_id]
        files[f"scripts/prefabs/{mod_id}.lua"] = _render_character_prefab(spec, mod_id, profile)
    elif template == "client_hud":
        files[f"scripts/widgets/{mod_id}_widget.lua"] = _render_client_hud_widget(spec)
    elif template == "native_hybrid":
        proxy_dll = spec["options"]["proxy_dll"]
        files["native/dinput8.def"] = "LIBRARY dinput8\nEXPORTS\n    DirectInput8Create\n"
        files["native/src/proxy_main.cpp"] = _render_native_proxy_source(spec)
        files["native/build.json"] = json.dumps(
            {
                "sources": ["src/proxy_main.cpp"],
                "def_file": "dinput8.def",
                "libs": [],
                "output": f"out/{proxy_dll}.dll",
                "expected_exports": ["DirectInput8Create"],
            },
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        ) + "\n"
        files["scripts/deploy_safe.ps1"] = _render_native_deploy_script(spec)

    files["modinfo.lua"] = _render_modinfo(spec)
    files[f"scripts/{mod_id}_strings.lua"] = _render_strings(spec, primary_prefab)
    files["modmain.lua"] = _render_modmain(spec, prefab_files, primary_prefab)
    files["README_GENERATED.md"] = _render_readme(spec, prefab_files)

    manifest = {
        "generator_version": GENERATOR_VERSION,
        "schema_version": SCHEMA_VERSION,
        "template": template,
        "mod_id": mod_id,
        "asset_profile": spec["asset_profile"],
        "prefab_files": prefab_files,
        "normalized_spec": spec,
    }
    files["dst_scaffold_manifest.json"] = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    return {k: files[k] for k in sorted(files)}


def contract_check(spec: dict[str, Any], files: dict[str, str]) -> dict[str, Any]:
    """Verify structural DST contracts beyond what dst_lint.py currently inspects."""
    errors: list[str] = []
    warnings: list[str] = []
    template = spec["template"]
    mod_id = spec["mod_id"]

    modinfo = files.get("modinfo.lua", "")
    for required_token in ("api_version = 10", "dst_compatible = true", "name =", "author =", "version ="):
        if required_token not in modinfo:
            errors.append(f"modinfo.lua missing required contract token: {required_token}")

    modmain = files.get("modmain.lua", "")
    strings_code = files.get(f"scripts/{mod_id}_strings.lua", "")
    if "MOD_STRINGS_EN" not in strings_code or "MOD_STRINGS_ZH" not in strings_code:
        errors.append("Bilingual STRINGS tables missing EN/ZH definitions.")

    if spec.get("recipe") is not None and template not in ("tweak", "food", "character", "client_hud", "native_hybrid"):
        if "AddRecipe2(" not in modmain:
            errors.append("Recipe template missing top-level AddRecipe2 registration in modmain.lua.")

    if template == "food" and "AddCookerRecipe(" not in modmain:
        errors.append("Food template missing AddCookerRecipe registration in modmain.lua.")

    if template == "client_hud":
        if "client_only_mod = true" not in modinfo or "all_clients_require_mod = false" not in modinfo:
            errors.append("client_hud modinfo.lua must declare client_only_mod = true and all_clients_require_mod = false.")
        if 'AddClassPostConstruct("widgets/controls"' not in modmain:
            errors.append("client_hud modmain.lua must hook widgets/controls safely.")
        if f"scripts/widgets/{mod_id}_widget.lua" not in files:
            errors.append(f"client_hud missing scripts/widgets/{mod_id}_widget.lua.")

    if template == "native_hybrid":
        if "client_only_mod = true" not in modinfo or "all_clients_require_mod = false" not in modinfo:
            errors.append("native_hybrid modinfo.lua must declare client_only_mod = true and all_clients_require_mod = false.")
        manifest_text = files.get("native/build.json", "")
        proxy_source = files.get("native/src/proxy_main.cpp", "")
        try:
            native_manifest = json.loads(manifest_text)
        except (json.JSONDecodeError, TypeError):
            native_manifest = {}
            errors.append("native_hybrid native/build.json must contain valid JSON.")
        for key in ("sources", "def_file", "libs", "output", "expected_exports"):
            if key not in native_manifest:
                errors.append(f"native_hybrid native/build.json missing '{key}'.")
        if "DirectInput8Create" not in manifest_text or "DirectInput8Create" not in files.get("native/dinput8.def", ""):
            errors.append("native_hybrid build manifest and .def must declare DirectInput8Create.")
        if "GetSystemDirectoryW" not in proxy_source or "LoadLibraryW" not in proxy_source or "GetProcAddress" not in proxy_source:
            errors.append("native_hybrid proxy must load and forward to the System32 DirectInput DLL.")
        if "WriteTelemetry" not in proxy_source or "GetPrivateProfileIntW" not in proxy_source:
            errors.append("native_hybrid proxy source must read bridged config and emit telemetry.")

    for rel_path, content in files.items():
        if not rel_path.startswith("scripts/prefabs/"):
            continue
        if template == "character":
            if "MakePlayerCharacter(" not in content:
                errors.append(f"{rel_path}: character prefab must call MakePlayerCharacter.")
            if "if not TheWorld.ismastersim then" not in content:
                errors.append(f"{rel_path}: master_postinit missing TheWorld.ismastersim guard.")
        else:
            if "SetPristine()" not in content:
                errors.append(f"{rel_path}: missing inst.entity:SetPristine().")
            if "if not TheWorld.ismastersim then" not in content:
                errors.append(f"{rel_path}: missing TheWorld.ismastersim guard.")
            fn_start = content.find("local function fn()")
            fn_body = content[fn_start:] if fn_start != -1 else content
            pristine_idx = fn_body.find("SetPristine()")
            master_idx = fn_body.find("if not TheWorld.ismastersim then")
            if pristine_idx != -1 and master_idx != -1 and pristine_idx > master_idx:
                errors.append(f"{rel_path}: SetPristine() must appear before TheWorld.ismastersim guard.")

        is_stateful = (
            template in ("structure", "character")
            or (template == "follower" and rel_path.endswith("_follower.lua"))
        )
        if is_stateful:
            if "OnSave" not in content or "schema_version" not in content:
                errors.append(f"{rel_path}: stateful prefab missing OnSave with schema_version.")

    install_ready = True
    if template == "native_hybrid":
        install_ready = False
        warnings.append("Native proxy DLLs must be deployed separately with scripts/deploy_safe.ps1.")
    if template == "character":
        profile = ASSET_PROFILES[spec["asset_profile"]]
        extra = dict(profile.extra)
        if extra.get("ui_assets_complete") != "true":
            install_ready = False
            warnings.append(
                "Character UI portraits/avatars are incomplete (TODO_EDIT_HERE); --install is blocked until character art assets are provided."
            )

    return {
        "ok": len(errors) == 0,
        "install_ready": install_ready and len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
    }


def _import_sibling_module(module_name: str) -> Any:
    sibling_path = Path(__file__).resolve().with_name(f"{module_name}.py")
    spec = importlib.util.spec_from_file_location(module_name, sibling_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load sibling module {sibling_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = mod
    spec.loader.exec_module(mod)
    return mod


def run_lint_check(mod_dir: Path, game_home: str | None = None) -> dict[str, Any]:
    """Run ``dst_lint.py --strict`` on ``mod_dir`` and return structured JSON payload."""
    dst_lint = _import_sibling_module("dst_lint")
    return dst_lint.lint_target(mod_dir, game_home=game_home, strict=True)


def _write_files_atomically(files: dict[str, str], target_dir: Path, *, force: bool = True) -> None:
    target_dir = target_dir.resolve()
    parent = target_dir.parent
    parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{target_dir.name}_stage_", dir=str(parent)))
    try:
        for rel_path, content in files.items():
            dest = staging / rel_path
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open("w", encoding="utf-8", newline="\n") as fh:
                fh.write(content)

        if target_dir.exists():
            if not force:
                raise FileExistsError(f"Destination already exists: {target_dir}")
            backup = Path(tempfile.mkdtemp(prefix=f".{target_dir.name}_bak_", dir=str(parent)))
            backup.rmdir()
            try:
                shutil.move(str(target_dir), str(backup))
            except OSError:
                # Windows raises WinError 32 when target_dir is an open cwd (--out .).
                # Fall back to atomic per-file replacement inside target_dir.
                for rel_path in files:
                    src_file = staging / rel_path
                    dst_file = target_dir / rel_path
                    dst_file.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(str(src_file), str(dst_file))
            else:
                try:
                    shutil.move(str(staging), str(target_dir))
                except Exception:
                    if not target_dir.exists() and backup.exists():
                        shutil.move(str(backup), str(target_dir))
                    raise
                shutil.rmtree(backup, ignore_errors=True)
        else:
            shutil.move(str(staging), str(target_dir))
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


def _install_to_game_mods(
    source_dir: Path,
    mod_id: str,
    *,
    game_home: str | None,
    force: bool,
) -> tuple[Path, Path, dict[str, Any]]:
    dst_locator = _import_sibling_module("dst_locator")
    resolved_home = dst_locator.locate_game_home(game_home)
    if resolved_home is None:
        raise FileNotFoundError(
            "Unable to locate DST game installation via dst_locator.py. Provide --game-home explicitly."
        )

    mods_root = (resolved_home / "mods").resolve()
    mods_root.mkdir(parents=True, exist_ok=True)
    dest_dir = (mods_root / mod_id).resolve()
    if dest_dir.parent != mods_root or dest_dir.name != mod_id:
        raise ValueError(f"Unsafe install destination resolved: {dest_dir}")

    if dest_dir.exists() and not force:
        raise FileExistsError(
            f"Mod directory already exists at '{dest_dir}'. Refusing to overwrite without --force."
        )

    stage_dir = mods_root / f".{mod_id}_install_{uuid.uuid4().hex[:8]}"
    try:
        shutil.copytree(source_dir, stage_dir, symlinks=False)
        stage_lint = run_lint_check(stage_dir, game_home=str(resolved_home))
        if not stage_lint["ok"]:
            raise RuntimeError(f"Staging lint failed before commit: {stage_lint['counts']}")

        if dest_dir.exists():
            backup_dir = mods_root / f".{mod_id}_backup_{uuid.uuid4().hex[:8]}"
            shutil.move(str(dest_dir), str(backup_dir))
            try:
                shutil.move(str(stage_dir), str(dest_dir))
            except Exception:
                if not dest_dir.exists() and backup_dir.exists():
                    shutil.move(str(backup_dir), str(dest_dir))
                raise
            shutil.rmtree(backup_dir, ignore_errors=True)
        else:
            shutil.move(str(stage_dir), str(dest_dir))
    finally:
        if stage_dir.exists():
            shutil.rmtree(stage_dir, ignore_errors=True)

    return resolved_home, dest_dir, stage_lint


def _compute_files_sha256(files: dict[str, str]) -> str:
    hasher = hashlib.sha256()
    for rel_path in sorted(files):
        hasher.update(rel_path.encode("utf-8"))
        hasher.update(b"\0")
        hasher.update(files[rel_path].encode("utf-8"))
        hasher.update(b"\0")
    return hasher.hexdigest()


def generate_mod(
    spec: dict[str, Any],
    out_dir: Path,
    *,
    run_lint: bool = False,
    install: bool = False,
    force: bool = False,
    game_home: str | None = None,
) -> tuple[int, dict[str, Any]]:
    """Generate mod files, validate contracts/lint, and optionally install to DST mods."""
    files = render_mod_files(spec)
    contract = contract_check(spec, files)
    content_hash = _compute_files_sha256(files)

    result: dict[str, Any] = {
        "ok": False,
        "generator_version": GENERATOR_VERSION,
        "template": spec["template"],
        "mod_id": spec["mod_id"],
        "out_dir": str(out_dir.resolve()),
        "files": sorted(files.keys()),
        "content_sha256": content_hash,
        "contract": contract,
        "lint": None,
        "game_home": None,
        "installed_to": None,
    }

    if not contract["ok"]:
        return EXIT_VALIDATION_OR_LINT, result

    _write_files_atomically(files, out_dir, force=True)

    need_lint = run_lint or install
    if need_lint:
        lint_res = run_lint_check(out_dir, game_home=game_home)
        result["lint"] = lint_res
        if not lint_res["ok"]:
            return EXIT_VALIDATION_OR_LINT, result

    if install:
        if not contract["install_ready"]:
            result["error"] = "; ".join(contract["warnings"]) or "Mod is not ready for automatic installation."
            return EXIT_INSTALL_CONFLICT, result
        try:
            resolved_home, installed_dir, stage_lint = _install_to_game_mods(
                out_dir, spec["mod_id"], game_home=game_home, force=force
            )
        except FileNotFoundError as exc:
            result["error"] = str(exc)
            return EXIT_CLI_OR_IO, result
        except FileExistsError as exc:
            result["error"] = str(exc)
            return EXIT_INSTALL_CONFLICT, result
        except Exception as exc:
            result["error"] = str(exc)
            return EXIT_INSTALL_CONFLICT, result
        result["game_home"] = str(resolved_home)
        result["installed_to"] = str(installed_dir)
        result["lint"] = stage_lint

    result["ok"] = True
    return EXIT_OK, result


def _default_spec_from_cli(args: argparse.Namespace) -> dict[str, Any]:
    template = args.template
    if not template:
        raise SpecValidationError("Either --spec or --template must be provided.")
    if template not in VALID_TEMPLATES:
        raise SpecValidationError(f"Invalid template {template!r}. Allowed: {sorted(VALID_TEMPLATES)}.")

    mod_id = args.mod_id or f"mymod_{template}"
    name_zh = args.name_zh or f"自定义{VALID_TEMPLATES[template]['zh'].split('（')[0]}"
    name_en = args.name_en or f"Custom {template.title()}"
    author = args.author or "Player"

    base: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "template": template,
        "mod_id": mod_id,
        "name": {"en": name_en, "zh": name_zh},
        "author": author,
        "asset_profile": DEFAULT_PROFILE_BY_TEMPLATE[template],
    }

    if template == "tweak":
        base["options"] = {"target": "spear", "damage_multiplier": 1.25}
    elif template == "weapon":
        base["options"] = {"kind": "melee", "damage": 40, "durability": 150}
        base["recipe"] = {"tech": "SCIENCE_ONE", "ingredients": [{"item": "twigs", "count": 2}, {"item": "flint", "count": 2}]}
    elif template == "armor":
        base["options"] = {"slot": "head", "absorb_percent": 0.8, "durability": 450}
        base["recipe"] = {"tech": "SCIENCE_ONE", "ingredients": [{"item": "pigskin", "count": 1}, {"item": "rope", "count": 1}]}
    elif template == "food":
        base["options"] = {
            "health": 20,
            "hunger": 62.5,
            "sanity": 10,
            "cook_time": 1.0,
            "priority": 1,
            "perish_days": 10,
            "foodtype": "GOODIES",
            "crockpot_ingredients": [{"tag": "meat", "min": 1}],
        }
    elif template == "structure":
        base["options"] = {"kind": "container", "slots": 9}
        base["recipe"] = {"tech": "SCIENCE_ONE", "ingredients": [{"item": "boards", "count": 3}]}
    elif template == "buff":
        base["options"] = {"trigger": "on_use", "duration": 60, "modifiers": {"walkspeed": 1.2}}
        base["recipe"] = {"tech": "MAGIC_TWO", "ingredients": [{"item": "nightmarefuel", "count": 1}, {"item": "cutgrass", "count": 2}]}
    elif template == "follower":
        base["options"] = {"health": 300, "damage": 20, "follow_distance": 8, "behavior": "defend_owner"}
        base["recipe"] = {"tech": "MAGIC_TWO", "ingredients": [{"item": "papyrus", "count": 1}, {"item": "goldnugget", "count": 2}]}
    elif template == "character":
        base["options"] = {
            "gender": "NEUTRAL",
            "base_character": "wilson",
            "health": 150,
            "hunger": 150,
            "sanity": 200,
            "starting_items": ["torch"],
        }
    elif template == "client_hud":
        base["options"] = {
            "anchor": "topright",
            "offset_x": -320,
            "offset_y": -150,
            "width": 240,
            "height": 240,
            "toggle_key": "KEY_M",
            "update_interval": 0.2,
        }
    elif template == "native_hybrid":
        base["options"] = {
            "proxy_dll": "dinput8",
            "config_filename": f"{mod_id}_config.ini",
            "telemetry_filename": f"{mod_id}_status.txt",
            "target_fps": 240,
        }
    return base


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Deterministic DST Mod scaffold generator with strict schema & lint checks."
    )
    parser.add_argument("--spec", "--spec-json", dest="spec_path", help="Path to mod specification JSON file.")
    parser.add_argument("--template", help="Template name (optional if present in --spec).")
    parser.add_argument("--mod-id", dest="mod_id", help="Mod identifier (used when --spec is omitted).")
    parser.add_argument("--name-zh", dest="name_zh", help="Chinese display name (when --spec is omitted).")
    parser.add_argument("--name-en", dest="name_en", help="English display name (when --spec is omitted).")
    parser.add_argument("--author", help="Author name (when --spec is omitted).")
    parser.add_argument("--out", "--output", dest="out_dir", help="Output mod directory (default: ./build/<mod_id>).")
    parser.add_argument("--install", action="store_true", help="Install validated mod into <game_home>/mods/<mod_id>.")
    parser.add_argument("--force", action="store_true", help="Allow overwriting existing mod directory during --install.")
    parser.add_argument("--game-home", dest="game_home", help="Explicit DST installation root directory.")
    parser.add_argument("--lint", action="store_true", help="Run dst_lint.py --strict after generation.")
    parser.add_argument("--validate-only", action="store_true", help="Validate spec without writing generated files.")
    parser.add_argument("--list-templates", action="store_true", help="List all supported templates and exit.")
    parser.add_argument("--json", action="store_true", help="Emit JSON output only to stdout.")
    return parser


def _normalize_subcommand_argv(argv: list[str]) -> tuple[str | None, list[str]]:
    if not argv:
        return None, argv
    head = argv[0]
    if head in ("list", "list-templates"):
        return "list", ["--list-templates", *argv[1:]]
    if head == "validate":
        return "validate", ["--validate-only", *argv[1:]]
    if head in ("generate", "create", "new"):
        return "generate", argv[1:]
    return None, argv


def _emit(payload: dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return
    if payload.get("ok"):
        print(f"OK: template={payload.get('template')} mod_id={payload.get('mod_id')}")
        if payload.get("out_dir"):
            print(f"Generated: {payload['out_dir']}")
        if payload.get("installed_to"):
            print(f"Installed: {payload['installed_to']}")
        lint_info = payload.get("lint")
        if isinstance(lint_info, dict):
            counts = lint_info.get("counts", {})
            print(
                f"Lint: {'PASS' if lint_info.get('ok') else 'FAIL'} "
                f"(errors={counts.get('error', 0)}, warnings={counts.get('warning', 0)}, "
                f"backend={lint_info.get('syntax_backend')})"
            )
    else:
        print(f"FAIL: {payload.get('error')}", file=sys.stderr)


def main(argv: Sequence[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    _, normalized_argv = _normalize_subcommand_argv(raw_argv)
    args = _build_arg_parser().parse_args(normalized_argv)

    if args.list_templates:
        payload = {
            "ok": True,
            "generator_version": GENERATOR_VERSION,
            "templates": [
                {"name": k, "zh": v["zh"], "en": v["en"], "default_profile": DEFAULT_PROFILE_BY_TEMPLATE[k]}
                for k, v in VALID_TEMPLATES.items()
            ],
        }
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            for item in payload["templates"]:
                print(f"{item['name']:10s} - {item['zh']} ({item['en']})")
        return EXIT_OK

    try:
        if args.spec_path:
            raw_spec = load_spec_file(Path(args.spec_path))
        else:
            raw_spec = _default_spec_from_cli(args)
        spec = validate_and_normalize_spec(raw_spec, template_override=args.template)
    except OSError as exc:
        _emit({"ok": False, "error": str(exc)}, args.json)
        return EXIT_CLI_OR_IO
    except SpecValidationError as exc:
        _emit({"ok": False, "error": str(exc)}, args.json)
        return EXIT_VALIDATION_OR_LINT

    if args.validate_only:
        files = render_mod_files(spec)
        contract = contract_check(spec, files)
        code = EXIT_OK if contract["ok"] else EXIT_VALIDATION_OR_LINT
        payload = {
            "ok": contract["ok"],
            "validate_only": True,
            "template": spec["template"],
            "mod_id": spec["mod_id"],
            "normalized_spec": spec,
            "contract": contract,
        }
        _emit(payload, args.json)
        return code

    out_dir = Path(args.out_dir) if args.out_dir else (Path.cwd() / "build" / spec["mod_id"])
    try:
        code, result = generate_mod(
            spec,
            out_dir,
            run_lint=args.lint,
            install=args.install,
            force=args.force,
            game_home=args.game_home,
        )
    except OSError as exc:
        _emit({"ok": False, "error": str(exc)}, args.json)
        return EXIT_CLI_OR_IO

    if not result.get("ok") and "error" not in result:
        contract_errs = (result.get("contract") or {}).get("errors", [])
        if contract_errs:
            result["error"] = "; ".join(contract_errs)
        elif isinstance(result.get("lint"), dict) and not result["lint"].get("ok"):
            counts = result["lint"].get("counts", {})
            result["error"] = f"dst_lint.py --strict failed (errors={counts.get('error')}, warnings={counts.get('warning')})."
    _emit(result, args.json)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
