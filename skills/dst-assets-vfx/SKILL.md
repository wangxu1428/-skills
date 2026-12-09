---
name: dst-assets-vfx
description: 制作与审计《饥荒联机版》（DST）美术、动画、特效、音频与着色器资源：动画/Build/Bank/Atlas注册（Asset/RegisterInventoryItemAtlas/ATLAS_BUILD）、人物SCML透明PNG拆件与规范（无脖子/pivot对齐/原版位置参考边界）、SCML动作制作与结构审计（source与baked模式/33ms节拍/接地原点）、手绘贴图风格规范、FX/VFX粒子生命周期、音频与相机震动（SoundEmitter/RemapSoundEvent/CameraShake）以及旧式GLSL Shader管线与ShaderCompiler.exe编译（.vs/.ps/.ksh/PostProcessor）。集成 scripts/dst_asset_audit.py 自动化审计。
---

# DST 资产、SCML 动画、FX 与 Shader 管线（Assets & VFX）

本 Skill 统管 DST Mod 的全部视听与渲染资源管线，强调**「源文件 → 官方编译产物 → Asset 声明 → 运行时契约」**四层严格对齐，并接入 `scripts/dst_asset_audit.py` 实现 SCML、透明 PNG 与 XML/TEX Atlas 自动化审计。

## 覆盖子域

1. `assets-animation-atlas`：`Asset` 声明、Bank/Build/Animation/Symbol 命名空间、`RegisterInventoryItemAtlas`、`AddMinimapAtlas` 与小木牌 `ATLAS_BUILD`
2. `character-parts`：人物三视图拆透明 PNG 部件、无脖子规范、关节补全、画布/pivot 对齐与原版位置参考红线
3. `make-scml-animation`：SCML 源工程与烘焙参考区分、33ms 节拍、接地世界原点、方向/镜像契约与 XML 引用一致性
4. `texture-style`：饥荒手绘视觉语言（黑白剪影、变宽近黑线稿、低彩度大块面+高彩度焦点、alpha 边清理）
5. `fx-vfx-authoring`：轻量 AnimState FX、`Follower`、光照/`Bloomer`/`ColourAdder` 与 `VFXEffect` 粒子生命周期
6. `audio-camera-effects`：`SoundEmitter` 循环音句柄、`RemapSoundEvent`、按距离触发的客户端 `CameraShake` 与防重播
7. `shader-authoring`：5 类渲染管线（世界 Bloom、`UIAnim`、`Image`、`VFXEffect`、单/多 Pass `PostProcessor`）、旧式 GLSL 约束与 `ShaderCompiler.exe`

## 标准工作流

1. **先定运行时契约**：用 `scripts/dst_graph.py` 检索同类原版资源的 `SetBank`/`SetBuild`/`PlayAnimation`/`OverrideSymbol` 或 Atlas/Shader 调用点，确认精确名称与管线。
2. **源资产制作与规范对齐**：
   - **人物拆件**：以用户三视图决定全部外观，原版角色仅作 symbol/尺寸/pivot 位置参考（严禁把原版人物图作为生图画面参考）；头部一律**不带脖子**，关节遮挡处外延 10%–15% 防露洞。
   - **SCML 动作**：只编辑可维护的源 SCML（不二次修改反编译烘焙 SCML）；落地物/建筑/FX 的世界原点必须落在**主体与地面实际接触线**，不按画布底边或 alpha 最低点机械设 pivot。
   - **UI 图集**：在 `modmain.lua` 顶层注册 `RegisterInventoryItemAtlas(atlas, "<img>.tex")`（避开未注册回退被缓存的坑），同时声明 `Asset("ATLAS", ...)` 与 `Asset("IMAGE", ...)`。
3. **官方工具编译（禁止伪造二进制）**：使用 DST Mod Tools 编译 SCML、TEX/XML 与 `.ksh`（`ShaderCompiler.exe -little <name> <vs> <ps> <out.ksh> -oglsl`）；工具不可用时如实报告阻塞，严禁手改二进制容器。
4. **自动化资产审计**：运行 `scripts/dst_asset_audit.py <MOD_DIR> --json`，自动核查 SCML 的 folder/file 引用、PNG 尺寸与透明通道、路径安全、XML/TEX 对应关系及大小写一致性。
5. **表现与联机隔离校验**：确认 FX/音效/相机不承担权威伤害判定、不因客主机预测重复触发、拥有者移除或返回主菜单时彻底清理。

## 核心不变量

- **四命名空间独立**：`bank`、`build`、`animation`、`symbol` 不可混为一谈；XML `<Element name>`、TEX 路径与 Lua 调用大小写 100% 一致。
- **图集顶层注册**：`GetInventoryItemAtlas` 会缓存失败回退值，必须在 `modmain.lua` 顶层注册，不得延迟到 PostInit 或 UI 构造时注册。
- **Shader 管线严禁混用**：DST 仅支持旧式 GLSL（`attribute`/`varying`/`texture2D`/`gl_FragColor`，禁 `#version`/`in`/`out`）；`SetBloomEffectHandle` 只替换 `RENDERPASS.BLOOM`，不替换世界实体主渲染；`PostProcessor` 仅在 `AddModShadersInit`/`AddModShadersSortAndEnable` 回调内读取 `GLOBAL.PostProcessor`。
- **循环资源必有归属**：循环 FX、循环音效（稳定句柄 `KillSound`）和相机接管必须绑定明确拥有者与全退出清理路径。

## 推荐引擎命令

```powershell
# 1. 自动化审计 SCML 引用/时序、透明 PNG 部件与 XML/TEX Atlas 完整性
python <PLUGIN_DIR>/scripts/dst_asset_audit.py <MOD_DIR> --json

# 2. 检索原版动画、图集注册与 Shader 绑定范例
python <PLUGIN_DIR>/scripts/dst_graph.py search "RegisterInventoryItemAtlas" --json
python <PLUGIN_DIR>/scripts/dst_graph.py search "AddModShadersInit" --json

# 3. 联动 Lua 静态检查，核对 Assets 声明与调用端别
python <PLUGIN_DIR>/scripts/dst_lint.py <MOD_DIR> --json
```

## 交付验收标准

- **编译与审计通过**：所有 `.ksh` / TEX / XML / anim 均由官方 Mod Tools 生成，`dst_asset_audit.py` 零缺图、零越界路径、零尺寸失配。
- **视觉与接地正确**：人物拆件无脖子且关节转动不露缝；落地物/建筑 pivot 贴合实际接地线；浅/深/棋盘背景无白边杂色。
- **表现无串扰**：FX、循环音效与相机震动在远端客户端不因预测双播，拥有者移除或中断时完全清理。

## 按需参考

- UI 图集注册速查、人物拆件/SCML 审计细则、手绘贴图原则、FX/音频规范与 5 类 Shader 管线对照表：读取 [references/assets-scml-shader-guide.md](references/assets-scml-shader-guide.md)。
