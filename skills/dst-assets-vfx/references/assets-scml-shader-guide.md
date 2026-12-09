# DST 资产、SCML 拆件动画、FX 与 Shader 实战指南

## 1. UI 图集注册 API 速查（全部须在 `modmain.lua` 顶层执行）

| 注册 API | 键名规则 | 消费场景 | 关键坑点 |
| :--- | :--- | :--- | :--- |
| `RegisterInventoryItemAtlas(atlas, "<img>.tex")` | 带 `.tex` 后缀 | 物品栏、容器、Recipe 产物、Ingredient、小木牌 | **先注册生效且会缓存失败回退**；必须顶层注册且不包在 `ismastersim` 内 |
| `AddMinimapAtlas(atlas)` | 整本 Atlas | `MiniMapEntity:SetIcon` | 进入世界后再注册无效；角色图标默认查 `<char>.png` |
| `RegisterScrapbookIconAtlas(atlas, "<img>.tex")` | 带 `.tex` 后缀 | 图鉴界面 | 仅管图标查找，条目可见性由图鉴数据决定 |
| `RegisterSkilltreeIconsAtlas(atlas, "<icon>.tex")` | `icon` + `.tex` | 技能树按钮 | 每个图标单独注册，未注册会静默落到原版图集显示错图 |
| `RegisterSkilltreeBGForCharacter(atlas, "<c>")` | 自动拼 `<c>_background.tex` | 技能树背景 | 缺失打印 `FIXME` 并显示黑底 |

- **小木牌/画框绘制模组物品**：除 `ATLAS`/`IMAGE` 外，还需声明 `Asset("ATLAS_BUILD", xml, 256)` 并在游戏内实测路径命中。

---

## 2. 人物透明 PNG 拆件与 SCML 动画核心规范

### 2.1 人物拆件铁律
- **原版参考边界**：原版角色素材**仅作位置参考**（symbol 名、画布尺寸、pivot、挂点、遮挡层级），严禁借用原版脸型/发型/服装外观或把原版人物 PNG 作为生图画面参考。
- **头部无脖子**：`headbase` 与帽子版头部止于完整下颌与后脑轮廓，不画颈柱、衣领或肩膀；领口/颈部连接在躯干侧处理。
- **关节补全与画布锁定**：被遮挡的关节边缘向外补全约部件长度的 10%–15% 防转动露缝；原模板替换时锁定像素尺寸与 `pivot_x/pivot_y`，保留透明留白（勿紧裁导致 pivot 漂移）；长发/蓬裙确需扩画布时必须保留语义原点并显式换算新 pivot。

### 2.2 SCML 数据与动作审计要点
- **源工程 vs 烘焙产物**：源工程保留骨骼（`bone_ref`）与补间；烘焙参考才是 `curve_type="instant"` 逐帧 `object_ref`。绝不把反编译 SCML 当二次编辑源。
- **世界原点（Ground Contact）**：地面物、建筑与落地 FX 的 pivot 必须位于**主体与地面实际接触线**，允许阴影与透明留白延伸到原点下方。
- **安全路径与尺寸**：图片路径一律使用正斜杠相对路径（拒绝绝对路径、UNC、`..` 与指向目录外的符号链接）；PNG 声明尺寸须为正整数且与实际文件一致（空白 `100x100` PNG 可能是合法 symbol 占位，勿误判为损坏）。
- **自动化验证**：每次修改 SCML 或 PNG 后必跑 `python <PLUGIN_DIR>/scripts/dst_asset_audit.py <MOD_DIR> --json`。

---

## 3. 饥荒手绘贴图视觉要点

- **轮廓优先**：在 1x 游戏显示尺寸用黑白剪影验证可读性，比例略夸张但保持结构逻辑。
- **线稿与色块**：近黑色变宽手绘线（受力、接缝、遮挡处加重，亮面减弱）；大面积压低彩度，高彩度集中在宝石、眼睛、火焰或交互部位；避免照片噪点与柔滑 3D 渐变。
- **透明边检查**：在浅色、深色与棋盘格三种背景下检查白边/杂色半透边。

---

## 4. FX、VFX 与音频/相机边界

| 类型 | 选型与生命周期规则 |
| :--- | :--- |
| **普通序列帧 FX** | 轻量 FX Prefab + `animover` 移除；纯客户端可推导时本地生成，不占网络实体名额 |
| **跟随/粒子 VFX** | 部位跟随用 `Follower`；大批量粒子才用 `VFXEffect`；`Bloomer`/`ColourAdder`/`Light` 优先挂独立子实体防污染本体 |
| **音频** | 循环音必须使用唯一稳定句柄并在所有退出/移除路径 `KillSound`；全局 `RemapSoundEvent` 须支持恢复 |
| **相机震动** | 按目标客户端距离与强度执行 `CameraShake`，严禁多人事件仅打到主机 `ThePlayer`；镜头接管必须有异常恢复路径 |

---

## 5. DST Shader 五大管线与编译契约

| 目标 | 绑定 API | 关键限制 |
| :--- | :--- | :--- |
| 世界 `AnimState` Bloom | `AnimState:SetBloomEffectHandle()` | **仅替换 `RENDERPASS.BLOOM`**，不替换主渲染；禁把 `ground`/`ocean`/`minimap.ksh` 借作普通实体 shader |
| UI 动画 | `UIAnim:GetAnimState():SetDefaultEffectHandle()` | 适用于 UI `AnimState` |
| UI 图片/HUD | `Image:SetEffect()` + `SetEffectParams()` | 保持预乘 Alpha；缩放透明度同步缩放预乘 RGB |
| GPU 粒子 | `VFXEffect:SetRenderResources()` | 区分 `vfx_particle_add`（预乘）与 `vfx_particle_reveal` 契约 |
| 全屏后处理 | `AddModShadersInit()` + `AddModShadersSortAndEnable()` | `PostProcessor` 晚于 `modmain.lua` 创建，必须在回调内读 `GLOBAL.PostProcessor`；普通 uniform 依次 `AddUniformVariable` → `SetEffectUniformVariables` → `SetUniformVariable` |

### 编译与旧式 GLSL 铁律
- 仅使用旧式 GLSL：`attribute`、`varying`、`texture2D`、`gl_FragColor`；禁用 `#version`、`layout`、`in`/`out` 与 UBO；VS/PS 的 `varying` 名称类型维度完全一致，`SAMPLER[n]` 大小匹配实际绑定数。
- 路径传递：`Asset("SHADER", "shaders/name.ksh")` 用相对路径；运行时传给引擎的路径用 `GLOBAL.resolvefilepath(...)`。
- 编译命令（零硬编码，通过 `DST_GAME_HOME` 定位）：
  ```powershell
  & "$env:DST_GAME_HOME\mod_tools\tools\bin\ShaderCompiler.exe" -little <name> <vertex.vs> <fragment.ps> <name.ksh> -oglsl
  ```
- 调试先让片元原样输出 `SAMPLER[0]` 排除黑屏，再逐步叠加数学与 uniform。
