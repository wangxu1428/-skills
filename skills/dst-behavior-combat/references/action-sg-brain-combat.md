# DST Action、StateGraph、Brain、战斗弹道与 Boss 深度契约

---

## 1. Action 与 ComponentAction 管道

### 1.1 六类 `AddComponentAction` 收集签名（`componentactions.lua`）

| 类型 | 回调参数 | 触发时机 |
| :--- | :--- | :--- |
| `SCENE` | `inst, doer, actions, right` | 指向世界中带该组件的实体 |
| `USEITEM` | `inst, doer, target, actions, right` | 手持带该组件的物品指向 `target` |
| `POINT` | `inst, doer, pos, actions, right, target` | 手持物品指向地面坐标 |
| `EQUIPPED` | `inst, doer, target, actions, right` | 装备带该组件的物品指向 `target` |
| `INVENTORY` | `inst, doer, actions, right` | 点击物品栏中带该组件的物品 |
| `ISVALID` | `inst, action, right` | 复核动作当前是否仍有效 |

- **双端执行红线**：收集回调在客户端也会运行，只能读取 `inst.replica.*` 和 `inst:HasTag(...)`，严禁访问 `inst.components.*`，严禁产生任何副作用。
- **服务端组件前提**：客户端能否收集到某组件动作，取决于服务器 `AddComponent` 时同步下来的 action component 列表；组件只在客户端存在不会触发收集。
- **常用 `Action({ ... })` 字段**：`priority`、`rmb`、`distance`、`mindistance`、`instant`、`mount_valid`、`encumbered_valid`、`ghost_valid`、`floating_valid`、`canforce`、`rangecheckfn`、`do_not_locomote`、`silent_fail`。动作文字按目标变化时设 `action.strfn` 并将 `STRINGS.ACTIONS[id]` 定义为子键表。

---

## 2. StateGraph 预测同步、碰撞与击退契约

### 2.1 `AddStategraph*` 合并顺序与防覆盖
`StateGraph` 构造时按 `actionhandlers → events → states → AddStategraphPostInit` 顺序合并模组注册。
- 名称为 `StateGraph("wilson", ...)` 首参（如 `"wilson"`、`"wilson_client"`），**不是**文件名 `"SGwilson"`。
- 预测动作必须在 `wilson` 和 `wilson_client` 两侧成对注册同名状态并保持 `tags` 一致（如 `busy`、`doing`、`predict`），避免客户端进不去状态或被服务器硬拉回。
- 修改原版状态一律在 `AddStategraphPostInit` 中保存旧 `onenter`/`onexit` 并用 `...` 透传，避免整态覆盖破坏其他 Mod。

### 2.2 玩家状态取消碰撞的唯一安全写法
```lua
-- onenter
inst.Physics:ClearCollidesWith(COLLISION.CHARACTERS)

-- onexit（除非链式状态通过 statemem 显式交接碰撞所有权）
inst.Physics:Stop()
inst.Physics:CollidesWith(COLLISION.CHARACTERS)
inst.Physics:Teleport(inst.Transform:GetWorldPosition())
```
> **严禁在玩家 SG 状态里调用 `ToggleOffCharacterCollisions` / `ToggleOnCharacterCollisions`**：它们操纵 `inst.sg.mem.physicstask`，遇死亡或强制切态可能触发对 `nil` 任务调用 `Cancel()` 导致炸服。

### 2.3 生物击退标准接入（`commonstates.lua`）
- 在自建生物 SG 的 `events` 表加入 `CommonHandlers.OnKnockback()`，在 `states` 构建处调用 `CommonStates.AddKnockbackStates(states, timelines, anims, fns, speedmult)`。
- 豁免击退的状态添加 `noknockback` 或 `nointerrupt` state tag；`busy` 中允许被打断的状态添加 `caninterrupt` tag。
- 攻击方发击退统一用 `target:PushEvent("knockback", { knocker = inst, radius = r, strengthmult = 1, forcelanded = false })`（注意玩家 SG 自有 `knockback_high`/`knockback_low` 体系，勿给玩家挂 `CommonHandlers.OnKnockback`）。

---

## 3. Brain 行为树组合与性能守则

- **推荐优先级骨架**：`死亡/禁用` → `恐慌/逃离/自保` → `当前战斗与技能` → `主人/领地/Leash 约束` → `采集/工作/社交` → `Wander / StandStill`。
- **性能底线**：`FindEntity` / `FindEntities` 必须限制半径与 `musttags`/`canttags`；静态 home 位置缓存在组件或 `knownlocations`；给 `PriorityNode` 和 `WhileNode` 设合理检查周期（如 `0.25–1.0s`），不在条件回调内每 tick 分配大表或新闭包。
- **自定义 BehaviourNode**：在 `Visit()` 内设置 `self.status`（`RUNNING`/`SUCCESS`/`FAILED`），按需 `self:Sleep(dt)`；实现 `Reset`/`Stop` 清理任何临时任务或监听。

---

## 4. 战斗、武器、弹道与 Boss 编排

### 4.1 战斗数值与弹道边界
- 伤害管线：`combat` + `weapon` + `armor` + `planardamage` / `planardefense` + `damagetypebonus` / `damagetyperesist`。避免在 `DoAttack`、`GetAttacked` 与手动 `health:DoDelta` 之间意外叠加双重扣血。
- 范围伤害（AOE）：使用有限半径 `TheSim:FindEntities(x, y, z, radius, musttags, canttags, oneoftags)`，严格过滤攻击者自身、同阵营盟友、无 `combat` 或已死亡/不可交互实体。
- 投射物（`projectile` / `complexprojectile`）：明确发射者、目标/落点、平台坐标、最大存活超时与命中/落空/移除回调；每条退出路径都取消定时任务、清理拖尾 FX 并避免重复命中。

### 4.2 多阶段 Boss 架构清单
1. **数据分层**：阶段号、技能冷却、召唤物列表由 `entitytracker` + `timer` + 自定义 Component 管理并持久化；Brain 仅据此挑技能；SG 仅播前摇/判定帧/后摇。
2. **阶段转换幂等**：按单调阶段索引（如 `phase < 2 and health_pct <= 0.6`）推进，防止多段伤害、治疗回血或读档回滚重复生成召唤物与掉落。
3. **场地与召唤物收口**：死亡、脱战重置、实体休眠（`OnEntitySleep`）、世界重载与玩家全灭时，明确清理或归位召唤物与场地危险物，避免孤儿实体永久泄漏。
4. **网络表现最小化**：仅通过少量 `net_*` 或 Replica 同步阶段、怒气/蓄力条与特效触发，音效/震屏/粒子在客户端按可复制状态表现。
