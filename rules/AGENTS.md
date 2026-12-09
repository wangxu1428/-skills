# DST Mod Studio Rules

1. **源码只读，事实优先**：永远把本机 DST 安装目录及 `data/databundles/scripts.zip` 视为只读参考，严禁修改游戏本体文件。所有 API 契约、事件名、组件方法必须先通过 `scripts/dst_graph.py` 查证精确文件与行号，禁止凭记忆编造。
2. **严守端别隔离与合规红线**：
   - 所有代码必须明确区分主机（`TheWorld.ismastersim`）、远端客户端、专用服务器、洞穴分片与前端环境。
   - 仅实现模组自有原创内容与合法 Mod API；严禁编写伪造官方皮肤所有权（entitlement）、绕过付费受限资产校验或破解官方经济系统的代码。
3. **按需加载，避免上下文膨胀**：根据当前任务仅读取最相关的 1–2 个 `dst-*` Skill 及其 `references/`，不预加载全部目录。
4. **交付前必跑实证**：修改或新建 DST Mod 后，必须先运行 `scripts/dst_lint.py` 静态检查与联机同步审计；有本机专服环境时，通过 `scripts/dst_test_runner.py` 做无头加载回归，不把静态检查等同于实机通过。
