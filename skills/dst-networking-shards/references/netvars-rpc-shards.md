# DST 网络变量、三类 ModRPC 与分片迁移深度契约

---

## 1. `net_*` 全类型位宽与行为（`netvars.lua`）

| 类型 | 位宽 / 取值范围 | 说明 |
| :--- | :--- | :--- |
| `net_bool` | 1 bit (`true`/`false`) | 布尔开关 |
| `net_tinybyte` / `net_smallbyte` / `net_byte` | `0..7` / `0..63` / `0..255` | 优先选最小够用位宽，或用 `GetIdealUnsignedNetVarForCount(n)` |
| `net_shortint` / `net_ushortint` | `-32767..32767` / `0..65535` | 16 位有符号/无符号整数 |
| `net_int` / `net_uint` | 32 位有符号 / 无符号整数 | 32 位整数 |
| `net_float` | 32 位浮点 | 连续浮点数值 |
| `net_hash` | 写入字符串或 hash，读取仅返回 hash | 适合只比较不展示的标识符 |
| `net_string` | 变长字符串 | 带宽开销较高，限制长度与更新频次 |
| `net_entity` | 网络实体引用 | 仅指向已网络化实体 |
| `net_bytearray` / `net_smallbytearray` / `net_ushortarray` | 数组（最多 31 元素） | 同步开销大，非必要不用 |
| `net_event(guid, name)` | 基于 `net_bool`，用 `:push()` 触发 | 仅适合瞬时信号，中途加入客户端收不到历史脉冲 |

### 关键同步规则
- 构造签名：`net_xxx(inst.GUID, "modprefix.field", "modprefix_field_dirty")`。
- **双端同序同类型**：任何 Prefab 直挂 `net_*` 必须在 `SetPristine()` 之前以完全相同的顺序、名称和类型声明；否则实体反序列化失败（含 netvar 的 Mod 必须 `all_clients_require_mod = true`）。
- `set(v)` 仅在值变化时同步并在双端触发 dirty；`set_local(v)` 仅改本地且强制下次 `set` 视为 dirty。
- 客户端反序列化完 Replica 后会调用 `inst.OnEntityReplicated(inst)`（在 `SetPristine()` 之后的非主机分支赋值，如 `inst.replica.container:WidgetSetup(...)`）。

---

## 2. 三类 ModRPC 注册、发送与校验

```lua
-- 必须在 modmain.lua 顶层注册，确保主机、客户端与所有分片 ID 一致
AddModRPCHandler("mymod", "interact", function(player, target, amount)
    -- 1. 校验发送者与目标实体
    if player == nil or not player:IsValid() or player:HasTag("playerghost") then
        return
    end
    if type(target) ~= "table" or target.IsValid == nil or not target:IsValid() then
        return
    end
    -- 2. 校验标量范围、距离、所有权、冷却与权限
    if type(amount) ~= "number" or amount ~= amount or amount < 1 or amount > 20 then
        return
    end
    if not player:IsNear(target, 6) then
        return
    end
    -- 3. 执行主机权威逻辑
end)

AddClientModRPCHandler("mymod", "notify", function(target, code)
    if target ~= nil and not target:IsValid() then
        return
    end
    -- 仅更新客户端表现/UI，绝不尝试直接修改主机组件
end)

AddShardModRPCHandler("mymod", "sync_boss", function(shardid, state_str, version)
    local src_id = tostring(shardid) -- 收到的是整数 shardid，按需转字符串
    -- 校验来源分片、单调递增 version 与幂等性
end)

-- 发送统一走 Get*ModRPC（勿用旧版 MOD_RPC 全局表）
SendModRPCToServer(GetModRPC("mymod", "interact"), target, 1)
SendModRPCToClient(GetClientModRPC("mymod", "notify"), userid_or_list_or_nil, target, "ok")
SendModRPCToShard(GetShardModRPC("mymod", "sync_boss"), shardid_or_list_or_nil, "alive", 1)
```

### 常见致命陷阱
1. **禁止传 `entity.GUID` 跨端查 `Ents[guid]`**：主机自测因为客主同进程会偶然成功，远端客户端必然拿错实体或 `nil`。必须直接传 `Entity`。
2. **禁止在 `SpawnPrefab` 同帧发引用该新实体的 Client RPC**：RPC 可能先于实体网络复制到达客户端，导致实体参数为 `nil` 或丢失瞬时 Talker/动画表现。
3. **禁止高频发送 RPC**：服务端队列受 `RPC_QUEUE_RATE_LIMIT` 限制（每逻辑 tick 基础 20 + 每注册 mod RPC 加 5），超限直接丢弃。
4. **延迟补偿（Lag Compensation）与预测动作**：当 `preview_cb` 在客户端进入预测动作时发 RPC，主机权威坐标往往落后一步；切勿让 RPC 处理器直接做严格距离判定并立刻结算，而应统一在主机重建 `BufferedAction` 交给 `locomotor:PushAction`（或复用原版动作 RPC），在主机动作帧执行最终校验与结算。

---

## 3. 地表与洞穴分片（Master / Caves）协作协议

把 Master 与 Caves 当作**完全独立的进程、独立的 Lua 虚拟机与独立的 `TheWorld`**：

1. **所有权与单一仲裁**：
   - 世界唯一状态（全局 Boss 进度、全服事件、唯一神器归属）必须指定**主分片（`TheShard:IsMaster()`）**作为唯一仲裁者，从分片只缓存投影或向主分片发请求。
   - 切勿让两个分片同时对同一唯一资源做最终判定。
2. **Shard RPC 容错设计**：
   - 将 Shard RPC 视为不可靠边界：消息可能延迟、重复、乱序，或对端分片已离线重启。
   - 载荷仅放纯数据（稳定 ID、版本号、数值/字符串），接收端校验 `shardid`、版本单调性与幂等性。
   - 洞穴重启重连时，通过 `master_shardconnected` / `shardconnected` 事件触发一次全量状态对齐，避免永久失步。
3. **玩家、宠物与门户迁移**：
   - 离开分片前在存档/迁移载荷中序列化纯数据状态；到达目标分片生成后重建引用，不跨分片保存任何 `EntityScript`、GUID 或任务句柄。
   - 玩家快速往返、目标分片超时、或世界回滚时，确保奖励/宠物/随从具备唯一幂等标识，防止复制刷物或孤儿残留。
   - 任何从分片离线都不得阻塞主分片的核心更新循环。
