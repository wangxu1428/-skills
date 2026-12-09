---
name: dst-gameplay-survival
description: 编写与调试《饥荒联机版》（DST）高频玩法与生存系统：物品/装备/容器（inventoryitem/equippable/container/MAXITEMSLOTS）、科技制作与制作站（AddRecipe2/prototyper）、食物烹饪与食谱书（AddIngredientValues/AddCookerRecipe）、建筑部署与物理（MakePlacer/deployable/workable）、生存属性与Buff（debuffable/health/sanity/temperature）、随从宠物坐骑（leader/follower/rideable）、植物农业与再生（growable/farming_manager/regrowth）、世界天气事件（WatchWorldState/seasons/weather）以及海洋船只与海钓（boatphysics/oceanfishingrod）。
---

# DST 高频玩法与生存系统（Gameplay & Survival）

本 Skill 覆盖 DST 最核心的 9 个玩法业务域，强调**「服务器权威结算 + 客户端最小表现/预测 + 对称生命周期清理」**，避免把 UI 分类、客户端预览或动画回调误当成权威逻辑。

## 覆盖子域

1. `inventory-equipment-containers`：物品、堆叠、耐久、燃料、腐败、装备对称切换、容器与 `container_replica`
2. `crafting-tech-prototypers`：`AddRecipe2`、`AddCharacterRecipe`、过滤器、制作站（`prototyper`）与拆解返还
3. `food-cooking`：食材标签（`AddIngredientValues`）、锅配方（`AddCookerRecipe`）、锅内贴图与食谱书图标
4. `building-deployment-physics`：建筑物理、`MakePlacer`、自定义部署校验（`_custom_candeploy_fn`）、拆除与燃烧
5. `status-buffs-survival`：`debuffable`、多来源属性修饰（source key）、周期伤害与状态同步
6. `followers-mounts-pets`：`leader`/`follower`、骑乘（`rideable`/`rider`/`domesticatable`）与跨分片伴随恢复
7. `plants-farming-regrowth`：`growable`/`pickable`、农田压力与养分（`farming_manager`）、`LongUpdate` 与世界再生
8. `world-systems-events-weather`：`TheWorld` 主机管理器、`WatchWorldState`、季节天气与世界设置覆盖
9. `ocean-boats-fishing`：船平台（`boatphysics`）、平台相对坐标转换、漏洞乘员与海钓（`oceanfishingrod`）

## 标准工作流

1. **源码图谱查证**：在写任何玩法组件或 `modutil` API 前，先用 `scripts/dst_graph.py` 定位最接近的原版 Prefab、Component、Replica 与 `modutil.lua` 签名，禁止凭记忆拼装旧版 API（如已废弃的 `AddRecipe` / `AddRecipeTab`）。
2. **切分端别边界**：
   - 在 `SetPristine()` 前完成所有端共享初始化（标签、网络字段、Placer/部署校验 `_custom_candeploy_fn`、容器参数 `containers.params`、配方注册 `AddRecipe2`）。
   - 在 `if not TheWorld.ismastersim then return inst end` 之后挂载主机权威组件与结算逻辑。
3. **对齐状态转换与对称清理**：
   - 装备 `onequip`/`onunequip`、Buff `attached`/`detached`、骑乘上下马、随从认主/解散必须成对撤销，使用唯一 `source key`。
   - 物品进 Limbo/容器、建筑锤毁/烧毁、船只沉没时停止世界任务与循环音效，防止重复掉落或孤儿实体。
4. **验证持久化与离线推进**：为定时/生长/Buff/世界事件实现幂等 `OnSave`/`OnLoad`/`OnLoadPostPass` 与有界 `LongUpdate`，兼容旧存档与回滚。
5. **静态审计与专服回归**：使用 `dst_lint.py` 检查端别与方法声明，再用 `dst_test_runner.py` 跑无头专服加载与基础行为验证。

## 核心不变量

- **容器双端一致**：`containers.params.<name>` 在所有端注册；超原版槽位数必须手动更新 `containers.MAXITEMSLOTS`；`itemtestfn` 在双端执行，严禁访问主机 `inst.components.*`。
- **配方与部署权限在主机**：`AddRecipeFilter` 与 `MakePlacer` 仅做 UI/预览，服务器必须独立校验材料、科技、角色与地形阻挡；配方注册不得包裹在 `ismastersim` 内。
- **烹饪零副作用**：`AddCookerRecipe` 的 `test` 必须纯函数无副作用；自定义料理需配置 `overridebuild`/`overridesymbolname` 并注册 `cookbook_atlas` 或 `RegisterInventoryItemAtlas`。
- **修饰符按来源隔离**：`health`/`hunger`/`sanity`/`locomotor`/`combat` 的外部倍率一律使用带模组前缀的唯一 `source key`，严禁覆盖他人数值。
- **平台坐标显式区分**：船上部署、范围搜索与投射物必须通过 `GetCurrentPlatform()` 区分平台相对坐标与世界坐标，不得跨船误判目标。
- **单一世界扫描**：全局天气/再生/刷怪由 `TheWorld` 单一主机管理器调度，禁止让每个实体各自跑全图 `FindEntities`。

## 推荐引擎命令

```powershell
# 1. 检索玩法组件、Replica 与原版范例（首次使用先 build 索引）
python <PLUGIN_DIR>/scripts/dst_graph.py search "container_replica" --json
python <PLUGIN_DIR>/scripts/dst_graph.py search "AddRecipe2" --json
python <PLUGIN_DIR>/scripts/dst_graph.py search "boatphysics" --json

# 2. 静态检查 Lua 5.1 语法、组件/Replica 方法声明与联机同步隐患
python <PLUGIN_DIR>/scripts/dst_lint.py <MOD_DIR> --json

# 3. 无头专用服务器加载回归（需本机安装 DST 专服）
python <PLUGIN_DIR>/scripts/dst_test_runner.py <MOD_DIR> --json
```

## 交付验收标准

- **双端与生命周期**：主机、远端客户端与洞穴分片下物品、容器、配方、部署、Buff、随从与船只状态完全一致，死亡/卸装/移除后零残留。
- **边界与幂等**：满容器、材料不足、多人同时部署、极端天气与 `LongUpdate` / 存档重载均不重复扣料、不重复掉落。
- **引擎证据**：`dst_lint.py` 零语法错误与高危端别误用，`dst_test_runner.py` 无头专服加载零 `LUA ERROR`。

## 按需参考

- 9 大玩法域核心组件锚点、容器/烹饪/部署代码契约、高频踩坑表与图谱检索速查：读取 [references/gameplay-systems-matrix.md](references/gameplay-systems-matrix.md)。
