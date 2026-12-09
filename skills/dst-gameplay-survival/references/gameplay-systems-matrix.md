# DST 9 大高频玩法域系统契约与避坑矩阵

本参考文档汇总 `dst-gameplay-survival` 覆盖的 9 个玩法域源码锚点、高频踩坑与 `dst_graph.py` 查证命令。所有原版源码均视为只读参考，游戏更新后优先以图谱最新检索结果为准。

## 1. 九大玩法域总览矩阵

| 玩法域 | 核心组件 / API 锚点 | 高频踩坑（必防） | 推荐图谱查询命令 |
| :--- | :--- | :--- | :--- |
| **物品/装备/容器** | `inventoryitem`, `equippable`, `stackable`, `finiteuses`, `fueled`, `perishable`, `container`, `container_replica`, `containers.lua` | 未更新 `containers.MAXITEMSLOTS` 导致超槽位不同步；`itemtestfn` 访问 `components.*` 客户端崩溃；堆叠物携带每件独立隐藏状态 | `dst_graph.py search "MAXITEMSLOTS"` / `search "container_replica"` |
| **科技/配方/制作站** | `AddRecipe2`, `AddCharacterRecipe`, `AddRecipeFilter`, `AddRecipePostInitAny`, `AddDeconstructRecipe`, `builder`, `prototyper` | 用 `ismastersim` 包裹配方注册导致双端扣料/显示不一致；用 `AddRecipePostInit` 改后加载模组配方不触发；沿用废弃 `AddRecipeTab` | `dst_graph.py search "AddRecipe2"` / `search "PROTOTYPER_DEFS"` |
| **食物与烹饪** | `AddIngredientValues`, `AddCookerRecipe`, `edible`, `stewer`, `cookable`, `dryable`, `prefabs/cookpot.lua` | 模组料理未配 `overridebuild`/`overridesymbolname` 导致锅中隐形；食谱书缺 `cookbook_atlas` 或未调用 `RegisterInventoryItemAtlas`；`priority` 过高劫持原版料理 | `dst_graph.py search "SetProductSymbol"` / `search "AddCookerRecipe"` |
| **建筑/部署/物理** | `MakePlacer`, `MakeDeployableKitItem`, `deployable`, `workable`, `burnable`, `propagator`, `MakeObstaclePhysics` | `_custom_candeploy_fn` 写在主机分支导致客户端 Placer 预览失效；烧毁与锤毁重复触发掉落；改动碰撞未保存/恢复完整 collision mask | `dst_graph.py search "_custom_candeploy_fn"` / `search "MakePlacer"` |
| **生存属性与 Buff** | `debuff`, `debuffable`, `EntityScript:AddDebuff`, `health`, `hunger`, `sanity`, `temperature`, `moisture`, `locomotor` | 修改移速/伤害不用唯一 `source key` 覆盖他人效果；依赖 FX 存活决定 Buff 结束；回调中未判目标已死亡或失去组件 | `dst_graph.py search "AddDebuff"` / `search "ExternalSpeedMultiplier"` |
| **随从/宠物/坐骑** | `leader`, `follower`, `follower_replica`, `rideable`, `rider`, `rider_replica`, `domesticatable`, `migrationpetsoverrider` | 同一随从同时挂多个 leader 未解绑旧关系；跨洞穴迁移未处理主人/宠物任一方缺失；Brain 追赶传送未检平台与水体 | `dst_graph.py search "follower_replica"` / `search "migrationpetsoverrider"` |
| **植物/农业/再生** | `growable`, `pickable`, `harvestable`, `farming_manager`, `farmplantstress`, `farmplanttendable`, `plantregrowth`, `regrowthmanager` | 阶段切换回调内实体被替换/移除后继续操作 `inst`；`LongUpdate` 无上限导致离线一次跨多季或重复产出；再生无密度上限拖垮服务器 | `dst_graph.py search "farmplantstress"` / `search "regrowthmanager"` |
| **世界/事件/天气** | `TheWorld`, `WatchWorldState`, `seasons`, `weather`, `caveweather`, `worldtemperature`, `worldsettingsutil.lua` | 订阅 `WatchWorldState` 后未在初始化时主动应用当前状态；假设地表与洞穴共享 Lua 内存；世界回滚导致一次性世界事件重复刷奖励 | `dst_graph.py search "WatchWorldState"` / `search "worldsettings_overrides"` |
| **海洋/船/海钓** | `boatphysics`, `boatcrew`, `boatleak`, `boatrotator`, `SGboat`, `oceanfishable`, `oceanfishingrod`, `oceanfishinghook` | 混用世界坐标与平台相对坐标；船沉没未清理乘员/附着实体/循环音效；AoE 跨船误伤相邻船只实体 | `dst_graph.py search "boatphysics"` / `search "oceanfishingrod"` |

---

## 2. 关键系统契约细则

### 2.1 模组容器双端注册契约
- **全端执行**：`containers.params.<key>` 必须在 `modmain.lua` 顶层（所有端）注册，切勿包裹在 `ismastersim` 中。
- **槽位上限**：`containers.lua` 仅在文件末尾计算一次 `MAXITEMSLOTS`，模组新增大容器必须手动执行：
  ```lua
  containers.MAXITEMSLOTS = math.max(containers.MAXITEMSLOTS, #params.widget.slotpos)
  ```
- **键名对齐**：客户端 `container_replica` 默认按 `params[inst.prefab]` 查找布局；若服务器 `WidgetSetup("custom_key")` 与 `inst.prefab` 不同，必须在非主机分支的 `inst.OnEntityReplicated` 中显式调用 `inst.replica.container:WidgetSetup("custom_key")`。
- **安全复制**：复用原版容器布局时先 `deepcopy(containers.params.<vanilla>)`，禁止直接修改原版表；不要在 `params` 中存放每实例可变状态。

### 2.2 配方与制作站契约
- **新建配方**：优先使用 `AddRecipe2` 与 `AddCharacterRecipe`；新建分类先 `AddRecipeFilter({ name, atlas, image })`，再通过 `AddRecipe2` 的 `filters` 参数或 `AddRecipeToFilter` 加入，过滤器名统一大写键。
- **修改已有配方**：改原版配方用 `AddRecipePostInit`；改其他模组或后加载配方必须用 `AddRecipePostInitAny` 并匹配 `recipe.name`。
- **拆解返还**：不可制作的 Prefab 使用 `AddDeconstructRecipe` 注册拆解材料，名称不得与已有制作配方冲突。

### 2.3 烹饪锅显示与食谱书图标契约
- **锅内显示**：`prefabs/cookpot.lua` 的 `SetProductSymbol` 默认在 `cook_pot_food` build 中按料理名查找 symbol；自定义料理必须在配方表显式提供 `overridebuild` 与 `overridesymbolname`，并在 `Assets` 中声明对应动画包。
- **食谱书图标**：依次查找 `recipe.cookbook_tex`（默认 `<name>.tex`）与 `recipe.cookbook_atlas`；省略 `cookbook_atlas` 时调用 `GetInventoryItemAtlas(tex, true)`（无回退），因此必须在 `modmain.lua` 顶层调用 `RegisterInventoryItemAtlas` 或直接填写 `cookbook_atlas`。

### 2.4 自定义部署（Placer 与主机校验一致）
- 在 `SetPristine()` 前的公共构造段挂载 `inst._custom_candeploy_fn = function(inst, pt, mouseover, deployer, rot) ... end`（只读客户端可见数据与 `TheWorld.Map`）。
- 主机分支添加 `deployable` 后调用 `inst.components.deployable:SetDeployMode(DEPLOYMODE.CUSTOM)`；使用 `MakeDeployableKitItem` 时直接传入 `deployable_data.custom_candeploy_fn` 与 `deployable_data.deploymode = DEPLOYMODE.CUSTOM`。
- 多人并发部署同一坐标时，服务器 `ondeploy` 内再次验证阻挡与消耗，防止双刷建筑。

### 2.5 生存 Buff 与跨分片/海洋边界
- **Buff 生命周期**：在 `OnAttached`、`OnExtended`、`OnDetached` 与 `OnRemoveEntity` 四条路径对称管理定时器、事件监听、标签、数值修饰和 FX；重复施加明确是刷新计时、叠层还是替换。
- **随从跨分片**：通过 `entitytracker` 与 `migrationpetsoverrider` 管理跨洞穴跟随，恢复阶段必须兼容“主人已换人/离线”或“宠物丢失”场景。
- **世界状态监听**：调用 `inst:WatchWorldState("season", OnSeasonChange)` 后，立即以当前 `TheWorld.state.season` 执行一次初始化回调，避免读档或中途生成时状态滞后。
- **船平台**：涉及船上相对位移时，统一通过 `inst:GetCurrentPlatform()` 与平台局部坐标 API 换算，脱离平台或船毁时立刻解除附着与状态锁。
