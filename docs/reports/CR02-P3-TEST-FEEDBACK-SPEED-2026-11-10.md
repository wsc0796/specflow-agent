# P3 测试反馈节奏与固定集合对照

2026-11-10。最终保留的是三级测试入口和批次节奏说明；**惰性scenarios夹具未采纳，已恢复原字节**。
固定91节点的一组普通双进程观察wall为79.31s，串行为96.55s，减少17.85%；不设默认并行，
不推广到全库，不以此宣称总交付周期收益。本轮没有删除节点/断言/参数、降低验收或压物理时限。

唯一checkout `C:/Users/50469/specflow-h04-f03-20261023`，branch
`codex/h04-f03-offline-verification`，HEAD `d2d5a65226ba661ea152c960e37c4c82552d90d4`。
Sol `/root/p3_recovery`负责A→B→C执行协调及唯一公共writer；Astra负责前期最小规划和最终审查。
旧4trial22HTTP、known338684+两UNKNOWN预占4322304micro-CNY只读保持，新Provider0；
不提交推送部署、新Goal/worktree或依赖，不修改pytest默认addopts，不引入xdist。

任务契约：[测试反馈提速](../tasks/CR02-P3-TEST-FEEDBACK-SPEED-2026-11-10.md)。统一证据根：
`C:/Users/50469/Documents/Codex/2026-11-10/specflow-p3-test-feedback-speed/`。

## A：按真实变更选择反馈层级

README与项目AGENTS已明确：小迭代先跑新增/失败节点、直接链及公共旧消费者；相邻同交付目标
改动各自完成必要定向后合成冻结稳定批次，再做必需全库和两Ruff。原全库红灯不能被定向绿
悄悄替代；是否再全库按风险与未决问题判断，不重跑就标明实际覆盖快照。
文档、格式与收尾按行为影响验证，不按扩展名机械豁免；真实线程/进程/恢复时限不统一缩为10秒，
预算/UNKNOWN/取消/恢复/权限/旧executor隔离不削弱。

本批次使用[pytest原生文件/node/@参数文件](https://docs.pytest.org/en/stable/how-to/usage.html)，
没有自动选择平台。collection实读：dev-fast=2、package-related=91、旧S4兼容例=2个参数实例、
formal=2208节点。README @快测选择与README旧消费者共7节点实际通过；包清单与C串行候选
内容及展开节点一致，91节点实际通过。选择正确子集不是减少正式交付覆盖。

典型开发节点R03原始实测wall28.55s；命令行为与README消费者7项wall36.03s。它们与正式
全库的覆盖不同，只分层报告等待时间，不将差异包装成相同覆盖的引擎加速。

## B：惰性候选的负结果与回滚

只试验test_memory_case_prep.py模块级按key Mapping缓存，仍用原run和独立场景临时Git/DB/app。
缓存剥离Client并仅保留完成收尾的静态结果，每次取值深复制；keys/values/items/get/缺失key、
可变消费者隔离和新Mapping空缓存诊断通过。values完整遍历固定六场景，variant保持独立。
原测试函数/装饰器/断言AST与28个展开节点全部不变。

| 对照 | 原版wall | 惰性候选wall | 结果 |
|---|---:|---:|---|
| 单选R03 | 28.554s | 5.064s | 构建6→1，均通过 |
| 原完整模块，正向 | 65.820s | 68.559s | 28节点均过，候选+4.2% |
| 原完整模块，反向顺序 | 68.622s | 76.661s | 28节点均过，候选+11.7% |

每次完整模块基础六场景各一次，所有观测Worker关闭后alive0/pendingIO0。setup降到接近0
主要是工作迁移到call，不能称净收益。按“快测净改善且全模块无明确退化”门槛，两种顺序均
出现模块变慢，因此拒绝候选，不挑最好结果、不再刷样本；原fixture严格恢复至保存的原字节。
快测5.064s属于**未保留候选**，不是当前默认fixture速度。B-DECISION.json/B-RESTORE.json与
全部源快照、phase/Git/场景计数、原日志保留。

首轮无效基线由外部观测探针误取不存在的ReviewStore.engine引发，已修探针并保留错误日志，
该失败耗时不计入有效对照；不是产品测试回归。没有修改产品或重做原git_repo seed/copytree优化。

## C：普通双进程仅对固定候选

资源审计在B回滚稳定后完成。第一组为memory_case_prep整文件，第二组为decision_scope与
snapshot_and_context整文件。每进程独立短临时根、cache、日志、JUnit和原测试fixture，
不共享活动Worker/SQLite/Client，不读取真实模型凭据，不并行共享固定账本或端口。
全部来源/节点/解释器/依赖插件一致；两组节点无交，并集严格等于相同串行91节点。

| 策略 | wall（含启动/collection/各phase/收尾） | 结果 |
|---|---:|---|
| 一进程串行相同91节点 | 96.547s | exit0 |
| 两普通pytest进程按文件分组 | 79.309s | 两退出码独立均0 |

一次观察净减少17.238s（17.85%），没有将两组时长相加冒充wall。原版模块两顺序约2.8s波动
低于该差值；因此未为挑选更好数字重复C对照。仍只有一组、整机背景负载未隔离，复现性和
全库效果未证实，所以不改默认并行策略。具体phase、构建计数及每进程pytest时长见COMPARISON.json，
observed_completion_seconds只是父进程观察到的结束时间，不能作每进程独立wall相加。

runtime_evaluation/provider_connection_reuse/timeout_evidence等敏感生命周期/真实localhost/TCP
边界留单独串行批次，40节点实际通过、wall40.04s，与两并行组无重叠。不把这一次串行耗时
拼入两个策略制造全套加速结论，也未将真实本地边界换成Mock。
候选分组仅借鉴[按文件分配和进程隔离原则](https://pytest-xdist.readthedocs.io/en/stable/distribution.html)，
当前没有安装或启用xdist。

## 正式门禁与周期口径

最终仓库没有保留测试/产品/配置修改，只保留README/AGENTS及本批次任务、报告、CURRENT。
既有完整源码manifest叠加累计续跑与离线证据阶段两个窄manifest，核452个运行源码/脚本/测试
（含fixture）/benchmark输入/pytest与依赖配置：missing/extra/changed均为空，原fixture字节一致。
因此复用上一已绿固定快照的全库session74357：2205passed/3skip/10warn、908.76s、exit0，
本轮**新全库次数0**；并单独验证改变的命令及README消费者。REUSED_GREEN_SNAPSHOT.json给出
现有manifest链和逐文件指纹，不复制整仓/新建worktree，不只凭HEAD假定WIP一致。

若无法建立该同版本证明，应标正式全库待验收，不能仅凭定向绿宣称可合并。本次没有复用仍红的
累计续跑旧全库，也不改写它的2失败/23项修复历史。上一全库908.76s只是实际已执行的正式回归耗时，
不冒称本轮新跑或17.85%全库收益；本轮全库提速NOT_MEASURED。

优化目标是“开始修改至满足交付门禁”的可靠变更总周期。本轮包括恢复、collection、探针返工、
候选试验/回滚、反向测量、并行资源审计及终审；阶段起止/运行耗时按原metadata归档。
没有匹配变更周期基线，**不宣称总周期收益**。不能把setup、单节点或固定候选收益直接外推总周期。

## 并行只读UNKNOWN证据调查

用户另授权现有Sol `/root/test_speed`只读核两笔具名UNKNOWN的最小身份资料及官方公开路径，
不登录、不访问凭据/账户、不试探API、不请求模型或联系支持，不写账本或重算整账本。
同伴已在证据边界收束：两笔均只有本地call/instance与派发时刻，response complete=false、
Provider真实ID/model/usage/settled均无完整记录，各2161152micro-CNY预占保持。
官方公开资料提供账户用量/交易入口，不保证导出具备单请求归属；未发现本次可用的补取接口，
未试探或登录。每笔均需可归属的官方usage/费用细项或明确不计费证明，Key聚合/余额变化/
查无记录/本地退出不够，新诊断不能反推旧timeout。费用结算与解除halt/恢复试次权限严格分开，
补齐费用也不自动授权第5试次。两UNKNOWN仍保留，不触碰预占或halt。
完整本地身份、官方URL、每笔缺失材料与最短停止条件见UNKNOWN_EVIDENCE.md/.json；
本轮没有任何凭据/账户访问、模型请求、支持联系或同伴文件写入。
