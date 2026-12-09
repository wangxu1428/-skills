# DST 运行环境、PostInit Hook 与发布契约

---

## 1. 四大入口与三种加载环境

| 文件 / 方式 | 运行环境 | 缓存与返回值 | 典型用途 |
| :--- | :--- | :--- | :--- |
| `modinfo.lua` | 无元表裸沙箱（仅 `folder_name`、`locale`、`ChooseTranslationTable`） | 读取顶层赋值字段 | 元数据、兼容标志、`configuration_options`、`mod_dependencies` |
| `modmain.lua` | `mods.lua` 构造的模组环境（含 `GLOBAL` 及运行时注册 API） | 忽略返回值 | `PrefabFiles`、`Assets`、RPC/Replica/Action/Hook 注册 |
| `modworldgenmain.lua` | 世界生成与建服前端部分加载（无 `TheWorld`/玩家） | 忽略返回值 | TaskSet、Room、Tile、世界生成预设与世界选项 |
| `modservercreationmain.lua` | 建服前端部分加载（无运行中世界） | 忽略返回值 | 建服界面与服务器创建阶段注册 |
| `modimport(path)` | 复用调用入口的 `env`（`setfenv`） | 不写入 `package.loaded`，丢弃返回值 | 拆分 `modmain` 中的注册文件 |
| `require(modname)` | Lua 全局环境（无 `GLOBAL`，直接访问 `Class`/`TheWorld`） | 按模块名缓存在 `package.loaded` | Prefab、Component、Replica、SG、Brain、Widget、纯库 |

### `modinfo.lua` 裸沙箱安全写法
- **禁用**：`ipairs`、`pairs`、`next`、`table.insert`、`math.*`、`tostring`、`tonumber`、`type`、`print`、`setmetatable`、`require`。
- **安全替代**：用数值 `for i = 1, #list do dst[#dst + 1] = list[i] end`；字符串值本身带有元表，可直接调用 `("v%s"):format(ver)` 或 `s:upper()`。
- **安装模型互斥表**：
  - 纯客户端 UI：`client_only_mod = true`, `all_clients_require_mod = false`（不支持 `mod_dependencies`）
  - 全端内容（含自定义 Prefab / 资产 / netvar / RPC / Action）：`client_only_mod = false`, `all_clients_require_mod = true`
  - 纯服务端逻辑（无客户端新资产/Prefab/RPC）：`client_only_mod = false`, `all_clients_require_mod = false`
- 注意：DST Lua 加载器不识别 `server_only_mod` 字段。

### `GLOBAL`、`__STRICT` 与 `GetModConfigData`
- `strict.lua` 会拦截对未声明全局变量的读取并抛出 `variable 'X' is not declared`。
- 在 `modmain.lua` 中，建议显式局部化所需全局（如 `local TheNet = GLOBAL.TheNet`），或仅在明确需要时使用 `GLOBAL.setmetatable(env, { __index = function(_, k) return GLOBAL.rawget(GLOBAL, k) end })`（注意用 `rawget` 避免触发 `__STRICT`）。
- 探测可选全局或第三方 Mod 变量必须使用 `GLOBAL.rawget(GLOBAL, "SYM")`（在 `require` 模块中为 `rawget(_G, "SYM")`）。
- `GetModConfigData(key)` 在 `modmain` / `modimport` 中自动绑定当前 `modname`；在 `require` 模块中应由 `modmain` 读取后以纯数据表传入，避免硬编码 `modname`。

---

## 2. 玩家初始化与 PostInit Hook 选择表

`AddPlayerPostInit(fn)` 本质是 `AddPrefabPostInitAny` + `inst:HasTag("player")`：世界内**每生成一个实体**（包括 FX、物品、classified、音效辅助实体）都会在主机和每个客户端创建闭包与 `xpcall`。除非确实需要“在角色 `master_postinit` 之后且 `OnLoad` 之前同步执行”，否则应优先挂在玩家专属组件上：

| 阶段（`prefabs/player_common.lua`） | 推荐组件钩子（玩家专属） | 执行端 | 适用场景 |
| :--- | :--- | :--- | :--- |
| `SetPristine` 之前（公共段） | `playervision`、`playerspeedmult`、`skilltreeupdater` | 主机 + 所有客户端 | 添加 pristine 标签、挂在玩家上的 `net_*` 及客户端 `dirty` 监听 |
| `SetPristine` 后、`master_postinit` 前 | `playerlightningtarget`、`playerinspectable` | 仅主机 | 添加服务端权威组件与存档逻辑（避免覆盖角色专属数值） |
| `OnSetOwner`（所有权建立） | `playercontroller`、`playeractionpicker` | 主机 + 拥有者客户端 | 本机输入、相机、HUD 交互（必须幂等可重入并清理监听） |
| 角色已定且允许延后 0 帧 | 上述回调内 `inst:DoTaskInTime(0, fn)` | 对应端 | 读取 `inst.prefab` 或角色最终数值（注意晚于 `OnLoad`） |
| 必须晚于 `master_postinit` 且早于 `OnLoad` | `AddPlayerPostInit(fn)` | 主机 + 所有客户端 | 同步修改角色专属属性并影响读档（写注释说明理由并尽早 return） |

> 针对少数特定角色，直接 `AddPrefabPostInit("wilson", fn)`；切勿遍历 `DST_CHARACTERLIST` 注册，否则会漏掉后加载的 Mod 角色。

### `AddClassPostConstruct` vs `AddGlobalClassPostConstruct`
- 普通返回类表的模块（`widgets/*`、`screens/*`、`components/*`）：`AddClassPostConstruct("widgets/statusdisplays", function(self, ...) ... end)`。
- 直接写全局而无 `return` 的类文件（如 `entityscript.lua` 的 `EntityScript`）：`AddGlobalClassPostConstruct("entityscript", "EntityScript", function(self, ...) ... end)`。
- 两者只包装构造函数 `_ctor`，对已存在实例无效。

---

## 3. 无损函数包装模板（保留 `...` 与含 `nil` 多返回值）

```lua
local select = GLOBAL.select
local unpack = GLOBAL.unpack

local function PackArgs(...)
    return { n = select("#", ...), ... }
end

-- 场景 A：仅在原函数之前介入（尾调用天然保留全部返回值）
AddComponentPostInit("health", function(self)
    local old_DoDelta = self.DoDelta
    self.DoDelta = function(self, amount, ...)
        if self.inst:HasTag("mymod_shielded") and amount < 0 then
            amount = amount * 0.5
        end
        return old_DoDelta(self, amount, ...)
    end
end)

-- 场景 B：需要在原函数之后读取/处理结果（防止中间 nil 截断多返回值）
AddComponentPostInit("combat", function(self)
    local old_GetAttacked = self.GetAttacked
    self.GetAttacked = function(self, ...)
        local ret = PackArgs(old_GetAttacked(self, ...))
        if ret[1] then
            self.inst:PushEvent("mymod_post_attacked")
        end
        return unpack(ret, 1, ret.n)
    end
end)
```

同样适用于 `State.onenter(inst, ...)`、`State.onexit(inst, ...)`、`Widget:OnControl(...)`、`Action.fn(act)` 等一切回调字段。

---

## 4. 创意工坊发布前检查单

1. **元数据准确**：`api_version = 10`（或以当前 `MOD_API_VERSION` 为准）、`dst_compatible = true`、版本号递增、`icon_atlas`/`icon` 文件真实存在且为合法 TEX/XML。
2. **安装模型匹配**：凡含新 Prefab、资产、`net_*`、`AddReplicableComponent`、自定义 `Action` 或 `ModRPC`，必须 `all_clients_require_mod = true` 且 `client_only_mod = false`。
3. **配置项向后兼容**：不随意重命名已发布的 `configuration_options` 键名；读取配置时对未知/缺失值提供安全回退。
4. **旧档与禁用安全**：禁用 Mod 后旧档仍可进入（除非明确声明不可卸载），模组自定义组件不使用 `add_component_if_missing = true`。
5. **打包目录纯净**：剔除 `.git/`、临时日志、未压缩 PSD/源工程、缓存数据库与调试热键；确保无硬编码本机路径。
6. **自动化验收通过**：`dst_lint.py` 零 P0、`dst_asset_audit.py` 通过（如有资产）、`dst_test_runner.py` 无头专服加载零报错。
