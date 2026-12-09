# Playbook 05 — 制作护甲与穿戴装备（Armor & Equipment）

- **适用范围**：新增头部或身体部位护甲/穿戴装备，含减伤吸收率、耐久、可选位面防御与制作配方。
- **停止线**：若需动态切换全身皮肤、复杂受击反伤 StateGraph 或多人光环同步，停止并查阅 `skills/dst-gameplay-survival/SKILL.md` 与 `skills/dst-networking-shards/SKILL.md`。

---

## 第 1 步：填空表（先向用户收齐）

| 槽位 | 类型 | 约束 / 示例 | 填入值 |
|---|---|---|---|
| `mod_id` | `IDENTIFIER` | 小写字母/数字/下划线，如 `mymod_steel_helm` | `[待填]` |
| `name.zh` / `name.en` | `STRING` | 中英文装备名称（非空） | `[待填]` |
| `asset_profile` | `ENUM` | 白名单基础外观，如 `footballhat` | `[待填]` |
| `slot` | `ENUM` | `head` / `body` | `[待填]` |
| `absorb_percent` | `NUMBER` | 伤害吸收率，区间 `[0, 1]`（如 `0.85`） | `[待填]` |
| `durability` | `NUMBER` | 护甲耐久值，正数（如 `600`） | `[待填]` |
| `planar_defense` | `NUMBER` | 可选，位面防御值（非负数） | `[待填]` |
| `recipe.tech` | `ENUM` | 如 `SCIENCE_ONE`、`SCIENCE_TWO` | `[待填]` |
| `recipe.ingredients` | `ARRAY` | 制作材料列表，如 `pigskin x1, rope x1` | `[待填]` |

---

## 第 2 步：查图谱 + 生成骨架

1. 核对护甲与穿戴组件签名及同类原版装备：
   ```bash
   python scripts/dst_graph.py component armor --json
   python scripts/dst_graph.py component equippable --json
   python scripts/dst_graph.py prefab footballhat --json
   ```
2. 准备 `spec.json`：
   ```json
   {
     "schema_version": 1,
     "template": "armor",
     "mod_id": "mymod_steel_helm",
     "name": { "en": "Steel Helm", "zh": "精钢头盔" },
     "author": "Player",
     "asset_profile": "footballhat",
     "options": {
       "slot": "head",
       "absorb_percent": 0.85,
       "durability": 600
     },
     "recipe": {
       "tech": "SCIENCE_ONE",
       "ingredients": [
         { "item": "pigskin", "count": 1 },
         { "item": "rope", "count": 1 }
       ]
     }
   }
   ```
3. 生成骨架：
   ```bash
   python scripts/dst_scaffold.py --spec spec.json --template armor --out <MOD_DIR> --json
   ```

---

## 第 3 步：只改 `TODO_EDIT_HERE` 槽位

- 仅修改 `TODO_EDIT_HERE` 标注的吸收率、耐久、位面防御、移动速度/防雨/保暖系数与配方材料。
- **高频避坑**：
  - `onequip` 中施加的任何属性倍率、监听事件或定时任务，必须在 `onunequip` 中**对称清理**（使用独立 `source` key），防止脱装备后效果永久残留或泄漏。
  - `armor`、`equippable`、`planardefense` 仅在 `if not TheWorld.ismastersim then return inst end` 之后挂载。
  - 禁止引用官方付费皮肤 Build 或篡改皮肤归属校验。

---

## 第 4 步：闭环验收（最多修 3 轮）

1. 静态检查（必跑）：
   ```bash
   python scripts/dst_lint.py <MOD_DIR> --strict --json
   ```
2. 有自定义装备贴图/动画时跑 `python scripts/dst_asset_audit.py <MOD_DIR> --json`。
3. 有专服时补跑 `python scripts/dst_test_runner.py <MOD_DIR> --json`，如实回报 `PASS`/`FAIL`/`UNKNOWN`。
