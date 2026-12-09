---
name: dst-world-ui
description: 开发《饥荒联机版》（DST）世界生成、地图地皮、演出与客户端界面扩展：WorldGen拓扑（modworldgenmain/TaskSet/Task/Room/锁钥/AddCustomizeItem）、Static Layout与旧档Retrofit、自定义地皮与小地图（RegisterTileRange/AddTile/地面变暗排查/AddMinimapAtlas）、Scenario/Setpiece/Cutscene演出、UI Widget树与手柄焦点（Widget/Grid/ScrollableList）、HUD/Screen/输入与斜杠命令（PlayerHud/AddUserCommand）以及纯客户端与建服前端扩展（client_only_mod/modservercreationmain/FrontEndAssets/AddLoadingTip）。
---

# DST 世界生成、地图地皮与 UI 前端扩展（World & UI）

本 Skill 覆盖世界生成（`modworldgenmain.lua`）、旧档兼容（Retrofit）、地皮渲染、剧情演出以及客户端 UI/前端扩展，核心在于**「严格隔离 WorldGen / FrontEnd / Client / Server 四类运行环境」**。

## 覆盖子域

1. `worldgen-authoring`：`modworldgenmain.lua`、Location/Level/TaskSet/Task/Room、锁钥可达性与世界设置项（`AddCustomizeGroup`/`AddCustomizeItem`）
2. `worldgen-layouts-retrofit`：`static_layouts`、Setpiece 注入与可重入幂等旧档 Retrofit
3. `tiles-map-minimap`：`RegisterTileRange`（跨度 >= 256）、`AddTile` 可重入保护、地皮变暗排查与 `AddMinimapAtlas`
4. `scenarios-setpieces-cutscenes`：`scenarios/`、NIS 演出、多人相机/控制锁异常恢复与一次性完成标记
5. `ui-widget-authoring`：`Class(Widget)`、锚点与 `ScaleMode`、事件驱动刷新、手柄 `SetFocusChangeDir` 与 `Kill` 清理
6. `hud-screens-input`：`PlayerHud` 窄范围注入、`Screen` 栈/暂停/焦点恢复、全局输入句柄与 `AddUserCommand`
7. `client-frontend-mods`：`client_only_mod`、`modservercreationmain.lua`、`FrontEndAssets`/`PreloadAssets` 与 `AddLoadingTip`

## 标准工作流

1. **界定运行环境与入口文件**：
   - 世界生成、自定义地皮、世界设置选项统一放 `modworldgenmain.lua`（不依赖 `TheWorld`/`ThePlayer` 或运行时组件）。
   - 建服界面扩展放 `modservercreationmain.lua`（勿创建无效的 `modfrontendmain.lua`）。
   - 游戏内 HUD/Screen/输入与加载提示放 `modmain.lua`。
2. **图谱核对原版基线**：先用 `scripts/dst_graph.py` 查清目标 `map/tasksets`、`tilemanager.lua`、`widgets/widget.lua`、`screens/playerhud.lua` 或 `usercommands.lua` 契约，避免使用已失效 API（如 `AddVoteCommand`）。
3. **WorldGen 与地皮安全实现**：
   - 覆盖全部森林/洞穴世界使用 `AddLevelPreInitAny` + `level.location` 判断；修改表前先拷贝。
   - `RegisterTileRange` + `AddTile` 仅在 `modworldgenmain.lua` 执行，且必须用稳定 `WORLD_TILES.<MOD_TILE>` 守卫防重入（前端切换模组会重复加载该入口）。
   - 旧世界补丁（Retrofit）与新世界生成解耦：先查完成标记再有界搜索，全部生成成功后原子写入标记。
4. **UI / HUD / 前端安全实现**：
   - 控件优先事件驱动 + `Refresh()`，仅连续动画才 `StartUpdating()`；`Hide()` 时在 `OnHide` 停更。
   - 区分 `SetHAnchor/SetVAnchor`（屏幕锚点）、`SetHRegPoint/SetVRegPoint`（图片原点）与 `SetHAlign/SetVAlign`（文本对齐）。
   - `OnControl` 先调基类，仅实际消费时返回 `true`；保存并在销毁时卸载全局输入句柄，重连/重建 HUD 前防重复注入。
5. **多环境验证**：用 `dst_lint.py` 静态扫描，配合 `dst_test_runner.py` 验证新世界多粒种子生成与无报错加载；UI/地皮视觉与手柄焦点需实机客户端复核。

## 核心不变量

- **地皮跨度与幂等**：`range_end - range_start >= 256`，禁止硬编码数字 Tile ID；同一进程重复执行 `modworldgenmain.lua` 不得触发重复注册断言。
- **纯客户端零服务端依赖**：`client_only_mod = true` 仅读客户端 Replica/公开状态；服务器未安装同模组时严禁发送自定义 RPC。
- **演出与输入必可恢复**：任何控制锁、相机接管、Screen 暂停或 HUD 隐藏，在跳过、死亡、断线和关闭时必须 100% 还原原状态。
- **不吞未处理输入**：Widget/Screen 未消费按键必须透传，不阻断聊天、制作栏、地图和暂停菜单焦点。

## 推荐引擎命令

```powershell
# 1. 查 WorldGen、TileManager、PlayerHud 与 UserCommand 源码契约
python <PLUGIN_DIR>/scripts/dst_graph.py search "RegisterTileRange" --json
python <PLUGIN_DIR>/scripts/dst_graph.py search "AddLevelPreInitAny" --json
python <PLUGIN_DIR>/scripts/dst_graph.py search "AddUserCommand" --json

# 2. 静态检查与资源校验
python <PLUGIN_DIR>/scripts/dst_lint.py <MOD_DIR> --json
python <PLUGIN_DIR>/scripts/dst_asset_audit.py <MOD_DIR> --json

# 3. 无头专服新世界生成与加载回归
python <PLUGIN_DIR>/scripts/dst_test_runner.py <MOD_DIR> --json
```

## 交付验收标准

- **世界与地皮稳定**：多粒随机种子下森林/洞穴生成无锁钥死锁；前端反复启用/禁用 Mod 无地皮重复注册断言；旧档重复加载不重复触发 Retrofit。
- **UI 与输入无泄漏**：键鼠/手柄焦点完整，不同分辨率与 UI Scale 不遮挡，死亡/重连/返回主菜单后仅存单一实例且无残留输入句柄。
- **引擎证据**：`dst_lint.py` 与 `dst_test_runner.py` 通过，纯客户端 Mod 加入未装该模组的服务器可正常工作。

## 按需参考

- WorldGen 锁钥/选项、地皮合成变暗排查、Retrofit 幂等规范、Widget/HUD/UserCommand 与前端资产契约：读取 [references/worldgen-and-ui-contracts.md](references/worldgen-and-ui-contracts.md)。
