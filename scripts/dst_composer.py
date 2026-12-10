#!/usr/bin/env python3
"""Discover and compose modular Don't Starve Together mod bricks."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable, Sequence

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_BRICKS_DIR = ROOT / "bricks"
REQUIRED_FIELDS = ("schema_version", "id", "domain", "side", "title_zh", "title_en", "summary_zh", "summary_en", "requires", "conflicts", "keywords", "vanilla_apis", "modinfo_flags", "modinfo_options", "files", "modmain_snippet", "worldgen_snippet", "assets", "prefab_files")
VANILLA_APIS = ("AddAction", "AddComponentAction", "AddModRPCHandler", "AddClientModRPCHandler", "AddShardModRPCHandler", "AddClassPostConstruct", "AddComponentPostInit", "AddPrefabPostInit", "AddTile", "RegisterTileRange", "AddLevelPreInitAny", "AddRecipe2", "AddCookerRecipe", "AddUserCommand", "AddBrainPostInit", "AddStategraphPostInit", "CreateSkillTreeFor", "AddMinimapAtlas", "TheInput:AddKeyDownHandler", "SetPersistentString", "containers.params", "AddModCharacter", "RegisterInventoryItemAtlas")


class BrickError(ValueError):
    """Invalid brick catalog or unsafe composition request."""


def _validate_brick(data: Any, file_path: Path) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise BrickError(f"{file_path}: brick must be a JSON object")
    missing = [key for key in REQUIRED_FIELDS if key not in data]
    if missing:
        raise BrickError(f"{file_path}: missing required fields: {', '.join(missing)}")
    if data["schema_version"] != 1:
        raise BrickError(f"{file_path}: unsupported schema_version {data['schema_version']!r}")
    if not isinstance(data["id"], str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", data["id"]):
        raise BrickError(f"{file_path}: invalid brick id")
    for key in ("requires", "conflicts", "keywords", "vanilla_apis", "modinfo_options", "files", "assets", "prefab_files"):
        if not isinstance(data[key], list):
            raise BrickError(f"{file_path}: {key} must be a list")
    for key in ("domain", "side", "title_zh", "title_en", "summary_zh", "summary_en"):
        if not isinstance(data[key], str):
            raise BrickError(f"{file_path}: {key} must be a string")
    for key in ("requires", "conflicts", "keywords", "vanilla_apis", "prefab_files"):
        if any(not isinstance(value, str) for value in data[key]):
            raise BrickError(f"{file_path}: {key} entries must be strings")
    if not isinstance(data["modinfo_flags"], dict):
        raise BrickError(f"{file_path}: modinfo_flags must be an object")
    for item in data["files"]:
        if not isinstance(item, dict) or not isinstance(item.get("src", item.get("source")), str) or not isinstance(item.get("dest", item.get("target")), str):
            raise BrickError(f"{file_path}: each files entry must contain string src/source and dest/target")
    for item in data["assets"]:
        if not isinstance(item, (str, dict)):
            raise BrickError(f"{file_path}: assets entries must be strings or objects")
    for item in data["modinfo_options"]:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            raise BrickError(f"{file_path}: each modinfo option must contain a string name")
    for key in ("modmain_snippet", "worldgen_snippet"):
        if data[key] is not None and not isinstance(data[key], str):
            raise BrickError(f"{file_path}: {key} must be a string or null")
    return data


def load_bricks(bricks_dir: str | Path = DEFAULT_BRICKS_DIR) -> list[dict[str, Any]]:
    """Load and validate all brick.json files, in stable domain/id order."""
    base = Path(bricks_dir)
    if not base.is_dir():
        return []
    bricks, seen = [], set()
    for path in sorted(base.glob("*/brick.json")):
        try:
            brick = _validate_brick(json.loads(path.read_text(encoding="utf-8")), path)
        except (OSError, json.JSONDecodeError) as exc:
            raise BrickError(f"{path}: unable to read brick JSON: {exc}") from exc
        if brick["id"] in seen:
            raise BrickError(f"{path}: duplicate brick id {brick['id']}")
        seen.add(brick["id"])
        brick["_root"] = str(path.parent)
        bricks.append(brick)
    return sorted(bricks, key=lambda item: (str(item["domain"]), str(item["id"])))


def _resolve(brick_ids: Iterable[str], bricks: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    by_id = {b["id"]: b for b in bricks}
    ordered, visiting, done = [], [], set()
    def visit(brick_id: str) -> None:
        if brick_id in done: return
        if brick_id not in by_id: raise BrickError(f"Unknown brick: {brick_id}")
        if brick_id in visiting: raise BrickError("Dependency cycle: " + " -> ".join([*visiting, brick_id]))
        visiting.append(brick_id)
        for dep in by_id[brick_id].get("requires", []): visit(dep)
        visiting.pop(); done.add(brick_id); ordered.append(by_id[brick_id])
    for brick_id in brick_ids: visit(brick_id)
    chosen = set(done)
    for brick in ordered:
        clashes = chosen.intersection(brick.get("conflicts", [])); clashes.discard(brick["id"])
        if clashes: raise BrickError(f"Conflict: {brick['id']} conflicts with {', '.join(sorted(clashes))}")
    return ordered


def _base_template(bricks: Sequence[dict[str, Any]], prompt: str = "") -> str:
    text = (prompt + " " + " ".join(str(b.get(k, "")) for b in bricks for k in ("id", "domain", "title_en", "summary_en"))).lower()
    domains = {str(b.get("domain", "")).lower() for b in bricks}
    if any(word in text for word in ("native", "dll", "proxy", "egl", "dinput8", "240fps")) or "native" in domains:
        return "native_hybrid"
    if any(word in text for word in ("weapon", "spear", "sword", "武器")): return "weapon"
    if any(word in text for word in ("station", "box", "container", "structure", "building", "工作台", "制作站", "容器", "箱", "盒", "建筑")): return "structure"
    if any(word in text for word in ("buff", "增益", "药水", "倒计时")): return "buff"
    if any(word in text for word in ("boss", "rpc", "worldgen", "turf", "multiplayer")): return "native_hybrid"
    if domains and domains <= {"client_ui", "client_hud", "hud"}: return "client_hud"
    if any(word in text for word in ("tweak", "balance", "数值", "调整")): return "tweak"
    return "tweak"


ZH_BRICK_KEYWORDS: dict[str, tuple[str, ...]] = {
    "hud_widget": ("小地图", "角标", "面板", "悬浮", "右上角", "左上角", "界面", "hud"),
    "hotkey_guard": ("快捷键", "热键", "按键", "防误触", "聊天框", "开关"),
    "draggable_persist": ("拖拽", "拖动", "位置记忆", "记忆位置", "持久化", "拖放"),
    "camera_smooth": ("平滑镜头", "镜头", "阻尼", "丝滑", "视角", "240"),
    "container_ui": ("容器", "箱子", "背包", "格子", "槽位", "储物"),
    "replica_netvar": ("联机同步", "同步变量", "状态同步", "数值同步", "netvar"),
    "mod_rpc": ("rpc", "网络通信", "客户端请求", "发包", "远程调用"),
    "shard_sync": ("洞穴", "分片", "跨世界", "地表洞穴", "多层世界"),
    "user_command": ("斜杠命令", "聊天指令", "命令", "指令", "控制台"),
    "action_sg_predict": ("自定义动作", "动作", "状态机", "预测", "右键交互", "施法"),
    "boss_brain_sg": ("boss", "首领", "怪物", "生物ai", "行为树"),
    "skilltree": ("技能树", "天赋树", "天赋", "洞察"),
    "worldgen_tile": ("地皮", "地形", "世界生成", "生态群系", "小地图纹理"),
    "bilingual_config": ("双语", "中英文", "多语言", "汉化", "配置项"),
    "save_migration": ("存档", "读档", "存档迁移", "旧档兼容"),
    "modicon_preview": ("图标", "预览图", "modicon", "贴图", "封面"),
    "workshop_publish": ("创意工坊", "工坊", "发布", "上传", "steam"),
    "native_dinput8_proxy": ("dinput8", "原生代理", "dll代理", "原生插件"),
    "native_egl_pacer": ("解锁帧率", "稳帧", "帧率上限", "vsync", "高刷", "240fps", "144hz"),
    "native_safe_deploy": ("安全部署", "备份还原", "一键回滚", "bin64"),
    "hook_chain": ("钩子链", "函数钩子", "挂钩", "保留原函数", "防覆盖", "兼容其他模组"),
    "custom_recipe_station": ("制作站", "工作台", "科技站", "制作分类", "配方分类", "专属配方"),
    "buff_hud_sync": ("增益", "减益", "buff", "状态栏", "倒计时", "效果同步"),
    "equip_slot_box": ("装备栏", "额外装备栏", "勋章", "勋章盒", "徽章", "徽章盒", "护符栏", "饰品栏"),
    "farming_cooking": ("料理", "烹饪锅", "食谱", "作物", "种植", "农场"),
}


def plan_bricks(prompt: str, bricks: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Rank bricks against a bilingual idea, resolve dependencies and report conflicts."""
    query, ranked = prompt.casefold(), []
    for brick in bricks:
        fields = (
            [brick.get(k, "") for k in ("id", "title_zh", "title_en", "summary_zh", "summary_en")]
            + list(brick.get("keywords", []))
            + list(ZH_BRICK_KEYWORDS.get(str(brick.get("id", "")), ()))
        )
        score = 0
        for value in fields:
            phrase = str(value).casefold().strip()
            if phrase and phrase in query: score += max(2, len(phrase.split()))
            elif phrase and re.search(r"[a-z0-9_]+", phrase): score += sum(1 for token in re.findall(r"[a-z0-9_]+", phrase) if len(token) > 2 and token in query)
        if score: ranked.append((score, brick))
    ranked.sort(key=lambda pair: (-pair[0], str(pair[1]["domain"]), str(pair[1]["id"])))
    conflicts = []
    try: resolved = _resolve([b["id"] for _, b in ranked], bricks)
    except BrickError as exc: resolved, conflicts = [], [{"error": str(exc)}]
    ids = [b["id"] for b in resolved]
    template = _base_template(resolved or [b for _, b in ranked], prompt)
    command = (
        f"dst.py create --template {template} --mod-id my_mod --out ./build/my_mod && "
        + "dst.py add ./build/my_mod " + " ".join(ids)
    ) if ids else f"dst.py create --template {template} --mod-id my_mod --out ./build/my_mod"
    return {"ok": not conflicts, "prompt": prompt, "brick_ids": ids, "bricks": ids, "conflicts": conflicts,
            "base_template": template, "recommended_template": template, "command": command,
            "scores": [{"id": b["id"], "score": score} for score, b in ranked]}


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle: handle.write(text.replace("\r\n", "\n").replace("\r", "\n"))
        os.replace(tmp_name, path)
    except Exception:
        try: os.unlink(tmp_name)
        except OSError: pass
        raise


def _substitute(value: str, mod_id: str, brick_id: str) -> str:
    return value.replace("{{mod_id}}", mod_id).replace("{{MOD_ID_UPPER}}", mod_id.upper()).replace("{{brick_id}}", brick_id)


def _lua(value: Any) -> str:
    if value is True: return "true"
    if value is False: return "false"
    if value is None: return "nil"
    if isinstance(value, (int, float)): return str(value)
    if isinstance(value, str): return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'
    if isinstance(value, list): return "{ " + ", ".join(_lua(item) for item in value) + " }"
    if isinstance(value, dict): return "{ " + ", ".join((f"{k} = {_lua(v)}" if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", str(k)) else f"[{_lua(str(k))}] = {_lua(v)}") for k, v in value.items()) + " }"
    raise BrickError(f"Unsupported Lua option value: {type(value).__name__}")


def _marked(text: str, marker: str, body: str) -> str:
    begin, end = f"-- [[{marker}:BEGIN]]", f"-- [[{marker}:END]]"
    block = f"{begin}\n{body.rstrip()}\n{end}"
    pattern = re.compile(re.escape(begin) + r".*?" + re.escape(end), re.S)
    if pattern.search(text): return pattern.sub(lambda _: block, text, count=1)
    return text.rstrip() + ("\n\n" if text.strip() else "") + block + "\n"


def _insert_table_values(text: str, table: str, values: Sequence[str]) -> str:
    if not values: return text
    match = re.search(rf"\b{re.escape(table)}\s*=\s*(?:{re.escape(table)}\s+or\s+)?\{{", text)
    if not match:
        render = lambda value: value if table == "Assets" and value.startswith("Asset(") else _lua(value)
        return text.rstrip() + f"\n\n{table} = {{\n" + "".join(f"    {render(v)},\n" for v in values) + "}\n"
    start, depth, quote, escaped, pos = match.end(), 1, None, False, match.end()
    while pos < len(text) and depth:
        ch = text[pos]
        if quote:
            if escaped: escaped = False
            elif ch == "\\": escaped = True
            elif ch == quote: quote = None
        elif ch in "'\"": quote = ch
        elif ch == "{": depth += 1
        elif ch == "}": depth -= 1
        pos += 1
    if depth: raise BrickError(f"Malformed {table} table in modmain.lua")
    existing = text[start:pos - 1]
    additions = [v for v in values if not (re.search(re.escape(v), existing) if table == "Assets" and v.startswith("Asset(") else re.search(r"['\"]" + re.escape(v) + r"['\"]", existing))]
    if additions:
        render = lambda value: value if table == "Assets" and value.startswith("Asset(") else _lua(value)
        prefix = text[:pos - 1].rstrip()
        if existing.strip() and not prefix.endswith((",", ";", "{")):
            prefix += ","
        return prefix + "\n" + "".join(f"    {render(v)},\n" for v in additions) + text[pos - 1:]
    return text


def _mod_id_for(mod_dir: Path, explicit: str | None) -> str:
    if explicit: return explicit
    for fname in ("dst_scaffold_manifest.json", "dst_bricks_manifest.json", "content_pack.json"):
        manifest = mod_dir / fname
        if manifest.is_file():
            try:
                data = json.loads(manifest.read_text(encoding="utf-8"))
                candidate = data.get("mod_id") or (data.get("spec") or {}).get("mod_id")
                if candidate: return str(candidate)
            except (OSError, json.JSONDecodeError, AttributeError): pass
    return re.sub(r"[^a-z0-9_]", "_", mod_dir.resolve().name.lower())


def _brick_source(brick: dict[str, Any], relative: str) -> Path:
    root = Path(brick.get("_root", ".")).resolve()
    source = (root / relative).resolve()
    if not source.is_relative_to(root):
        raise BrickError(f"Brick {brick['id']}: source path escapes brick directory")
    if not source.is_file():
        raise BrickError(f"Brick {brick['id']}: source file not found: {relative}")
    return source


def _public_brick(brick: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in brick.items() if not key.startswith("_")}


def _client_only(modinfo: str) -> bool:
    return bool(re.search(r"client_only_mod\s*=\s*true\b", modinfo, re.I))


def _option_marker(info: str, brick_id: str, body: str) -> str:
    match = re.search(r"\bconfiguration_options\s*=\s*\{", info)
    if not match:
        info = info.rstrip() + "\n\nconfiguration_options = {}\n"
        match = re.search(r"\bconfiguration_options\s*=\s*\{", info)
    start, depth, pos, quote, escaped = match.end(), 1, match.end(), None, False
    while pos < len(info) and depth:
        ch = info[pos]
        if quote:
            if escaped: escaped = False
            elif ch == "\\": escaped = True
            elif ch == quote: quote = None
        elif ch in "'\"": quote = ch
        elif ch == "{": depth += 1
        elif ch == "}": depth -= 1
        pos += 1
    if depth:
        raise BrickError("Malformed configuration_options table in modinfo.lua")
    content = info[start:pos - 1]
    begin, end = f"-- [[DST_BRICK_OPT:{brick_id}:BEGIN]]", f"-- [[DST_BRICK_OPT:{brick_id}:END]]"
    block = f"{begin}\n{body.rstrip()}\n{end}"
    pattern = re.compile(re.escape(begin) + r".*?" + re.escape(end), re.S)
    updated = pattern.sub(lambda _: block, content, count=1) if pattern.search(content) else content.rstrip() + "\n" + block + "\n"
    return info[:start] + updated + info[pos - 1:]


def add_bricks(mod_dir: str | Path, brick_ids: Sequence[str], bricks: Sequence[dict[str, Any]] | None = None,
               *, bricks_dir: str | Path = DEFAULT_BRICKS_DIR, mod_id: str | None = None, force: bool = False,
               dry_run: bool = False, lint: bool = False) -> dict[str, Any]:
    """Compose selected bricks into a mod directory; writes are atomic per file."""
    mod_path = Path(mod_dir); catalog = list(bricks) if bricks is not None else load_bricks(bricks_dir)
    selected = _resolve(brick_ids, catalog)
    if not selected: raise BrickError("No bricks selected")
    identifier = _mod_id_for(mod_path, mod_id)
    info_path = mod_path / "modinfo.lua"
    info = info_path.read_text(encoding="utf-8") if info_path.is_file() else ""
    if _client_only(info) and not force and any(b.get("side") in ("server_or_all", "worldgen") or b.get("worldgen_snippet") for b in selected):
        raise BrickError("拒绝注入服务端/全端或世界生成砖块到 client_only_mod=true 模组；请使用 --force。 Refusing server_or_all/worldgen bricks in a client_only_mod=true mod; pass --force.")
    payload = {"ok": True, "mod_dir": str(mod_path), "mod_id": identifier, "installed_bricks": [b["id"] for b in selected], "files_written": [], "dry_run": dry_run}
    if dry_run: return payload
    mod_path.mkdir(parents=True, exist_ok=True)
    main_path, world_path = mod_path / "modmain.lua", mod_path / "modworldgenmain.lua"
    main = main_path.read_text(encoding="utf-8") if main_path.is_file() else ""
    world = world_path.read_text(encoding="utf-8") if world_path.is_file() else ""
    prefab_names, asset_values = [], []
    for brick in selected:
        bid = brick["id"]
        for item in brick.get("files", []):
            source_path = _brick_source(brick, item.get("src", item.get("source")))
            dest_rel = _substitute(item.get("dest", item.get("target")), identifier, bid).replace("\\", "/")
            dest = (mod_path / dest_rel).resolve()
            if not dest.is_relative_to(mod_path.resolve()): raise BrickError(f"Brick {bid}: destination escapes mod directory")
            if dest.name == "publishedfileid.txt" and dest.is_file():
                existing_id = dest.read_text(encoding="utf-8", errors="replace").strip()
                if existing_id and existing_id != "0":
                    continue
            _atomic_write(dest, _substitute(source_path.read_text(encoding="utf-8"), identifier, bid))
            payload["files_written"].append(str(dest))
        if brick.get("modmain_snippet"):
            source = _brick_source(brick, brick["modmain_snippet"]).read_text(encoding="utf-8")
            main = _marked(main, f"DST_BRICK:{bid}", _substitute(source, identifier, bid))
        if brick.get("worldgen_snippet"):
            source = _brick_source(brick, brick["worldgen_snippet"]).read_text(encoding="utf-8")
            world = _marked(world, f"DST_BRICK:{bid}", _substitute(source, identifier, bid))
        prefab_names.extend(str(v) for v in brick.get("prefab_files", []))
        for asset in brick.get("assets", []):
            if isinstance(asset, str): value = asset if asset.startswith("Asset(") else (f'Asset("{asset.split(":", 1)[0]}", "{asset.split(":", 1)[1]}")' if ":" in asset else asset)
            elif isinstance(asset, dict): value = f'Asset({_lua(asset.get("type", ""))}, {_lua(_substitute(str(asset.get("path", "")), identifier, bid))})'
            else: raise BrickError(f"Brick {bid}: malformed asset {asset!r}")
            asset_values.append(value)
    main = _insert_table_values(main, "PrefabFiles", list(dict.fromkeys(prefab_names)))
    main = _insert_table_values(main, "Assets", list(dict.fromkeys(asset_values)))
    _atomic_write(main_path, main + ("\n" if main and not main.endswith("\n") else "")); payload["files_written"].append(str(main_path))
    if world.strip():
        _atomic_write(world_path, world + ("\n" if not world.endswith("\n") else "")); payload["files_written"].append(str(world_path))
    options = [(b, option) for b in selected for option in b.get("modinfo_options", [])]
    if options:
        if not re.search(r"\bconfiguration_options\s*=\s*\{", info): info = info.rstrip() + "\n\nconfiguration_options = {}\n"
        for brick, option in options:
            lines = ["    {", f"        name = {_lua(option['name'])},", f"        label = {_lua(option.get('label_en', ''))},", f"        hover = {_lua(option.get('hover_en', ''))},", f"        options = {_lua(option.get('options', []))},", f"        default = {_lua(option.get('default'))},", "    },"]
            info = _option_marker(info, brick["id"], "\n".join(lines))
        _atomic_write(info_path, info); payload["files_written"].append(str(info_path))
    manifest_path = mod_path / "dst_bricks_manifest.json"
    installed = {}
    if manifest_path.is_file():
        try:
            previous = json.loads(manifest_path.read_text(encoding="utf-8"))
            installed.update(previous.get("bricks", {}))
        except (OSError, json.JSONDecodeError, AttributeError):
            pass
    installed.update({b["id"]: {"domain": b.get("domain"), "side": b.get("side")} for b in selected})
    _atomic_write(manifest_path, json.dumps({"schema_version": 1, "mod_id": identifier, "bricks": installed}, ensure_ascii=False, indent=2) + "\n")
    payload["files_written"].append(str(manifest_path))
    if lint:
        lint_script = Path(__file__).with_name("dst_lint.py")
        if lint_script.is_file():
            import subprocess
            completed = subprocess.run([sys.executable, str(lint_script), str(mod_path), "--strict", "--json"], capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
            try: payload["lint"] = json.loads(completed.stdout)
            except json.JSONDecodeError: payload["lint"] = {"ok": completed.returncode == 0, "returncode": completed.returncode, "stdout": completed.stdout, "stderr": completed.stderr}
        else: payload["lint"] = {"ok": False, "error": "dst_lint.py not found"}
    return payload


def _discover_mods(mods: Sequence[str] | None, mods_root: str | None, game_home: str | None) -> list[Path]:
    if mods:
        candidates = [Path(p).expanduser() for p in mods]
    else:
        root = Path(mods_root).expanduser() if mods_root else (Path(game_home).expanduser() / "mods" if game_home else None)
        if root is None:
            try:
                from dst_locator import locate_game_home
            except ImportError:
                try:
                    from scripts.dst_locator import locate_game_home
                except ImportError:
                    locate_game_home = None
            if locate_game_home is not None:
                found = locate_game_home()
                if found:
                    root = Path(found) / "mods"
        candidates = sorted(root.iterdir()) if root and root.is_dir() else []
    return [p for p in candidates if p.is_dir() and not p.name.startswith((".", "__dst_qa_"))]


def scan_mod_needs(mods_dirs: Sequence[str | Path], bricks: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Count only allowlisted vanilla API identifiers in local Lua files."""
    try: from dst_lint import strip_comments_preserve_lines
    except ImportError:
        try: from scripts.dst_lint import strip_comments_preserve_lines
        except ImportError:
            def strip_comments_preserve_lines(text: str) -> str:
                return re.sub(r"(['\"]).*?\1", "", re.sub(r"--[^\n]*", "", text), flags=re.S)
    seen_by_mod = {}
    for mod_dir in mods_dirs:
        root, found = Path(mod_dir), set()
        if not root.is_dir(): continue
        for lua_path in root.rglob("*.lua"):
            try: source = strip_comments_preserve_lines(lua_path.read_text(encoding="utf-8", errors="replace"))
            except OSError: continue
            for api in VANILLA_APIS:
                pattern = r"(?<![\w.])" + re.escape(api) + r"(?![\w])" if "." in api or ":" in api else r"\b" + re.escape(api) + r"\b"
                if re.search(pattern, source): found.add(api)
        seen_by_mod[root.name] = found
    frequencies = Counter(api for apis in seen_by_mod.values() for api in apis)
    covered_map = defaultdict(list)
    for brick in bricks:
        for api in brick.get("vanilla_apis", []):
            if api in VANILLA_APIS: covered_map[api].append(brick["id"])
    observed = sorted(frequencies)
    return {"scanned_mods": sorted(seen_by_mod), "api_frequency": [{"api": a, "mod_count": frequencies[a]} for a in observed],
            "covered_apis": [{"api": a, "bricks": sorted(covered_map[a])} for a in observed if covered_map[a]],
            "uncovered_apis": [{"api": a, "mod_count": frequencies[a]} for a in observed if not covered_map[a]]}


def main(argv: Sequence[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__); sub = parser.add_subparsers(dest="command", required=True)
    for name in ("list", "plan", "add", "scan-needs"):
        child = sub.add_parser(name); child.add_argument("--bricks-dir", default=str(DEFAULT_BRICKS_DIR)); child.add_argument("--json", action="store_true")
    sub.choices["list"].add_argument("--domain"); sub.choices["plan"].add_argument("prompt")
    ap = sub.choices["add"]; ap.add_argument("mod_dir"); ap.add_argument("brick_ids", nargs="+"); ap.add_argument("--mod-id"); ap.add_argument("--force", action="store_true"); ap.add_argument("--lint", action="store_true"); ap.add_argument("--dry-run", action="store_true")
    sp = sub.choices["scan-needs"]; sp.add_argument("--mods", nargs="+"); sp.add_argument("--mods-root"); sp.add_argument("--game-home")
    args = parser.parse_args(argv)
    try:
        bricks = load_bricks(args.bricks_dir)
        if args.command == "list": payload = {"ok": True, "bricks": [_public_brick(b) for b in bricks if not args.domain or b["domain"] == args.domain]}
        elif args.command == "plan": payload = plan_bricks(args.prompt, bricks)
        elif args.command == "add": payload = add_bricks(args.mod_dir, args.brick_ids, bricks, mod_id=args.mod_id, force=args.force, lint=args.lint, dry_run=args.dry_run)
        else:
            payload = scan_mod_needs(_discover_mods(args.mods, args.mods_root, args.game_home), bricks); payload["ok"] = True
        print(json.dumps(payload, ensure_ascii=False, indent=2)); return 0 if payload.get("ok", True) else 1
    except (BrickError, OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2)); return 1


if __name__ == "__main__": raise SystemExit(main())
