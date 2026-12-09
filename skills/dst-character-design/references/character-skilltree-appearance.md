# DST 角色资产清单、技能树契约、合规外观与本地化参考

下文 `<c>` 均代表原创角色的唯一 Prefab 名（建议带模组前缀）。所有源码锚点均可在游戏更新后用 `scripts/dst_graph.py` 复核。

---

## 1. 角色 UI 资源路径契约

引擎按固定路径与 XML 元素名加载角色界面资源（见 `characterutil.lua`、`recipes_filter.lua`、`widgets/targetindicator.lua`、`widgets/inventorybar.lua`、`screens/morguescreen.lua`）：

| 用途 | Atlas 路径 | XML 元素名 | 缺失表现 / 备注 |
| :--- | :--- | :--- | :--- |
| 选人大立绘（无皮肤） | `bigportraits/<c>.xml` | `<c>.tex` | 选人界面空白或报错 |
| 选人大立绘（有自有皮肤） | `bigportraits/<c>_none.xml` | `<c>_none_oval.tex`（回退 `<c>_none.tex`） | 仅当 `PREFAB_SKINS[<c>]` 存在时走此路径 |
| 名字图（灰） | `images/names_<c>.xml` | `<c>.tex` | 选人界面不显示名字图 |
| 名字图（金，可选） | `images/names_gold_<c>.xml`（中文客户端查 `names_gold_cn_<c>.xml`） | `<c>.tex` | 自动回退灰色名字图 |
| 通用头像 | `images/avatars/avatar_<c>.xml` | `avatar_<c>.tex` | 回退 `avatar_mod.tex` |
| 鬼魂/状态头像 | `images/avatars/avatar_ghost_<c>.xml`（及 `_1`/`_2`/`_3`） | 同文件名 `.tex` | 目标指示器图标缺失 |
| 制作栏角色头像 | `images/crafting_menu_avatars/avatar_<c>.xml` | `avatar_<c>.tex` | 回退通用头像 |
| 自检按钮 | `images/avatars/self_inspect_<c>.xml` | `self_inspect_<c>.tex` | 回退 `self_inspect_mod.tex` |
| 讣告（Morgue）图标 | `images/saveslot_portraits/<c>.xml` | `<c>.tex` | 死亡记录页缺图 |
| 小地图图标 | 自定义 Atlas（`AddMinimapAtlas` 注册） | **`<c>.png`** | `player_common.lua` 固定调用 `SetIcon(name..".png")`，也可在 `common_postinit` 覆盖 |

- **自定义目录**：可通过 `MOD_AVATAR_LOCATIONS[<c>]` 与 `MOD_CRAFTING_AVATAR_LOCATIONS[<c>]` 重定向头像目录。
- **前端加载**：选人界面的大立绘与名字图除声明在 `Assets` 外，还需确认在前端阶段可加载（见 `dst-world-ui` 的 `FrontEndAssets` 规范）。
- **已废弃目录**：`images/selectscreen_portraits/` 在当前源码中已无引用，不再制作。

### 角色辅助 API
- `ExcludeClothingSymbolForModCharacter("<c>", "torso")`：阻止衣物（CLOTHING）覆盖特殊体型的指定 symbol，不影响装备 `OverrideSymbol`；每个 symbol 单独调用一次。
- `RemoveDefaultCharacter("wilson")`：仅接受 `DST_CHARACTERLIST` 原版角色，同步影响前端选人与服务器 `ValidateSpawnPrefabRequest`，必须做成 `modinfo.lua` 可选配置项并说明旧存档影响。

---

## 2. 技能树注册与同步契约

```lua
local defs = require("prefabs/skilltree_defs")
defs.CreateSkillTreeFor("<c>", skills)
defs.SKILLTREE_ORDERS["<c>"] = orders
defs.SKILLTREE_METAINFO["<c>"].BACKGROUND_SETTINGS = background_settings
if custom_functions ~= nil then
    defs.CUSTOM_FUNCTIONS["<c>"] = custom_functions
end
```

### 必须守住的 5 条硬约束
1. **32 槽位上限**：`CreateSkillTreeFor` 对非 `lock_open`、非 `infographic` 节点从 `rpc_id = 0` 编号，计数达 `32` 即报 `TOO MANY`；当前引擎初次选点与检查只用首个 32-bit 槽，联网节点必须严格 `< 32`。
2. **图结构完整**：恰好 1 个节点声明 `defaultfocus = true`（保证手柄初始焦点）；所有普通节点必须为 `root` 或能通过 `connects`/`locks` 到达，无 `FLOATING` 诊断。
3. **双端回调分工**：
   - `onactivate(inst, fromload)` / `ondeactivate(inst, fromload)` 在服务器 `components/skilltreeupdater.lua` 中执行，必须幂等且不因 `fromload = true` 重复叠加属性。
   - 客户端表现监听 `onactivateskill_client` / `ondeactivateskill_client` 事件，严禁在 UI 中授予权威能力。
4. **图集注册**：在 `modmain.lua` 顶层调用 `RegisterSkilltreeBGForCharacter(atlas, "<c>")`（查找 `<c>_background.tex`）与 `RegisterSkilltreeIconsAtlas(atlas, "<icon>.tex")`（逐个图标注册）。
5. **版本迁移**：已上线节点 ID 视为持久化主键；删改节点前必须提供旧档兼容逻辑，避免读档报错或技能点卡死。

---

## 3. 合规外观变体与 Symbol Override

- **合规边界**：
  - 允许：模组自有编译 `.zip` Build、自有装备/形态的 `AnimState:SetBuild`、`OverrideSymbol`、`ClearOverrideSymbol`、客户端网络字段同步的本地变体切换。
  - 禁止：任何伪造 Klei 官方 `entitlement`、解锁付费官方皮肤、修改官方受限 Build 校验或介入官方交易/掉落体系的代码。
- **层隔离原则**：
  - 装备与形态切换时，清除覆盖只撤销本模组占用的 symbol，避免误清其他装备或第三方模组的覆盖层。
  - 客户端变体状态通过 `net_tinybyte`/`net_hash` 或 Replica 同步，缺失可选资源时安全回退基础 Build，不得隐形或崩溃。

---

## 4. 本地化与角色台词规范

- **必备字符串键**：补齐 `STRINGS.CHARACTER_NAMES.<c>`、`STRINGS.CHARACTER_TITLES.<c>`、`STRINGS.CHARACTER_DESCRIPTIONS.<c>`、`STRINGS.CHARACTER_QUOTES.<c>`、`STRINGS.CHARACTER_SURVIVABILITY.<c>` 与 `STRINGS.CHARACTERS.<C>`（加载 `speech_<c>.lua`）。
- **只写叶子键**：永远按 `STRINGS.NAMES.MYMOD_ITEM = "..."` 精确赋值，严禁覆盖 `STRINGS.NAMES`、`STRINGS.CHARACTERS`、`STRINGS.ACTIONS` 整表。
- **多语言与 `.po`**：大批量翻译在 `modmain.lua` 使用 `LoadPOFile(path, lang)`；严格核对 `%s`、`%d`、`%%`、换行符数量与顺序，防止 `string.format` 运行时崩溃。
- **服务器无关性**：服务器玩法判定严禁依赖本地化后的显示文本。
