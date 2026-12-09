# Playbook 07 — 制作原创可玩角色（Original Character）

- **适用范围**：基于 `AddModCharacter` 与 `MakePlayerCharacter` 创建合规原创角色，含基础三维、初始物品、角色台词与本地化。
- **合规红线**：严格仅使用模组自有原创资产或合法基础复用配置；**严禁**伪造官方皮肤所有权（entitlement）、篡改受限皮肤 Build 或绕过官方校验。
- **停止线**：若需制作 32 槽技能树、全新角色动画 SCML 拆件或专属 HUD，停止并先读 `skills/dst-character-design/SKILL.md` 与 `skills/dst-assets-vfx/SKILL.md`。

---

## 第 1 步：填空表（先向用户收齐）

| 槽位 | 类型 | 约束 / 示例 | 填入值 |
|---|---|---|---|
| `mod_id` | `IDENTIFIER` | 小写字母/数字/下划线，如 `mymod_hero_lin` | `[待填]` |
| `name.zh` / `name.en` | `STRING` | 中英文角色名与称号（非空） | `[待填]` |
| `gender` | `ENUM` | `MALE` / `FEMALE` / `ROBOT` / `NEUTRAL` / `PLURAL` | `[待填]` |
| `base_character` | `ENUM` | 白名单基础参考角色（如 `wilson`） | `[待填]` |
| `health` / `hunger` / `sanity` | `NUMBER` | 基础三维上限（正数，如 `150` / `150` / `200`） | `[待填]` |
| `starting_items` | `ARRAY` | 合法原版 Prefab ID 列表（如 `["torch", "spear"]`） | `[待填]` |
| `custom_assets` | `ASSET_PATH` | 已存在的模组自有立绘/头像/小地图路径（缺图时留空待补） | `[待填]` |

---

## 第 2 步：查图谱 + 生成骨架

1. 核对角色注册与相近原版角色实现：
   ```bash
   python scripts/dst_graph.py search "AddModCharacter" --json
   python scripts/dst_graph.py prefab wilson --json
   ```
2. 准备 `spec.json`：
   ```json
   {
     "schema_version": 1,
     "template": "character",
     "mod_id": "mymod_hero_lin",
     "name": { "en": "Lin", "zh": "阿林" },
     "author": "Player",
     "options": {
       "gender": "NEUTRAL",
       "base_character": "wilson",
       "health": 150,
       "hunger": 150,
       "sanity": 200,
       "starting_items": ["torch"]
     }
   }
   ```
3. 生成骨架：
   ```bash
   python scripts/dst_scaffold.py --spec spec.json --template character --out <MOD_DIR> --json
   ```

---

## 第 3 步：只改 `TODO_EDIT_HERE` 槽位

- 仅修改 `TODO_EDIT_HERE` 标注的三维数值、初始物品、角色台词（`STRINGS.CHARACTERS.<ID>`）与选人界面文案。
- **缺图防呆**：原创角色的选人大立绘、名字图、头像与小地图图标有固定资源路径要求；**绝不凭空编造不存在的 `.tex`/`.xml` 路径**。若模组自有 UI 资产尚未就绪，保留 `TODO_EDIT_HERE` 并在验收报告中明确标注待补资产（此时不可强行 `--install`）。
- **高频避坑**：`AddModCharacter` 必须在 `modmain.lua` 顶层双端执行；服务端属性初始化写在 `master_postinit`，双端共享标签写在 `common_postinit`。

---

## 第 4 步：闭环验收（最多修 3 轮）

1. 静态检查（必跑）：
   ```bash
   python scripts/dst_lint.py <MOD_DIR> --strict --json
   ```
2. 角色资产审计（必跑）：
   ```bash
   python scripts/dst_asset_audit.py <MOD_DIR> --json
   ```
3. 资产完整且本机有专服时补跑 `python scripts/dst_test_runner.py <MOD_DIR> --json`，如实回报 `PASS`/`FAIL`/`UNKNOWN`。
