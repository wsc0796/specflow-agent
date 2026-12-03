# P3 累计续跑：新增 UNKNOWN 后停止

2026-11-10，Asia/Shanghai。**本轮新增的真实试次仍未生成正文、候选、Reviewer或正式方案，
业务UNSCORABLE。** 追加授权最多2个新试次，本轮只实际运行其中1个；第4次HTTP发生新的
UNKNOWN，守卫停止后续派发。没有为凑试次数追加运行，也没有降低业务验收。

唯一checkout为 `C:/Users/50469/specflow-h04-f03-20261023`，分支
`codex/h04-f03-offline-verification`，HEAD `d2d5a65226ba661ea152c960e37c4c82552d90d4`。
协调owner `01a1c36c-2a75-7b10-8146-16964a8596c9`，实现/授权/公共文档writer
`/root/p3_recovery`（Sol/xhigh），独立B测试和独立语义初评 `/root/test_speed`。
用户后续模型分工更新后，执行收尾协调、修复及交付由Sol接管；先前派发前审查是当时实际Sol配置，
不声称既有审查者自动换型。最终另交Astra只读审查。
保留后续MINIMAL执行者的全部WIP及旧记录；无提交、推送、部署、新Goal/worktree、依赖或充值。

任务契约：[累计续跑](../tasks/CR02-P3-CUMULATIVE-RESUME-2026-11-10.md)。统一证据根：
`C:/Users/50469/Documents/Codex/2026-11-10/specflow-p3-cumulative-resume/`。

## 恢复事实与累计授权

最初续作说明只列原2trial/8HTTP，但恢复实际发现另一个MINIMAL批次已有1trial/10HTTP，
其中一个旧UNKNOWN保留2161152micro-CNY。先只读核对两库、后续报告/释放回执和当前源码，
没有照旧基线重做目录恢复或把未知消费清零。用户补充确认“按真实总账继续，保留 UNKNOWN 预占”。
有效新授权为历史3trial+新增最多2=**总5trial/24HTTP/CNY5**；准入时只余6HTTP，包含Reviewer。

同一原主ledger只追加 `authorization_revisions`，旧batch.policy、旧calls/trials、初始化marker不重写。
新revision锁定原主历史及MINIMAL唯一只读快照/10个call IDs，旧库halt与UNKNOWN保持。
revision为 `7cacbaa9cd23246f48a07cafb18f5b3c7b43f77ffc3e812403da97a76f3c5ed5`。
显式新窗口截止北京时间17:21:23，窗口变化不重置累计；幂等重试不会重复链接责任。
此授权仅携带点名且已物理收尾的旧UNKNOWN，任何新增UNKNOWN仍立刻halt，不自动扩大名单。

fresh prepare将新profile.model_call_limit设为实时余量6，沿用既有累计grant与remaining_budget，
Reviewer消耗同一额度。trial注册事务重查至少Task+Reviewer两槽；先prepare、前试次消耗后仅余1
不能注册，冻结profile超过实时剩额也在注册前拒绝。未另建阶段调度或减证据标准。

## 实际新试次与两条 UNKNOWN

目录名 `PLX-CONFIG-01-attempt-03` 对应**全局第4试次**，不是第三个历史试次。
固定SHA、1564路径、原CONFIG请求、模型/渠道/JSON/thinking/max8000保持，oracle未注入。
派发前独立QG核对累计授权/负例/新评分授权门及fresh prepare，无剩余准入阻断。
主协调在07:52:29 UTC核官方价格，上海15:52高峰，费率和旧别名未变。

| 本试次HTTP | 本地call ID | Provider response ID | prompt / completion tokens | 结果 |
|---:|---|---|---|---|
| 1 | call_37230ef74d8c47229257282e12a53173 | 78be12f6-9c6a-4605-a9c6-b76e86d33899 | 5428 / 106 | list_tree，已结算 |
| 2 | call_f3c7fad6e4ff408680829f2572b1e2e7 | dfeff734-899f-4c34-a169-b66722207d00 | 10736 / 257 | search，已结算 |
| 3 | call_11bf423acc334e32a391a93f00368892 | b48c946b-46f2-4c7d-a4be-c89feda19ca0 | 10981 / 947 | 换query/scope的search，已结算 |
| 4 | call_7c5b20fba9ef4a2ca5be2fb6b700e902 | 未取得 | 未知 / 未知 | PROVIDER_TIMEOUT，UNKNOWN |

前三次cache hit各128，费用按Provider usage/cache和公开费率计算，合计64020micro-CNY；
第四预占2161152micro-CNY保留。未查询账号实际扣款，不把预占称为实际消费。

| 全局累计 | 数值 |
|---|---:|
| trials / HTTP | 4 / 22 |
| 已知计算成本 | 338684micro-CNY（0.338684元） |
| 旧+新UNKNOWN预占 | 4322304micro-CNY（4.322304元） |
| 合计占额责任 | 4660988micro-CNY（4.660988元） |
| 尚余名义请求 | 2 |

原MINIMAL UNKNOWN `call_d312685693e74c00b1e4486aa1514d45` 和旧halt不变；新增UNKNOWN已使
原主库halt=PLANNING_PROVIDER_UNKNOWN。即使只看金额，4.660988+一次保守预占2.161152>5元，
也不能再准入请求。停止由明确的新UNKNOWN/货币边界触发，不是擅自减少已授权工作。

本试次68.984s，API/Popen/runtime PID23980身份一致；child exit0、parent命令exit1，
process_exited=true，无强停，Worker已退出、adapter closed/active0。物理收尾不能把远端结果变已知。
run-receipt的HTTP22是全局累计，child-lifecycle的4是本试次，不相加为26。

## 归因及实际改动

前一轮的目录参数前置纠正已存在，本轮不重复实现。新增仅两部分：

- 累计授权修订、不可重复/降额的固定历史链接、全局费用/请求/试次准入及现有评分绑定；
  prepare和注册共同防止过时的剩余额度声明。
- 同input/source、规范化默认参数后的精确重复search，在之前请求页已完整覆盖且无新增覆盖时
  前置反馈；新query/scope/page/limit和未扫完页继续允许。反馈只含真实next_cursor、已返回可读候选，
  不预判相关性、不强读无关文件。schema反馈仅给安全loc/type，保留原连续一次纠错上限。

本次前三动作均为严格JSON，没有重复同参数页或schema纠错触发；不能称新反馈已由真实轨迹验证。
没有取得可引用正文，不能以搜索/目录齐全推断业务正确；第4次未返回完整内容，不能猜其动作。
现有HTTPX映射统一捕获TimeoutException并仅留PROVIDER_TIMEOUT，Connect/Read/Write/Pool subtype
在本次记录中已丢失；不能归因为“网络不稳定”或Provider排队。没有增加超时诊断平台、延长45秒/
300秒期限、自动HTTP重试或超时后补派。现有样例是纯JSON，标签只出现在禁止说明中，未证实提示词
诱导因果，未做大范围prompt改写。

## 工程验证及证据

相关旧guard/runtime/minimal回归54passed/1warning、68.03s；A最终8项预算/并发/历史保护与
stale prepare负例通过（1.78s）；评分固定授权门/外来授权/篡改与旧真实子进程完整评分链
合计10passed/1warning、8.98s。独立B为8passed/1warning、28.17s，涵盖默认值归一、精确重复、
有效新范围/分页、schema安全反馈、一次连续纠错和跨input/source隔离。
首轮B未接入的产品红灯及pause缺options的测试构造问题保留，未放宽产品规则。

真实归档 `validate_live_budget` 对跨账本费用独立重算PASS。原始响应、usage、call/instance、
事件、Worker、配置与物理回执在本试次目录；汇总为 `LIVE_RESULT.json` 和
`REQUEST_IDENTITY_AND_FAILURE.json`，授权为 `AUTHORIZATION_REVISION.json`。
本轮唯一联合全库session40150已正常结束exit1：**2184 passed / 2 failed / 3 skipped /
10 warnings，970.04s**，2189 collected；共同版本为9文件 `candidate-01/MANIFEST.json`。
全库期间没有修改产品，没有中断或重复启动；两项全Ruff通过389文件。

两个失败是已有S4的 `test_s3_format_correction_is_exactly_once[1/2]`：本轮将
protocol_feedback从原错误码字符串改成对象，破坏已有字段合同。产品最小修复恢复原字符串，
S3安全loc/type作为新增schema_feedback附加字段；原一次连续纠错、严格JSON和旧S4断言不变。
新B测试同时明确旧字符串保持、原安全详情断言迁至附加字段，没有删除安全或停止断言。

修后必要定向23 passed / 1 warning、38.32s、exit0，覆盖原两失败、8项B、9项A、
Reviewer绑定、旧profile/hash、完整wire和旧完整评分链；两全Ruff再次exit0、389文件。
相对全库候选仅workflow.py与新增B测试两文件变化。原全库红灯保留，最终源码未重跑整库、
未真实Provider复测，不能称全库全绿或最终每字节都已通过全库。
原始结果在final-pytest.*、post-full-targeted.*与post-full-ruff-*，精确差异另存。

独立非盲初评 `/root/test_speed` 已返回GLOBAL04：总体UNSCORABLE，C08=U、C09=0/FAIL、
C10=U、N01=0/FAIL、N02=U，无有效方案不汇总总分，用户终审待定。
三个已接受观察的evidence均空；两次search为50/1564与50/1305，next_cursor50且truncated，
不能推出全仓无相关功能。第四wire实际含search_progress与真实候选、正文计数0，但重复拒绝/
schema反馈均未触发，不能称其已真实验证。精确checkpoint/event/call见SEMANTIC_GLOBAL04.json。
独立QG对真实预算、usage、责任、停止及物理收尾核对PASS，见LIVE_QUALITY_GUARD_RECEIPT.json；
该工程处置PASS不等于业务成功。没有方案可供完整语义评分，不计算ROI或业务成功率。
本轮不继续未使用的后一个试次，也不释放两条UNKNOWN。后续需要先处理未知责任和单独决策，
不把本报告当新增派发授权。
