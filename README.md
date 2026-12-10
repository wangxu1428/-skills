# DST Mod Studio · 饥荒联机版 Mod 工坊

**让 AI 照着本地游戏源码写饥荒 Mod，写完自动检查、自动进专服试跑，不靠瞎猜 API。**

一套给 Don't Starve Together (DST) Mod 开发用的 Python 工具箱，专为 AI 写饥荒 Mod 设计：模板起步、积木拼功能、一份 JSON 批量出物品，饥荒专服自动测试，最后一条命令走 Steam 创意工坊发布。不会写代码也能用，任意 AI（包括小模型）都能接。

![DST](https://img.shields.io/badge/Don't%20Starve%20Together-Mod-8B4513) ![Lua](https://img.shields.io/badge/Lua-5.1-2C2D72) ![Python](https://img.shields.io/badge/Python-3-3776AB) ![License](https://img.shields.io/badge/license-MIT-green)

## 一句话发给 AI 开工

```text
请按照 https://github.com/wangxu1428/DST-Mod-Studio 中的 DST Mod Studio 指引，带我一步步做一个原创、可联机的饥荒联机版 Mod。先用 dst.py plan 选模板和积木（批量物品用 dst.py pack-content），生成后跑 lint / cross-audit / client-test / scenario 检查；不要猜游戏 API。
```

## 30 秒上手

```bash
# 1. 说出想法，让工具推荐模板和积木
python dst.py plan "右上角可拖拽小地图，快捷键开关" --json
# 2. 生成 Mod 并顺手体检
python dst.py create --template client_hud --mod-id my_hud --out ./build/my_hud --lint
# 3. 加功能积木，再严格检查一遍
python dst.py add ./build/my_hud hotkey_guard draggable_persist --json
python dst.py lint ./build/my_hud --strict --json
```

不想用命令行：Windows 双击 [`start_studio.bat`](./start_studio.bat) 打开本地可视化 Mod 工坊（或运行 `python dst.py studio`）。完全零基础请看 [新手教程](./BEGINNER_GUIDE.md)。

## 和直接问 AI 比，多了什么

| 环节 | 直接问 AI | DST Mod Studio |
| :--- | :--- | :--- |
| 查游戏 API | 凭记忆，常编出不存在的函数 | 只读本地 `scripts.zip`，建索引后按符号秒查（`graph`） |
| 批量内容 | 几十个物品手写，容易漏字段 | 一份 JSON 生成全部物品、配方和中英文名（`pack-content`） |
| 图标和动画 | 逐张转图、手算坐标 | 多张 PNG 合成一张合图 Atlas（`atlas`），生成 Spriter SCML 骨架（`scml`） |
| 查错 | 只看单个文件 | 跨文件查事件名拼错、RPC 参数对不上、物品/贴图/文字断链（`cross-audit`） |
| 试跑 | 只能读代码 | 纯客户端 Mod 用 Lua 5.1 离线跑（`client-test`）；有本机专服时自动开服试刷物品、跑自定义剧本（`test` / `scenario`） |
| 崩溃 | 自己翻几千行日志 | 找出第一条真正的报错并说明原因（`doctor`）；多 Mod 冲突扫描（`radar`） |
| 发布 | 手写 `workshop.vdf`，容易把日志一起传上去 | 先预演、自动剔除开发文件，确认后才上传（`publish`） |

## 安装与离线检查

```bash
python -m pip install -r requirements.txt
```

核心依赖为 `lupa>=2.0`，用于 Lua 5.1 语法解析及离线客户端沙箱。无网络安装时可预先准备匹配平台和 Python 版本的 `lupa` wheel；没有可用 wheel 时，语法检查可使用系统 `luac` 后端。缺少 `lupa`/`luac` 时，Lua 语法检查会返回 `UNKNOWN`；缺少本地 DST `scripts.zip` 时，源码图查询会返回 `UNKNOWN`；缺少专服或 Steam 客户端时，对应服务器或真机检查会返回 `UNKNOWN`。这些情况不会被报告为 `PASS`。

## Wave 3.1 闭卷实测基准参考

`runs/wave3_1_eval/sol_exam_ledger.json` 记录候选模型 `gpt-6.2-sol` 的闭卷运行，`repo_sample_exposed: false`；总消耗 18,121 Tokens（输入 5,793、输出 12,328），串行 3 轮、5 次 LLM 调用。账本记录真实 Prefab 无头专服 Smoke 为 17/17 全绿，服务器 Scenario 没有 Lua 报错；本地 Steam `client-live` 真机验收通过。原始账本和独立审查意见可在 [`runs/wave3_1_eval/`](./runs/wave3_1_eval/) 查看。

审查文件 [`astra_examiner_verdict.md`](./runs/wave3_1_eval/astra_examiner_verdict.md) 给出 `CONDITIONAL_PASS`：功能、服务端 RPC、17/17 prefab smoke 与可观察的 BuffHud netvar 跳变有证据支持，但账本 `feature_fill.metrics.slots_retried: 0` 与 `local_retry_triggers: 1` 及第 5 次 `server_local_retry` 调用存在未解释的不一致，因此不能据此宣称无条件 PASS。

## 内容一览

<details>
<summary><b>10 套模板</b></summary>

`tweak` · `weapon` · `armor` · `food` · `structure` · `buff` · `follower` · `character` · `client_hud` · `native_hybrid`

</details>

<details>
<summary><b>25 块功能积木</b>（<code>python dst.py bricks</code> 查看）</summary>

| 类别 | 积木 |
| :--- | :--- |
| 客户端界面（5） | `hud_widget` `hotkey_guard` `draggable_persist` `camera_smooth` `container_ui` |
| 联机同步（4） | `replica_netvar` `mod_rpc` `shard_sync` `user_command` |
| 玩法与大修（8） | `action_sg_predict` `boss_brain_sg` `skilltree` `worldgen_tile` `custom_recipe_station` `buff_hud_sync` `equip_slot_box` `farming_cooking` |
| 配置与发布（5） | `bilingual_config` `save_migration` `modicon_preview` `workshop_publish` `hook_chain` |
| 原生扩展（3） | `native_dinput8_proxy` `native_egl_pacer` `native_safe_deploy` |

</details>

<details>
<summary><b>全部 27 条命令</b>（<code>python dst.py --help</code>）</summary>

| 命令 | 作用 |
| :--- | :--- |
| `create` | 从模板或配置生成 Mod；加 `--lint` 顺手体检，加 `--smoke` 再进专服试跑 |
| `plan` | 用一句话描述想法，推荐模板和积木 |
| `bricks` / `add` | 列出积木 / 把积木装进 Mod |
| `scan-needs` | 统计常用原版 API，找还缺哪些积木 |
| `pack-content` | 一份 `content_pack.json` 批量生成物品、配方、中英文名 |
| `graph` | 查本地游戏源码里的函数、组件、预制物 |
| `lint` | Lua 5.1 语法和联机规则检查 |
| `cross-audit` | 跨文件对账：事件名、RPC 参数、物品、贴图、文字 |
| `assets` | 检查贴图、XML 合图和 SCML |
| `tex` | PNG 转 DST 的 TEX + XML |
| `atlas` | 多张图标合成一张合图，并生成注册用 Lua |
| `scml` | 从静态 PNG 生成 Spriter `.scml` 骨架 |
| `client-test` | 纯客户端 Mod 的 Lua 5.1 离线行为测试 |
| `client-live` | 用 Steam 启动隔离的游戏客户端做真机验收（`--dry-run` 只看计划） |
| `test` | 隔离的无头专服检查，`--smoke` 实际刷出物品 |
| `scenario` | 在专服上跑自定义联机剧本，`--with-smoke` 一次开服两项都测 |
| `doctor` | 读崩溃日志，找出第一条真正的报错 |
| `radar` | 多个 Mod 一起装时的冲突扫描 |
| `pack` | 打包成可分享的 ZIP |
| `publish` | 发布到 Steam 创意工坊，先 `--dry-run` 预演 |
| `native` | 可选的 x64 DLL 检查、编译和加载验证 |
| `studio` | 打开本地可视化 Mod 工坊 |
| `bench` | 离线或指定模型的生成质量对照基准 |
| `compile-spec` | 用一份规格 JSON/YAML 在隔离区编译整套 Mod 并做静态熔断 |
| `transact` | 事务流水线：编译规格、确定性自动修复并分级验收 |
| `verify-gate` | 对现有 Mod 执行零进程静态熔断与分级门禁验收 |

</details>

## 验证情况

结果只按真实运行报告 `PASS` / `FAIL` / `UNKNOWN`，没跑过的不算通过。

| 能力 | 状态 |
| :--- | :--- |
| 25 块积木、样例大修包 | 严格 lint 0 错 0 警，冲突扫描 0 冲突 |
| `cross-audit` / `atlas` / `scml` / `client-test` / `publish` | 自动化测试通过 |
| 无头专服 `scenario --with-smoke` | 已在本机 DST 专服实跑通过：一次开服刷出全部物品并跑完剧本，0 个 Lua 报错 |
| 可视化工坊 | 单元测试和浏览器点击测试通过 |
| `client-live` 真机验收 | 已在本机 Steam + DST 真机实跑通过（隔离专服 + 图形客户端自动验收，0 Lua 报错、0 临时残留，自动出关键帧拼图）；未配置本机环境时报 `UNKNOWN` |
| 缺少依赖时 | 没装专服、`lupa`、`scml.exe` 或编译器时，对应检查报 `UNKNOWN` |

运行测试：`python -m unittest discover -s tests -v`。完整原生编译测试需设置 `DST_CPP_COMPILER` 指向本机 C++ 编译器。

## 给 AI 编程工具

先读 [`AGENTS.md`](./AGENTS.md) 和 [`SKILL-CATALOG.md`](./SKILL-CATALOG.md)，按需加载单个 Playbook 或 Skill。网页版 AI 可直接复制 [`prompts/web-chat-starter.md`](./prompts/web-chat-starter.md)。

## 合规

只用于原创内容和官方允许的 Mod API。不伪造官方皮肤、不改受限官方资源、不绕过所有权检查；游戏本体文件只读不改。

## License

[MIT](./LICENSE)
