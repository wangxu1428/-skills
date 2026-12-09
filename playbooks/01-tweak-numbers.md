# Playbook 01 — 修改原版数值（Tweak Numbers）

- **适用范围**：修改原版武器/工具伤害倍率、无限耐久、物品堆叠上限、玩家移速倍率等纯数值调优。
- **停止线**：若需求涉及全新机制、改写 StateGraph 或修改非白名单对象，停止并说明“超出数值调优剧本范围”。

---

## 第 1 步：填空表（先向用户收齐）

| 槽位 | 类型 | 约束 / 示例 | 填入值 |
|---|---|---|---|
| `mod_id` | `IDENTIFIER` | 小写字母/数字/下划线，如 `mymod_tweak_spear` | `[待填]` |
| `name.zh` / `name.en` | `STRING` | 中英文 Mod 名（非空） | `[待填]` |
| `target` | `ENUM` | 白名单原版 Prefab ID（如 `spear`、`hambat`、`axe`） | `[待填]` |
| `damage_multiplier` | `NUMBER` | 可选，建议 `0.1`–`10.0` | `[待填]` |
| `infinite_durability` | `ENUM` | 可选，`true` / `false` | `[待填]` |
| `max_stack_size` | `NUMBER` | 可选，正整数（如 `40`、`99`） | `[待填]` |
| `player_speed_multiplier` | `NUMBER` | 可选，建议 `0.5`–`3.0` | `[待填]` |

---

## 第 2 步：查图谱 + 生成骨架

1. 核对目标 Prefab 与组件是否支持该属性：
   ```bash
   python scripts/dst_graph.py prefab <target> --json
   python scripts/dst_graph.py component finiteuses --json
   ```
2. 将第 1 步填空写入 `spec.json`（仅保留需要的 `options` 字段）：
   ```json
   {
     "schema_version": 1,
     "template": "tweak",
     "mod_id": "mymod_tweak_spear",
     "name": { "en": "Stronger Spear", "zh": "强力长矛" },
     "author": "Player",
     "options": {
       "target": "spear",
       "damage_multiplier": 1.5,
       "infinite_durability": true
     }
   }
   ```
3. 生成确定性骨架（新手也可用 `python scripts/dst_wizard.py`）：
   ```bash
   python scripts/dst_scaffold.py --spec spec.json --template tweak --out <MOD_DIR> --json
   ```

---

## 第 3 步：只改 `TODO_EDIT_HERE` 槽位

- 仅修改 `modinfo.lua` 配置选项与 `modmain.lua` 中带 `TODO_EDIT_HERE` 标记的数值倍率/开关。
- **严禁**：在 `AddPrefabPostInit` 中跳过 `if not GLOBAL.TheWorld.ismastersim then return end` 直接改主机组件（如 `inst.components.weapon` / `finiteuses`）；堆叠上限需注意双端显示同步。
- **严禁**：直接修改游戏目录或 `scripts.zip`；不得覆写原版实体已有的 `OnSave`/`OnLoad`。

---

## 第 4 步：闭环验收（最多修 3 轮）

1. 跑静态与联机检查：
   ```bash
   python scripts/dst_lint.py <MOD_DIR> --strict --json
   ```
2. 若有本地专服，补跑无头加载测试：
   ```bash
   python scripts/dst_test_runner.py <MOD_DIR> --json
   ```
3. 如报错则读首条根因 → 仅改槽位 → 重跑 lint；3 轮未通过即停止并报告 `FAIL` / `UNKNOWN`。
