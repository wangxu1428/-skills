# Playbook 03 — 制作烹饪锅料理（Custom Food）

- **适用范围**：新增烹饪锅料理（含三维属性、保质期、烹饪时间、优先级、食材条件、锅内显示资源与图集）。
- **停止线**：若需编写带副作用的食材测试函数、复杂自定义烹饪锅或特殊吃后全屏特效，停止并查阅 `skills/dst-gameplay-survival/SKILL.md`。

---

## 第 1 步：填空表（先向用户收齐）

| 槽位 | 类型 | 约束 / 示例 | 填入值 |
|---|---|---|---|
| `mod_id` | `IDENTIFIER` | 小写字母/数字/下划线，如 `mymod_honey_soup` | `[待填]` |
| `name.zh` / `name.en` | `STRING` | 中英文料理名（非空） | `[待填]` |
| `asset_profile` | `ENUM` | 白名单料理基础外观，如 `meatballs` | `[待填]` |
| `health` / `hunger` / `sanity` | `NUMBER` | 生命/饱食/精神回复值（可负，合理范围） | `[待填]` |
| `cook_time` | `NUMBER` | 烹饪倍率，正数（`1` ≈ 20 秒） | `[待填]` |
| `priority` | `NUMBER` | 配方优先级整数（如 `1`、`10`、`20`） | `[待填]` |
| `crockpot_ingredients` | `ARRAY` | 食材标签与最少数量，如 `meat >= 1` | `[待填]` |

---

## 第 2 步：查图谱 + 生成骨架

1. 核对锅料理注册 API 与原版料理字段：
   ```bash
   python scripts/dst_graph.py search "AddCookerRecipe" --json
   python scripts/dst_graph.py prefab preparedfoods --json
   ```
2. 准备 `spec.json`：
   ```json
   {
     "schema_version": 1,
     "template": "food",
     "mod_id": "mymod_honey_soup",
     "name": { "en": "Honey Soup", "zh": "蜂蜜浓汤" },
     "author": "Player",
     "asset_profile": "meatballs",
     "options": {
       "health": 20,
       "hunger": 62.5,
       "sanity": 5,
       "cook_time": 1,
       "priority": 10,
       "crockpot_ingredients": [
         { "tag": "meat", "min": 1 },
         { "tag": "sweetener", "min": 1 }
       ]
     }
   }
   ```
3. 生成骨架：
   ```bash
   python scripts/dst_scaffold.py --spec spec.json --template food --out <MOD_DIR> --json
   ```

---

## 第 3 步：只改 `TODO_EDIT_HERE` 槽位

- 仅修改 `TODO_EDIT_HERE` 标注的三维数值、保质期、食材判定条件与中英文名。
- **高频避坑**：
  - 锅料理必须用 `AddCookerRecipe("cookpot", def)`（禁止用 `AddRecipe2` 注册锅料理）。
  - `test(cooker, names, tags)` 必须是**纯函数**（无副作用、不读 `ThePlayer`）。
  - 保留骨架生成的 `overridebuild` / `overridesymbolname` 及 `RegisterInventoryItemAtlas`，防止锅内变白块或隐形。
  - 若需支持便携锅，仅在允许槽位追加 `"portablecookpot"`。

---

## 第 4 步：闭环验收（最多修 3 轮）

1. 静态检查（必跑）：
   ```bash
   python scripts/dst_lint.py <MOD_DIR> --strict --json
   ```
2. 若使用了自定义料理贴图/图集，必跑资产审计：
   ```bash
   python scripts/dst_asset_audit.py <MOD_DIR> --json
   ```
3. 有专服时补跑 `python scripts/dst_test_runner.py <MOD_DIR> --json`，如实回报 `PASS`/`FAIL`/`UNKNOWN`。
