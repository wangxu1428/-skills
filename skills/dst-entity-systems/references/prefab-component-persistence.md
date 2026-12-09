# DST Prefab、Component/Replica、生命周期与持久化契约

---

## 1. Prefab 构造 7 步法与 `standardcomponents.lua` 落位

| 步骤 | 执行端 | 内容 |
| :--- | :--- | :--- |
| 1 | 双端 | `local inst = CreateEntity()` |
| 2 | 双端 | 原生子系统：`AddTransform`、`AddAnimState`、`AddSoundEmitter`、`AddMiniMapEntity`、`AddNetwork` 及物理（`MakeInventoryPhysics`、`MakeCharacterPhysics`、`MakeObstaclePhysics` 等） |
| 3 | 双端 | 初始 `AnimState`、客户端所需标签、`Make*Pristine`（如 `MakeInventoryFloatable`、`MakeSnowCoveredPristine`）、Prefab 直接挂载的 `net_*` 及其客户端 `dirty` 监听 |
| 4 | 双端 | `inst.entity:SetPristine()` |
| 5 | 仅客户端 | 客户端专属初始化（如挂载 `inst.OnEntityReplicated`），随后 `if not TheWorld.ismastersim then return inst end` |
| 6 | 仅主机 | 普通 Component（可复制组件会由 `AddComponent` 自动触发 `ReplicateComponent`）、`Make*Burnable`/`MakeHauntable*`、`SetStateGraph`、`SetBrain`、`inst.OnSave`/`OnLoad`/`OnLoadPostPass`/`OnLongUpdate` |
| 7 | 主机 | `return inst` |

> **关键区分**：
> - `inst._foo = net_*` 直接挂在 Prefab 上时，**必须**写在 `SetPristine()` 之前，保证双端声明顺序一致。
> - `Replica` 内部创建的 `net_*` 由 `ReplicateComponent`（服务端 `AddComponent` 时）和 `ReplicateEntity`（客户端反序列化 `_<cmp>` 标签后）管理，**不要**在 Prefab 公共段重复声明，也**不要**手动移除引擎自动添加的 `_<cmp>` / `__<cmp>` 标签。

---

## 2. Component 与 Replica 协作细节

1. **顶层注册**：`AddReplicableComponent("mymod_state")` 必须在 `modmain.lua` 顶层、任何相关实体实例化之前调用。
2. **复用陷阱**：移除服务器组件后，底层 Replica 实例会被保留并在下次 `AddComponent` 时复用。因此服务器 Component 构造函数内必须把默认状态主动写回 `inst.replica.<name>`，不能指望 Replica 构造函数再次运行。
3. **只读客户端视图**：Replica 的 setter 必须包裹 `if TheWorld.ismastersim then ... end`，客户端只调用 getter。
4. **避免滥用 `OnUpdate`**：能用事件或低频 `DoPeriodicTask` 表达的逻辑绝不挂 `StartUpdatingComponent`；若实体休眠可暂停，则在 `OnEntitySleep` 暂停、`OnEntityWake` 恢复。

---

## 3. 事件与任务生命周期防泄漏规则

| 资源 | 常见泄漏点 | 标准清理位置 |
| :--- | :--- | :--- |
| 自身 `DoTaskInTime` / `DoPeriodicTask` | 状态切换或组件移除后回调仍触发，访问已失效字段 | `OnRemoveFromEntity` / `OnRemoveEntity` 中置 `task:Cancel(); task = nil` |
| 跨实体 `inst:ListenForEvent(ev, fn, target)` | `inst` 或组件被移除时未对 `target` 解绑，长期挂在 `target`（尤其 `TheWorld`）的事件表里 | 保存回调函数引用，在 `OnRemoveFromEntity` 中调用 `self.inst:RemoveEventCallback(ev, self._on_ev, target)` |
| 循环音效 `SoundEmitter:PlaySound(path, "loop_id")` | 实体移除、死亡或进入物品栏后声音残留 | 在 `OnRemoveEntity` / `onputininventory` / `onexit` 调用 `KillSound("loop_id")` |
| 附属视觉子实体（`SetParent` / `Follower`） | 父实体死亡或移除未同步清理 | 设为 `child.persists = false`，在父实体 `OnRemoveEntity` 或组件移除时 `child:Remove()` |

---

## 4. 持久化、引擎调用序与旧档迁移

### 4.1 引擎 `GetPersistData` / `SetPersistData` 精确顺序（`entityscript.lua`）

**保存阶段**：
1. 遍历 `self.components`，调用 `cmp:OnSave()` → 返回 `data, refs`（仅当 `data` 非空表时写入 `savedata[cmpname]`）。
2. 调用 `inst.OnSave(inst, savedata)`，可向 `savedata` 写入字段并返回 `refs`。
3. 若 `savedata` 与 `refs` 均为空，该实体不落盘额外数据。

**加载阶段**：
1. 扫描 `add_component_if_missing` 标记并执行 `AddComponent`。
2. 调用 `inst.OnPreLoad(inst, data, newents)`。
3. 以 `pairs` 无序遍历各组件调用 `cmp:OnLoad(data[cmpname], newents)`。
4. 调用 `inst.OnLoad(inst, data, newents)`。
5. 全部世界实体加载完毕后，依次调用 `cmp:LoadPostPass(newents, data[cmpname])` 与 `inst.OnLoadPostPass(inst, newents, data)`。

### 4.2 跨实体引用保存与恢复范式

```lua
function MyComp:OnSave()
    local data = { schema_version = 1, charge = self.charge }
    local refs = nil
    if self.linked ~= nil and self.linked:IsValid() then
        data.linked_guid = self.linked.GUID
        refs = { self.linked.GUID }
    end
    return data, refs
end

function MyComp:OnLoad(data)
    if data == nil then
        return
    end
    -- 逐步升级旧 schema，保持幂等；对未知更高版本不强行降级覆盖
    local ver = data.schema_version or 0
    if ver < 1 then
        self:SetCharge(data.old_energy or 0)
    else
        self:SetCharge(data.charge or 0)
    end
end

function MyComp:LoadPostPass(newents, data)
    if data ~= nil and data.linked_guid ~= nil then
        local entry = newents[data.linked_guid]
        if entry ~= nil and entry.entity ~= nil and entry.entity:IsValid() then
            self:LinkEntity(entry.entity)
        else
            -- 目标已缺失：执行明确降级而非报错
            self:LinkEntity(nil)
        end
    end
end
```

### 4.3 `LongUpdate` 与回滚安全
- 组件实现 `LongUpdate(dt)`，Prefab 设置 `inst.OnLongUpdate = function(inst, dt) ... end`。
- 对极大 `dt` 做边界夹紧（clamp），明确哪些冷却/腐败/蓄能随离线时间推进，哪些应暂停。
- 避免给模组自定义组件写 `add_component_if_missing = true`，确保玩家移除 Mod 后原存档仍可正常加载。
- 仅世界顶层实体（有 `Transform`、无 `GetParent()`、`IsValid()` 且 `persists ~= false`）会被世界自动保存；库存/容器内物品与子实体由父容器或父实体负责持久化。
