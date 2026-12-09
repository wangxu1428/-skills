---
name: dst-character-design
description: 设计与开发《饥荒联机版》（DST）原创可玩角色：角色全栈编排（AddModCharacter/player_common/SGwilson挂钩）、角色技能树（CreateSkillTreeFor/skilltreeupdater/32槽位限制）、合规自定义外观变体与Symbol Override（SetBuild/OverrideSymbol/ExcludeClothingSymbolForModCharacter），以及本地化字符串与角色台词（STRINGS/speech/LoadPOFile）。严格仅限模组自有合法原创资产，严禁伪造官方皮肤所有权。
---

# DST 原创角色、技能树与本地化设计（Character Design）

本 Skill 负责 DST 原创可玩角色的全栈编排，串联角色注册、技能树图结构、模组自有外观覆盖与多语言台词，并严格守住官方皮肤合规边界。

> **合规红线**：本 Skill 仅实现模组自有原创角色、自有编译 Build 与合法 `OverrideSymbol` 外观变体；**严禁**伪造 Klei 官方皮肤所有权（entitlement）、篡改官方受限资产校验或绕过官方交易/掉落体系。

## 覆盖子域

1. `character-authoring`：`MakePlayerCharacter`、`AddModCharacter`、角色肖像/头像/地图图标路径、衣物排除与玩家 SG 增量扩展
2. `skilltree-authoring`：`CreateSkillTreeFor`、节点图校验、`SKILLTREE_ORDERS`、`skilltreeupdater` 双端同步与旧档迁移
3. `skins-symbol-overrides`：模组自有 Build/Symbol 覆盖、多形态切换、对称恢复与缺失回退
4. `localization-speech`：`STRINGS` 叶子键写入、角色 `speech_*.lua`、`.po` 翻译（`LoadPOFile`）与占位符守恒

## 标准工作流

1. **图谱考证基线**：用 `scripts/dst_graph.py` 查阅 `prefabs/player_common.lua`、相近原版角色 Prefab、`prefabs/skilltree_defs.lua` 与 `characterutil.lua`，核对当前版本的注册签名与 UI 资源查找路径。
2. **角色骨架与注册**：
   - 在 `modmain.lua` 仅调用一次 `AddModCharacter(name, gender, modes)`，显式传入 `'FEMALE'` / `'MALE'` / `'ROBOT'` / `'NEUTRAL'` / `'PLURAL'`，避免 `nil` 警告。
   - 按公共段（`common_postinit`：标签、网络变量、地图图标、客户端表现）与主机段（`master_postinit`：三维、初始物品、事件监听、存档）分离实现。
   - 仅向 `SGwilson` / `SGwilson_client` 增量添加状态或 `ActionHandler`，严禁整文件覆盖原版玩家 SG。
3. **技能树编排（可选）**：
   - 调用 `CreateSkillTreeFor` 注册节点，并显式设置 `SKILLTREE_ORDERS`、`SKILLTREE_METAINFO[char].BACKGROUND_SETTINGS` 及按需设置 `CUSTOM_FUNCTIONS`。
   - 保证联网技能节点数 `< 32`（避开当前引擎 32-bit 槽位上限与 `TOO MANY` 告警），且恰好 1 个节点设置 `defaultfocus`。
   - `onactivate`/`ondeactivate` 由服务器 `skilltreeupdater` 执行且必须幂等对称；客户端表现只监听 `onactivateskill_client`/`ondeactivateskill_client`。
4. **合法外观与本地化**：
   - 模组自有外观切换统一通过 `SetBuild` / `OverrideSymbol` / `ClearOverrideSymbol` 成对管理；不希望被衣物覆盖的身体部位调用 `ExcludeClothingSymbolForModCharacter`。
   - 只写带模组前缀的 `STRINGS` 叶子键，绝不覆盖整个 `STRINGS`、`CHARACTERS` 或 `ACTIONS` 表；保留所有 `%s`/`%d` 占位符数量与顺序。
5. **静态与实机验证**：运行 `dst_lint.py` 校验端别与方法声明，`dst_asset_audit.py` 核对立绘/头像/动画 Atlas，`dst_test_runner.py` 验证专服加载与角色生成无报错。

## 核心不变量

- **严格合规**：严禁伪造官方皮肤 entitlement 或篡改官方受限皮肤数据；未实际提供皮肤时不乱写 `STRINGS.SKIN_NAMES`。
- **资产路径契约**：角色大立绘、名字图、头像、自检按钮、讣告与 `<name>.png` 小地图图标必须匹配引擎固定路径（不再使用已废弃的 `images/selectscreen_portraits/`）。
- **技能树图完整**：除 `root` 外每个普通节点必须由 `connects` 或 `locks` 可达，零浮空节点、零循环依赖；节点 ID 进档后不可随意更名。
- **生命周期清理**：死亡、复活、换人（天体传送门重选）和跨洞穴时彻底清理旧角色的监听、子实体与专属 UI。

## 推荐引擎命令

```powershell
# 1. 检索角色与技能树源码契约
python <PLUGIN_DIR>/scripts/dst_graph.py search "AddModCharacter" --json
python <PLUGIN_DIR>/scripts/dst_graph.py search "CreateSkillTreeFor" --json
python <PLUGIN_DIR>/scripts/dst_graph.py search "ExcludeClothingSymbolForModCharacter" --json

# 2. 静态检查与资产审计
python <PLUGIN_DIR>/scripts/dst_lint.py <MOD_DIR> --json
python <PLUGIN_DIR>/scripts/dst_asset_audit.py <MOD_DIR> --json

# 3. 专服加载回归
python <PLUGIN_DIR>/scripts/dst_test_runner.py <MOD_DIR> --json
```

## 交付验收标准

- **全流程生存**：原创角色在主机、专服远端客户端与洞穴中均能正常选人、出生、死亡复活、天体门换人与重连。
- **技能树零诊断**：`CreateSkillTreeFor` 无 `TOO MANY` / `defaultfocus` / `FLOATING` 警告，重选/读档不重复叠加数值。
- **合规与资产完整**：零伪造官方皮肤逻辑，`dst_lint.py` 与 `dst_asset_audit.py` 全部通过，中英文台词无占位符错配。

## 按需参考

- 角色全套 UI 资源路径清单、技能树注册模板、合规外观覆盖与本地化核对表：读取 [references/character-skilltree-appearance.md](references/character-skilltree-appearance.md)。
