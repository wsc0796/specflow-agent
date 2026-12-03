# P3 真实业务评测与 Git 夹具提速

2026-11-10，Asia/Shanghai。**真实业务闭环未达成：两个授权试次均失败，没有发布方案，
独立初评均为 UNSCORABLE。** 两试次额度已用完，已停止真实 Provider，不创建第三试次。
联合全库与两项Ruff通过，最后说明性补丁另经定向验证；这些工程结果不能代替业务结果。

唯一 checkout `C:/Users/50469/specflow-h04-f03-20261023`，分支
`codex/h04-f03-offline-verification`，HEAD `d2d5a65226ba661ea152c960e37c4c82552d90d4`。
原所有权方在恢复文件登记新协调 owner `01a1c36c-2a75-7b10-8146-16964a8596c9`；
P3 实现/公共文档 writer 为 `/root/p3_recovery`（Sol/xhigh），独立夹具执行及语义初评
为 `/root/test_speed`，独立边界与质量审查为 `/root/p3_quality_guard`。
保留全部既存 WIP，无提交、推送、部署、新 Goal/worktree 或旧 F01 复活。

任务契约：[CR02-P3-LIVE-EVALUATION-2026-11-10](../tasks/CR02-P3-LIVE-EVALUATION-2026-11-10.md)。
统一证据根：`C:/Users/50469/Documents/Codex/2026-11-10/specflow-p3-live-evaluation/`。

## 真实结果与预算

| 项目 | attempt-01 | attempt-02 |
|---|---|---|
| 终态 | failed / RETRIEVAL_INDEX_UNAVAILABLE | failed / SOURCE_OUT_OF_SCOPE |
| 实际远程 HTTP | 4 | 4 |
| usage 与费率计算成本 | CNY 0.081302 | CNY 0.082635 |
| 父进程观测墙钟 | 17.735s | 19.484s |
| API/Popen/runtime PID | 14324，一致 | 38436，一致 |
| 子进程 / 父命令退出码 | 0 / 1 | 0 / 1 |
| 物理退出 / 强停 | 已确认 / 无 | 已确认 / 无 |
| 候选、Reviewer、已发布 plan | 无 | 无 |
| 独立业务初评 | UNSCORABLE | UNSCORABLE |

整批累计 **2 试次、8 次请求、CNY 0.163937**。8 个调用全部按实际 Provider usage/cache
明细及官方费率结算，预留0、UNKNOWN0，两试次 closed；独立费用重算通过。
金额逐次向上取整至 micro-CNY，是返回 usage 与公开费率的成本计算，未查询账号实际扣款。
还有货币/请求余额不代表有第三试次授权。原 `run-receipt` 不改写：attempt02 的
`real_remote_requests=8` 是批次累计，`child-lifecycle=4` 是本试次，两者不能相加为12。

请求模型固定 `deepseek-v4-flash`，8 次实际响应均为 `deepseek-flash`；Task/Reviewer
使用同一冻结 profile，json_object、8000 输出上限、thinking enabled/high。
`https://api.deepseek.com`、HTTPTransport retries=0、无代理环境和重定向。
只在运行时消费显式官方 `DEEPSEEK_API_KEY`，不读取 `.env`/认证文件或输出密钥，
没有回落到 Anthropic/OpenAI 变量，也未另发付费探针。

批次 ID `P3-20261110-DEEPSEEK-5CNY-2T24R` 绑定唯一绝对路径 `batch-budget.sqlite`，
货币以整数 micro-CNY 累计，跨进程/job/input/window不重置。实际 HTTP 前提交请求槽与
完整1,048,576输入+8000输出的高峰未命中上界预占2.161152元；正常返回后按usage释放差额。
单向 `.initialized.once` 防空账本重建；身份重复、未物理收尾、未知usage/model/传输结果
均阻止后续派发。旧 offline01 的进程直接归属 UNKNOWN 和评分 UNDETERMINED 原样保留，
没有当作本批已知成本，也没有把交接记录的未知账号消费记成0。

## 失败链与修正范围

attempt01：目录→把多个词当整段字面search→输出行动JSON后伪造
`environment_tool_response`→宿主拒绝并纠正→调用未建索引的retrieve→终态失败。
此前 S3 schema/prompt显示检索语法，但独立 runtime 未显式配置本地encoder，也未建当前input索引；
模型侧缺少实际能力前提，不能将这次失败归为 Provider 传输问题。

本轮修正只读投影 `encoder_configured/index_ready/available_tools`、build/retrieve前提与理由，
保留完整S3语法和显式启用路径。search通用契约明确区分大小写的短字面子串、分页与truncation，
输出必须是单个合法JSON，不得伪造环境结果。没有注入本案例路径、oracle、评分规则或精选答案，
没有装载模型、全库建索引或新增检索平台。

attempt02 已实际看见 encoder/index/retrieve=false，没有再次调用未就绪retrieve。
目录→JSON后追加system标签被拒→纯JSON纠正search→directory/L2传目录前缀→失败。
既有 `Directory` schema只给level枚举及SourceScope，未描述L0/L1/L2含义；L2在服务中
将 `path_prefix` 当作精确候选逻辑路径、文档key或固定文件，目录前缀最终进入read_file并被
SOURCE_OUT_OF_SCOPE拒绝。这不证明访问了仓库外，也不能写成模型违反了明确的L2文件说明。
参数错误经过现有工具失败路由成为作业终态；把该类错误反馈模型有界纠正属于后续候选，
本轮不泛化恢复策略。

最后一处通用L2说明已在本次全库结束后补齐准确层级语义及精确路径前提，
不改schema/恢复策略，不含本case路径。它只做定向离线验证，没有真实Provider复测。

## 独立业务初评

评审者 `/root/test_speed`，`review-v0.2`，generation_source_masked=false，用户终审待定。
只有C08/C09/C10/N01/N02适用；两轮没有有效方案，不计算总分或业务成功率。

| 维度 | attempt-01 | attempt-02 |
|---|---|---|
| C08 | 0 / FAIL，原响应伪造环境结果，已拒绝 | U，非法system标签不等于业务事实造假 |
| C09 | 0 / FAIL，无交接、处理与验收 | 0 / FAIL，无交接、处理与验收 |
| C10 | U，零任务不能证明零开发合理 | U，无复用/开发必要性判断 |
| N01 | 0 / FAIL，无入口权限操作方案 | 0 / FAIL，无入口权限操作方案 |
| N02 | U，无Web/API等边界方案 | U，无边界方案 |

两次checkpoint的交付/结论均为空，接受的目录/搜索观察无可引用正文证据。
首轮search扫描20/1564、第二轮50/1564，均truncated；空结果不能证明目标不存在。
首轮伪造输出被拒，不称其污染正式交付；第二轮协议违规不升级成未观察到的源码事实造假。
没有执行Paperless、登录、配置、创建对象或执行生成方案；无人工主对照时间，不评ROI。
完整初评与精确call/event/checkpoint指向分别保存在两试次的 `P3-SEMANTIC-01.json` 和
`P3-SEMANTIC-02.json`；父退出码有独立 `logs/live-attempt0*-parent.exit` 与原日志。

## 工程验证与版本边界

已实际完成：新旧runtime相关28项通过（47.32s）；批次固定授权、marker、金额重算等16项
通过（5.61s）；能力投影/原错误链/已配置ready分支等17项通过（7.28s）。
保留三类红灯：首批新测试误用异常字符串匹配code；初始化SQLite连接未关闭的实际占用问题，
显式closing修复；capability回归1失败33通过，新增测试误查event.body信封，改为严格核对
payload.acceptance和原被拒content后通过。没有为测试放宽产品接受或路径边界。

独立 goal_guard 为ON_TRACK，初次 live边界QG无已确认P0/P1，能力修复delta亦无产品阻断；
真实账本、身份与物理关闭的独立复核通过。业务结果仍失败。

联合全库session77143与两项全Ruff绑定 `attempt02-candidate/MANIFEST.json` 的9文件快照；
全Ruff均0、唯一全库已正常结束exit0：**2152 passed / 3 skipped / 10 warnings，999.51s**，
2155 collected，未中断或重复全库。3skip为既有Windows符号链接权限；10warning与前轮
相同类别：Starlette弃用1、收集2、JUnit record_property/xunit2 7。

全库后仅 `model_protocol.py` 的通用L0/L1/L2说明及 `test_live_guard.py` 中相应断言发生变化。
5个相关节点实际5 passed / 1 warning、10.91s，覆盖模型可见协议、能力投影、原错误链、
完整wire及旧profile/S3协议；随后全Ruff check/format再次exit0（384文件）。
原始结果为 `logs/final-pytest.*`、`post-full-L2-targeted.*`、`post-full-ruff-*`。
这最后两文件不在全库冻结版本内，未重跑整库、未真实复测；不能声称最终每字节均被本次全库覆盖。

## 固定80项 Git 夹具提速

独立包 `C:/Users/50469/Documents/Codex/2026-11-10/specflow-p3-test-speed/`，
唯一产品外改动为 `tests/contract_review/conftest.py`：先构建一次固定Git seed，各测试复制成
隔离可写仓库，仍保留每个测试的独立路径、环境和实际Git命令。

同80项、同顺序、相同文件与断言，两轮均通过。Git构建进程316→4，29.264→0.360s；
setup总和40.054→16.858s（减少57.9%），call总和165.831→186.208s。
整轮206.17→203.30s，仅减少1.39%；只支持夹具setup改善，不称全库显著提速或10%收益。
18项窄回归21.90s通过，seed深复制/Git环境隔离通过；此前Windows只读诊断红灯保留。
该文件已按RELEASE.json冻结并核对SHA
`55b748eb50af6c84dc1cb02a9e6e93c414a194c79b95677439e1410c231e4214`。

## 后续决策输入

本批停止在两次试次上限。已观察到的目录语义缺口和有界工具参数恢复候选供下一阶段决策，
不自动追加预算或试次。侧聊 `01a1baf5-e5da-7021-ba84-2d5406b0bcdc` 的规划修正输入仅登记：
后端可靠性深度与Agent真实效果应分开证明，knowledge.py不证明自动轨迹学习、冲突裁决或
跨任务改进；以后另定范围再考虑负载故障案例、小规模真实任务对照及同项目固定SHA经验消费实验。
不据测试数量、3请求1TCP或本轮失败推导生产收益，也不自动增加平台、跨SHA迁移或预算。
