# Playbook 06 — 制作限时 Buff 技能（Timed Buff & Skill）

- **适用范围**：基于 `debuffable` 的限时增益/减益 Buff（如加速、增伤、减伤、回血/回 san），通过白名单触发方式激活并支持刷新与安全清理。
- **停止线**：若触发条件不在模板支持枚举内，或需要新增自定义客户端按键 RPC / 复杂技能 StateGraph，停止并查阅 `skills/dst-gameplay-survival/SKILL.md` 与 `skills/dst-networking-shards/SKILL.md`。

---

## 第 1 步：填空表（先向用户收齐）

| 槽位 | 类型 | 约束 / 示例 | 填入值 |
|---|---|---|---|
| `mod_id` | `IDENTIFIER` | 小写字母/数字/下划线，如 `mymod_haste_buff` | `[待填]` |
| `name.zh` / `name.en` | `STRING` | 中英文 Buff/技能名称（非空） | `[待填]` |
| `trigger` | `ENUM` | 仅选模板支持的触发方式（如食用道具/攻击触发等白名单枚举） | `[待填]` |
| `duration` | `NUMBER` | 持续秒数，正数且在模板上限内（如 `60`） | `[待填]` |
| `modifiers` | `OBJECT` | 属性倍率/周期效果（如移速倍率、攻击倍率） | `[待填]` |
| `refresh_rule` | `ENUM` | 重复施加规则：刷新计时（默认）或忽略 | `[待填]` |

---

## 第 2 步：查图谱 + 生成骨架

1. 核对 `debuffable`、`debuff` 及目标修改组件方法：
   ```bash
   python scripts/dst_graph.py component debuffable --json
   python scripts/dst_graph.py component debuff --json
   python scripts/dst_graph.py search "AddDebuff" --json
   ```
2. 准备 `spec.json`（字段以 `dst_scaffold.py --list-templates` 与模板 Schema 为准）：
   ```json
   {
     "schema_version": 1,
     "template": "buff",
     "mod_id": "mymod_haste_buff",
     "name": { "en": "Swift Wind Buff", "zh": "疾风增益" },
     "author": "Player",
     "options": {
       "duration": 60,
       "trigger": "on_eat",
       "modifiers": {
         "speed_multiplier": 1.25
       }
     }
   }
   ```
3. 生成骨架：
   ```bash
   python scripts/dst_scaffold.py --spec spec.json --template buff --out <MOD_DIR> --json
   ```

---

## 第 3 步：只改 `TODO_EDIT_HERE` 槽位

- 仅修改 `TODO_EDIT_HERE` 标注的持续时间、倍率数值、Mod 专属 `source` key 与文本描述。
- **高频避坑**：
  - 所有 `SetModifier`（如移速、伤害、减伤）必须传入**Mod 专属 source key**，并在 `OnDetached` 中按相同 key 调用 `RemoveModifier`。
  - 重复触发时在 `OnExtended` 中重置 `timer`（不要叠出多个同名孤儿定时任务）；若使用周期任务，必须在 `OnDetached` 取消任务。
  - 禁止在客户端直接调用 `AddDebuff` 或改写 `target.components.*`。

---

## 第 4 步：闭环验收（最多修 3 轮）

1. 静态检查（必跑）：
   ```bash
   python scripts/dst_lint.py <MOD_DIR> --strict --json
   ```
2. 有专服时补跑 `python scripts/dst_test_runner.py <MOD_DIR> --json`，如实回报 `PASS`/`FAIL`/`UNKNOWN`。
