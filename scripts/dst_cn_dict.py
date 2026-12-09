#!/usr/bin/env python3
"""Offline Chinese/English DST quick dictionary and recipe helper."""
from __future__ import annotations

import argparse
import ast
import difflib
import json
import re
import sys
import zipfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DICT_PATH = ROOT / "data" / "dst_quick_dict.json"

# The vanilla recipe ingredient list covers the practical crafting vocabulary;
# these frequent world items and crafting stations extend it beyond recipes.
EXTRA_PREFABS = """
log twigs cutgrass rocks flint nitre goldnugget marble moonrocknugget thulecite
nightmarefuel horrorfuel gears rope boards cutstone papyrus purplegem bluegem redgem
greengem orangegem yellowgem opalpreciousgem livinglog charcoal ash poop guano
silk spidergland houndstooth stinger beeswax honey wax paper pigskin manrabbit_tail
beefalowool fur tuft ice red_cap green_cap blue_cap berries berries_juicy carrot corn
pumpkin eggplant durian pomegranate dragonfruit watermelon asparagus garlic onion potato
tomato pepper kelp fruittree fruit med_fruit meat cookedmeat smallmeat monstermeat
meat_dried jerky fish fish_meat fishmeat_raw bird_egg butter honey ham batwing
crockpot portablecookpot campfire firepit torch lantern minerhat backpack piggyback
icebox saltbox chest treaseurechest science_machine alchemy_machine prestihatitator
shadow_manipulator ancient_altar ancient_altar_broken endtable tent bedroll_straw
bedroll_furry spear spear_wathgrithr axe pickaxe shovel hammer pitchfork razor
armorwood armorgrass armormarble armorruins armor_sanity footballhat log suit
footballhat slurtlehat beehat earmuffs winterhat rainhat umbrella strawhat
trap birdtrap backpack_seed parachute anchor boat boat_item oar mast net
researchlab researchlab2 researchlab3 researchlab4 sewing_kit healing salve
""".split()

ALIASES: dict[str, list[str]] = {
    "log": ["木头", "木材", "原木"], "goldnugget": ["金块", "金子", "金矿石"],
    "nightmarefuel": ["噩梦燃料", "暗影燃料"], "gears": ["齿轮"],
    "rocks": ["石头", "石块", "岩石"], "twigs": ["树枝", "小树枝"],
    "cutgrass": ["草", "割下的草"], "flint": ["燧石"], "boards": ["木板"],
    "cutstone": ["石砖", "切石"], "rope": ["绳子", "绳索"],
    "monstermeat": ["怪物肉", "怪兽肉"], "meat": ["肉"],
    "pigskin": ["猪皮"], "silk": ["蜘蛛丝", "蜘蛛网"],
    "spidergland": ["蜘蛛腺体"], "charcoal": ["木炭"], "poop": ["粪便", "便便"],
    "ice": ["冰"], "goldnugget": ["金块"], "science_machine": ["一本", "科学机器"],
    "researchlab": ["一本", "科学机器"], "researchlab2": ["二本", "炼金引擎"],
    "researchlab3": ["魔法一本", "灵子分解器"], "researchlab4": ["魔法二本", "暗影操纵器"],
    "ancient_altar": ["远古", "远古祭坛"], "ancient_altar_broken": ["破损远古祭坛"],
}

TECH_ALIASES = {
    "二本": "TECH.SCIENCE_TWO", "科学二本": "TECH.SCIENCE_TWO", "一本": "TECH.SCIENCE_ONE",
    "三本": "TECH.SCIENCE_THREE", "魔法一本": "TECH.MAGIC_TWO", "魔法二本": "TECH.MAGIC_THREE",
    "远古": "TECH.ANCIENT_FOUR", "远古二本": "TECH.ANCIENT_TWO", "远古三本": "TECH.ANCIENT_THREE",
    "天体": "TECH.CELESTIAL_THREE", "月台": "TECH.CELESTIAL_THREE", "航海": "TECH.SEAFARING_ONE",
    "雕塑": "TECH.SCULPTING_ONE", "暗影锻炉": "TECH.SHADOWFORGING_ONE", "月亮锻炉": "TECH.LUNARFORGING_ONE",
}
TECH_BASE_ZH = {
    "SCIENCE": "科学", "MAGIC": "魔法", "ANCIENT": "远古知识", "CELESTIAL": "天体",
    "SHADOW": "暗影", "CARTOGRAPHY": "制图", "SEAFARING": "航海", "SCULPTING": "雕塑",
    "ORPHANAGE": "宠物收容", "PERDOFFERING": "火鸡祭坛供奉", "WARGOFFERING": "战争祭坛供奉",
    "PIGOFFERING": "猪王供奉", "CARRATOFFERING": "鼹鼠供奉", "BEEFOFFERING": "皮弗娄牛供奉",
    "CATCOONOFFERING": "浣猫供奉", "RABBITOFFERING": "兔人供奉", "DRAGONOFFERING": "龙蝇供奉",
    "WORMOFFERING": "蠕虫供奉", "KNIGHTOFFERING": "发条骑士供奉", "MADSCIENCE": "疯狂科学",
    "CARNIVAL_PRIZESHOP": "蟹年华奖品商店", "CARNIVAL_HOSTSHOP": "蟹年华主持人商店",
    "FOODPROCESSING": "食物加工", "FISHING": "钓鱼", "HERMITCRABSHOP": "寄居蟹商店",
    "SHELLWEAVER": "贝壳编织", "RABBITKINGSHOP": "兔王商店", "WAGPUNK_WORKSTATION": "发条装置工作台",
    "TURFCRAFTING": "地皮制作", "MASHTURFCRAFTING": "蘑菇地皮制作", "WINTERSFEASTCOOKING": "冬季盛宴烹饪",
    "SPIDERCRAFT": "蜘蛛制作", "ROBOTMODULECRAFT": "机器人模块制作", "BOOKCRAFT": "书籍制作",
    "LUNARFORGING": "月亮锻造", "SHADOWFORGING": "暗影锻造", "CARPENTRY": "木工",
    "VAULT_REFINE": "远古宝库精炼", "CARNIVAL_GOLFPROPS": "蟹年华高尔夫道具",
}
EVENT_ZH = {"HALLOWED_NIGHTS":"万圣夜活动", "WINTERS_FEAST":"冬季盛宴活动", "YOTG":"猪年活动", "YOTV":"火鸡年活动", "YOTP":"兔年活动", "YOTC":"浣猫年活动", "YOTB":"牛年活动", "YOT_CATCOON":"浣猫年活动", "YOTR":"兔年活动", "YOTD":"龙年活动", "YOTS":"蛇年活动", "YOTH":"马年活动", "LOST":"失落科技"}
FILTER_ZH = {
    "FAVORITES":"收藏", "CRAFTING_STATION":"制作站", "SPECIAL_EVENT":"特殊活动", "MODS":"模组",
    "CHARACTER":"角色专属", "TOOLS":"工具", "LIGHT":"光源", "PROTOTYPERS":"科技与原型",
    "REFINE":"精炼", "WEAPONS":"武器", "ARMOUR":"护甲", "CLOTHING":"服装",
    "RESTORATION":"恢复与治疗", "MAGIC":"魔法", "DECOR":"装饰", "STRUCTURES":"建筑",
    "CONTAINERS":"容器", "COOKING":"烹饪", "GARDENING":"种植", "FISHING":"钓鱼",
    "SEAFARING":"航海", "RIDING":"骑乘", "WINTER":"冬季", "SUMMER":"夏季",
    "RAIN":"雨天", "EVERYTHING":"全部分类",
}
COOK_TAGS = {
    "meat":"肉类值", "veggie":"蔬菜值", "fruit":"水果值", "sweetener":"甜味剂值",
    "egg":"蛋类值", "monster":"怪物肉值", "dairy":"乳制品值", "fish":"鱼类值",
    "inedible":"不可食用值",
}


def _lua_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _po_entries(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    context = None
    chunks = re.split(r"\n\s*\n", text)
    for chunk in chunks:
        m = re.search(r'^msgctxt\s+("(?:\\.|[^"\\])*")', chunk, re.M)
        if not m:
            continue
        try:
            context = ast.literal_eval(m.group(1))
        except (SyntaxError, ValueError):
            continue
        value_match = re.search(r'^msgstr\s+("(?:\\.|[^"\\])*")', chunk, re.M)
        if value_match and context:
            try:
                result[context] = ast.literal_eval(value_match.group(1))
            except (SyntaxError, ValueError):
                pass
    return result


def _scripts_zip() -> Path:
    try:
        from dst_locator import locate_scripts_zip  # type: ignore
    except ImportError:
        sys.path.insert(0, str(ROOT / "scripts"))
        from dst_locator import locate_scripts_zip  # type: ignore
    path = locate_scripts_zip()
    if path is None:
        raise FileNotFoundError("找不到 DST scripts.zip；请先通过 scripts/dst_locator.py 配置本机游戏路径")
    return Path(path)


def build_dictionary(zip_path: Path | None = None) -> dict[str, Any]:
    archive_path = zip_path or _scripts_zip()
    with zipfile.ZipFile(archive_path) as archive:
        names = set(archive.namelist())
        po_path = "scripts/languages/chinese_s.po"
        constants_path = "scripts/constants.lua"
        recipe_path = next((p for p in ("scripts/recipes2.lua", "scripts/recipes.lua") if p in names), None)
        filters_path = "scripts/recipes_filter.lua"
        missing = [p for p in (po_path, constants_path, recipe_path, filters_path) if p is None or p not in names]
        if missing:
            raise ValueError("scripts.zip 缺少需要的源文件: " + ", ".join(str(x) for x in missing))
        po = _po_entries(archive.read(po_path).decode("utf-8", "replace"))
        constants = archive.read(constants_path).decode("utf-8", "replace")
        recipes = archive.read(recipe_path).decode("utf-8", "replace")
        filters_lua = archive.read(filters_path).decode("utf-8", "replace")

    prefab_ids = {s.lower() for s in re.findall(r'Ingredient\(\s*["\']([a-zA-Z0-9_]+)', recipes)}
    prefab_ids.update(EXTRA_PREFABS)
    entries = []
    for prefab in sorted(prefab_ids):
        zh = po.get(f"STRINGS.NAMES.{prefab.upper()}", "").strip()
        if not zh:
            continue
        # Exclude untranslated/template placeholders and avoid adding names without content.
        aliases = ALIASES.get(prefab, [])
        entries.append({"prefab_id": prefab, "en": prefab.replace("_", " "), "zh": zh, "aliases": aliases,
                        "category": _category(prefab)})

    tech_body = re.search(r"\bTECH\s*=\s*\{(.*?)\n\}", constants, re.S)
    if not tech_body:
        raise ValueError("constants.lua 未找到 TECH 表")
    tech_keys = re.findall(r"^\s*([A-Z][A-Z0-9_]*)\s*=", tech_body.group(1), re.M)
    techs = []
    for key in tech_keys:
        if key == "NONE":
            desc = "无需科技原型"
        elif key in EVENT_ZH:
            desc = EVENT_ZH[key] + "配方解锁条件"
        elif key == "LOST":
            desc = EVENT_ZH[key] + "配方解锁条件"
        else:
            base_key = next((k for k in sorted(TECH_BASE_ZH, key=len, reverse=True)
                             if key.startswith(k + "_") or key == k), "")
            base = TECH_BASE_ZH.get(base_key)
            suffix = key[len(base_key):].lstrip("_")
            level = {"ONE":"一级", "TWO":"二级", "THREE":"三级", "FOUR":"四级", "FIVE":"五级", "SEVEN":"七级"}.get(suffix, "")
            desc = (base or key.replace("_", " ")) + (level + "解锁条件" if level else "科技解锁条件")
        aliases = [zh for zh, code in TECH_ALIASES.items() if code == f"TECH.{key}"]
        techs.append({"id": f"TECH.{key}", "zh": desc, "aliases": aliases})

    filter_keys = list(dict.fromkeys(re.findall(r'\{\s*name\s*=\s*"([A-Z0-9_]+)"', filters_lua)))
    filters = [{"id": f"CRAFTING_FILTERS.{key}", "zh": FILTER_ZH.get(key, key.replace("_", " ")), "aliases": []} for key in filter_keys]
    return {
        "language": "zh-CN", "source": {"archive": "DST scripts.zip", "translation": po_path,
        "recipes": recipe_path.removeprefix("scripts/"), "constants": constants_path.removeprefix("scripts/"),
        "generated_from_local_game": True},
        "entries": entries, "tech": techs, "crafting_filters": filters,
        "cooking_tags": [{"id": key, "zh": value} for key, value in COOK_TAGS.items()],
    }


def _category(prefab: str) -> str:
    p = prefab.lower()
    if any(x in p for x in ("cooked", "crockpot", "meat", "berries", "carrot", "fish", "egg", "durian", "dragonfruit", "pumpkin", "corn", "food", "honey", "butter")):
        return "food" if p not in {"gears", "monstermeat"} else "material"
    if any(x in p for x in ("armor", "armour", "hat", "helmet", "suit")):
        return "armor"
    if any(x in p for x in ("spear", "sword", "axe", "boomerang", "slingshot", "blowdart")):
        return "weapon"
    if any(x in p for x in ("campfire", "firepit", "chest", "house", "wall", "researchlab", "altar", "machine", "station", "crockpot", "icebox", "tent")):
        return "structure"
    return "material"


def _load() -> dict[str, Any]:
    try:
        return json.loads(DICT_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"无法读取离线词典 {DICT_PATH}: {exc}") from exc


def _normalize(value: str) -> str:
    return re.sub(r"[\s_\-]+", "", value).casefold()


def _search(items: list[dict[str, Any]], query: str, fields: tuple[str, ...], limit: int = 12) -> list[dict[str, Any]]:
    q = _normalize(query)
    exact, partial = [], []
    for item in items:
        values = [str(item.get(f, "")) for f in fields]
        values += [str(alias) for alias in item.get("aliases", [])]
        normalized = [_normalize(v) for v in values if v]
        if q in normalized:
            exact.append(item)
        elif any(q in v or v in q for v in normalized if q):
            partial.append(item)
    if exact:
        return exact[:limit]
    if partial:
        return partial[:limit]
    scored = []
    for item in items:
        values = [str(item.get(f, "")) for f in fields] + [str(a) for a in item.get("aliases", [])]
        ratio = max((difflib.SequenceMatcher(None, q, _normalize(v)).ratio() for v in values if v), default=0)
        scored.append((ratio, item))
    return [item for score, item in sorted(scored, key=lambda pair: pair[0], reverse=True)[:limit] if score >= 0.28]


def lookup(query: str, data: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    dictionary = data or _load()
    return _search(dictionary["entries"], query, ("zh", "en", "prefab_id"))


def lookup_tech(query: str, data: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    dictionary = data or _load()
    candidates = _search(dictionary["tech"], query, ("id", "zh"))
    canonical = TECH_ALIASES.get(query.strip())
    if canonical:
        hits = [x for x in dictionary["tech"] if x["id"] == canonical]
        return hits or candidates
    return candidates


def parse_recipe(text: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
    dictionary = data or _load()
    result, unknown = [], []
    for part in text.split(","):
        token = part.strip()
        if not token:
            continue
        match = re.fullmatch(r"(.+?)\s*:\s*(\d+)", token)
        if not match or int(match.group(2)) <= 0:
            unknown.append({"input": token, "suggestions": []})
            continue
        name, amount = match.group(1).strip(), int(match.group(2))
        found = lookup(name, dictionary)
        if not found or _normalize(name) not in {_normalize(x) for x in [found[0]["zh"], found[0]["en"], found[0]["prefab_id"], *found[0].get("aliases", [])]}:
            unknown.append({"input": name, "suggestions": found[:5]})
            continue
        entry = found[0]
        result.append({"prefab_id": entry["prefab_id"], "amount": amount, "zh": entry["zh"]})
    lua = ", ".join(f"Ingredient({_lua_string(item['prefab_id'])}, {item['amount']})" for item in result)
    return {"ingredients": result, "lua": lua, "unknown": unknown}


def _emit(value: Any, as_json: bool) -> None:
    if as_json:
        print(json.dumps(value, ensure_ascii=False, indent=2))
    elif isinstance(value, dict) and "lua" in value:
        print(value["lua"])
        if value["unknown"]:
            for item in value["unknown"]:
                hints = "、".join(f"{x['zh']}({x['prefab_id']})" for x in item["suggestions"])
                print(f"未知材料：{item['input']}" + (f"；候选：{hints}" if hints else ""), file=sys.stderr)
    else:
        for item in value if isinstance(value, list) else [value]:
            print(json.dumps(item, ensure_ascii=False))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DST 离线中英速查词典与配方转换器")
    sub = parser.add_subparsers(dest="command", required=True)
    p_lookup = sub.add_parser("lookup", help="查询中文/英文物品名")
    p_lookup.add_argument("keyword"); p_lookup.add_argument("--json", action="store_true")
    p_recipe = sub.add_parser("parse-recipe", help="将材料列表转为 Lua Ingredient")
    p_recipe.add_argument("recipe"); p_recipe.add_argument("--json", action="store_true")
    p_tech = sub.add_parser("tech", help="查询科技解锁条件")
    p_tech.add_argument("keyword"); p_tech.add_argument("--json", action="store_true")
    p_rebuild = sub.add_parser("rebuild", help="从本机 scripts.zip 更新 JSON 词典")
    p_rebuild.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "rebuild":
            data = build_dictionary()
            DICT_PATH.parent.mkdir(parents=True, exist_ok=True)
            DICT_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            _emit({"path": str(DICT_PATH), "entries": len(data["entries"]), "tech": len(data["tech"]), "filters": len(data["crafting_filters"])}, args.json)
            return 0
        data = _load()
        if args.command == "lookup":
            found = lookup(args.keyword, data)
            _emit(found, args.json)
            return 0 if found else 1
        if args.command == "tech":
            found = lookup_tech(args.keyword, data)
            _emit(found, args.json)
            return 0 if found else 1
        value = parse_recipe(args.recipe, data)
        _emit(value, args.json)
        return 1 if value["unknown"] else 0
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
