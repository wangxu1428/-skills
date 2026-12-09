# DST Mod Studio

> **Universal AI Agent Skill Suite & Zero-Dependency Toolchain for Don't Starve Together (DST) Modding**
>
> 面向**任意 AI 工作台与大模型**（Antigravity / Claude Code / OpenAI Codex / Cursor / Windsurf / Cline / 通用 LLM 对话）的《饥荒联机版》全栈模组开发 Skill 套件与纯 Python 标准库硬核引擎。

## ✨ 核心特性（100% 原创自研）

- **全工作台一键接入**：原生自带 `AGENTS.md`（Codex / Antigravity / 通用 Agent）、`CLAUDE.md`（Claude Code）、`.cursor/rules/dst-mod-studio.mdc`（Cursor）、`plugin.json`（Antigravity 原生插件）、`SKILL-CATALOG.md`（任意聊天模型路由表）及 `install.ps1` / `install.sh` 一键安装器。
- **零本机路径硬编码、零第三方强依赖**：全部 6 个核心脚本仅用 **Python 3 标准库**，自动探测 Windows Steam / WeGame / Linux / macOS / `DST_GAME_HOME`，换台电脑 clone 下来开箱即用。
- **SQLite + FTS5 源码关系图谱（秒级构建、毫秒查询）**：只读直扫 `data/databundles/scripts.zip`，自动提取 50,000+ 符号、Prefab、Component ↔ Replica ↔ `*_classified` netvar、ModRPC、Push/Listen 双向事件图谱、StateGraph 与 Action，绝不修改游戏本体文件。
- **深度联机同步与合规静态审计**：不只是 Lua 5.1 语法检查，还内置 `modinfo.lua` 冲突检测、组件/Replica 方法声明核对、`TheWorld.ismastersim` 端别防混用、`GLOBAL`/`__STRICT` 崩溃预警、任务/事件泄漏检查与合规红线守护。
- **跨平台版本更新 Diff + 无头专服回归 + 资产/SCML 审计**：游戏大更新后一键生成 API 变更报告并交叉定位受影响的 Mod 行号；支持隔离临时集群跑无头专服回归、自动提取首条有效 Lua 报错堆栈；纯标准库校验 SCML / XML Atlas / PNG IHDR 透明通道。
- **10 大高内聚领域 Skill（覆盖全部 48 个 DST 开发子域）**：按需加载、极低上下文开销，附带深度 `references/` 契约与可复用 Lua 模板 `assets/`。

---

## 🚀 快速开始

### 1. 克隆并一键接入你的 AI 工作台

```powershell
# Windows (PowerShell)
git clone https://github.com/<your-username>/dst-mod-studio.git
cd dst-mod-studio

# 按你的工作台任选其一（支持 antigravity | claude | codex | cursor | project）
.\install.ps1 -Target antigravity -BuildGraph
# .\install.ps1 -Target claude -BuildGraph
# .\install.ps1 -Target codex -BuildGraph
# .\install.ps1 -Target cursor
```

```bash
# macOS / Linux
git clone https://github.com/<your-username>/dst-mod-studio.git
cd dst-mod-studio
chmod +x install.sh
./install.sh claude   # 或 antigravity | codex | cursor | project
```

### 2. 核心引擎命令行速查

```bash
# 1) 自动定位本机 DST 安装目录与版本号
python scripts/dst_locator.py --json

# 2) 构建/复用本机 scripts.zip 的 SQLite + FTS5 源码图谱
python scripts/dst_graph.py build --json
python scripts/dst_graph.py component health --json
python scripts/dst_graph.py event attacked --json
python scripts/dst_graph.py search "AddModRPCHandler" --json

# 3) 对目标 Mod 执行 Lua 5.1 语法 + 组件声明 + 联机同步风险静态审计
python scripts/dst_lint.py /path/to/your_mod --json

# 4) 资产 / SCML / XML Atlas / PNG 规范审计
python scripts/dst_asset_audit.py /path/to/your_mod --json

# 5) 隔离无头专用服务器加载回归（支持 --dry-run）
python scripts/dst_test_runner.py /path/to/your_mod --dry-run --json

# 6) 跨版本官方 API 快照与破坏性更新影响 Diff
python scripts/dst_snapshot.py capture --out baseline.json
python scripts/dst_snapshot.py diff old.json new.json --mod-dir /path/to/your_mod --json
```

---

## 📚 10 大高内聚领域 Skill 索引

详见 [SKILL-CATALOG.md](./SKILL-CATALOG.md)：

| Skill | 覆盖核心领域 |
| :--- | :--- |
| `skills/dst-source-graph` | 源码关系图谱检索、调用链反查、跨版本 API Diff |
| `skills/dst-mod-architecture` | Mod 脚手架、Lua 5.1 / `GLOBAL` / `__STRICT`、PostInit 安全包装、工坊发布 |
| `skills/dst-entity-systems` | Prefab 构造、`SetPristine()`、Component/Replica、生命周期清理、旧档迁移 |
| `skills/dst-networking-shards` | `net_*` 网络变量、三类 ModRPC 安全校验、洞穴分片与世界迁移 |
| `skills/dst-behavior-combat` | Action/ComponentAction、StateGraph 预测同步、Brain 行为树、武器弹道与 Boss |
| `skills/dst-gameplay-survival` | 物品容器、科技配方、料理、建筑部署、Buff、随从坐骑、农业、天气与海洋 |
| `skills/dst-character-design` | 原创角色全栈编排、32 槽技能树、合规自定义外观与本地化台词 |
| `skills/dst-world-ui` | WorldGen 拓扑、Layout/Retrofit、自定义地皮小地图、UI Widget/HUD 与前端扩展 |
| `skills/dst-assets-vfx` | 动画/Atlas 管线、人物 SCML 透明拆件与动作审计、贴图风格、FX/音频/Shader |
| `skills/dst-qa-verification` | 静态检查与联机审计、无头专服回归、首错堆栈诊断、性能剖析与重构审查 |

---

## 🧪 运行全套单元测试

```bash
python -m unittest discover -s tests -v
```

## 🛡️ 合规声明

本套件严格遵循《饥荒联机版》官方模组开发规范：仅面向模组自有原创内容与合法 Mod API 扩展，**严禁**用于伪造官方皮肤所有权（entitlement）、篡改受限官方资产或破坏官方游戏经济系统。

## 📄 License

[MIT](./LICENSE)
