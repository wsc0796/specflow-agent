# P3 离线调查与超时证据改进

2026-11-10。离线实现与工程门禁已完成：**2205 passed / 3 skipped / 10 warnings，908.76s，
全库及两项全Ruff均exit0；真实业务效果NOT_RUN**。旧真实总账4trial/22HTTP、
known338684micro-CNY与两UNKNOWN预占4322304micro-CNY保持；没有新Provider授权或调用。

任务契约：[P3离线调查与超时证据](../tasks/CR02-P3-EVIDENCE-INVESTIGATION-2026-11-10.md)。
唯一checkout/branch/HEAD不变，保留全部既存WIP。Astra负责前期计划和最终只读审查；
Sol `/root/p3_recovery` 执行协调、A/B实现、集成、门禁及公共文档，
Sol `/root/test_speed` 独占C超时诊断接点与测试。没有新Router、产品Agent、向量路由、
置信阈值、评测平台、依赖、Goal/worktree或提交推送部署。

## 已落地范围

A复用Todo/问题/结论/进度动作，提示将交付、范围、既有行为、权限和操作验收变为待查目标。
区分用户输入、接受的原文证据与模型判断，未证假设仍待核实；是否需要开发必须有依据。
没有新增业务协议字段/迁移、强制首次进度动作或独立分类调用。

B在现有search_progress中投影真实覆盖、候选、accepted正文引用的路径/行段、当前Todo与
未答阻塞，摘要长度和集合数有界且显式标明截断。新query只改变覆盖；正文数只证明取得正文，
相关性和目标完成仍not_determined。不会因候选/正文计数自动完成Todo或业务验收，也不要求读无关文件。
严格JSON、旧protocol_feedback字符串、一次连续纠错、精确重复前置、正文交付门槛及Reviewer保持。

C已由独占worker实现并定向验证：可选白名单diagnostics、独立本地host等待观察与adapter失败观察，
不改变超时/重试/状态/UNKNOWN/物理收尾。只记录实际本地接点，不据此推断远端接受或排队。

## 已执行验证

首批A/B聚焦测试及旧搜索反馈回归：13 passed / 1既有warning、22.05s，exit0。
受控相关正文→candidate→同候选Reviewer accept→正式发布成立；无正文即便引用用户input仍拒绝。
不同query无正文缺口不消失，无关正文不会自动完成目标；摘要截断明确、问题与Todo分开，
旧新input/source隔离及连续一次纠错回归通过。它们只证明工程合同，不证明真实模型调查效果。
C首轮14项13pass/1fail、3.38s，唯一失败是测试错误比较两个不同起点的elapsed大小；
两份观察/身份/幂等当时已过。改用受控release前后证明顺序，各自耗时非负，不改产品语义。
第二轮自身14项+旧相关4项共18passed/2已有warning、4.15s，exit0，局部Ruff及diff-check通过。
白名单只保timeout子类、实际有效超时/单调耗时、本地阶段和有效context期限；
读取尝试、实际chunk到达、完整迭代分别记录，不能把ReadTimeout写成Provider排队。
本地等待诊断首写，adapter迟到失败独立保存，不改状态、重派或旧failure字段形状。

新证据根 `C:/Users/50469/Documents/Codex/2026-11-10/specflow-p3-evidence-investigation/`。
上一阶段最终12文件包、报告、真实归档及其原全库红灯/23项兼容修复记录均作为冻结基线保留。
两包稳定后共同8文件candidate-01冻结，唯一本阶段合并全库session74357正常结束exit0，
2208 collected、2205passed/3skip/10warn、908.76s；两项全Ruff均exit0，391文件。
3skip仍为既有Windows符号链接权限；10warning为既有Starlette/收集与本次JUnit属性格式提示。
没有中断、重开或重复全库，也没有在门禁中或门禁后修改产品。

旧主账本calls/trials/policy/revision逐项匹配最后真实归档，MINIMAL整库原字节、两marker、
两个原UNKNOWN的Worker行全部字段及上一冻结交付12文件读回均不变。
没有给旧UNKNOWN回填本次新增diagnostics，没有增加Provider调用；见FROZEN_HISTORY_PRESERVATION.json。
本阶段的合并绿灯不改写前阶段原全库红灯、23项兼容修复或业务UNSCORABLE历史。

最终8文件源码/测试与冻结候选逐字节绑定，完整门禁为FINAL_GATES.json，准确命令在COMMANDS.json，
局部差异与最终文件在final-delivery/。Sol完成实现、协调与验证后交新阶段Astra只读终审，
正式结论以FINAL_DELIVERY引用的独立回执为准。没有实际模型效果、超时根因归属或ROI的新增实证，
也没有解除原Provider硬停；controlled MockTransport仅证明新增工程合同。
