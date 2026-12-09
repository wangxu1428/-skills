# DST 世界生成、地皮渲染、演出与 UI 前端契约参考

## 1. WorldGen 与世界选项契约

- **入口隔离**：`modworldgenmain.lua` 运行在独立的世界生成环境，**不可**访问 `TheWorld`、`ThePlayer`、网络或运行时组件。
- **全预设覆盖**：自定义世界预设的 `level.id` 可能不等于原版 ID，需覆盖全部森林或洞穴时统一用 `AddLevelPreInitAny` 并检查 `level.location`（`"forest"` / `"cave"`）。`AddTaskSetPreInitAny` 接收当前 TaskSet 的拷贝。
- **世界设置选项**：
  - 在 `modworldgenmain.lua` 调用 `AddCustomizeGroup`、`AddCustomizeItem` 注册带模组前缀的选项（可用 `GetCustomizeDescription` 复用原版描述，`RemoveCustomizeItem`/`RemoveCustomizeGroup` 隐藏选项）。
  - 世界生成阶段读取 `level.overrides`，运行时服务器读取 `TheWorld.topology.overrides`，两处都必须对 `nil` 提供合法默认回退。
- **锁钥可达性**：修改 Task 的 `locks`/`keys_given` 后，必须验证起点、关键资源与出口在多粒随机种子下均连通且不死锁。

---

## 2. Static Layout、Setpiece 与旧档 Retrofit

- **职责分离**：新世界放置走 `map/static_layouts/` + Room/Task 注入；已有旧世界补丁走服务器权威 Retrofit 流程，切勿把旧档改造塞进新世界生成。
- **幂等 Retrofit 四步法**：
  1. 读世界存档组件中的版本/完成标记，已完成则直接返回。
  2. 在有界尝试次数内搜索合法地形（避开海洋、不可通行区域与玩家现有建筑密集区）。
  3. 全部实体生成成功后再建立关联引用并原子写入完成标记；部分失败时回滚已建实体或保留可诊断跳过状态。
  4. 绝不在每次载入世界时执行无界全图扫描。

---

## 3. 自定义地皮、变暗排查与小地图

### 3.1 可重入地皮注册（仅放 `modworldgenmain.lua`）
前端切换模组或存档时可能在同一 Lua 进程多次加载 `modworldgenmain.lua`，且 `FrontendUnloadMod` 不会清理 `TileManager`：
```lua
-- modworldgenmain.lua
if WORLD_TILES.MYMOD_TILE == nil then
    RegisterTileRange("MYMOD_RANGE", 1000, 1256) -- range_end - range_start >= 256
    AddTile("MYMOD_TILE", "LAND", tile_data, ground_tile_def, minimap_tile_def, turf_def)
end
```

### 3.2 自定义地皮“整体变暗”根因排查
- `ground_tile_def.name` 并非分类标签：`tilemanager.lua` 用它解析 `levels/tiles/<name>.tex` 基础图集，世界初始化时 `MapLayerManager:CreateRenderLayer` 将该基础图集与 `noise_texture` **相乘合成**。
- 原版 `cobblestone` 图集自带深色石路 RGB，与彩色 `noise_texture` 合成会显著压暗并混入石路纹；希望忠实保留自定义 `noise_texture` 颜色时，优先参考 `COTL_BRICK` 使用近白色 `blocky` 基础图集，或自制近白色 RGB 专用基础图集。
- 不要在未核对基础图集前盲目拉高源 PNG 亮度（会毁掉高光层次）；更换 `ground_tile_def.name` 或地面 TEX 后必须**完全重启游戏**验证（渲染层仅在世界初始化时构建）。

### 3.3 小地图图标
- 在 `modmain.lua` 顶层声明 `Asset("ATLAS", xml)` + `Asset("IMAGE", tex)` 并调用 `AddMinimapAtlas(xml)`（进入世界后再注册无效）。
- Prefab 公共段调用 `inst.entity:AddMiniMapEntity()` 与 `inst.MiniMapEntity:SetIcon("<element_name>")`，名称与 XML `<Element name=...>` 大小写完全一致。

---

## 4. Scenario、Setpiece 与多人演出

- 静态物件由 Layout 放置，动态剧情由 `scenarios/` 或控制器 Prefab 的服务器状态机推进；客户端只消费阶段状态做对话、动画、音效和镜头表现。
- 严禁在多人演出中把 `ThePlayer` 当作全体参与者；凡临时接管相机、锁控制、无敌或隐藏 HUD，必须在正常结束、跳过、死亡、断线与异常中断路径全部恢复。

---

## 5. UI Widget、HUD/Screen 与斜杠命令

- **对齐三元组不混用**：`SetHAnchor/SetVAnchor`（UITransform 屏幕锚点）≠ `SetHRegPoint/SetVRegPoint`（Image 内容原点）≠ `SetHAlign/SetVAlign`（Text 排版对齐）。
- **更新与销毁**：`Hide()` 不停止 `OnUpdate`，须在 `OnHide` 调 `StopUpdating()`、`OnShow` 按需恢复；`RemoveChild` 只脱离父级不销毁，`Kill()` 才销毁子树；换绑实体必须卸载旧事件回调与全局 `TheInput` 句柄。
- **HUD 防重注入**：在 `AddClassPostConstruct("screens/playerhud", ...)` 或 `controls` 中挂载单个命名容器，创建前检查旧实例，兼容死亡复活、换人与重连。
- **斜杠与投票命令**：统一用 `AddUserCommand`（改变世界的逻辑放 `serverfn` 并由服务器重检权限，`localfn` 仅做本地表现；投票使用 `AddUserCommand` 的 `vote` 字段，**不要**用已无调用者的 `AddVoteCommand`）。

---

## 6. 纯客户端与建服前端规范

| 场景 | 正确入口与 API | 注意事项 |
| :--- | :--- | :--- |
| 纯客户端运行时 | `modinfo.lua` 设 `client_only_mod = true` + `modmain.lua` | 延迟到 `ThePlayer` 与 `ThePlayer.HUD` 就绪；不向未装模组的服务器发自定义 RPC |
| 建服前端界面 | `modservercreationmain.lua` + `FrontEndAssets` + `ReloadFrontEndAssets()` | 前端阶段通常无 `TheWorld`/`ThePlayer`；不要创建引擎不识别的 `modfrontendmain.lua` |
| 加载界面与提示 | `modmain.lua` 顶层 `PreloadAssets` + `ReloadPreloadAssets()` + `AddLoadingTip` | `OTHER` 分类默认权重为 0，仅放 `OTHER` 不会显示；用 `SetLoadingTipCategoryWeights` 调整 |
