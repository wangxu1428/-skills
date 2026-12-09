---
name: dst-mod-architecture
description: 《饥荒联机版》（DST）Mod 项目脚手架、Lua 5.1 运行环境隔离、GLOBAL/__STRICT 规范、PostInit 安全包装与创意工坊发布清单。用于新建 Mod 结构、编写 modinfo.lua/modmain.lua、区分 modimport 与 require、设计高兼容性的 Hook 包装、处理配置项迁移及发布前验收。Use when scaffolding a DST mod, fixing GLOBAL/__STRICT errors, writing PostInit hooks, or preparing a Steam Workshop release.
---

# DST Mod 架构、运行环境与高兼容 Hook 规范

清晰划分 `modinfo.lua` 裸沙箱、`modmain.lua` 模组注册环境与 `require` 全局模块环境；用低开销、可叠加的 PostInit 与 `...` 透传包装构建长期可维护的联机 Mod。

## 定位与覆盖子域

- **Mod 脚手架与入口契约**（`dst-mod-scaffolding`）：`modinfo.lua`、`modmain.lua`、`modworldgenmain.lua`、`modservercreationmain.lua` 及安装模型（纯客 / 客主必装 / 服务端）。
- **Lua 5.1 运行环境与严格模式**（`dst-lua-runtime`）：`GLOBAL`、`__STRICT` 防崩溃、`modimport` vs `require` 环境边界、`GetModConfigData` 传递规范。
- **高兼容性 Hook 策略**（`dst-hooking-compatibility`）：玩家专属组件钩子替代 `AddPlayerPostInit`、原函数 `...` 与多返回值无损包装、`AddClassPostConstruct` / `AddGlobalClassPostConstruct`。
- **创意工坊发布前验收**（`dst-workshop-release`）：版本号、依赖声明、配置键向后兼容、旧档禁用安全性与打包清理。

## 标准工作流

1. **选定安装模型**：先确定是纯客户端 UI（`client_only_mod = true`）、全端内容（`all_clients_require_mod = true`）还是纯服务端逻辑（两者均为 `false`），严禁将两者同时设为 `true`。
2. **搭建最小入口骨架**：基于 `assets/modinfo-template.lua` 与 `assets/modmain-template.lua` 初始化目录，只创建实际需要的入口文件。
3. **严格隔离环境边界**：
   - 注册类脚本（需要 `AddAction`、`AddPrefabPostInit` 等）：放在 `scripts/` 或 `main/` 中由 `modmain.lua` 通过 `modimport` 加载。
   - 领域模块（Prefab、Component、Replica、StateGraph、Brain、Widget、工具库）：由 `require` 加载，直接显式 `return`，不依赖 `GLOBAL`。
4. **选最窄作用域的 Hook**：
   - 优先 `AddPrefabPostInit(name, fn)` 或玩家专属 `AddComponentPostInit("playervision" / "playerlightningtarget" / "playercontroller", fn)`。
   - 仅当必须在 `master_postinit` 之后且 `OnLoad` 之前同步执行时，才使用 `AddPlayerPostInit` / `AddPrefabPostInitAny`，并做好廉价早退与注释说明。
5. **包装已有方法必须无损透传**：保存旧函数，用 `...` 转发全部参数，后处理时用 `select("#", ...)` + `unpack(ret, 1, ret.n)` 完整保留含 `nil` 的多返回值。
6. **发布前跑静态与无头回归**：依次执行 `dst_lint.py`、`dst_asset_audit.py`（如有资产）与 `dst_test_runner.py`。

## 核心不变量

- **`modinfo.lua` 零标准库假设**：其环境是无元表裸表，仅含 `folder_name`、`locale`、`ChooseTranslationTable`；严禁调用 `ipairs`/`pairs`/`table.*`/`math.*`/`tostring`/`require`。
- **严禁裸读未声明全局触发 `__STRICT`**：探测可选全局或跨 Mod 符号一律用 `rawget(GLOBAL, "X")`（入口内）或 `rawget(_G, "X")`（模块内）。
- **绝不吞参或吞返回值**：所有函数 Hook 必须携带 `...` 并完整返回原函数返回值，避免游戏更新追加尾参或其他 Mod 链式 Hook 静默失效。
- **所有命名带稳定 Mod 前缀**：Prefab、Component、Replica、Action、SG State、netvar、RPC namespace 均加唯一前缀，防止与原版或其他 Mod 冲突。
- **合规红线**：仅开发原创功能与合法 Mod API，严禁修改游戏本体文件或编写伪造官方皮肤所有权的代码。

## 推荐引擎命令

```bash
# 核对 modutil / player_common 挂载时机与最新源码契约
python <PLUGIN_DIR>/scripts/dst_graph.py show scripts/modutil.lua --start 1 --end 140
python <PLUGIN_DIR>/scripts/dst_graph.py search "AddComponent(\"playervision\")"

# 静态语法、GLOBAL/__STRICT 与联机规范审计
python <PLUGIN_DIR>/scripts/dst_lint.py <MOD_DIR> --json

# 隔离无头专用服务器加载回归
python <PLUGIN_DIR>/scripts/dst_test_runner.py <MOD_DIR> --json
```

## 按需参考路径

- 运行环境边界、玩家组件挂载时序、无损包装模式与工坊发布检查单：[references/runtime-hooking-release.md](references/runtime-hooking-release.md)
- 安全沙箱 `modinfo.lua` 模板：[assets/modinfo-template.lua](assets/modinfo-template.lua)
- 规范 `modmain.lua` 入口模板：[assets/modmain-template.lua](assets/modmain-template.lua)
