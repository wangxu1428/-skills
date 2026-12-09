---
name: dst-qa-verification
description: 执行《饥荒联机版》（DST）Mod 全链路质量保障与验收闭环：Lua 5.1 静态检查与联机同步审计（scripts/dst_lint.py）、无头专用服务器自动化回归与首错堆栈定位（scripts/dst_test_runner.py）、服务端/客户端性能剖析与卡顿优化（profiler/FindEntities/OnUpdate）、证据驱动代码审查与安全重构，以及调度内置 dst-mod-reviewer（只读审查）与 dst-mod-tester（实测验收）双子代理。
---

# DST 质量保障、专服回归与审查重构（QA & Verification）

本 Skill 建立从**静态审计 → 只读架构审查 → 无头专服实测 → 性能剖析 → 证据交付**的完整闭环，严守**「静态通过 ≠ 实机通过、首条有效堆栈即根因、缺环境标 UNKNOWN 绝不虚报 PASS」**。

## 覆盖子域

1. `debugging-testing`：首错堆栈提取、最小世界复现、二分排查冲突、Lua 5.1 语法与组件/Replica 方法静态校验
2. `dedicated-server-testing`：隔离无头专用服务器（Dedicated Server）回归、Master/Caves 多分片验证与客户端实机分层判定
3. `performance-profiling`：服务端 tick / 客户端帧率 / 网络流量归因，`FindEntities`、`OnUpdate`、Brain、SG 与内存分配热点优化
4. `mod-review-refactoring`：按 P0/P1/P2 分级的只读代码审查、原版源码证据核对与小步安全重构

## 标准工作流（证据闭环）

1. **静态预检（零启动成本）**：
   - 运行 `scripts/dst_lint.py <MOD_DIR> --json` 检查 Lua 5.1 语法、组件/Replica 方法声明（精准识别“主组件有、Replica 无”等跨端误用）与联机同步高危反模式。
   - 若 Mod 含 `anim/`、`images/` 或 `.scml`，同步运行 `scripts/dst_asset_audit.py <MOD_DIR> --json`。
2. **只读深度审查（按需调用 `dst-mod-reviewer`）**：
   - 大改或合入前派发只读子代理 `dst-mod-reviewer`，联合 `scripts/dst_graph.py` 交叉核对原版契约，输出 `P0/P1/P2` 缺陷单（精确文件与行号、触发场景、根因、最小修复建议）。
3. **无头专服回归（按需调用 `dst-mod-tester`）**：
   - 运行 `scripts/dst_test_runner.py <MOD_DIR> --json`（或派发 `dst-mod-tester`），在隔离集群/端口中启动本机无头专用服务器，验证 Mod 加载零 `LUA ERROR`。
   - 遇到报错时，**只以第一条有效错误及其完整 Lua 堆栈作为根因**，严禁被后续连锁 `nil` 干扰，也禁止仅在报错行打 `if x ~= nil` 创可贴掩盖状态损坏。
4. **性能剖析与优化（卡顿/高负载场景）**：
   - 先固定可复现负载场景（玩家数、天数、实体数）并用 `profiler.lua`/`perfutil.lua` 或限流计时测量基线，再按「算法/事件替代轮询 → 降频/标签过滤/平方距离 → 消除每帧 table/闭包分配」顺序优化，同口径复测对比前后数据。
5. **诚实出具验收单**：逐项标明 `PASS / FAIL / UNKNOWN`，明确区分「静态通过」「无头专服通过」与「仍需真实客户端/多人手测项（UI 观感、预测手感、音效）」。

## 核心不变量

- **证据分级不可混淆**：严禁把本地主机测试等同于专服测试，严禁把 `dst_lint.py` 通过说成实机运行通过。
- **不吞错、不留调试垃圾**：禁止用 `pcall` 包裹整段业务逻辑掩盖状态损坏；回归通过后移除临时高频日志。
- **隔离与脱敏**：所有测试在隔离 Cluster/目录运行，未经确认不触碰用户生产存档；日志与报告严禁泄露 `cluster_token`、密码或个人绝对路径。
- **审查与改码分离**：审查请求默认只读输出证据单，获批后再做范围受控的小步重构并复测。

## 推荐引擎命令与子代理

```powershell
# 1. Lua 5.1 语法 + 组件/Replica 方法声明 + 联机同步审计
python <PLUGIN_DIR>/scripts/dst_lint.py <MOD_DIR> --json

# 2. 隔离无头专用服务器加载回归与首错堆栈提取
python <PLUGIN_DIR>/scripts/dst_test_runner.py <MOD_DIR> --json

# 3. 资产与 SCML 完整性审计（含美术/动画改动时）
python <PLUGIN_DIR>/scripts/dst_asset_audit.py <MOD_DIR> --json

# 4. 沿报错堆栈查证原版源码调用契约
python <PLUGIN_DIR>/scripts/dst_graph.py search "<SymbolOrMethod>" --json
```

- **原生子代理协同**：
  - `dst-mod-reviewer`：只读审查客主机混用、`__STRICT`、存档迁移、生命周期泄漏与合规红线。
  - `dst-mod-tester`：自动串行执行 `dst_lint.py` → `dst_asset_audit.py` → `dst_test_runner.py` 并输出结构化验收单。

## 交付验收标准

- **根因闭环**：修复能完整解释日志中第一条有效 `LUA ERROR` 的成因，而非仅在报错行追加空值吞错。
- **分层证据单**：报告明确列明每项检查的 `PASS / FAIL / UNKNOWN`、命令退出码、首错堆栈（如有）及未执行的客户端手测项。
- **性能与回归**：性能优化具备同口径前后对比数据；重构前后公开配置、Prefab ID 与旧存档 schema 保持兼容。

## 按需参考

- P0/P1/P2 审查清单、分端测试矩阵、无头与客户端验证分层及性能热点排查顺序：读取 [references/qa-profiling-review-matrix.md](references/qa-profiling-review-matrix.md)。
