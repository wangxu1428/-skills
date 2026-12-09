# Playbook 02 — 制作自定义武器（Custom Weapon）

- **适用范围**：新增近战、远程或位面伤害武器，带耐久、配方与基础复用外观。
- **停止线**：若需自定义全新攻击动画 StateGraph、复杂多段连招或自定义投射物渲染，停止并说明“需要扩展骨架”，按需查阅 `skills/dst-behavior-combat/SKILL.md`。

---

## 第 1 步：填空表（先向用户收齐）

| 槽位 | 类型 | 约束 / 示例 | 填入值 |
|---|---|---|---|
| `mod_id` | `IDENTIFIER` | 小写字母/数字/下划线，如 `mymod_iron_spear` | `[待填]` |
| `name.zh` / `name.en` | `STRING` | 中英文武器名称（非空） | `[待填]` |
| `asset_profile` | `ENUM` | 白名单基础外观，如 `spear`、`hambat` | `[待填]` |
| `kind` | `ENUM` | `melee` / `ranged` / `planar` | `[待填]` |
| `damage` | `NUMBER` | 物理伤害，正数（如 `42.5`） | `[待填]` |
| `durability` | `NUMBER` | 耐久次数，正整数（如 `200`） | `[待填]` |
| `planar_damage` | `NUMBER` | 仅 `kind=planar` 时必填，正数 | `[待填]` |
| `recipe.tech` | `ENUM` | 如 `NONE`、`SCIENCE_ONE`、`SCIENCE_TWO`、`MAGIC_TWO` | `[待填]` |
| `recipe.ingredients` | `ARRAY` | 原版材料列表，如 `twigs x2, flint x2` | `[待填]` |

---

## 第 2 步：查图谱 + 生成骨架

1. 核对武器组件与同类原版武器：
   ```bash
   python scripts/dst_graph.py component weapon --json
   python scripts/dst_graph.py prefab spear --json
   ```
2. 准备 `spec.json`：
   ```json
   {
     "schema_version": 1,
     "template": "weapon",
     "mod_id": "mymod_iron_spear",
     "name": { "en": "Iron Spear", "zh": "铁矛" },
     "author": "Player",
     "asset_profile": "spear",
     "options": {
       "kind": "melee",
       "damage": 45,
       "durability": 200
     },
     "recipe": {
       "tech": "SCIENCE_ONE",
       "ingredients": [
         { "item": "twigs", "count": 2 },
         { "item": "flint", "count": 2 }
       ]
     }
   }
   ```
3. 生成骨架：
   ```bash
   python scripts/dst_scaffold.py --spec spec.json --template weapon --out <MOD_DIR> --json
   ```

---

## 第 3 步：只改 `TODO_EDIT_HERE` 槽位

- 仅修改 `TODO_EDIT_HERE` 标注的伤害、耐久、攻击距离、配方材料与中英文描述。
- **必须保持**：
  - `inst.entity:SetPristine()` 之后才执行 `if not TheWorld.ismastersim then return inst end`，再挂 `weapon`、`finiteuses`、`equippable`、`planardamage`。
  - 配方用 `AddRecipe2` 放在 `modmain.lua` 顶层（双端执行，禁止包在 `ismastersim` 内）。
  - 禁止用旧 `AddRecipe` / `AddRecipeTab`，禁止引用付费官方皮肤 Build。

---

## 第 4 步：闭环验收（最多修 3 轮）

1. 静态检查（必跑）：
   ```bash
   python scripts/dst_lint.py <MOD_DIR> --strict --json
   ```
2. 若替换了自定义图标/动画贴图，补跑资产审计：
   ```bash
   python scripts/dst_asset_audit.py <MOD_DIR> --json
   ```
3. 本机有专服时补跑：
   ```bash
   python scripts/dst_test_runner.py <MOD_DIR> --json
   ```
4. 严格按真实运行结果回报 `PASS` / `FAIL` / `UNKNOWN`。
