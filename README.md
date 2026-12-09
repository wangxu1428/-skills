# DST Mod Studio v4.0

不用懂代码，也可以把自己的饥荒想法做成原创、合规、可联机的 Mod。DST Mod Studio v4.0 提供 **10 套脚手架模板 + 20 块可组合能力积木 + 统一 18 命令 `dst.py` 工具链 + 本地可视化工坊**，覆盖从查原版源码、拼装功能、静态与实机回归到 Steam 创意工坊预检推送的全流程。

> ### 「把这句话复制给你的 AI，不懂代码也能直接开工」
>
> ```text
> 请按照 https://github.com/wangxu1428/-skills 中的 DST Mod Studio 指引，带我一步步制作一个原创、合规、可联机的饥荒联机版 Mod。先用 dst.py plan 规划模板与积木，再生成文件并运行检查；不要猜测游戏 API。
> ```
>
> 不想使用命令行？Windows 双击 [`start_studio.bat`](./start_studio.bat)，打开本地可视化 Web Studio。

## 为什么不只裸问 AI？对比矩阵

| 环节 | Bare AI Whole-File | DST Mod Studio v4.0 |
| :--- | :--- | :--- |
| 查游戏源码 | 依赖模型记忆，容易猜错 API | 只读本地 `scripts.zip`，SQLite + FTS5 检索 50,000+ 符号，增量缓存秒级查询 |
| 模块化搭建 | 每次从零手写整文件，容易漏边界 | **10 套模板 + 20 块可拼装积木**（`dst.py plan` / `add` / `scan-needs`），幂等注入 `modinfo` / `modmain` / `modworldgenmain` |
| 制作图标 | 手动转换并反复进游戏试错 | PNG → 合法 KTEX + Atlas XML（`dst.py tex`），Web 工坊内置 64×64 背包格 Canvas 预览 |
| 纯客户端回归 | 无法离线验证 `modinfo` 沙箱与 HUD 销毁 | `dst.py client-test`：`lupa.lua51` 跑双语裸沙箱 `modinfo`、`__STRICT`、`Controls`/`MapScreen` 与快捷键防误触清理 |
| 服务器验证 | 通常只能静态阅读代码 | 隔离无头专用服务器 `--smoke` 探针：`spawn` / `equip_or_use` / `attack_living` / `attack_inanimate` / `save_load` / `tweak` / `cleanup_and_delayed` |
| 运行时崩溃 | 需要自己翻日志反复排查 | Stage 3 运行时崩溃自动修复：`dst_doctor` 开方、行号到槽位反查与超限原子回滚 |
| 多 Mod 共存 | 难以发现破坏性 Hook 和命名冲突 | `dst.py radar` 覆盖 6 类混装冲突，支持双语 `modinfo` 解析与 `--timeout-ms` 限幅 |
| 创意工坊发布 | 手写 `workshop.vdf`，常误传日志或源码 | `dst.py publish`：AppID `322330` 前置硬门禁、自动剔除开发/测试/原生编译产物、安全 `--dry-run` 预演与显式 `--confirm-publish` |
| 原生混合（可选） | 缺 PE64 检查与无外链 DLL 校验 | `dst.py native`：只读 PE64 导入/导出与 `.text` RIP 交叉引用、多编译器构建、独立进程 `LoadLibraryW` 验证 |
| 可复现对比 | 难以横向评测不同模型 | `python dst.py bench --mock --markdown`：离线 24 题基线裸问 AI 0/24（72 条严格 lint 问题）vs 受限槽位 24/24（0 问题）；`--profile <id>` 可实测自有 LLM |

## 20 块可组合能力积木（`python dst.py bricks`）

| 领域 | 已入库积木 ID |
| :--- | :--- |
| **Client UI / UX（5）** | `hud_widget`、`hotkey_guard`、`draggable_persist`、`camera_smooth`、`container_ui` |
| **Networking / Shards（4）** | `replica_netvar`、`mod_rpc`、`shard_sync`、`user_command` |
| **Gameplay & WorldGen（4）** | `action_sg_predict`、`boss_brain_sg`、`skilltree`、`worldgen_tile` |
| **Ops & Release（4）** | `bilingual_config`、`save_migration`、`modicon_preview`、`workshop_publish` |
| **Native Hybrid（3）** | `native_dinput8_proxy`、`native_egl_pacer`、`native_safe_deploy` |

## 当前能力与诚实验证状态（`UNKNOWN ≠ PASS`）

| 能力 | 状态 | 验证记录 |
| :--- | :--- | :--- |
| 统一 `dst.py` 18 命令命令行 | ✅ 自动化通过 | `create` / `bricks` / `add` / `plan` / `scan-needs` / `graph` / `assets` / `tex` / `native` / `lint` / `client-test` / `doctor` / `radar` / `test` / `pack` / `publish` / `studio` / `bench` |
| 10 套模板 + 20 块能力积木仓 | ✅ 自动化通过 | 全部积木通过 schema、幂等合成、`dst_lint --strict` 与 `dst_conflict_radar` 回归 |
| 纯客户端 Lua 5.1 行为回归（`client-test`） | ✅ 自动化通过 | 验证裸沙箱双语 `modinfo`、`__STRICT`、`MapScreen` 生命周期与键位清理；缺失 `lupa` 时降级报 `UNKNOWN` |
| Steam 创意工坊发布管线（`publish`） | ✅ 预演与单测通过 | 前置门禁、干净暂存、VDF 转义与越界符号链接拒绝已测；真实 `steamcmd` 线上上传需本机账号显式 `--confirm-publish` |
| 隔离无头专用服务器 `--smoke` | ✅ 实机通过 | 本地 DST 专用服务器 8/8 探针 PASS（0 Lua 错误、0 残留）；无本地专服时离线单测覆盖 dry-run 与解析 |
| Stage 3 运行时崩溃热自愈与 24 题基准 | ✅ 自动化通过 | `dst_doctor` + 行号反查槽位 + 失败原子回滚全闭环；离线基准 24/24 vs 0/24 |
| 多 Mod 冲突雷达（`radar`） | ✅ 实机与单测通过 | 覆盖 6 类冲突，支持双语三元 `name` 与嵌套配置防误判；真实多 Mod 扫描 0 崩溃 |
| 原生 x64 PE64 工具链（`native`） | ✅ 自动化通过 | PE64 解析与 CLI 单测离线通过；配置本机 C++ 编译器（`--compiler` / `DST_CPP_COMPILER`）可完成 DLL 编译与 `LoadLibraryW` 实测 |
| Steam 图形客户端实机画面渲染 | ⚠️ 视本机实测 | 无头与沙箱回归不可替代进游戏肉眼查看；最终视觉效果须由玩家在本地 DST 图形客户端中确认 |

## 快速开始

### 可视化工坊

Windows 双击 [`start_studio.bat`](./start_studio.bat) 即可启动，或在仓库根目录运行：

```bash
python dst.py studio
```

### 统一命令行（18 个子命令）

```bash
python dst.py --help
python dst.py plan "右上角可拖拽实时小地图，支持快捷键开关" --json
python dst.py create --template client_hud --mod-id my_hud --out ./build/my_hud --lint
python dst.py bricks --json
python dst.py add ./build/my_hud hotkey_guard draggable_persist --json
python dst.py scan-needs --json
python dst.py graph search "FollowCamera" --json
python dst.py tex pack icon.png ./build/my_hud/modicon.tex --xml ./build/my_hud/modicon.xml --size 128
python dst.py assets ./build/my_hud --json
python dst.py lint ./build/my_hud --strict --json
python dst.py client-test ./build/my_hud --locale zh --json
python dst.py radar --mods <MOD_DIR_1> <MOD_DIR_2> --timeout-ms 5000 --json
python dst.py test <MOD_DIR> --smoke --json
python dst.py doctor --json
python dst.py pack <MOD_DIR> --json
python dst.py publish <MOD_DIR> --dry-run --json
python dst.py native doctor --json
python dst.py bench --mock --markdown
```

`create --smoke` 会生成并严格 lint Mod，随后在存在本机 DST Dedicated Server 时自动触发隔离专服冒烟检查。

### 网页版 AI 与编程工作台

可打开 [`prompts/web-chat-starter.md`](./prompts/web-chat-starter.md) 复制引导词到网页 AI。AI 编程工作台请先读 [`AGENTS.md`](./AGENTS.md) 与 [`SKILL-CATALOG.md`](./SKILL-CATALOG.md)，按需加载单个 Playbook 或 Skill。

## 引擎清单

| 引擎 / 目录 | 用途 |
| :--- | :--- |
| `dst.py` | 统一 18 命令入口，覆盖创建、积木拼装、图谱、资源、原生编译、测试、排雷与工坊推送 |
| `bricks/` + `scripts/dst_composer.py` | 20 块正交 DST 能力积木仓与幂等合成器（`bricks` / `plan` / `add` / `scan-needs`） |
| `scripts/dst_scaffold.py` / `scripts/dst_wizard.py` | 10 套确定性模板（含 `client_hud` 与 `native_hybrid`）与中文命令行向导 |
| `scripts/dst_client_harness.py` | 基于 `lupa.lua51` 的纯客户端 Mod 裸沙箱与 HUD/快捷键生命周期回归引擎 |
| `scripts/dst_workshop_publish.py` | Steam Workshop（AppID `322330`）前置门禁、干净暂存、`workshop.vdf` 生成与安全推送 |
| `scripts/dst_native.py` | 纯标准库 PE64 只读剖析、跨编译器 x64 DLL 构建与独立进程 `LoadLibraryW` 验证 |
| `scripts/dst_studio_web.py` | 本地可视化 Web Studio v4.0（64×64 物品栏预检、冲突雷达、Tab 6 20 积木拼装 / 纯客户端实测 / 工坊安全预检） |
| `scripts/dst_lint.py` / `scripts/dst_asset_audit.py` | Lua 5.1 静态语法、联机同步规则与贴图/Atlas/SCML 资源审计 |
| `scripts/dst_graph.py` / `scripts/dst_snapshot.py` | 本地只读 `scripts.zip` SQLite + FTS5 源码图谱与跨版本 API Diff |
| `scripts/dst_doctor.py` / `scripts/dst_slot_agent.py` | 崩溃诊断、受限槽位 3 轮静态/2 轮运行时自愈与原子回滚 |
| `scripts/dst_smoke_probes.lua` / `scripts/dst_test_runner.py` | 隔离无头专用服务器探针与回归 runner |
| `scripts/dst_conflict_radar.py` | 多 Mod 6 类混装冲突静态雷达 |
| `scripts/dst_tex_packer.py` / `scripts/dst_packager.py` | PNG → KTEX + Atlas 打包与可分享 ZIP 归档 |
| `tests/bench_guardrails.py` | 离线 mock 或指定 LLM profile 的 24 题防护对照基准 |

## 自动化测试

```bash
python -m unittest discover -s tests -v
```

若本机已安装 C++ 编译器（Zig / Clang / GCC / MSVC），可设置环境变量运行完整原生编译端到端单测：

```bash
DST_CPP_COMPILER=/path/to/compiler python -m unittest tests/test_native.py -v
```

## 合规声明

本工具严格仅用于原创 Mod 内容与官方允许的 Mod API 扩展。请遵守游戏与平台规则，不伪造官方皮肤所有权、不篡改受限官方资产，也不绕过任何所有权检查。

## License

[MIT](./LICENSE)
