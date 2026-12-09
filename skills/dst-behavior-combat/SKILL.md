---
name: dst-behavior-combat
description: 《饥荒联机版》（DST）Action 与 ComponentAction 管道、SGwilson/SGwilson_client 预测同步、可安全中断 StateGraph、BT 行为树（Brain）、武器弹道护甲与位面攻防、以及完整生物/Boss 跨系统编排。用于新增交互动作、编写自定义技能状态机、设计生物 AI、制作武器投射物或编排多阶段 Boss。Use when authoring DST actions, stategraphs, brains, combat/weapons/projectiles, or multi-phase bosses.
---

# DST 动作、状态机、AI 行为树、战斗弹道与 Boss 编排

清晰拆分「意图（Brain）→ 交互入口（Action）→ 时序表演（StateGraph）→ 权威结算（Component）」四层职责，严防客主机预测错乱、状态中断卡死、双重命中与 Boss 阶段重入。

## 定位与覆盖子域

- **Action 完整管道**（`dst-action-authoring`）：`AddAction`、6 类 `AddComponentAction` 收集签名、Replica 驱动客户端候选、`BufferedAction` 校验。
- **StateGraph 状态机**（`dst-stategraph-authoring`）：`SGwilson` / `SGwilson_client` 预测配对、可安全中断与 `onexit` 对称清理、玩家碰撞安全恢复、`CommonHandlers.OnKnockback` 击退接入。
- **Brain 行为树**（`dst-brain-authoring`）：`PriorityNode`/`SequenceNode`/`WhileNode` 优先级编排、有限半径低开销感知、自定义 `BehaviourNode`。
- **战斗、武器与弹道**（`dst-combat-weapons-projectiles`）：`combat`/`weapon`/`armor`/`planardamage`/`planardefense`、`projectile`/`complexprojectile`、范围伤害与击退事件。
- **生物与 Boss 跨系统编排**（`dst-creature-boss-authoring`）：遭遇规格、多阶段幂等转换、召唤物/场地/回滚与卸载清理。

## 标准工作流

1. **先画职责表，拒绝单文件大杂烩**：
   - Component 管持久数值、冷却、阶段、伤害与掉落；
   - Brain 只选下一步意图，不直接结算伤害；
   - Action 定义交互语义与客户端候选收集；
   - StateGraph 只负责短期可中断的动画、时间线帧事件与临时 `statemem`。
2. **构建自定义玩家 Action 必须三端对齐**：
   - `AddAction`（大写带前缀 ID）→ `AddComponentAction`（客户端仅查 Replica/Tag，绝不读 `inst.components`）→ 同时注册 `wilson` 与 `wilson_client` 的 `ActionHandler` 及同名/同 tags 预测状态。
3. **编写可安全中断的 StateGraph**：
   - 任何在 `onenter` 修改的移动、物理碰撞、无敌、缩放/颜色、循环音效或控制锁，必须在 `onexit` 无条件对称恢复（绝不假设只有 `animover` 才退出）。
   - 玩家状态取消角色碰撞一律直接用 `Physics:ClearCollidesWith/CollidesWith`，严禁调用 `ToggleOffCharacterCollisions`。
   - 新建生物 SG 接入 `CommonHandlers.OnKnockback()` 与 `CommonStates.AddKnockbackStates(...)`。
4. **编排低开销 Brain 与权威战斗/弹道**：
   - 搜索函数限半径与必须/排除标签，给 `PriorityNode` 与节点设合理睡眠周期。
   - 投射物在命中、落空、跨平台与被移除的所有出口都清理任务、拖尾与碰撞状态；范围伤害排除施法者、盟友与无效实体。
5. **Boss 阶段幂等与异常路径闭环**：确保血量阈值触发不因多段伤害或回滚重复刷怪/发奖励；处理玩家全灭、脱战、实体休眠与重载恢复。

## 核心不变量

- **客户端绝不决定命中、伤害、消耗或掉落**：`ComponentAction` 收集阶段零副作用，客户端预测状态只播动画与预览。
- **不在 `modmain.lua` 提前 `require("stategraphs/SGwilson")`**：SG 合并只在首次 `require` 时执行一次，提前加载会让后续 Mod 的 `AddStategraph*` 失效。
- **独立 SG 必须通过第 5 参数 `actionhandlers` 响应动作**：严禁伪造 `EventHandler("doaction", ...)`，`PushBufferedAction` 不会触发该事件。
- **`ontimeout` 对应 `sg:SetTimeout(t)`**：到期调用状态的 `ontimeout` 回调，不会发送 `"timeout"` 事件。
- **严禁覆盖原版同名 State/EventHandler**：新增状态与事件一律加 Mod 前缀；改原版状态优先在 `AddStategraphPostInit` 中无损包装。

## 推荐引擎命令

```bash
# 查原版 Action / SG / Brain / Combat / Projectile 范例
python <PLUGIN_DIR>/scripts/dst_graph.py show scripts/componentactions.lua --start 1 --end 100
python <PLUGIN_DIR>/scripts/dst_graph.py event knockback
python <PLUGIN_DIR>/scripts/dst_graph.py component complexprojectile
python <PLUGIN_DIR>/scripts/dst_graph.py prefab dragonfly

# 静态审计客主机越界与方法声明
python <PLUGIN_DIR>/scripts/dst_lint.py <MOD_DIR> --json

# 无头专服加载与回归实测
python <PLUGIN_DIR>/scripts/dst_test_runner.py <MOD_DIR> --json
```

## 按需参考路径

- Action 收集签名、SG 预测/碰撞/击退契约、Brain 节点选型与战斗/Boss 编排详解：[references/action-sg-brain-combat.md](references/action-sg-brain-combat.md)
- Action + ComponentAction + 双端 ActionHandler 模板（`modimport` 加载）：[assets/action-template.lua](assets/action-template.lua)
- 标准优先级 Brain 行为树模板：[assets/brain-template.lua](assets/brain-template.lua)
