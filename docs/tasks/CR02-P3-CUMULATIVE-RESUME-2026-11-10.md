# P3 累计授权续跑

最终执行状态：新增1个试次后因新UNKNOWN/货币预占停止，未追加后一个；全局4trial/22HTTP、
已知338684+预占4322304micro-CNY，业务UNSCORABLE/零plan。唯一全库2184pass/2fail/3skip/10warn、
970.04s，两个字段兼容失败最小修复后定向23passed/1warn、38.32s与两Ruff通过；未重跑整库/真实复测。
旧全库红灯、旧字段合同、两条UNKNOWN和所有历史保留。下方冻结授权与范围原文继续供追溯。

2026-11-10。用户要求继续修复并实测，追加最多2个试次。恢复时发现后续MINIMAL批次，
用户进一步明确“按真实总账继续，保留 UNKNOWN 预占”。因此有效范围为：历史3trial/18HTTP，
新增最多2trial，**总5trial/24HTTP/CNY5**，当前余6HTTP，任务、格式纠错、Reviewer和失败均计入。
不是原先误以为的余16请求；不降低业务验收，不自动用满追加试次。

协调owner `01a1c36c-2a75-7b10-8146-16964a8596c9`，产品/授权/公共文档及实际派发
writer `/root/p3_recovery`（Sol/xhigh）；独立测试Sol只写test_resume_search_feedback.py。
唯一checkout、分支、HEAD不变，保留所有WIP。禁止提交推送部署、新Goal/worktree、充值、
额外探针、读打印.env/auth/key或未计账HTTP重试。

原主ledger同路径继续使用，原batch.policy、旧calls/trials、marker均保留，只追加
authorization_revisions。修订冻结原主8HTTP/2trial/163937micro-CNY和MINIMAL唯一只读链接：
10HTTP/1trial/已知110727micro-CNY+UNKNOWN2161152micro-CNY，后者旧halt和UNKNOWN原态不动。
准入合计已知274664、预留2161152micro-CNY；窗口显式追加，预算不重置。
每新trial冻结revision hash；任何新UNKNOWN立即halt，不能自动扩携带名单。

旧目录参数反馈已经由后续工程实现，本轮不重复。仅增加：同input/source、规范化默认参数后
完全相同且之前已完整覆盖的search前置反馈；新query/scope/page/limit或此前未覆盖完整页继续放行。
真实next_cursor/已返回可读候选和安全schema loc/type帮助原连续一次纠错，不强读无关文件、
不含oracle、不伪造正文。当前prompt样例是单JSON，未见混合标签的正向示例；不据此推断标签违规根因。
timeout诊断元数据保留候选，不扩大本次实现或延长45秒/300秒期限。

profile.model_call_limit复用min(12,实时全局剩额)，累计grant与既有remaining_budget一致。
注册trial同一BEGIN IMMEDIATE事务重查至少Task+Reviewer两槽；serve拒绝过时prepare预算。
首个新增试次目录attempt03对应**全局第4试次**，先fresh prepare余6；结果后暂停后一个，
由独立语义初评决定是否在剩额内继续。

先受控回归、独立新边界QG，再真实派发。固定Paperless SHA、1564路径、原CONFIG请求及
review-v0.2五项不变；成功须相关正文→complete候选→同绑定Reviewer accept→正式发布，
独立初评后用户终审。partial/测试/物理退出不代替业务成功，不宣称ROI。

证据根 `C:/Users/50469/Documents/Codex/2026-11-10/specflow-p3-cumulative-resume/`。
一轮必要合并验证即可，既有红灯与UNKNOWN全部保留；不为取得更好数字重复完成包。
