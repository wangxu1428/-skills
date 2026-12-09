---
name: dst-entity-systems
description: 《饥荒联机版》（DST）Prefab 客主机构造模式、pristine() 边界、Component/Replica 配对设计、事件与任务生命周期清理、以及 OnSave/OnLoad/LoadPostPass 旧档兼容与迁移。用于新建物品/建筑/实体 Prefab、编写自定义组件与 Replica、排查内存泄漏或读档崩服。Use when authoring DST prefabs, components, replicas, task/event cleanup, or OnSave/OnLoadPostPass persistence migration.
---

# DST 实体、组件、生命周期与存档迁移

严格遵守 `SetPristine()` 客主机分界线；用服务器 Component 持有权威状态、Replica 暴露最小只读客户端视图，并以版本化、幂等、可卸载的存档契约保证旧档零崩溃。

## 定位与覆盖子域

- **Prefab 客主机构造**（`dst-prefab-authoring`）：`CreateEntity` → 原生子系统与 `Pristine` 标签/netvar → `SetPristine()` → 非主机早退 → 主机权威装配。
- **Component 与 Replica 配对**（`dst-component-authoring`）：`AddReplicableComponent` 注册顺序、Replica 复用同步、脏事件与服务端领域事件隔离。
- **事件与任务生命周期**（`dst-events-tasks-lifecycle`）：`DoTaskInTime`/`DoPeriodicTask`、`ListenForEvent` 跨实体监听、`OnEntitySleep`/`OnEntityWake` 与 `OnRemoveEntity`/`OnRemoveFromEntity` 清理。
- **持久化与旧档迁移**（`dst-persistence-migration`）：`OnSave`/`OnLoad`/`LoadPostPass`/`LongUpdate`、实体 GUID 引用恢复、`schema_version` 迁移与禁 Mod 安全性。

## 标准工作流

1. **先查同类原版范例**：用 `dst_graph.py prefab <similar_prefab>` 与 `dst_graph.py component <name>` 核对原生子系统顺序及 `standardcomponents.lua` 辅助函数位置。
2. **严格按 7 步顺序编写 Prefab**：
   - `CreateEntity()` → `AddTransform`/`AddAnimState`/`AddSoundEmitter`/`AddNetwork` 与物理/`Make*Pristine` → 初始动画、客户端标签、Prefab 直挂 `net_*` → `inst.entity:SetPristine()` → `if not TheWorld.ismastersim then return inst end` → 主机组件/Brain/SG/存档回调。
3. **拆清 Component 与 Replica 边界**：
   - 在 `modmain.lua` 顶层先调用 `AddReplicableComponent("mymod_xxx")`。
   - `components/mymod_xxx_replica.lua` 仅提供动作发现、UI 与预测所需最小只读接口；服务器 Component 构造时主动向 Replica 同步初值（防移除重加复用旧值）。
4. **收口任务与事件句柄**：
   - 所有跨实体 `ListenForEvent(ev, fn, other)`、定时任务句柄、循环音效与子实体，都在 `OnRemoveFromEntity` / `OnRemoveEntity` 中对称取消与解除。
5. **设计向后兼容的存档 Schema**：
   - `OnSave` 只返回纯数据表（数字/字符串/布尔/普通表）和可选 `refs`；禁止保存 `EntityScript`、函数、任务句柄或循环表。
   - 跨实体引用在 `OnSave` 返回 `refs`，并在 `LoadPostPass(newents, data)` / `inst.OnLoadPostPass(inst, newents, data)` 中按 `newents[guid]` 恢复且容忍缺失。
6. **静态核对方法声明与联机风险**：执行 `dst_lint.py` 验证 Component/Replica 方法对齐、客主机越界访问与空值保护。

## 核心不变量

- **非主机绝不触碰 `inst.components.*`**：所有主机组件装配与访问必须位于 `TheWorld.ismastersim` 分支内。
- **严禁模组自定义组件使用 `add_component_if_missing = true`**：玩家禁用 Mod 后读档会因 `require("components/...")` 缺失直接炸档；应改由 Prefab/PostInit 固定挂载或 Prefab `OnSave`/`OnLoad` 自行判定恢复。
- **不依赖组件间 `OnLoad` 顺序**：`SetPersistData` 用 `pairs` 遍历组件数据，跨组件/跨实体依赖统一推迟到 `LoadPostPass`。
- **脏事件与领域事件分离**：netvar 的 `dirty` 事件只用于客户端复制刷新，服务器领域通知使用独立事件名，避免双端 `data` 契约冲突。
- **`OnSave` 返回 `nil` 或空表时 `OnLoad` 不会被调用**：所有字段默认值必须在构造函数内初始化完整。

## 推荐引擎命令

```bash
# 核对原版 Prefab 装配、standardcomponents 与 entityscript 持久化顺序
python <PLUGIN_DIR>/scripts/dst_graph.py prefab axe
python <PLUGIN_DIR>/scripts/dst_graph.py component perishable
python <PLUGIN_DIR>/scripts/dst_graph.py show scripts/standardcomponents.lua --start 1 --end 120

# 校验 Component/Replica 方法声明与客主机边界
python <PLUGIN_DIR>/scripts/dst_lint.py <MOD_DIR> --json

# 无头专服实测 Prefab 生成、存档与重载
python <PLUGIN_DIR>/scripts/dst_test_runner.py <MOD_DIR> --json
```

## 按需参考路径

- Prefab 装配顺序、`standardcomponents.lua` 分类、生命周期与持久化/迁移完整契约：[references/prefab-component-persistence.md](references/prefab-component-persistence.md)
- 服务器 Component 标准模板：[assets/component-template.lua](assets/component-template.lua)
- 配对 Replica 标准模板：[assets/replica-template.lua](assets/replica-template.lua)
