# Playbook 08 — 使用 Doctor 排查与修复崩溃（Fix Crash with Doctor）

- **适用范围**：联机/单机启动崩溃、进服闪退、Lua 运行时报错、物品白块/隐形、配方不可见、洞穴分片启动失败。
- **核心铁律**：**只修日志中的第一条有效 Lua 根因，忽略后续连锁报错；严禁无证据盲打 `if x then` 创可贴。**

---

## 第 1 步：收集诊断输入

| 输入项 | 说明 | 填入值 |
|---|---|---|
| `MOD_DIR` | 待排查的 Mod 目录路径 | `[待填]` |
| `LOG_PATH` | 可选；若不传，`dst_doctor.py` 会自动发现最新客户端与专服日志 | `[自动/待填]` |
| `SYMPTOM` | 可选；无 Lua 崩溃但有异常时填：`white-icon` / `recipe-missing` / `caves` / `join-failure` | `[可选]` |

---

## 第 2 步：运行只读日志诊断器 `dst_doctor.py`

1. 自动发现日志并结合 Mod 目录做证据核对：
   ```bash
   python scripts/dst_doctor.py --mod-dir <MOD_DIR> --json
   ```
2. 指定日志文件或无报错症状排查：
   ```bash
   python scripts/dst_doctor.py <LOG_PATH> --mod-dir <MOD_DIR> --json
   python scripts/dst_doctor.py --mod-dir <MOD_DIR> --symptom white-icon --json
   ```
3. 从输出中提取 4 个关键字段（严禁把引擎抛错位置与 Mod 调用位置混淆）：
   - `first_error.headline`（首条根错误正文）
   - `first_error.error_location`（实际抛错文件与行号）
   - `first_error.mod_location`（调用栈中首个 Mod 文件与行号）
   - `diagnoses[0]`（规则 ID、置信度 `high`/`medium`/`low`、修复模板）

---

## 第 3 步：核对图谱 + 受限最小修复

1. 若错误涉及原版组件、方法或事件，先用 `dst_graph.py` 查证精确签名：
   ```bash
   python scripts/dst_graph.py search "<symbol>" --json
   python scripts/dst_graph.py component <component_name> --json
   ```
2. 对照 `WEAK_MODEL_GUARDRAILS.md` 的 15 大高频幻觉表，只修改 `mod_location` 指向的根因代码（如补齐 `if not TheWorld.ismastersim then return inst end`、用 `GLOBAL.rawget` 替代裸全局、把 `net_*` 移到 `SetPristine()` 之前）。
3. **停止线**：若 `dst_doctor.py` 返回 `status: "unknown"`、置信度低且缺少栈帧、或需要大幅重构非模板结构，**立即停止**，输出 `UNKNOWN` 与最小复现信息，不得猜测性乱改。

---

## 第 4 步：回归闭环验收（最多修 3 轮）

1. 静态检查（必跑）：
   ```bash
   python scripts/dst_lint.py <MOD_DIR> --strict --json
   ```
2. 若涉及贴图/白块/动画，补跑：
   ```bash
   python scripts/dst_asset_audit.py <MOD_DIR> --json
   ```
3. 本机有专服时必跑无头加载回归：
   ```bash
   python scripts/dst_test_runner.py <MOD_DIR> --json
   ```
4. 汇报首条根因、改动文件与行号，以及每项检查的真实状态（`PASS` / `FAIL` / `UNKNOWN`）。
