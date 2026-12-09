---
name: dst-networking-shards
description: 《饥荒联机版》（DST）网络同步、net_* 类型边界、Replica 复制钩子、三类 ModRPC 安全校验（Client/Server/Shard）、以及地表与洞穴分片数据同步和玩家迁移契约。用于排查联机不同步、RPC 失灵、GUID 错乱、高延迟预测冲突或洞穴往返数据丢失。Use when implementing DST netvars, ModRPCs, client-server replication, or Master/Caves shard synchronization and migration.
---

# DST 网络同步、三类 RPC 与洞穴分片契约

所有权威状态归属服务器，所有网络边界视为不可信输入；将地表与洞穴视作彼此独立的服务器与 `TheWorld`，仅通过确定性 netvar、受校验 RPC 与持久数据交换状态。

## 定位与覆盖子域

- **网络变量与三类 ModRPC**（`dst-networking-rpc`）：`net_*` 位宽与声明顺序、Replica 与 `OnEntityReplicated`、`AddModRPCHandler` / `AddClientModRPCHandler` / `AddShardModRPCHandler` 安全校验、实体参数传递与限流。
- **洞穴分片与世界迁移**（`dst-shards-caves-portals`）：Master/Caves 独立进程模型、分片仲裁权、门户/玩家/宠物迁移与防刷物幂等设计。

## 标准工作流

1. **按场景选最小同步原语**：
   - 仅主机内部状态 → 普通 Component 字段
   - 客户端持续读取的小状态 → `net_*` 或 `Replica + net_*`
   - 一次性瞬时信号（不需要补发给中途加入客户端）→ `net_event`
   - 客户端请求主机操作 → `SendModRPCToServer`
   - 主机定向/广播通知客户端 → `SendModRPCToClient`
   - 跨地表/洞穴通信 → `SendModRPCToShard`
2. **锁定双端一致的声明与注册**：
   - Prefab 直挂 `net_*` 必须在 `SetPristine()` 之前双端同序同类型同名称声明。
   - 三类 `Add*ModRPCHandler` 必须在 `modmain.lua` 顶层双端/全分片统一注册；发送统一使用 `GetModRPC` / `GetClientModRPC` / `GetShardModRPC`。
3. **建立服务端 RPC 零信任校验**：对收到的 `player`、目标实体、`IsValid()`、距离、所有权、权限、冷却、数值范围与字符串长度逐项重验，防止伪造包、过期包或延迟补偿导致的越权/双重执行。
4. **划清分片权威与冲突策略**：明确每份跨分片状态的拥有分片（通常由 Master 仲裁世界唯一状态）、同步方向与分片离线/重启后的收敛策略。
5. **用远端客户端与双分片矩阵验证**：覆盖主机、远端客户端、中途加入（Join-in-progress）、高延迟预测、地表↔洞穴往返与回滚场景。

## 核心不变量

- **严禁跨网络传递 `entity.GUID` 并在对端 `Ents[guid]` 查找**：必须直接传递 `Entity` 对象由引擎序列化层映射；且勿在 `SpawnPrefab` 同帧发送依赖该新实体的 Client RPC（可能先于实体复制到达）。
- **严禁把 `net_event` 当持久状态用**：中途加入或断线重连客户端收不到历史 `net_event`。
- **严禁高频 RPC 传输连续状态**：服务端 RPC 队列受 `RPC_QUEUE_RATE_LIMIT` 限流（每逻辑 tick 基础 20 + 每注册 mod RPC 加 5），超限直接丢弃。
- **严禁让两个分片同时对同一世界唯一状态做最终仲裁**：不同分片不共享 Lua 表、GUID 或任务句柄，迁移离开前保存纯数据，到达后重建实体引用。
- **预测动作与非预测动作必须汇合到同一服务端动作入口**：避免高延迟下客户端 `preview_cb` 触发距离校验失败而空播动画。

## 推荐引擎命令

```bash
# 查原版 netvar 类型、RPC 队列与分片通信源码契约
python <PLUGIN_DIR>/scripts/dst_graph.py show scripts/netvars.lua --start 1 --end 140
python <PLUGIN_DIR>/scripts/dst_graph.py search "AddShardModRPCHandler"
python <PLUGIN_DIR>/scripts/dst_graph.py component shard_clock

# 静态审计客主机越界、netvar 与 RPC 风险
python <PLUGIN_DIR>/scripts/dst_lint.py <MOD_DIR> --json

# 无头专服加载验证
python <PLUGIN_DIR>/scripts/dst_test_runner.py <MOD_DIR> --json
```

## 按需参考路径

- `net_*` 全类型表、三类 RPC 签名与零信任校验清单、延迟补偿汇合与分片迁移协议：[references/netvars-rpc-shards.md](references/netvars-rpc-shards.md)
