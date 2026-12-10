# DST Mod Studio v0.1.0

## 核心能力

- 提供 10 套 DST Mod 模板、25 块可组合能力积木及统一命令行工作流。
- 支持本地游戏源码索引查询、Lua 静态检查、跨文件审计、客户端离线行为测试、资源处理及发布预演。
- 支持在可用的本地 Dedicated Server 与 Steam/DST 客户端环境中执行服务器和图形客户端验证。
- 支持 Mod 生成、内容包编译、打包及 Steam Workshop 发布前 dry-run。

## Wave 4 工程收口

- `dst_lint` 在 Lua 语法后端不可用时采用 Fail-Closed 行为：返回 `UNKNOWN`，不把未验证代码报告为 `PASS`。
- 离线检查统一使用 `UNKNOWN` 表示所需环境或后端缺失，包括 Lua 语法后端和本地游戏/客户端资源不可用的场景。
- 清理全仓 Python 文件 UTF-8 BOM，并在 CI 中巡检 `.py` 文件开头。
- 为 `create -> publish --dry-run` 建立 CI 黄金路径。
- 增加 GitHub Actions 双验证环境：安装依赖的全量单元测试，以及不安装 `requirements.txt` 的标准库降级检查；两者覆盖 Python 3.11 和 3.12。
- 增加 PEP 621 项目元数据与 `lupa>=2.0` 依赖声明。

## 环境约束

Lua 5.1 语法解析和离线客户端沙箱依赖 `lupa>=2.0`。离线安装需准备匹配环境的 wheel；在可用情况下也可使用系统 `luac` 进行语法检查。缺少 `lupa`/`luac`、本地 DST `scripts.zip`、Dedicated Server 或 Steam 客户端时，相应验证会报告 `UNKNOWN`。真实专服与真机验收需要用户本机安装及配置相应游戏环境。

## 测试与验证

全仓单元测试 `python -m unittest discover -s tests -v`（含新增 `tests/test_wave4_engineering_polish.py` 5 项）共 238 项用例（237 通过、1 项依赖环境能力跳过），0 失败、0 错误。同时通过子进程无 `lupa` 隔离、`graph` 缺游戏文件、`create -> publish --dry-run` 黄金路径与全仓 `.py` UTF-8 BOM 零命中实测。

## 发布参考

Wave 3.1 闭卷实测及其 `CONDITIONAL_PASS` 审查说明见 [`runs/wave3_1_eval/`](../runs/wave3_1_eval/)。该审查指出账本中 `slots_retried: 0` 与一次本地重试及第 5 次调用之间仍有未解释的不一致。
