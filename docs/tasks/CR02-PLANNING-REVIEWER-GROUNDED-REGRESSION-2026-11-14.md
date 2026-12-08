# Planning Reviewer 逐项源码依据回归（2026-11-14）

本任务由用户授权离线推进，先验证四组单错误与合法对照判据，再做最小提示补丁；不调用真实模型。唯一 checkout 为 `C:/Users/50469/specflow-h04-f03-20261023`。

生产只允许修改 `src/specflow/planning/protocol.py` 中 `S3ProviderProfile.review_prompt`。新增测试为 `tests/planning/test_reviewer_grounding.py` 及 `fixtures/reviewer_grounded_regression.json`。schema、协议版本、acceptance、Worker、持久化与业务实现保持现有合同；保留所有其他 WIP。不提交、推送或部署。

材料与判据先冻结在 [独立工作目录](C:/Users/50469/Documents/Codex/2026-11-12/astra-high-specflow-goal-c-users/work/reviewer-grounded-regression/CONTRACT.md)。真实 08 请求、响应及已发布方案只读，原空 accept 仍按原判保留。case_id 到期望的映射只供 oracle，不作为 Reviewer 能力实现，也不进入发送内容。

验收包括四类错误、整体合法及措辞/位置/日期/offset/跨 work item/合成 source 变体的判据区分；真实 `ReviewResult` 解析、五绑定、引用与候选位置的机械检查；助手语义审查单独记录；新 prompt 通过真实 Worker+MockTransport 到达 Reviewer wire，覆盖 revise→accept、reject、错误绑定、相关交付预算与旧 profile bytes/hash。仅运行影响范围内门禁和变更 Python 的 Ruff。

现有合法 `accept / issues=[]` 必须仍允许。自由文本 issues 可表达定位、公开要求与已接受原文支持，但不新增强制结构字段。离线只能证明材料、判据和传输/接受合同；真实模型发现错误的改善为 `NOT_OBSERVABLE`。新默认注册会改变有效 profile 摘要；旧明确冻结配置可原样验证，不承诺旧任务用新默认 registry 无缝 resume。
