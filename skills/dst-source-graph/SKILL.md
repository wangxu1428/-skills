---
name: dst-source-graph
description: 《饥荒联机版》（DST）只读源码关系图谱考证与跨版本 API 更新 Diff。用于检索 scripts.zip 原版符号、Prefab/Component/Replica/Event/Action/StateGraph 调用链、核对组件方法签名、捕获游戏版本快照并评估更新对 Mod 的破坏性影响。Use when researching vanilla DST source code, querying prefabs/components/events/RPCs via dst_graph.py, or running cross-version API diff via dst_snapshot.py.
---

# DST 源码关系图谱考证与 API 更新 Diff

永远以本机当前版本 `data/databundles/scripts.zip` 为唯一事实来源，通过 SQLite + FTS5 符号图谱和跨版本快照做精确考证，严禁凭记忆编造 API、事件名或默认参数。

## 定位与覆盖子域

- **原版源码只读考证**（`dst-source-research`）：定位 Prefab、Component、Replica、Event、Action、StateGraph、ModRPC 的定义与全量引用，核对精确文件路径与行号。
- **跨版本更新影响评估**（`dst-api-update-diff`）：在游戏更新前后捕获 API 快照、对比新增/删除/变更符号与源码哈希，按破坏等级排定 Mod 回归清单。

## 标准工作流

1. **构建或复用图谱索引**：首次排查或游戏版本更新后，先运行 `dst_graph.py build` 从 `scripts.zip` 构建本地只读 SQLite + FTS5 索引（通过 `dst_locator.py` 自动发现游戏目录，无需硬编码路径）。
2. **先按域精准查，再全文检索**：
   - 查组件定义、方法及 Replica 配对：`dst_graph.py component <name>`
   - 查事件发射者（`PushEvent`）与监听者（`ListenForEvent` / `EventHandler`）：`dst_graph.py event <event_name>`
   - 查 Prefab 组件装配、标签、资产与 netvar：`dst_graph.py prefab <prefab_name>`
   - 查任意符号或关键字：`dst_graph.py search "<query>"`
3. **直读精确行段核验上下文**：用 `dst_graph.py show <zip_rel_path> --start <L1> --end <L2>` 查阅真实源码上下文，避免盲读整文件。
4. **版本更新前后做快照对比**：
   - 更新前/当前基线：`dst_snapshot.py capture --out <baseline.json>`
   - 更新后：`dst_snapshot.py capture --out <current.json>` 并运行 `dst_snapshot.py diff <baseline.json> <current.json>`
5. **联动静态审计与回归**：将高风险变更映射到目标 Mod 依赖项后，交由 `dst_lint.py` 与 `dst_test_runner.py` 做实证验证。

## 核心不变量

- **本体绝对只读**：绝不修改游戏安装目录与 `scripts.zip` 内任何文件。
- **事实先于记忆**：所有事件载荷字段、组件方法签名、`standardcomponents.lua` 辅助函数参数，必须给出 `scripts.zip` 内的文件与行号依据。
- **原生 C++ 边界识别**：`Entity:AddAnimState`、`AddPhysics`、`AddNetwork`、`TheSim:*`、`TheNet:*` 等引擎原生方法在 Lua 中无定义，须通过同类原版 Prefab 的真实调用点确认参数与顺序。
- **哈希差异 ≠ 语义结论**：`dst_snapshot.py diff` 用于收窄排查范围，高风险文件必须用 `dst_graph.py show` 核对语义与客主机边界变化。
- **合规边界**：仅考证公开脚本与合法 Mod API，不检索或利用任何绕过官方皮肤鉴权/经济系统的逻辑。

## 推荐引擎命令

```bash
# 1. 自动探测本机 DST 安装路径（支持 --dst-dir 或 DST_GAME_HOME 覆盖）
python <PLUGIN_DIR>/scripts/dst_locator.py --json

# 2. 构建/刷新只读源码图谱索引
python <PLUGIN_DIR>/scripts/dst_graph.py build

# 3. 毫秒级双向检索（支持 --json 输出）
python <PLUGIN_DIR>/scripts/dst_graph.py component health
python <PLUGIN_DIR>/scripts/dst_graph.py event knockback
python <PLUGIN_DIR>/scripts/dst_graph.py prefab wilson
python <PLUGIN_DIR>/scripts/dst_graph.py search "AddReplicableComponent"
python <PLUGIN_DIR>/scripts/dst_graph.py show scripts/modutil.lua --start 1 --end 120

# 4. 捕获版本快照与跨版本破坏性变更 Diff
python <PLUGIN_DIR>/scripts/dst_snapshot.py capture --out ./dst-baseline.json
python <PLUGIN_DIR>/scripts/dst_snapshot.py diff ./dst-baseline.json ./dst-current.json --json
```

## 按需参考路径

- 完整图谱检索策略、原版核心文件索引与版本更新影响分级矩阵：[references/graph-and-diff-workflow.md](references/graph-and-diff-workflow.md)
