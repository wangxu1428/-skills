# DST QA 验收矩阵、性能剖析与代码审查参考

## 1. 测试层级与运行端选择矩阵

| 验证目标 | 推荐工具 / 方式 | 判定与局限 |
| :--- | :--- | :--- |
| Lua 5.1 语法、组件/Replica 方法声明、端别反模式 | `scripts/dst_lint.py <MOD_DIR> --json` | 静态证据；`NEEDS_REVIEW` 需人工追踪动态赋值/原生组件，不等于运行通过 |
| SCML 引用、透明 PNG 尺寸、XML/TEX Atlas | `scripts/dst_asset_audit.py <MOD_DIR> --json` | 校验结构与路径一致性；视觉贴地与观感仍需进游戏复核 |
| 服务端加载、Prefab/Component/Action/SG/存档回归 | `scripts/dst_test_runner.py <MOD_DIR> --json`（或 `dst-mod-tester`） | 原生无头专服实证；仅提取首条有效 `LUA ERROR` 堆栈；无本机专服时标 `UNKNOWN` |
| 洞穴/多分片迁移、跨分片通信 | Master + Caves 独立隔离 Cluster | 分别保存两进程日志与时间戳，逐端检查首错 |
| UI 布局、手柄焦点、RPC 预测手感、音效、观感 | 真实图形客户端连入专服手测 | 不可由无头专服替代；验收单中必须单列为“待人工/客户端确认项” |

---

## 2. 首错定位六步法

1. **冻结复现上下文**：记录游戏 Build、启用 Mod 列表、配置项、世界类型（地表/洞穴）与运行端（主机/专服/远端客户端）。
2. **只盯第一条错误**：从日志定位首条 `LUA ERROR`、完整堆栈及紧邻前置警告；忽略后续连锁 `nil` 报错。
3. **按阶段归类**：区分 `modinfo` 加载 → 入口加载（`modworldgenmain`/`modmain`）→ Prefab 构造 → 运行时事件 → 网络同步 → 存读档 → 资源加载。
4. **最小化隔离**：在最小世界仅启用目标 Mod 复现；疑似多 Mod 冲突时用二分启用或调整加载优先级定位。
5. **对照源码契约**：用 `scripts/dst_graph.py` 核对堆栈中涉及的原版组件/函数签名，定位真正破坏不变量的上游位置。
6. **回归与清理**：验证最小复现与原始场景均恢复正常，补充关联边界（重连、死亡复活、换洞穴、读档重载），删除临时调试打印。

---

## 3. 代码审查分级清单（`dst-mod-reviewer` 基准）

### P0 致命崩溃 / 联机崩服 / 存档损坏
- 客户端未判 `TheWorld.ismastersim` 直接访问 `inst.components.*`。
- 裸读未声明全局符号触发 `__STRICT` 报错（应改用 `rawget(_G, ...)` 或显式 `GLOBAL.` 局部化）。
- 客户端与服务端 `net_*` 声明顺序、类型或数量不一致导致同步错位。
- `OnSave`/`OnLoad`/`OnLoadPostPass` 缺少空值保护或旧档兼容导致读档崩服。
- 客户端可任意伪造 RPC 参数直接修改服务器权威属性或无限刷奖励。

### P1 联机不同步 / 状态错乱 / 模组冲突
- 自定义 `Action` / `StateGraph` 客主机预测缺失或与主机状态不一致。
- `AddPrefabPostInit` / `AddComponentPostInit` / `AddClassPostConstruct` 包装原方法时丢弃可变参数 `...` 或原返回值。
- 使用 `AddRecipePostInit` 修改后加载模组配方（应改用 `AddRecipePostInitAny`）；使用已无调用者的 `AddVoteCommand` 或废弃 `AddRecipeTab`。
- 配方、容器 `containers.params`、地皮注册被错误包裹在 `ismastersim` 内导致远端客户端缺失。

### P2 内存泄漏 / 性能退化 / 可维护性
- `DoPeriodicTask`、`ListenForEvent`（尤其跨实体监听）或全局 `TheInput` 句柄在实体移除、状态退出或 HUD 销毁时未清理。
- 滥用 `AddPrefabPostInitAny` 执行只需挂在特定玩家组件或单类 Prefab 的钩子。
- 合规红线违背：任何伪造官方皮肤所有权（entitlement）或修改游戏本体文件的逻辑。

---

## 4. 性能剖析与热点优化顺序

1. **先分域测量**：区分服务器 tick 掉帧、客户端渲染/UI 掉帧、网络带宽峰值与世界生成/载入卡顿；用 `profiler.lua`、`perfutil.lua` 或带限流的高精度计时器建立基线。
2. **高频排查优先级**：
   - `OnUpdate` 与短周期 `DoPeriodicTask`：优先改为事件驱动或 `WatchWorldState`；不可见 Widget 在 `OnHide` 停更；休眠实体用 `OnEntitySleep`/`OnEntityWake` 暂停任务。
   - `TheSim:FindEntities`：收紧搜索半径、必填白名单 `musttags` 与黑名单 `canttags`、避免在多实体上重复执行全局扫描（上收至 `TheWorld` 单一管理器）。
   - 每帧分配：消除 `OnUpdate` / Brain 节点 / SG timeline 中的高频临时表、闭包与字符串拼接；距离比较优先 `distsq`（平方距离）。
   - 网络与实体膨胀：禁止对纯表现 FX 滥用 `Network` 实体；避免每帧写 `netvar` 触发高频 dirty 广播。
3. **同口径验证**：在相同玩家数与实体规模下对比优化前后均值与峰值，并确认未因降频或缓存破坏 `LongUpdate`、暂停或服务器权威校验。
