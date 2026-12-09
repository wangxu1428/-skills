# Weak Model Guardrails — DST Mod 弱模型零幻觉防呆规范

面向小参数 / 免费大模型（如 7B–32B）与低上下文会话。核心原则：**用确定性脚本生成骨架，只在限定槽位填空，用静态检查与日志诊断闭环自修，绝不凭记忆手搓 DST API。**

---

## 一、弱模型 3 步铁律

### 第 1 步：生成骨架（禁止空文件手搓）
1. 先按文末路由表只读 **1 份** `playbooks/` 剧本；每次只做一类功能。
2. 优先用确定性脚手架生成目录与代码，或用交互向导生成 Spec：
   - 查看可用模板：`python scripts/dst_scaffold.py --list-templates`
   - 从 Spec 生成骨架：`python scripts/dst_scaffold.py --spec <spec.json> --out <MOD_DIR> --json`
   - 零代码交互向导：`python scripts/dst_wizard.py`
3. 核对任何原版 API、组件方法或同类 Prefab，必须查本机只读图谱（绝不修改游戏目录或 `scripts.zip`）：
   - 首次或游戏更新后建索引：`python scripts/dst_graph.py build`
   - 查符号/全文：`python scripts/dst_graph.py search "<symbol>" --json`
   - 查组件与 Replica：`python scripts/dst_graph.py component <component_name> --json`
   - 查同类实体：`python scripts/dst_graph.py prefab <prefab_name> --json`

### 第 2 步：只改 `TODO_EDIT_HERE` 槽位
1. 仅修改骨架中显式标注的 `TODO_EDIT_HERE` 区域；其余构造顺序、端别分支与注册结构**一字不改**。
2. 严守槽位类型约束：
   - `NUMBER`：有限范围内的数值（禁止 `NaN`/负数耐久/越界吸收率）。
   - `IDENTIFIER`：小写字母/数字/下划线，统一带 Mod 前缀。
   - `ENUM`：仅从剧本或模板白名单选择。
   - `ASSET_PATH`：仅填白名单基础资产或已存在的模组自有资源路径。
   - `PATTERN`：仅选用剧本给出的安全代码片段模板并填参。
3. **禁止越界**：不得在槽位外擅自新增文件、`require`、PostInit Hook、RPC、全局变量或自由发挥 Lua 逻辑。
4. **遇阻即停**：需求超出已有槽位时，停止并说明“需要扩展骨架”；图谱中查不到 API 证据时，标为 `UNKNOWN` 并停止该项，严禁瞎编参数。

### 第 3 步：跑 `dst_lint.py` / `dst_doctor.py` 闭环自修
1. 静态语法与联机审计（必跑）：
   `python scripts/dst_lint.py <MOD_DIR> --strict --json`
2. 游戏报错或闪退时，先跑只读日志诊断器定位**首条有效根因**：
   `python scripts/dst_doctor.py --mod-dir <MOD_DIR> --json`
   （也可显式指定日志：`python scripts/dst_doctor.py <log_path> --mod-dir <MOD_DIR> --json`）
3. 自修循环：**读首条根因 → 用 `dst_graph.py` 查证 API → 仅在对应槽位内修改 → 重跑 `dst_lint.py`**。最多修 **3 轮**；3 轮未清零或需改槽位外结构时立即停止并报告。
4. 按需补充验收：
   - 含自定义贴图/动画/SCML：`python scripts/dst_asset_audit.py <MOD_DIR> --json`
   - 本机有 DST 专服：`python scripts/dst_test_runner.py <MOD_DIR> --json`

---

## 二、15 大弱模型高频幻觉 API 速查表（❌错误 vs ✅正确）

| # | ❌ 弱模型常见错误写法 | ✅ 正确写法与契约 |
|---:|---|---|
| 1 | 新制作配方沿用旧 `AddRecipe(...)` | 新配方用 `AddRecipe2(...)`（角色配方可用 `AddCharacterRecipe`），并用图谱核对签名 |
| 2 | 新增制作分类沿用已废弃的 `AddRecipeTab(...)` | 使用 `AddRecipeFilter(...)` 并将配方挂入对应过滤器 |
| 3 | 用 `AddRecipe2` 注册烹饪锅料理 | 锅料理必须用 `AddCookerRecipe("cookpot", recipe)`（及按需 `"portablecookpot"`） |
| 4 | 用 `AddCookerRecipe` 注册工作台制作配方 | 工作台/科技制作配方必须用 `AddRecipe2` |
| 5 | 服务端/专服逻辑里直接读 `ThePlayer` | 专服无本地玩家；服务端必须使用经校验的事件/回调传入玩家参数（`doer`/`owner`） |
| 6 | 客户端回调里读 `inst.components.foo` | 客户端只能读 `inst.replica.foo`、`net_*` 网络变量或 `inst:HasTag(...)` |
| 7 | `modmain.lua` 中裸读可能未声明的全局 `X` | 已知全局写 `GLOBAL.X`；可选全局用 `GLOBAL.rawget(GLOBAL, "X")` 防 `__STRICT` 崩溃 |
| 8 | 在 `modworldgenmain.lua` 访问 `TheWorld` / `ThePlayer` | WorldGen 阶段不存在运行时世界和玩家对象，严禁访问 |
| 9 | 在 `inst.entity:SetPristine()` 之后才做双端共享初始化 | 动画/物理/Tag/网络变量等双端共享初始化必须在 `SetPristine()` **之前**完成 |
| 10 | 在 `SetPristine()` 之后才声明 Prefab 的 `net_*` 变量 | 所有端必须在 `SetPristine()` 之前按完全一致的顺序、名称和类型声明 `net_*` |
| 11 | 实体已经实例化后才调用 `AddReplicableComponent` | 必须在 `modmain.lua` 顶层提前注册 `AddReplicableComponent("...")` |
| 12 | 用 `net_event` 存储重连后仍需保留的持久状态 | `net_event` 只发瞬时触发信号；持久同步状态用 `net_bool`/`net_float` 等 + `OnSave`/`OnLoad` |
| 13 | 客户端直接调用 `AddModRPCHandler` 来发请求 | `AddModRPCHandler` 仅注册服务端处理器；客户端用 `SendModRPCToServer` 发送且服务端必校验 |
| 14 | 把实体 `OnLoadPostPass` 与组件 `LoadPostPass` 写成同签名 | 实体为 `inst.OnLoadPostPass(inst, newents, data)`；组件为 `Component:LoadPostPass(newents, data)` |
| 15 | 读档时直接用 `Ents[guid]` 恢复跨实体引用 | `OnSave` 返回 `refs` 表；在 `PostPass` 中通过 `newents[guid]` 安全恢复并容忍缺失 |

---

## 三、端别与合规红线

- **主机隔离**：所有权威组件与数值结算必须放在 `if not TheWorld.ismastersim then return inst end` 之后。
- **双端一致**：`AddRecipe2`、`AddCookerRecipe`、容器布局参数、`AddReplicableComponent`、`RegisterInventoryItemAtlas` 不得只放进主机分支。
- **Hook 保真**：包装原版函数必须完整透传参数与返回值；不确定签名先查 `dst_graph.py`。
- **绝对合规**：仅制作原创 Mod 内容与合法 Mod API；严禁伪造官方皮肤所有权（entitlement）、篡改受限皮肤 Build 或绕过官方校验。

---

## 四、快速路由表（每次只读 1 份剧本）

| 任务场景 | 剧本路径 | 首选命令 | 备选深读 Skill（按需） |
|---|---|---|---|
| 改原版数值/倍率 | `playbooks/01-tweak-numbers.md` | `dst_scaffold.py` (`tweak`) | `dst-gameplay-survival` |
| 做自定义武器 | `playbooks/02-custom-weapon.md` | `dst_scaffold.py` (`weapon`) | `dst-behavior-combat` |
| 做烹饪锅料理 | `playbooks/03-custom-food.md` | `dst_scaffold.py` (`food`) | `dst-gameplay-survival` |
| 做箱子/工作台建筑 | `playbooks/04-structure-container.md` | `dst_scaffold.py` (`structure`) | `dst-gameplay-survival` |
| 做护甲/穿戴装备 | `playbooks/05-armor-equipment.md` | `dst_scaffold.py` (`armor`) | `dst-gameplay-survival` |
| 做限时 Buff 技能 | `playbooks/06-buff-skill.md` | `dst_scaffold.py` (`buff`) | `dst-gameplay-survival` |
| 做原创可玩角色 | `playbooks/07-original-character.md` | `dst_scaffold.py` (`character`) | `dst-character-design` |
| 排查/修复游戏崩溃 | `playbooks/08-fix-crash-with-doctor.md` | `dst_doctor.py` | `dst-qa-verification` |

---

## 五、诚实交付报告规范

每项检查必须按实际执行结果如实标注，**严禁把静态 lint 通过伪装成实机通过，严禁把 `UNKNOWN` 写成 `PASS`**：
- `PASS`：命令已真实运行且返回通过。
- `FAIL`：命令已运行且检出错误/警告（附首条错误与文件行号）。
- `UNKNOWN`：本机缺环境（如无专服/无 `scripts.zip`）、命令未运行或图谱无证据。
