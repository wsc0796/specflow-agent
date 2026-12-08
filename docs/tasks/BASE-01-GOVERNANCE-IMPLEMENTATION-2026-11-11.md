# BASE-01：治理与完整Web实施合同

日期：2026-11-11，Asia/Shanghai。状态：设计门已PASS，正式进入已授权本地实施；产品验收NOT_RUN。

唯一checkout C:/Users/50469/specflow-h04-f03-20261023，分支codex/h04-f03-offline-verification，HEAD d2d5a65226ba661ea152c960e37c4c82552d90d4；大量既有WIP全部保留。设计权威为C:/Users/50469/Documents/Codex/2026-11-11/astra-xhigh-sol-high-xhigh-16/outputs/specflow-design-baseline-2026-11-11/的00—09 DESIGN-20261111-v0.2。/root/design_gate_review（Astra/xhigh）实际复审四项修订PASS；这是设计READY，不是产品测试或业务验收通过。

用户已明确授权设计pass后自主推进本地前后端实现、测试、集成、修复和交付。主窗口已实际创建active Goal（无token budget），本执行者不重复创建。该当前工程授权覆盖旧学习SURVEY及历史只读限制；不改变学习进度/Ownership记录。真实Provider、旧账本/UNKNOWN/halt、充值、部署、提交推送和新worktree均不授权。

## 当前三执行角色

- Core（/root/current_capabilities，Sol/xhigh）：执行协调/公共集成，唯一写planning主模块、公共schema/迁移/worker/ledger/app_factory/projects/security、治理readmodel与新接口；维护恢复状态。
- Web/Eval（/root/primary_references，Sol/xhigh）：只写web/**及自己的work证据；typed client/页面/单测/ChromeE2E；后续eval独立文件另由Core明确交接。
- Write（/root/current_capabilities/write_executor，Sol/xhigh）：只写src/specflow/changes/**及tests/changes/**，导出CHANGE_DDL和ChangeService；公共挂载、迁移、worker由Core集成。

所有人共享工作区，不回滚其他人的改动，不继续子委派。API合同不稳退两执行者；Astra仅规划/阶段和最终只读审查，不代Sol执行。当前共四槽含根Astra。

## 第一批冻结接点

1. 新governance_version=planning-governance.v1仅新profile注册；旧S1/S2/S3/Profile/Provider类与S3_ACTION shape/hash不改。采用新治理动作adapter，engine保持S3复用原运行时。
2. allowed_actions字典以operation为key，值为enabled与reason；bootstrap={execution_mode,profiles:[{id,name,kind,enabled,disabled_reason}],capabilities}；分页={items,next_cursor}。
3. POST /api/v1/command-receipts/lookup只读鉴权查询，登记operation/scope+稳定command/key+可选指纹，不接正文、不派发。journal仅非敏感身份/版本/指纹/receipt，正文内存；not_recorded不证明未在途，不自动换key重发。
4. 摘要为当前analysis job内持久summary_step，在下一analysis请求前安全边界执行；模型事务外、原guard/预算/UNKNOWN；不另排等待同runner退出的summary job。
5. 自动经验来源事件→durable意图→受guard调用→pending_review；人工确认精确版本/source后才reusable。API-M04/M05修订产生新pending_review对象，旧批准历史保留而不继承。
6. RSI系统生成仅针对SpecFlow登记Prompt/Skill/策略资产，固定允许反馈/资产版本，原预算与UNKNOWN；独立回归→人审→新input激活/回滚，不改全局AGENTS/宿主技能/工具/Harness源码。
7. W独立模块ChangeService(base,configuration)，导出review_router/planning_router/artifact_router、CHANGE_DDL；Report/Plan origin区分，expected_version沿Review，精确批准/隔离副本/本次验证/UNKNOWN只读核对。

## 验收与开发节奏

先新/失败/直接影响链和公开消费者定向验证；固定稳定批次再统一pytest -v、Ruff check/format、Web typecheck/build/unit、Chrome E2E。保留红灯及真实日志/exit，不弱化取消/UNKNOWN/预算/进程收尾，不以两天目标删scope。旧profile样本、旧迁移checksum、旧PLX评分保留。

完整任务、AC/WAC/ENG/GOV/Chrome按设计01/07逐项跟踪。设计通过不替代功能实现或验收；真实P3门仍需独立准入，先完成所有已授权本地工作。当前新工程测试NOT_RUN；不得把此前2213通过算本批测试。
