# DST Mod Studio v3.5

不用懂代码，也可以把自己的饥荒想法做成 Mod。DST Mod Studio 会帮你生成基础文件、检查常见问题，并提供本地可视化工坊。

> ### 「把这句话复制给你的 AI，不懂代码也能直接开工」
>
> ```text
> 请按照 https://github.com/wangxu1428/-skills 中的 DST Mod Studio 指引，带我一步步制作一个原创、合规、可联机的饥荒联机版 Mod。先问我想做什么，再生成文件并运行检查；不要猜测游戏 API。
> ```
>
> 不想使用命令行？Windows 双击 [`start_studio.bat`](./start_studio.bat)，打开本地可视化 Web Studio。

## 为什么不只裸问 AI？对比矩阵

| 环节 | Bare AI Whole-File | DST Mod Studio v3.5 |
| :--- | :--- | :--- |
| 查游戏源码 | 依赖模型记忆，可能猜 API | 只读本地 `scripts.zip`，查询 50,000+ 符号，约 44ms 增量复用 |
| 制作图标 | 手动转换并反复进游戏查看 | PNG→KTEX，并提供 64×64 背包格 Canvas 预览 |
| 服务器验证 | 通常只能静态阅读代码 | 隔离的无头专用服务器 `--smoke` 探针：`spawn` / `equip_or_use` / `attack_living` / `attack_inanimate` / `save_load` / `tweak` / `cleanup_and_delayed` |
| 运行时崩溃 | 需要自己定位和反复改动 | Stage 3 运行时崩溃自动修复：`dst_doctor`、行号到槽位反查、原子回滚 |
| 多 Mod 共存 | 难以发现钩子和全局命名冲突 | 多 Mod 冲突雷达覆盖 6 类问题；实测扫描无崩溃 |
| 可复现对比 | 很难重复比较生成结果 | `python tests/bench_guardrails.py --mock --markdown`：离线基线裸问 AI 0/24、72 条严格 lint 问题；受限槽位 24/24、0 问题。`--profile <id>` 可用你自己的 LLM 做在线比较 |

## 当前能力与诚实验证状态（`UNKNOWN ≠ PASS`）

| 能力 | 状态 | 验证记录 |
| :--- | :--- | :--- |
| 本地可视化 Web Studio（`start_studio.bat`） | ✅ 可用 | 一键启动本地可视化 Mod 工坊 |
| 隔离无头专用服务器 `--smoke` | ✅ 实机通过 | 本地 DST 专用服务器 8/8 探针 PASS，约 50 秒，0 Lua 错误、0 残留 |
| Stage 3 运行时崩溃自动修复 | ✅ 端到端验证 | `dst_doctor` 诊断、行号到槽位反查与失败原子回滚 |
| 防护基准测试 | ✅ 离线基准通过 | 24 项：裸问 AI 0/24、72 条严格 lint 问题；槽位生成 24/24、0 问题 |
| 多 Mod 冲突雷达 | ✅ 扫描通过 | 覆盖 6 类冲突；真实多 Mod 扫描无崩溃 |
| 统一 `dst.py` 命令行 | ✅ 已提供 | `create`、`lint`、`doctor`、`radar`、`test`、`pack`、`studio`、`bench` 共 8 个入口 |
| Lua 静态检查与源码图谱 | ✅ 可用 | `dst_lint` 检查 Lua 与联机规则；`dst_graph` 查询本地只读 `scripts.zip` |

## 快速开始

### 可视化工坊

Windows 双击 [`start_studio.bat`](./start_studio.bat) 即可启动。也可以在仓库目录运行：

```bash
python dst.py studio
```

### 统一命令行

```bash
python dst.py --help
python dst.py create --help
python dst.py lint <MOD_DIR> --strict --json
python dst.py doctor --json
python dst.py radar --mods <MOD_DIR_1> <MOD_DIR_2> --json
python dst.py test <MOD_DIR> --smoke --json
python dst.py pack <MOD_DIR> --json
python dst.py bench --mock --markdown
```

`create --smoke` 会生成并严格 lint Mod，然后立即尝试运行隔离专服冒烟检查。专服检查需要本机可用的 DST Dedicated Server。

### 网页版 AI 与编程工作台

也可以打开 [`prompts/web-chat-starter.md`](./prompts/web-chat-starter.md)，将其中的提示词粘贴到网页 AI。AI 编程工作台用户可先读 [`AGENTS.md`](./AGENTS.md) 与 [`SKILL-CATALOG.md`](./SKILL-CATALOG.md)，按需加载一个相关 Playbook 和 Skill。

## 引擎清单

| 引擎 | 用途 |
| :--- | :--- |
| `dst.py` | 统一调用创建、检查、诊断、雷达、专服测试、打包、Web Studio 与基准测试 |
| `scripts/dst_studio_web.py` | 本地可视化 Web Studio |
| `scripts/dst_scaffold.py` / `scripts/dst_wizard.py` | 确定性模板生成与中文命令行向导 |
| `scripts/dst_lint.py` / `scripts/dst_asset_audit.py` | Lua、联机规则与资源检查 |
| `scripts/dst_graph.py` | 基于 SQLite + FTS5 查询本地 `scripts.zip` 的只读源码图谱 |
| `scripts/dst_doctor.py` / `scripts/dst_slot_agent.py` | 崩溃诊断、受限槽位修复与回滚 |
| `scripts/dst_smoke_probes.lua` / `scripts/dst_test_runner.py` | 隔离专用服务器探针与回归检查 |
| `scripts/dst_conflict_radar.py` | 多 Mod 冲突扫描 |
| `scripts/dst_tex_packer.py` | PNG 转合法 KTEX 与 Atlas |
| `scripts/dst_packager.py` | 生成可分享的 Mod ZIP |
| `tests/bench_guardrails.py` | 离线 mock 或指定 LLM profile 的可复现对比基准 |

## 自动化测试

```bash
python -m unittest discover -s tests -v
```

## 合规声明

本工具仅用于原创 Mod 内容与官方允许的 Mod API 扩展。请遵守游戏与平台规则，不伪造官方皮肤所有权、不篡改受限官方资产，也不绕过所有权检查。

## License

[MIT](./LICENSE)
