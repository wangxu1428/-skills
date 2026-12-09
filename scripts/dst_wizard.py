#!/usr/bin/env python3
"""Zero-code Chinese interactive wizard for creating and installing DST Mods.

Uses Python 3 standard library only. Guides non-programmers through numbered
Chinese choices, calls ``dst_scaffold.py`` and ``dst_lint.py --strict``, and
provides clear in-game activation instructions. Supports ``--answers-json`` for
deterministic non-interactive automation and testing.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import Any, Callable, Sequence


TEMPLATE_MENU: tuple[tuple[str, str], ...] = (
    ("tweak", "调整原版数值/机制（如长矛伤害倍率、工具耐久、材料堆叠上限、玩家移速）"),
    ("weapon", "原创武器（近战 / 远程 / 位面伤害武器，可设定伤害与耐久）"),
    ("armor", "原创护甲（头部头盔或身体护甲，可设定减伤比例与耐久）"),
    ("food", "原创料理（烹饪锅食谱与回血/饱食/精神数值）"),
    ("structure", "原创建筑（可放置的储物箱子或科技制作站）"),
    ("buff", "原创药水与增益 Buff（使用后获得限时加速或回复效果）"),
    ("follower", "原创随从伙伴（忠诚跟随主人并协助战斗的伙伴）"),
    ("character", "原创人物模板（自定义三维属性、初始物品与双语台词，需后续补立绘）"),
)

INGREDIENT_MENU: tuple[tuple[str, str], ...] = (
    ("twigs", "树枝 (twigs)"),
    ("flint", "燧石 (flint)"),
    ("cutgrass", "草 (cutgrass)"),
    ("log", "木头 (log)"),
    ("boards", "木板 (boards)"),
    ("rocks", "石头 (rocks)"),
    ("cutstone", "石砖 (cutstone)"),
    ("goldnugget", "金块 (goldnugget)"),
    ("silk", "蜘蛛丝 (silk)"),
    ("pigskin", "猪皮 (pigskin)"),
    ("nightmarefuel", "噩梦燃料 (nightmarefuel)"),
    ("rope", "草绳 (rope)"),
    ("papyrus", "莎草纸 (papyrus)"),
)

TECH_MENU: tuple[tuple[str, str], ...] = (
    ("NONE", "徒手制作（无需科技台）"),
    ("SCIENCE_ONE", "一本科技（科学机器）"),
    ("SCIENCE_TWO", "二本科技（炼金引擎）"),
    ("MAGIC_TWO", "魔法一本（灵子分解器）"),
)

TWEAK_TARGETS_MENU: tuple[tuple[str, str, str], ...] = (
    ("spear", "长矛 (spear)", "damage_multiplier"),
    ("axe", "斧头 (axe)", "infinite_durability"),
    ("footballhat", "橄榄球头盔 (footballhat)", "infinite_durability"),
    ("cutgrass", "草堆叠上限 (cutgrass)", "max_stack_size"),
    ("player", "玩家基础移速 (player)", "player_speed_multiplier"),
)

CROCKPOT_TAG_MENU: tuple[tuple[str, str], ...] = (
    ("meat", "肉度 (meat)"),
    ("veggie", "菜度 (veggie)"),
    ("sweetener", "甜味剂 (sweetener)"),
    ("fruit", "水果 (fruit)"),
    ("egg", "蛋度 (egg)"),
)

MOD_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,47}$")


class WizardBackStep(Exception):
    """Raised when user inputs '0' to go back to the previous wizard step."""


class WizardCancelled(Exception):
    """Raised when user cancels the wizard cleanly."""


def _scripts_dir() -> Path:
    return Path(__file__).resolve().parent


def _import_sibling(name: str) -> Any:
    path = _scripts_dir() / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load sibling module {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _slugify_mod_id(name_en: str, template: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", name_en.lower()).strip("_")
    if not slug or not slug[0].isalpha():
        slug = f"mymod_{template}"
    return slug[:40]


def _ask_line(prompt: str, *, default: str | None = None, allow_back: bool = True) -> str:
    suffix = f" [默认: {default}]" if default is not None else ""
    hint = "（输入 0 返回上一步）" if allow_back else ""
    try:
        raw = input(f"{prompt}{suffix}{hint}: ").strip()
    except (EOFError, KeyboardInterrupt) as exc:
        raise WizardCancelled("用户取消了向导。") from exc
    if allow_back and raw == "0":
        raise WizardBackStep()
    if not raw and default is not None:
        return default
    return raw


def _ask_choice(
    title: str,
    options: Sequence[tuple[str, str]],
    *,
    default_idx: int = 1,
    allow_back: bool = True,
) -> str:
    print(f"\n=== {title} ===")
    for idx, (key, label) in enumerate(options, start=1):
        print(f"  [{idx}] {label}")
    while True:
        raw = _ask_line(f"请选择编号 1-{len(options)}", default=str(default_idx), allow_back=allow_back)
        if raw.isdigit():
            pos = int(raw)
            if 1 <= pos <= len(options):
                return options[pos - 1][0]
        print(f"输入无效，请输入 1 到 {len(options)} 之间的数字。")


def _ask_number(
    prompt: str,
    *,
    default: float,
    min_val: float,
    max_val: float,
    integer_only: bool = False,
    unit: str = "",
) -> int | float:
    unit_text = f" {unit}" if unit else ""
    while True:
        raw = _ask_line(
            f"{prompt}（范围 {min_val}~{max_val}{unit_text}）",
            default=str(int(default) if integer_only else default),
            allow_back=True,
        )
        try:
            val = float(raw)
        except ValueError:
            print("请输入合法的数字。")
            continue
        if val < min_val or val > max_val:
            print(f"数值超出范围，请输入 {min_val} 到 {max_val} 之间的数。")
            continue
        return int(round(val)) if integer_only else round(val, 2)


def _interactive_collect() -> tuple[dict[str, Any], dict[str, Any]]:
    state: dict[str, Any] = {}
    print("欢迎使用《饥荒联机版》零基础 Mod 中文向导！按 Ctrl+C 可随时退出。")

    def step_type() -> None:
        state["template"] = _ask_choice("第 1/5 步：你想做什么类型的 Mod？", TEMPLATE_MENU, default_idx=2, allow_back=False)

    def step_name_id() -> None:
        print("\n=== 第 2/5 步：取个名字和英文 ID ===")
        name_zh = _ask_line("中文显示名（例如：星光铁矛）", default="星光示范模组")
        name_en = _ask_line("英文显示名（例如：Starlight Spear）", default=f"Custom {state['template'].title()}")
        suggested = _slugify_mod_id(name_en, state["template"])
        while True:
            mod_id = _ask_line("英文 Mod ID（仅小写字母/数字/下划线，用作文件夹名）", default=suggested)
            if MOD_ID_RE.fullmatch(mod_id):
                break
            print("格式不对！ID 必须以小写字母开头，仅包含小写字母、数字和下划线（长度 2~48）。")
        author = _ask_line("作者名", default="Player")
        state.update({"name_zh": name_zh, "name_en": name_en, "mod_id": mod_id, "author": author})

    def step_core_values() -> None:
        tpl = state["template"]
        print(f"\n=== 第 3/5 步：设置核心数值（{tpl}） ===")
        if tpl == "tweak":
            target_opts = [(k, lbl) for k, lbl, _ in TWEAK_TARGETS_MENU]
            target = _ask_choice("选择要修改的原版目标", target_opts, default_idx=1)
            cap = next(c for k, _, c in TWEAK_TARGETS_MENU if k == target)
            if cap == "damage_multiplier":
                val = _ask_number("伤害倍率", default=1.5, min_val=0.2, max_val=5.0, unit="倍")
                state["options"] = {"target": target, "damage_multiplier": val}
            elif cap == "infinite_durability":
                state["options"] = {"target": target, "infinite_durability": True}
                print(f"已设定：{target} 无限耐久。")
            elif cap == "max_stack_size":
                val = _ask_number("堆叠上限", default=99, min_val=10, max_val=200, integer_only=True, unit="个")
                state["options"] = {"target": target, "max_stack_size": val}
            else:
                val = _ask_number("玩家移速倍率", default=1.25, min_val=0.5, max_val=2.5, unit="倍")
                state["options"] = {"target": target, "player_speed_multiplier": val}
        elif tpl == "weapon":
            kind = _ask_choice(
                "选择武器类型",
                [("melee", "近战武器（长矛骨架）"), ("ranged", "远程吹箭（吹箭骨架）"), ("planar", "位面近战武器")],
                default_idx=1,
            )
            dmg = _ask_number("物理伤害", default=42.5, min_val=10, max_val=300, unit="点")
            uses = _ask_number("武器耐久次数", default=150, min_val=20, max_val=1000, integer_only=True, unit="次")
            opts: dict[str, Any] = {"kind": kind, "damage": dmg, "durability": uses}
            if kind == "ranged":
                opts["projectile_profile"] = "blowdart_pipe"
                state["asset_profile"] = "blowdart_pipe"
            elif kind == "planar":
                opts["planar_damage"] = _ask_number("位面伤害", default=20, min_val=5, max_val=200, unit="点")
                state["asset_profile"] = "spear"
            else:
                state["asset_profile"] = "spear"
            state["options"] = opts
        elif tpl == "armor":
            slot = _ask_choice("选择装备部位", [("head", "头部防具（橄榄球头盔骨架）"), ("body", "身体护甲（木甲骨架）")], default_idx=1)
            absorb = _ask_number("物理减伤比例", default=0.8, min_val=0.1, max_val=0.95, unit="(0.8=80%)")
            dur = _ask_number("护甲耐久值", default=450, min_val=100, max_val=3000, integer_only=True, unit="点")
            state["asset_profile"] = "footballhat" if slot == "head" else "armorwood"
            state["options"] = {"slot": slot, "absorb_percent": absorb, "durability": dur}
        elif tpl == "food":
            hp = _ask_number("回复生命值", default=20, min_val=-20, max_val=150, unit="点")
            hunger = _ask_number("回复饱食度", default=62.5, min_val=5, max_val=150, unit="点")
            sanity = _ask_number("回复精神值", default=15, min_val=-20, max_val=100, unit="点")
            tag = _ask_choice("选择烹饪锅主原料分类", CROCKPOT_TAG_MENU, default_idx=1)
            state["options"] = {
                "health": hp,
                "hunger": hunger,
                "sanity": sanity,
                "cook_time": 1.0,
                "priority": 5,
                "perish_days": 10,
                "foodtype": "GOODIES",
                "crockpot_ingredients": [{"tag": tag, "min": 1}],
            }
        elif tpl == "structure":
            kind = _ask_choice(
                "选择建筑功能",
                [("container", "储物箱子（自定义格数）"), ("workstation", "科技制作站（科学机器）"), ("container_workstation", "箱子 + 科技站二合一")],
                default_idx=1,
            )
            opts = {"kind": kind}
            if kind in ("container", "container_workstation"):
                slot_choice = _ask_choice(
                    "选择箱子格子数量",
                    [("3", "3 格"), ("6", "6 格"), ("9", "9 格 (标准 3x3)"), ("12", "12 格")],
                    default_idx=3,
                )
                opts["slots"] = int(slot_choice)
                state["asset_profile"] = "treasurechest"
            else:
                state["asset_profile"] = "researchlab"
            if kind in ("workstation", "container_workstation"):
                opts["tech_tier"] = "SCIENCEMACHINE"
            state["options"] = opts
        elif tpl == "buff":
            dur = _ask_number("Buff 持续时间", default=60, min_val=10, max_val=300, unit="秒")
            spd = _ask_number("移速加成倍率", default=1.25, min_val=0.8, max_val=2.0, unit="倍")
            regen = _ask_number("每秒回血量（0 表示不回血）", default=1, min_val=0, max_val=15, unit="点/秒")
            mods: dict[str, Any] = {"walkspeed": spd}
            if regen > 0:
                mods["health_regen"] = regen
            state["options"] = {"trigger": "on_use", "duration": dur, "modifiers": mods}
        elif tpl == "follower":
            hp = _ask_number("随从最大血量", default=350, min_val=100, max_val=2000, unit="点")
            dmg = _ask_number("随从基础攻击力", default=25, min_val=5, max_val=150, unit="点")
            beh = _ask_choice(
                "选择随从行为模式",
                [("defend_owner", "护主模式（协助攻击主人目标）"), ("follow_only", "纯跟随卖萌（不主动开怪）")],
                default_idx=1,
            )
            state["options"] = {"health": hp, "damage": dmg, "follow_distance": 8, "behavior": beh}
        elif tpl == "character":
            gender = _ask_choice(
                "选择角色性别代词",
                [("NEUTRAL", "中性 (NEUTRAL)"), ("FEMALE", "女性 (FEMALE)"), ("MALE", "男性 (MALE)"), ("ROBOT", "机械 (ROBOT)")],
                default_idx=1,
            )
            hp = _ask_number("最大生命值", default=150, min_val=60, max_val=400, unit="点")
            hunger = _ask_number("最大饱食度", default=150, min_val=60, max_val=400, unit="点")
            sanity = _ask_number("最大精神值", default=200, min_val=60, max_val=400, unit="点")
            state["options"] = {
                "gender": gender,
                "base_character": "wilson",
                "health": hp,
                "hunger": hunger,
                "sanity": sanity,
                "starting_items": ["torch", "axe"],
            }

    def step_recipe() -> None:
        tpl = state["template"]
        if tpl in ("tweak", "food", "character"):
            state.pop("recipe", None)
            return
        print("\n=== 第 4/5 步：设置制作配方 ===")
        tech = _ask_choice("选择解锁所需科技站", TECH_MENU, default_idx=2)
        item1 = _ask_choice("选择第 1 种合成材料", INGREDIENT_MENU, default_idx=1)
        count1 = _ask_number("需要数量", default=2, min_val=1, max_val=20, integer_only=True, unit="个")
        ings = [{"item": item1, "count": count1}]
        add_second = _ask_choice("是否添加第 2 种合成材料？", [("yes", "是，再加一种材料"), ("no", "否，一种材料就够了")], default_idx=1)
        if add_second == "yes":
            item2 = _ask_choice("选择第 2 种合成材料", INGREDIENT_MENU, default_idx=2)
            count2 = _ask_number("第 2 种材料数量", default=2, min_val=1, max_val=20, integer_only=True, unit="个")
            ings.append({"item": item2, "count": count2})
        state["recipe"] = {"tech": tech, "ingredients": ings}

    def step_install() -> None:
        print("\n=== 第 5/5 步：保存与安装方式 ===")
        dst_locator = _import_sibling("dst_locator")
        detected_home = dst_locator.locate_game_home(None)
        if state["template"] == "character":
            print("提示：原创人物模板需要补充选人立绘后才可进游戏，向导将先为你保存到输出目录。")
            state["install_choice"] = "save_only"
            state["game_home"] = None
            return

        if detected_home is not None:
            print(f"已检测到本机《饥荒联机版》mods 目录：{detected_home / 'mods'}")
        else:
            print("未自动检测到本机游戏安装目录。")

        choice = _ask_choice(
            "请选择输出方式",
            [("save_only", "仅保存到本地输出目录 (generated_mods/<mod_id>)"), ("install", "生成并安装到本机游戏 mods 目录")],
            default_idx=1 if detected_home is None else 2,
        )
        state["install_choice"] = choice
        if choice == "install":
            if detected_home is not None:
                state["game_home"] = str(detected_home)
            else:
                manual_path = _ask_line("请粘贴你的《饥荒联机版》安装根目录（包含 data/ 和 bin64/ 或 bin/）")
                state["game_home"] = manual_path
            target = Path(state["game_home"]) / "mods" / state["mod_id"]
            if target.exists():
                ow = _ask_choice(
                    f"目标目录已存在 ({target})，是否覆盖？",
                    [("abort", "不覆盖，改为保存到本地目录"), ("force", "确认覆盖该 Mod 目录")],
                    default_idx=1,
                )
                if ow == "force":
                    state["force"] = True
                else:
                    state["install_choice"] = "save_only"
                    state["force"] = False

    steps: list[Callable[[], None]] = [step_type, step_name_id, step_core_values, step_recipe, step_install]
    idx = 0
    while idx < len(steps):
        try:
            steps[idx]()
            idx += 1
        except WizardBackStep:
            if idx > 0:
                idx -= 1
                print("已返回上一步。")

    print("\n=== 生成前确认 ===")
    print(f"  类型: {state['template']} | 名称: {state['name_zh']} ({state['name_en']})")
    print(f"  Mod ID: {state['mod_id']} | 作者: {state['author']}")
    print(f"  安装模式: {'直接安装到游戏 mods' if state.get('install_choice') == 'install' else '仅保存到输出目录'}")
    confirm = _ask_choice("确认开始生成并通过静态验血吗？", [("go", "确认生成"), ("cancel", "取消退出")], default_idx=1, allow_back=True)
    if confirm != "go":
        raise WizardCancelled("用户取消了生成。")

    spec: dict[str, Any] = {
        "schema_version": 1,
        "template": state["template"],
        "mod_id": state["mod_id"],
        "name": {"en": state["name_en"], "zh": state["name_zh"]},
        "author": state["author"],
        "options": state["options"],
    }
    if state.get("asset_profile"):
        spec["asset_profile"] = state["asset_profile"]
    if state.get("recipe"):
        spec["recipe"] = state["recipe"]

    opts = {
        "install": state.get("install_choice") == "install",
        "force": bool(state.get("force", False)),
        "game_home": state.get("game_home"),
    }
    return spec, opts


def _answers_to_spec(answers: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Convert structured answers JSON into canonical scaffold spec + execution flags."""
    if "spec" in answers and isinstance(answers["spec"], dict):
        spec = answers["spec"]
    else:
        template = answers.get("template")
        mod_id = answers.get("mod_id")
        name_zh = answers.get("name_zh") or (answers.get("name") or {}).get("zh")
        name_en = answers.get("name_en") or (answers.get("name") or {}).get("en") or f"Custom {template}"
        if not mod_id and isinstance(name_en, str) and isinstance(template, str):
            mod_id = _slugify_mod_id(name_en, template)
        spec = {
            "schema_version": 1,
            "template": template,
            "mod_id": mod_id,
            "name": {"en": name_en, "zh": name_zh},
            "author": answers.get("author", "Player"),
            "options": answers.get("options", {}),
        }
        if answers.get("asset_profile"):
            spec["asset_profile"] = answers["asset_profile"]
        if answers.get("recipe") is not None:
            spec["recipe"] = answers["recipe"]
        if answers.get("description") is not None:
            spec["description"] = answers["description"]

    exec_opts = {
        "install": bool(answers.get("install", False)),
        "force": bool(answers.get("force", False)),
        "game_home": answers.get("game_home"),
        "out_dir": answers.get("out_dir"),
    }
    return spec, exec_opts


def _run_scaffold_subprocess(
    spec: dict[str, Any],
    out_dir: Path,
    *,
    install: bool,
    force: bool,
    game_home: str | None,
) -> tuple[int, dict[str, Any]]:
    scaffold_script = _scripts_dir() / "dst_scaffold.py"
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", encoding="utf-8", delete=False) as tmp:
        json.dump(spec, tmp, ensure_ascii=False, indent=2)
        spec_tmp_path = Path(tmp.name)

    try:
        cmd = [
            sys.executable,
            str(scaffold_script),
            "--spec",
            str(spec_tmp_path),
            "--out",
            str(out_dir),
            "--lint",
            "--json",
        ]
        if install:
            cmd.append("--install")
        if force:
            cmd.append("--force")
        if game_home:
            cmd.extend(["--game-home", game_home])

        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
        try:
            payload = json.loads(proc.stdout) if proc.stdout.strip() else {"ok": False, "error": proc.stderr.strip()}
        except json.JSONDecodeError:
            payload = {"ok": False, "error": proc.stdout.strip() or proc.stderr.strip() or "Invalid JSON from dst_scaffold.py"}
        return proc.returncode, payload
    finally:
        spec_tmp_path.unlink(missing_ok=True)


def _print_zh_report(payload: dict[str, Any]) -> None:
    if not payload.get("ok"):
        print("\n[生成/检查失败]")
        print(f"原因: {payload.get('error', '未知错误')}")
        lint = payload.get("lint")
        if isinstance(lint, dict) and lint.get("issues"):
            for issue in lint["issues"][:10]:
                print(f"  - [{issue['severity']}] {issue['file']}:{issue['line']} {issue['code']}: {issue['message']}")
        return

    lint = payload.get("lint") or {}
    counts = lint.get("counts") or {}
    print("\n==========================================")
    print("恭喜！你的 DST Mod 已生成并通过静态验血！")
    print("==========================================")
    print(f"  Mod ID   : {payload.get('mod_id')}")
    print(f"  模板类型 : {payload.get('template')}")
    print(f"  输出目录 : {payload.get('out_dir')}")
    if payload.get("installed_to"):
        print(f"  安装目录 : {payload['installed_to']}")
    print(
        f"  静态验血 : PASS (Error={counts.get('error', 0)}, Warning={counts.get('warning', 0)}, "
        f"语法引擎={lint.get('syntax_backend', 'unknown')})"
    )
    if not lint.get("scripts_zip"):
        print("  提示     : 未检测到本机 scripts.zip，跳过原版组件方法核对。")

    print("\n【进游戏启用指引】")
    if not payload.get("installed_to"):
        print(f"  1. 把整个文件夹 `{payload.get('out_dir')}` 复制到游戏安装目录下的 `mods/` 文件夹中（注意不要套娃多一层目录）。")
        print("  2. 启动《饥荒联机版》，在主菜单打开【模组 (Mods)】页面。")
    else:
        print("  1. 启动《饥荒联机版》，在主菜单打开【模组 (Mods)】页面。")
    print(f"  3. 找到 `{payload.get('mod_id')}` 并勾选启用（创建世界时也要在【模组】标签页勾选）。")
    if payload.get("template") != "tweak":
        print("  4. 联机提示：本 Mod 设为 `all_clients_require_mod = true`，和好友联机时需把同一份文件夹发给所有好友！")
    else:
        print("  4. 联机提示：本调整类 Mod 设为服务端生效，房主启用即可。")


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Zero-code Chinese interactive wizard for Don't Starve Together Mods."
    )
    parser.add_argument("--answers-json", dest="answers_json", help="Non-interactive JSON answers file for automation.")
    parser.add_argument("--out", "--output", dest="out_dir", help="Override output directory.")
    parser.add_argument("--install", action="store_true", help="Install validated mod into DST mods directory.")
    parser.add_argument("--force", action="store_true", help="Allow overwriting existing mod directory during --install.")
    parser.add_argument("--game-home", dest="game_home", help="Explicit DST installation root directory.")
    parser.add_argument("--json", action="store_true", help="Emit structured JSON output only.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(argv)

    try:
        if args.answers_json:
            ans_path = Path(args.answers_json)
            raw_answers = json.loads(ans_path.read_text(encoding="utf-8-sig"))
            if not isinstance(raw_answers, dict):
                raise ValueError("--answers-json must contain a JSON object.")
            spec, exec_opts = _answers_to_spec(raw_answers)
        else:
            spec, exec_opts = _interactive_collect()
    except WizardCancelled as exc:
        if args.json:
            print(json.dumps({"ok": False, "cancelled": True, "error": str(exc)}, ensure_ascii=False))
        else:
            print(str(exc))
        return 1
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        else:
            print(f"输入读取失败: {exc}", file=sys.stderr)
        return 2

    install = args.install or bool(exec_opts.get("install"))
    force = args.force or bool(exec_opts.get("force"))
    game_home = args.game_home or exec_opts.get("game_home")
    raw_out = args.out_dir or exec_opts.get("out_dir")
    mod_id_str = str(spec.get("mod_id") or "custom_mod")
    out_dir = Path(raw_out) if raw_out else (Path.cwd() / "generated_mods" / mod_id_str)

    code, payload = _run_scaffold_subprocess(
        spec,
        out_dir,
        install=install,
        force=force,
        game_home=game_home,
    )

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        _print_zh_report(payload)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
