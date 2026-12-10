# 饥荒联机版 Mod 零基础教程

不会写代码也能做：跟着下面 5 步，几分钟就能做出自己的武器、工具、护甲、食物或道具，放进游戏里玩。

## 第 1 步：生成 Mod（二选一）

### 方法 A：本机问答向导（推荐）

需要先装 Python 3（Windows 可在微软商店或 python.org 安装）。

1. 打开本仓库文件夹，在地址栏输入 `powershell` 回车（macOS / Linux 打开终端并进入本目录）。
2. 运行：

```bash
python scripts/dst_wizard.py
```

3. 按提示回答几个中文问题：
   - **类型**：武器、工具、护甲、食物或普通物品。
   - **名字**：中文名（如“月光茶”）和英文 ID（如 `moon_tea`，只能用小写字母、数字、下划线；留空会自动起）。
   - **数值**：伤害、耐久、回血等，向导会给出原版参考值。
   - **配方**：从材料清单里选。
   - **保存位置**：直接装进游戏，或先存到本地文件夹。
4. 输入 `0` 返回上一步，`Ctrl + C` 随时退出，不会动到游戏文件。
5. 向导写好文件后会自动做一遍严格检查。如果游戏里已有同名 Mod，会先问你要不要覆盖。

### 方法 B：用网页 AI 生成（不用装 Python）

1. 打开 [prompts/web-chat-starter.md](./prompts/web-chat-starter.md)，复制里面整段提示词。
2. 发给任意网页 AI（DeepSeek、豆包、Kimi、ChatGPT、Gemini 都行），按它的问题回答。
3. 它会给你 `modinfo.lua`、`modmain.lua` 和保存步骤。网页 AI 不能直接写文件，需要你自己新建文件夹，用 **UTF-8** 编码保存。

## 第 2 步：放进 `mods` 文件夹

选了“直接装进游戏”的话，向导会自动找游戏目录，并让你确认。手动放的话，位置是：

| 平台 | `mods` 文件夹位置 |
| :--- | :--- |
| Windows (Steam) | `<Steam安装目录>/steamapps/common/Don't Starve Together/mods/` |
| Windows (WeGame) | 启动器里右键游戏 → 打开安装目录 → `mods/` |
| macOS | `~/Library/Application Support/Steam/steamapps/common/Don't Starve Together/dontstarve_steam.app/Contents/mods/` |
| Linux | `~/.local/share/Steam/steamapps/common/Don't Starve Together/mods/` |

**最常见的坑：文件夹多套了一层。** `modinfo.lua` 必须在你的 Mod 文件夹里直接看到：

```text
✅ 正确                         ❌ 错误（游戏里找不到）
mods/                          mods/
└── moon_tea/                  └── moon_tea/
    ├── modinfo.lua                └── moon_tea/
    └── modmain.lua                    ├── modinfo.lua
                                       └── modmain.lua
```

如果 `mods` 里已经有同名文件夹，先确认是不是别人的 Mod，别直接覆盖。

## 第 3 步：进游戏启用

1. 启动游戏，主菜单点 **模组**，确认能看到你的 Mod。
2. 点 **创建游戏**（或已有存档的 **管理世界**），切到 **模组** 页，勾选你的 Mod。配置先用默认值。
3. 进世界后打开制作栏找配方，做出来试一次。

检查通过只说明代码写法没问题。进游戏亲手试过一次，才算真的做好。

## 第 4 步：和朋友联机

`modinfo.lua` 里这行决定朋友要不要也装这个 Mod：

```lua
all_clients_require_mod = true
```

- 加了新物品、新配方、新贴图或新界面，就必须是 `true`，否则朋友会看不见物品、崩溃或被踢。
- 只改服务器规则、不加任何新东西的小改动，才可能用 `false`。
- 还没发到 Steam 创意工坊？把整个 Mod 文件夹发给每个朋友，让他们原样放进自己的 `mods` 文件夹（同样别多套一层）。

## 第 5 步：崩了怎么办

黑屏、弹红字或退回主菜单时，在仓库根目录运行：

```bash
python dst.py doctor
```

它会找到本机最新的游戏日志，挑出第一条真正导致崩溃的报错（后面的一长串通常是连锁反应），再用中文告诉你大概是什么问题、怎么修。它只读日志，不会改你的游戏文件和存档。

自己改过 `.lua` 之后，可以再跑这两条检查：

```bash
# 语法和联机规则检查
python dst.py lint <你的Mod文件夹> --strict --json

# 检查专服环境和启动参数（只检查，不开服）
python dst.py test <你的Mod文件夹> --dry-run --json
```

想做更大的 Mod（批量物品、合图、专服自动测试、发布到创意工坊），回到 [README](./README.md) 看全部命令。
