# DST Mod Studio (v2.0)

> ### **让每一个有想法的人，都有能力创造自己的饥荒**
>
> 无论你是**完全不懂代码的普通玩家**、**只用网页版免费大模型（DeepSeek / 豆包 / Kimi / ChatGPT / Gemini）的新手**，还是使用 **Antigravity / Claude Code / OpenAI Codex / Cursor / 7B 本地小模型** 的开发者——都能 100% 零第三方依赖、开箱即用地做出**不崩服、可联机、零白块**的原创《饥荒联机版》（Don't Starve Together）Mod。

```mermaid
flowchart LR
    A["Web 可视化编辑器 / 中文向导\ndst_studio_web.py · dst_wizard.py"] --> B["中文词典 & 统一 Mod Spec\ndst_cn_dict.py"]
    B --> C["确定性骨架生成 & PNG转KTEX\ndst_scaffold.py · dst_tex_packer.py"]
    C --> D["弱模型受限槽位微调\nWEAK_MODEL_GUARDRAILS.md\n仅改 TODO_EDIT_HERE"]
    D --> E["原版源码关系图谱核验\ndst_graph.py (SQLite+FTS5)"]
    E --> F["Lua 5.1 & 联机同步审计\ndst_lint.py · dst_asset_audit.py"]
    F --> G["崩溃日志自动看病\ndst_doctor.py (33规则)"]
    G --> H["隔离无头专服回归\ndst_test_runner.py"]
```

### 📊 当前能力与诚实验证状态（`UNKNOWN ≠ PASS`）

| 能力模块 | 当前状态 | 实测验证口径 |
| :--- | :--- | :--- |
| 本地可视化 Web 工坊（`start_studio.bat` / `dst_studio_web.py`） | ✅ 已实现 | 6/6 HTTP 全链路集成测试通过（未做真桌面浏览器手工点测） |
| 中文零代码问答向导（`dst_wizard.py`） | ✅ 已实现 | 非交互端到端测试通过 |
| 8 大模板确定性生成器（`dst_scaffold.py`） | ✅ 已实现 | 8/8 模板经 `lupa-lua51` + 真实 `scripts.zip` 严格 lint 0 报错 |
| 弱模型防幻觉体系（`WEAK_MODEL_GUARDRAILS.md` + 8 份剧本） | ✅ 已实现 | 首轮路由 ~824 tokens，15 大幻觉 API 对照 + 最多 3 轮自愈规则 |
| SQLite + FTS5 源码关系图谱（`dst_graph.py`） | ✅ 已实现 | 真实 DST Build 实测 51,331 符号，增量复用 44ms |
| 纯 Python PNG → KTEX 图标打包器（`dst_tex_packer.py`） | ✅ 已实现 | 4/4 单测 + `dst_asset_audit.py` 0 报错（游戏客户端实机渲染待测） |
| 33 条规则崩溃诊断医生（`dst_doctor.py`） | ✅ 已实现 | 11/11 单测覆盖首错堆栈提取与中文修复处方 |
| 中文材料词典 & Mod 一键无损汉化（`dst_cn_dict.py` / `dst_mod_remix.py`） | ✅ 已实现 | 10/10 单测通过（341 物品 / 73 TECH / 26 分类） |
| 隔离无头专服回归（`dst_test_runner.py`） | ✅ 已实现入口 | `--dry-run` 与首错提取单测通过（完整启服联机实测待接入 CI） |
| 多厂商大模型 API 接入中心 & Web 内置 AI 槽位自愈闭环 | 🚧 规划中 (v3.0) | 下一阶段重点：直连 OpenAI 兼容端点 / Ollama 本地模型自动改槽位 |

---

## 🎯 4 种傻瓜上手姿势（按门槛从低到高）

### 姿势 1：完全怕黑框框？双击直接开网页点点点造 Mod！
1. 安装 Python 3.10+，下载本仓库。
2. **Windows 直接双击 [`start_studio.bat`](./start_studio.bat)**（macOS/Linux 运行 `./start_studio.sh`）。
3. 浏览器自动打开本地暗色工坊页面（纯离线 `127.0.0.1`，零外部依赖）：
   - **傻瓜造 Mod**：选 8 大模板 → 中文填数值和配方（直接写 `木头:4,金块:2` 自动转代码）→ 拖入任意 PNG 图片自动转 KTEX 图标 → 实时看代码 → 一键生成、自动装进本机饥荒并体检！
   - **报错一键看病**：游戏崩了？点一下自动抓取本机最新日志，33 条中文诊断规则秒开修复处方！
   - **Mod 体检与一键汉化**：选中本机任意 Mod，一键查错或导出/应用无损中文翻译！

### 姿势 2：只想用网页版 DeepSeek / 豆包 / Kimi / ChatGPT？
直接打开 **[`prompts/web-chat-starter.md`](./prompts/web-chat-starter.md)**（浓缩不到 1000 中文字），复制代码块粘贴进任何网页聊天大模型，它立刻化身**饥荒 Mod 傻瓜教练**，一问一答带你吐出完整无坑的 `modinfo.lua` + `modmain.lua`！配套保姆教程见 **[`BEGINNER_GUIDE.md`](./BEGINNER_GUIDE.md)**。

### 姿势 3：想在命令行一问一答造 Mod？
```bash
python scripts/dst_wizard.py
```
像做选择题一样答 5 个中文问题，自动调用 `dst_scaffold.py` 生成并通过 `dst_lint.py` 严格体检！

### 姿势 4：接入任意 AI 编程工作台（Codex / Claude Code / Antigravity / Cursor / 7B 小模型）
- **一键安装**：
  ```powershell
  # Windows (支持 antigravity | claude | codex | cursor | project)
  .\install.ps1 -Target antigravity -BuildGraph
  ```
  ```bash
  # macOS / Linux
  ./install.sh claude
  ```
- **弱模型防呆体系**：[`AGENTS.md`](./AGENTS.md) + [`SKILL-CATALOG.md`](./SKILL-CATALOG.md) 首轮路由仅 ~824 tokens；内置 **[`WEAK_MODEL_GUARDRAILS.md`](./WEAK_MODEL_GUARDRAILS.md)**（3 步铁律 + 15 大高频幻觉 API 红黑对照表）与 **[`playbooks/`](./playbooks/)** 8 份填空式傻瓜剧本，再弱的模型也不会写错 `SetPristine()` / `ismastersim` / `AddRecipe2`。

---

## 🛠️ 11 大纯 Python 标准库硬核引擎（零第三方强依赖）

| 引擎脚本 | 一句话能干嘛 |
| :--- | :--- |
| `scripts/dst_studio_web.py` | 本地浏览器可视化造 Mod 工坊（4 大 Tab 全链路接通，`127.0.0.1` + Token/CSP 安全防护） |
| `scripts/dst_wizard.py` | 零基础中文命令行选择题造 Mod 向导 |
| `scripts/dst_scaffold.py` | 8 类高频模板确定性生成器（`tweak`/`weapon`/`armor`/`food`/`structure`/`buff`/`follower`/`character`），合法复用免费基础资产防白块，全过严格 lint |
| `scripts/dst_tex_packer.py` | 纯标准库 **PNG → DST 合法 KTEX (`.tex`) + `.xml` Atlas** 一键图标打包器（告别官方编译工具） |
| `scripts/dst_cn_dict.py` | 离线 341+ 物品 / 73 TECH / 26 分类中英词典，把 `木头:4,金块:2` 一键翻译成合法 Lua `Ingredient(...)` |
| `scripts/dst_doctor.py` | 自动抓取本机 `client_log.txt` / 最新专服日志首错堆栈，**33 条中文规则**自动开药 |
| `scripts/dst_mod_remix.py` | 合法分析本地 Mod 可调数值，一键导出并无损注入中文汉化层（自动 `.bak` 备份） |
| `scripts/dst_graph.py` | 基于 **SQLite + FTS5** 的 `scripts.zip` 只读符号与关系图谱（50,000+ 符号、双向事件图谱，毫秒查询） |
| `scripts/dst_lint.py` | Lua 5.1 语法 + 组件/Replica 方法声明 + 联机同步与合规反模式静态审计 |
| `scripts/dst_asset_audit.py` | 纯标准库 SCML / XML Atlas / PNG IHDR 透明通道与尺寸审计 |
| `scripts/dst_test_runner.py` & `dst_snapshot.py` | 隔离无头专服自动化加载回归 + 跨版本官方 API 快照破坏性 Diff |

---

## 📚 知识库与两层实战血泪宝典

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
