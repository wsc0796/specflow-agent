# RSI领域最小接点

2026-11-12。沿DESIGN-20261111-v0.2的03/04/07与根已核定分工，不增加运行时或产品范围。仅冻结公共执行与拟独立RSI领域的接点；本文不是功能完成或回归PASS。

## 文件归属

根正式移交后，RSI Sol/xhigh仅写新增`src/specflow/planning/improvements.py`、必要的`improvement_assets.py`及`tests/planning/test_improvements.py`/`test_improvement_generations.py`。Core独占公共schema/迁移/Service/Worker/API/receipt及新input冻结。RSI领域不得创建第二Worker、绕原guard调用模型，或修改宿主AGENTS/已安装技能/工具/Harness源码。

## 构造与系统生成

```python
Improvements(planning_service, *, regression_runner, case_manifest)

prepare_generation_in_tx(conn, context: dict, command: dict) -> dict
accept_generation_in_tx(
    conn, context: dict, intent: dict, call_id: str, result: dict
) -> dict  # {"proposal_ids": [str, ...]}

freeze_active_in_tx(conn, project_id: str) -> list[dict]
```

`context`由Core根据真实current input加载并检查项目归属、control_version和写执行busy，至少含project_id/review_id/input_id/control_version/frozen以及允许feedback/source receipt映射；不是HTTP任意提供的权限对象。`command`是Core严格schema规范化后的I07正文。

`prepare_generation_in_tx`只冻结登记资产、当前版本、目标、允许feedback与来源，返回`{"asset": asset, "model_data": dict, "binding": dict}`。model_data包含asset/objective/allowed_feedback_refs及允许反馈正文，不含隐藏oracle/expected/Holdout或任意本机文件。binding包含资产/来源/策略指纹，不能让模型覆盖。

Core以返回值登记唯一durable generation intent并沿现有planning job的purpose派发，负责预算/owner/slot/原guard、事务外模型调用、原响应capture、UNKNOWN及恢复。`intent`为Core读取的持久记录（id/project_id/review_id/input_id/status/body），body内保留prepared asset/model_data/binding及原profile身份。

Core在同接受事务中调用`accept_generation_in_tx`：call已由原ledger核quiesced/response_recorded、真实wire与本input/purpose匹配；result已通过既有ImprovementResult严格schema。领域再次核asset版本/hash、允许feedback/source归属及proposal内容边界，生成immutable Proposal及diff/出处，返回proposal_ids。不得自动批准、评测成功或激活，不创建新模型调用。Proposal事务失败必须随原call接受一起回滚。

## 资产与冻结

资产统一为`{asset_id,kind,version_id,text,config,content_hash}`，kind限prompt/skill/strategy，content_hash=`digest({"text": text, "config": config})`。只登记应用内资产；权限、工具/预算/guard不是可修改资产字段，config不能扩这些边界。领域维护不可变版本、Proposal/回归/人工批准/激活回滚历史及active指针；Core把`freeze_active_in_tx`的精确版本列表冻结到**后续新input**。历史和在途input不重新绑定active指针，rollback创建新receipt，不删除历史。

## 独立回归注册

Core注入的`regression_runner`是宿主登记的本地执行闭包，合同如下：

```python
regression_runner(proposal_asset, baseline_asset, case_manifest, *, output) -> dict
```

闭包调用已有`run_regression(proposal_asset, baseline_asset, case_manifest, runner=registered_actual_runner, output=host_output_directory)`；case_manifest由宿主固定，不接受HTTP提供runner、grader或PASS结果。资产形状及输出沿Eval已实现接口，含verdict/checks/results/fingerprints/evidence_refs/evaluator_scope/product_regression_eligible。缺实际runner/基线/必要观察为INCONCLUSIVE，设施失败为INFRA_ERROR，证实硬违规为FAIL；控制样例或schema/hash自检不能签业务PASS。

评测意图/状态与Proposal绑定由领域负责；实际重型回归在短事务之外运行。需异步执行时由Core给现有共享Worker增加purpose并调用领域执行接点，领域不启动第二生产Worker/队列。根移交领域writer前，先与Core核准该具体调用入口。人工审批/激活只认可精确proposal/hash、独立evaluation receipt与当前active CAS；命令schema/defaults/receipt按冻结04与Web依赖单由Core统一接入。
