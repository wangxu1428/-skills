# DST Mod Studio (v3.0)

> ### **让每一个有想法的人，都有能力创造自己的饥荒**
>
> 无论你是**完全不懂代码的普通玩家**、**只用网页版免费大模型（DeepSeek / 豆包 / Kimi / ChatGPT / Gemini）的新手**，还是使用 **Antigravity / Claude Code / OpenAI Codex / Cursor / Ollama 7B 本地小模型** 的开发者——都能 100% 零第三方依赖、开箱即用地做出**不崩服、可联机、零白块、可一键分享给好友**的原创《饥荒联机版》（Don't Starve Together）Mod。

```mermaid
flowchart LR
    A["Web 工坊 v3.0 / 中文向导\ndst_studio_web.py · dst_wizard.py"] --> B["中文词典 & 统一 Mod Spec\ndst_cn_dict.py"]
    B --> C["确定性骨架 & PNG转KTEX\ndst_scaffold.py · dst_tex_packer.py"]
    C --> D["多厂商 API 中心 & 弱模型槽位3轮自愈\ndst_llm_hub.py · dst_slot_agent.py"]
    D --> E["源码图谱 & 静态/资产校验流水线\ndst_graph.py · dst_lint.py · dst_asset_audit.py"]
    E --> F["崩溃看病 & 实机无头专服回归\ndst_doctor.py · dst_test_runner.py"]
    F --> G["一键纯净好友分享 .zip\ndst_packager.py"]
```

### 📊 当前能力与诚实验证状态（`UNKNOWN ≠ PASS`）

| 能力模块 | 当前状态 | 实测验证口径 |
| :--- | :--- | :--- |
| 本地可视化 Web 工坊 v3.0（5 大 Tab：`start_studio.bat` / `dst_studio_web.py`） | ✅ 已实机验收 | 7/7 HTTP 全链路集成测试 + **真实桌面浏览器端到端点击验收 PASS**（5 大 Tab、草稿生成、`.zip` 导出、Tab 5 模型配置脱敏回显、0 控制台报错） |
| 多厂商大模型 API 接入中心（`dst_llm_hub.py`） | ✅ 已实现 | 10/10 单测通过（8 大厂商一键预设 + Ollama 原生 `/api/chat` 回退 + `capabilities` 标签 + Key 零回显/异常脱敏） |
| 弱模型受限槽位 AI 3 轮自愈流水线（`dst_slot_agent.py`） | ✅ 已实现 | 7/7 Mock OpenAI HTTP 端到端单测通过（1 轮过 / 2 轮语法自愈 / 越界篡改拦截 / 3 轮失败原子回滚 + 三段式槽位 ID/行号反查 + 可插拔 `VerifyResult` 流水线） |
| 隔离无头专服回归（`dst_test_runner.py`） | ✅ 已真机启服通过 | **本机 Steam DST 专服真实启服加载回归 PASS**（`ready_marker: Sim paused`，耗时 `25.61s`，0 Lua 报错，进程树与临时 staging 目录 0 残留；CI 仍保留 `--dry-run` 离线单测） |
| 一键 `.zip` 好友分享打包器（`dst_packager.py`） | ✅ 已实现 | 7/7 单测通过（自动剔除 `.bak`/缓存/敏感文件、防符号链接越界、内嵌中文安装指南与 SHA256 校验） |
| 8 大模板确定性生成器 & 中文零代码向导（`dst_scaffold.py` / `dst_wizard.py`） | ✅ 已实现 | 8/8 模板经 `lupa-lua51` + 真实 `scripts.zip` 严格 lint 0 报错，全部模板槽位精准提取 |
| 弱模型防幻觉体系（`WEAK_MODEL_GUARDRAILS.md` + 8 份剧本） | ✅ 已实现 | 首轮路由 ~824 tokens，15 大幻觉 API 对照 + 最多 3 轮自愈规则 |
| SQLite + FTS5 源码关系图谱（`dst_graph.py`） | ✅ 已实现 | 真实 DST Build 实测 51,331 符号，增量复用 44ms |
| 纯 Python PNG → KTEX 图标打包器（`dst_tex_packer.py`） | ✅ 已实现 | 4/4 单测 + `dst_asset_audit.py` 0 报错（游戏客户端实机渲染细节校准规划于 v3.5） |
| 33 条规则崩溃诊断医生（`dst_doctor.py`） | ✅ 已实现 | 11/11 单测覆盖首错堆栈提取与中文修复处方 |
| 中文材料词典 & Mod 一键无损汉化（`dst_cn_dict.py` / `dst_mod_remix.py`） | ✅ 已实现 | 10/10 单测通过（341 物品 / 73 TECH / 26 分类） |
| 后续演进（v3.5 专服冒烟热修 / v4.0 多文件 DAG / v4.5 美术换皮 / v5.0 冲突雷达） | 🗺️ 路线图已定 | 详见 **[`ROADMAP.md`](./ROADMAP.md)**（v3.0 已预埋 3 个 P0 架构钩子） |

---

## 🎯 4 种零门槛上手姿势（按门槛从低到高）

### 姿势 1：完全怕黑框框？双击直接开网页全自动造 Mod！
1. 安装 Python 3.10+，下载本仓库。
2. **Windows 直接双击 [`start_studio.bat`](./start_studio.bat)**（macOS/Linux 运行 `./start_studio.sh`）。
3. 浏览器自动打开本地暗色工坊 v3.0 页面（纯离线 `127.0.0.1` + Token/Host/Origin/CSP 安全防护）：
   - **Tab 1 · 可视化造 Mod**：选 8 大模板 → 中文填数值和配方（直接写 `木头:4,金块:2`）→ 拖入任意 PNG 转 KTEX 图标 → 可选**用中文提特效需求让 AI 仅改受限槽位（自动 3 轮自愈）** → **一键无头专服真机实测** → **一键装入饥荒**或**一键导出带中文说明的好友分享 `.zip`**！
   - **Tab 2 · 报错一键看病**：游戏崩了？点一下自动抓取本机最新日志，33 条中文诊断规则秒开修复处方！
   - **Tab 3 · Mod 体检与汉化**：选中本机任意 Mod，一键严格查错或导出/应用无损中文翻译！
   - **Tab 4 · 网页大模型 Prompt**：一键复制极简 Prompt 贴进免费网页大模型。
   - **Tab 5 · 模型 API 设置中心**：一键切换 8 大厂商预设（DeepSeek / 硅基流动 / Kimi / 豆包火山方舟 / 通义千问 / OpenAI / Ollama 本地 7B / 自定义），API Key 仅存用户本机目录（`~/.config/dst-mod-studio/llm_profiles.json`），界面与日志永不回显明文。

### 姿势 2：只想用网页版 DeepSeek / 豆包 / Kimi / ChatGPT？
直接打开 **[`prompts/web-chat-starter.md`](./prompts/web-chat-starter.md)**（浓缩不到 1000 中文字），复制代码块粘贴进任何网页聊天大模型，它立刻化身**饥荒 Mod 零基础教练**，一问一答带你吐出完整无坑的 `modinfo.lua` + `modmain.lua`！配套保姆教程见 **[`BEGINNER_GUIDE.md`](./BEGINNER_GUIDE.md)**。

### 姿势 3：想在命令行一问一答造 Mod？
```bash
python scripts/dst_wizard.py
```
像做选择题一样答 5 个中文问题，自动调用 `dst_scaffold.py` 生成并通过 `dst_lint.py` 严格体检！

### 姿势 4：接入任意 AI 编程工作台（Antigravity / Claude Code / Codex / Cursor / 7B 小模型）
- **一键安装**：
  ```powershell
  # Windows (支持 antigravity | claude | codex | cursor | project)
  .\install.ps1 -Target antigravity -BuildGraph
  ```
  ```bash
  # macOS / Linux
  ./install.sh claude
  ```
- **弱模型防呆体系**：[`AGENTS.md`](./AGENTS.md) + [`SKILL-CATALOG.md`](./SKILL-CATALOG.md) 首轮路由仅 ~824 tokens；内置 **[`WEAK_MODEL_GUARDRAILS.md`](./WEAK_MODEL_GUARDRAILS.md)**（3 步铁律 + 15 大高频幻觉 API 红黑对照表）与 **[`playbooks/`](./playbooks/)** 8 份填空式标准剧本。

---

## 🛠️ 14 大纯 Python 标准库硬核引擎（零第三方强依赖）

| 引擎脚本 | 一句话能干嘛 |
| :--- | :--- |
| `scripts/dst_studio_web.py` | 本地浏览器可视化造 Mod 工坊 v3.0（5 大 Tab 全链路接通，`127.0.0.1` + Token/CSP 安全防护） |
| `scripts/dst_llm_hub.py` | 多厂商 OpenAI 兼容 + Ollama 本地模型接入中心（8 大预设、脱敏凭据隔离、连通性测试、`capabilities` 能力标签） |
| `scripts/dst_slot_agent.py` | 弱模型受限槽位 AI 自愈引擎（三段式槽位定址 + `dst_graph` 契约注入 + 越界拦截 + 最多 3 轮自愈 + 失败原子回滚） |
| `scripts/dst_packager.py` | 一键纯净 `.zip` 好友分享打包器（自动过滤 `.bak`/敏感文件、防符号链接越界、内嵌中文安装指南与 SHA256） |
| `scripts/dst_wizard.py` | 零基础中文命令行选择题造 Mod 向导 |
| `scripts/dst_scaffold.py` | 8 类高频模板确定性生成器（`tweak`/`weapon`/`armor`/`food`/`structure`/`buff`/`follower`/`character`），合法复用免费基础资产防白块 |
| `scripts/dst_tex_packer.py` | 纯标准库 **PNG → DST 合法 KTEX (`.tex`) + `.xml` Atlas** 一键图标打包器 |
| `scripts/dst_cn_dict.py` | 离线 341+ 物品 / 73 TECH / 26 分类中英词典，把 `木头:4,金块:2` 一键翻译成合法 Lua `Ingredient(...)` |
| `scripts/dst_doctor.py` | 自动抓取本机 `client_log.txt` / 最新专服日志首错堆栈，**33 条中文规则**自动开药 |
| `scripts/dst_mod_remix.py` | 合法分析本地 Mod 可调数值，一键导出并无损注入中文汉化层（自动 `.bak` 备份） |
| `scripts/dst_graph.py` | 基于 **SQLite + FTS5** 的 `scripts.zip` 只读符号与关系图谱（50,000+ 符号、双向事件图谱，毫秒查询） |
| `scripts/dst_lint.py` | Lua 5.1 语法 + 组件/Replica 方法声明 + 联机同步与合规反模式静态审计 |
| `scripts/dst_asset_audit.py` | 纯标准库 SCML / XML Atlas / PNG IHDR 透明通道与尺寸审计 |
| `scripts/dst_test_runner.py` & `dst_snapshot.py` | 隔离无头专服实机加载回归 + 跨版本官方 API 快照破坏性 Diff |

---

## 📚 知识库、路线图与实战宝典

- **[`ROADMAP.md`](./ROADMAP.md)**：v3.5 – v5.0 架构演进路线图（专服冒烟热修、多文件 DAG 契约编排、纯标准库美术换皮、跨版本自动热迁与多 Mod 冲突雷达）。
- **[`BATTLE_TESTED_PITFALLS.md`](./BATTLE_TESTED_PITFALLS.md)**（入门通用防坑层）：多 Mod 共存与钩子解耦、KTEX/地皮/图标防黑防白块、传送视角复位、客户端 Mod 权限边界、工坊发布避坑。
- **[`skills/dst-qa-verification/references/advanced-perf-and-assets-tuning.md`](./skills/dst-qa-verification/references/advanced-perf-and-assets-tuning.md)**（高阶进阶层）：重度多 Mod 公服 Lua 性能与 GC 调优、制作栏同帧去重、实体查询降频与高清材质包架构解耦。
- **[`SKILL-CATALOG.md`](./SKILL-CATALOG.md)**：10 大高内聚领域 Skill（覆盖全部 48 个 DST 开发子域），按需加载不膨胀上下文。

---

## 🧪 运行全套自动化测试

```bash
python -m unittest discover -s tests -v
```

## 🛡️ 合规声明

本套件严格遵循《饥荒联机版》官方模组开发规范：仅面向模组自有原创内容与合法 Mod API 扩展，**严禁**用于伪造官方皮肤所有权（entitlement）、篡改受限官方资产或破坏官方游戏经济系统。

## 📄 License

[MIT](./LICENSE)
