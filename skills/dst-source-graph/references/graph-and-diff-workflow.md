# DST 源码图谱考证与跨版本 Diff 深度指南

本文档定义使用 `scripts/dst_locator.py`、`scripts/dst_graph.py` 与 `scripts/dst_snapshot.py` 进行原版源码考证与版本更新影响评估的标准协议。

---

## 1. 游戏路径自动探测优先级（`dst_locator.py`）

严禁在脚本、配置或文档中硬编码个人盘符路径。引擎按以下优先级定位 `scripts.zip` 与专服二进制：

1. 显式命令行参数：`--dst-dir <path>` / `--scripts-zip <path>`
2. 环境变量：`DST_GAME_HOME`（或 `DST_DEDICATED_SERVER_HOME`）
3. 跨平台自动发现：Steam `libraryfolders.vdf`、常见 Steam/WeGame 默认目录、Linux/macOS `~/.local/share/Steam` 等。

若本机未安装 DST 或路径未命中，工具会返回明确错误状态，不得捏造源码行号，应将未验证项标为 `UNKNOWN`。

---

## 2. 高频原版源码锚点地图

使用 `dst_graph.py show <path> --start <L1> --end <L2>` 直达核心契约：

| 主题域 | 原版核心文件（`scripts.zip` 相对路径） | 关注重点 |
| :--- | :--- | :--- |
| Mod 入口与沙箱 | `scripts/mods.lua`、`scripts/modutil.lua`、`scripts/modindex.lua` | `InitializeModInfo` 裸表沙箱、`setfenv`、`PostInit` 合并顺序、RPC 注册表 |
| 实体与生命周期 | `scripts/entityscript.lua`、`scripts/mainfunctions.lua` | `AddComponent`、`ReplicateEntity`、`GetPersistData`、`SetPersistData`、`LoadPostPass` |
| 网络与 RPC | `scripts/netvars.lua`、`scripts/networkclientrpc.lua` | `net_*` 类型边界、`RPC_QUEUE_RATE_LIMIT`、实体参数序列化 |
| 分片与迁移 | `scripts/shardnetworking.lua`、`scripts/shardindex.lua`、`scripts/components/shard_*.lua` | `AddShardModRPCHandler`、地表/洞穴状态同步与玩家迁移 |
| 通用装配与物理 | `scripts/standardcomponents.lua` | `MakeInventoryPhysics`、`Make*Pristine`、`Make*Burnable`、`MakeHauntable*` |
| 玩家公共构造 | `scripts/prefabs/player_common.lua` | `playervision` / `playerlightningtarget` / `playercontroller` 挂载时机 |
| 动作与预测 | `scripts/actions.lua`、`scripts/componentactions.lua`、`scripts/bufferedaction.lua` | `Action` 构造参数、6 类 `ComponentAction` 签名、`preview_cb` |
| 状态机与通用状态 | `scripts/stategraph.lua`、`scripts/stategraphs/commonstates.lua`、`scripts/stategraphs/SGwilson.lua`、`scripts/stategraphs/SGwilson_client.lua` | `AddStategraph*` 合并顺序、`CommonHandlers.OnKnockback`、`caninterrupt`、玩家碰撞恢复 |
| 行为树与战斗 | `scripts/behaviourtree.lua`、`scripts/components/combat.lua`、`scripts/components/health.lua` | `BT` 节点调度、伤害与位面攻防结算、击退冷却 |

---

## 3. 图谱双向溯源范式

### 3.1 核对组件与 Replica 契约
```bash
python <PLUGIN_DIR>/scripts/dst_graph.py component inventoryitem
```
核对以下四要素：
1. 服务端组件方法签名与返回值（防止 Hook 时丢参或丢返回值）。
2. 是否存在同名 `*_replica.lua` 及客户端可安全读取的方法集合。
3. 哪些原版 Prefab 添加了该组件（用于参考标准初始化顺序与依赖标签）。
4. 组件是否在 `OnSave`/`OnLoad`/`LoadPostPass`/`LongUpdate`/`OnRemoveFromEntity` 中维护内部状态。

### 3.2 核对事件契约（防跨端载荷冲突）
```bash
python <PLUGIN_DIR>/scripts/dst_graph.py event attacked
```
核对：
- 发射侧（`PushEvent`）传入的 `data` 表字段与触发端别（仅主机 / 双端 / 仅客户端）。
- 监听侧（`ListenForEvent`、`EventHandler`）对 `data` 的判空与消费逻辑。
- **关键禁忌**：区分 netvar `dirty` 事件与服务端领域事件，严禁同名事件在主客机携带不同 `data` 契约。

### 3.3 考证无 Lua 定义的原生 C++ 引擎接口
对于 `Transform`、`AnimState`、`Physics`、`Network`、`SoundEmitter`、`Light`、`Follower`、`VFXEffect`、`TheSim`、`TheNet`：
1. 用 `dst_graph.py search "AnimState:OverrideSymbol"` 或类似方法名搜索 3–5 个原版调用点。
2. 优先选取同类原版 Prefab（同为手持物/建筑/生物/玩家）核对参数顺序与调用时机（`SetPristine` 之前或之后）。

---

## 4. 跨版本更新影响评估流程（`dst_snapshot.py`）

### 4.1 推荐排查顺序（由底向上）
1. **模组基础设施**：`mods.lua`、`modutil.lua`、`modindex.lua`、`mainfunctions.lua`
2. **实体与持久层**：`entityscript.lua`、目标 Mod 依赖的 `components/*.lua` 与 `*_replica.lua`
3. **交互与行为层**：`actions.lua`、`componentactions.lua`、`stategraph.lua`、`commonstates.lua`、`SGwilson*.lua`
4. **网络与分片层**：`netvars.lua`、`networkclientrpc.lua`、`shardnetworking.lua`
5. **目标 Mod 直接 Hook 的原版 Prefab / Widget / WorldGen 文件**
6. **回归实证**：执行 `dst_lint.py` + `dst_test_runner.py` 验证目标 Mod。

### 4.2 变更影响分级矩阵

| 等级 | 判定条件 | 必须动作 |
| :--- | :--- | :--- |
| **P0 必然破坏** | 被 Hook 的文件/符号/状态/方法被删除，或参数签名不兼容导致直接报错 | 立即定位替代 API 并修复，阻断发布 |
| **P1 高风险** | 客主机边界、调用顺序、`player_common` 组件挂载顺序、保存/网络字段契约变化 | 用 `dst_graph.py show` 逐行核对语义并在专服+远端客户端复测 |
| **P2 行为变化** | API 仍存在，但数值常量、默认标签、事件触发时机或新增尾部参数改变 | 核对包装函数是否完整透传 `...` 与返回值，确认玩法是否漂移 |
| **P3 低风险** | 仅涉及目标 Mod 未引用的无关文件或内部注释/局部重构 | 记录跳过理由即可 |
| **UNKNOWN 未确认** | 仅看到文件哈希变化，尚未做源码语义核对 | 严禁标为安全，须先抽样 `show` 核实 |

### 4.3 典型版本更新踩坑检查点
- **Hook 尾参追加**：Klei 常在 `DoDelta`、`GetAttacked`、`AddRecipe2` 等函数末尾新增可选参数；未用 `...` 转发的旧 Hook 会静默吞参。
- **`player_common.lua` 挂载顺序变更**：核对 `playervision`、`playerlightningtarget`、`playercontroller` 是否仍为玩家独占且处于预期阶段。
- **新通用状态接入**：例如新版 `CommonHandlers.OnKnockback()` / `CommonStates.AddKnockbackStates(...)`，自定义生物 SG 应按需对齐。
