# DST Mod Studio 演进路线图（v3.5 – v5.0）

在 **v3.0** 完成「多厂商大模型 API 接入中心 + Web 内置受限槽位 3 轮自愈 + 实机无头专服回归 + 一键 `.zip` 好友分享打包」之后，后续版本继续严格遵循四条架构铁律：

1. **100% 纯 Python 标准库零强依赖**：确保零基础玩家双击 `start_studio.bat` / `./start_studio.sh` 开箱即用。
2. **极窄上下文预算与图谱按需注入**：守住首轮路由约 `824 tokens` 的轻量化红线，按需通过 `dst_graph.py` 抽取原版 API 契约。
3. **确定性骨架主导、AI 受限填槽**：主客机同步安全（`SetPristine()` / `ismastersim` / `Replica` / `net_*` / `AddModRPCHandler`）由确定性引擎锁死，AI 仅在受限槽位内编码。
4. **有界自愈与可回滚熔断**：静态审计自愈上限 3 轮，运行时专服热自愈上限 2 轮，超限自动原子回滚并标 `NEEDS_REVIEW`。

---

## v3.0 已预埋的 3 个跨版本架构钩子（P0 ✅）

- **三段式槽位定址与行号反查表**：`dst_slot_agent.py` 已采用 `<rel_path>::<scope>::<slot_name>`（兼容旧 `#slot_N` 别名），输出 `slot_line_map` 并提供 `lookup_slot_by_line(...)`，供 v3.5 专服堆栈反查肇事槽位。
- **可插拔 `VerifyResult` 校验流水线**：`dst_slot_agent.py` 默认挂载 Stage 1（`static_lint`）与 Stage 2（`asset_audit`），v3.5 只需追加 Stage 3（`runtime_server`）而无需改写状态机主循环。
- **提供商 `capabilities` 能力标签**：`dst_llm_hub.py` 预设与持久化配置均包含 `capabilities`（`chat` / `stream` / `vision` / `image_gen`），为 v4.5 文生图与界面报错截图诊断复用同一套密钥底座。

---

## 阶段全景规划

| 版本 | 核心里程碑定位 | 重点模块 | 验收闭环标准（DoD） |
| :--- | :--- | :--- | :--- |
| **v3.5**（真机闭环） | 无头专服探针冒烟与运行时崩溃热自愈 | 升级 `dst_test_runner.py` / `dst_doctor.py` / `dst_tex_packer.py`，新增 `dst_smoke_probes.lua`、`tests/bench_guardrails.py` | 隔离专服自动执行生成/穿戴/交互/存读档冒烟，动态崩溃自动经医生开药反向热修（上限 2 轮）；校准 KTEX 预乘 Alpha 并新增 Web 64x64 物品栏背景框 Canvas 预览 |
| **v4.0**（复杂跃迁） | 契约先行的多文件蓝图与复杂机制编排 | 新增 `dst_blueprint_dag.py`，升级 `dst_lint.py`（v2 跨文件审计） | 推出 Mod Spec v2，先确定性冻结 Component / Replica / RPC / EventBus / StateGraph / Brain / Widget 跨文件契约，再按 DAG 拓扑序分片填槽；静态审计 RPC 参数校验与跨文件事件闭环 |
| **v4.5**（美术打通） | 纯标准库多模态美术清洗与基础骨骼换皮 | 新增 `dst_art_pipeline.py`、`dst_scml_templater.py`、`data/base_rigs/` | 复用 `dst_llm_hub.py` 调文生图/本地 ComfyUI，纯标准库 `zlib`/`struct` 实现抠图去边与 64x64 打包直出 `.tex`+`.xml`；内置 5 套合规自绘基础骨骼换皮模板 |
| **v5.0**（常青生态） | 跨官方版本自动热迁与多 Mod 冲突雷达 | 新增 `dst_migrator.py`、`dst_conflict_radar.py`、`dst_workshop_prep.py` | Klei 更新破坏 API 后自动基于 `dst_snapshot.py` Diff 生成最小兼容补丁；批量扫描多 Mod 破坏性 Hook/Prefab/RPC 冲突并输出加载权重与胶水补丁；工坊发布合规终检 |
