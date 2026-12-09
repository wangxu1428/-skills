# Playbook 04 — 制作箱子与工作台建筑（Structure & Container）

- **适用范围**：新增可部署箱子（容器）、制作站或“容器+工作台”复合建筑，含槽位布局、制作配方、可锤毁与基础外观。
- **停止线**：若需自定义超高格数 UI 皮肤、跨世界/洞穴联动容器或复杂自动化逻辑，停止并查阅 `skills/dst-gameplay-survival/SKILL.md` 与 `skills/dst-networking-shards/SKILL.md`。

---

## 第 1 步：填空表（先向用户收齐）

| 槽位 | 类型 | 约束 / 示例 | 填入值 |
|---|---|---|---|
| `mod_id` | `IDENTIFIER` | 小写字母/数字/下划线，如 `mymod_big_chest` | `[待填]` |
| `name.zh` / `name.en` | `STRING` | 中英文建筑名（非空） | `[待填]` |
| `asset_profile` | `ENUM` | 白名单基础外观，如 `treasurechest` | `[待填]` |
| `kind` | `ENUM` | `container` / `workstation` / `container_workstation` | `[待填]` |
| `slots` | `NUMBER` | 白名单允许的格子数（如 `9`、`12`、`16`） | `[待填]` |
| `recipe.tech` | `ENUM` | 如 `SCIENCE_ONE`、`SCIENCE_TWO` | `[待填]` |
| `recipe.ingredients` | `ARRAY` | 建造材料列表，如 `boards x4, goldnugget x2` | `[待填]` |

---

## 第 2 步：查图谱 + 生成骨架

1. 核对容器组件、Replica 与原版箱子定义：
   ```bash
   python scripts/dst_graph.py component container --json
   python scripts/dst_graph.py prefab treasurechest --json
   ```
2. 准备 `spec.json`：
   ```json
   {
     "schema_version": 1,
     "template": "structure",
     "mod_id": "mymod_big_chest",
     "name": { "en": "Reinforced Chest", "zh": "加固大箱子" },
     "author": "Player",
     "asset_profile": "treasurechest",
     "options": {
       "kind": "container",
       "slots": 12
     },
     "recipe": {
       "tech": "SCIENCE_ONE",
       "ingredients": [
         { "item": "boards", "count": 4 },
         { "item": "goldnugget", "count": 2 }
       ]
     }
   }
   ```
3. 生成骨架：
   ```bash
   python scripts/dst_scaffold.py --spec spec.json --template structure --out <MOD_DIR> --json
   ```

---

## 第 3 步：只改 `TODO_EDIT_HERE` 槽位

- 仅修改 `TODO_EDIT_HERE` 标注的格子数/物品过滤白名单、配方材料、锤毁次数与描述文字。
- **高频避坑**：
  - 容器参数（`containers.params`）与 `AddRecipe2` 必须在**双端顶层**注册；否则客机打开箱子会崩溃或无界面。
  - `MakePlacer` 的 Prefab 名必须与 `AddRecipe2` 的 `placer` 字段严格一致。
  - `inst:AddComponent("container")`、`workable`、`lootdropper` 必须留在 `if not TheWorld.ismastersim then return inst end` 之后。

---

## 第 4 步：闭环验收（最多修 3 轮）

1. 静态检查（必跑）：
   ```bash
   python scripts/dst_lint.py <MOD_DIR> --strict --json
   ```
2. 有自定义贴图时跑 `python scripts/dst_asset_audit.py <MOD_DIR> --json`。
3. 本机有专服时必跑无头加载测试（验证容器与 Placer 注册不崩服）：
   ```bash
   python scripts/dst_test_runner.py <MOD_DIR> --json
   ```
4. 按实际运行结果回报 `PASS` / `FAIL` / `UNKNOWN`。
