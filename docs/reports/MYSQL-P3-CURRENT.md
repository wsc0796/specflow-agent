# MySQL P3 CURRENT

- 日期：2026-11-24；阶段：P3实施和必要定点完成，原完整门槛3红已定位并完成受影响修复，Astra独立终审限定PASS，P3已收尾，无必须修复项；没有测试在运行。
- 唯一checkout：C:/Users/50469/specflow-h04-f03-20261023；HEAD d2d5a65226ba661ea152c960e37c4c82552d90d4；开始460条工作区记录保留，不提交/推送/部署。
- 证据根：D:/Documents/SpecFlow-Migration/mysql-p3-20261124（受限ACL）。P0-P2记录和旧库不覆盖，默认SQLite、普通MySQL URL拒绝；只允许显式登记合成MySQL配置及受控test adapter。
- 本轮核心/SQL/五键/v2/所有app准入/共boot/Run/Worker/旁路守卫已接；同物理不可重连writer、统一Core+ORM门、RR只读快照、lost禁止新写/派发，旧迟到不写业务且保UNKNOWN/占槽。

## 完整门槛与修复覆盖

- 唯一完整uv run pytest -v已结束（原会话24454）：2707 passed / 3 failed / 58 skipped / 3 warnings，2405.81秒，exit1。pytest-full.log/result.json原红完整保留；未另起全套，不能写最终快照全量全绿。
- 58 skip=55显式MySQL新库opt-in+3 Windows符号链接；真库按已完成的独立分批验收，不把默认skip当真库重跑。
- 三红：旧单参Database factory不接mysql_test_registration=None；提炼/摘要两测试把0.2/0.12秒施于所有普通前置调用，seq1 analysis先CALL_RESULT_UNKNOWN，目标阶段未到。两份原失败SQLite只读快照及时间线在full-failure-databases和full-failures-readonly-diagnosis.json。
- 修复：仅登记非None传新构造关键字；仅两失败测试按持久step.role将真正目标物理等待保持0.2/0.12秒，普通前置用原通用fixture等待。entered.wait(5)、UNKNOWN/迟到/占槽断言不放宽，不改生产超时。
- 原失败3项定点：full-failures-targeted-fix-01.log，3pass/5.29秒；三文件受影响消费者：post-full-affected-consumers-02.log，33pass/55.07秒；修改3个Python Ruff check/format通过。
- 原全套运行相关494文件冻结，结束后仅上述1产品+2测试改变；post-full-fix-preimages.json保存原始失败版本，stable-after-fixes.json记录最终与原全量覆盖边界。最终清单63项（49改、14新），旧460项与对方成果不混入。

## 已完成真实定点

- 核心real-kernel-01：8pass/39.41秒；真实1213：1pass/7.58秒；v2：4pass/45.50秒，保P2 v1 checksum、合法后继及两中断窗口、末表非空首DDL前拒绝。
- Happy HTTP/fake Worker已通过；legacy Run及lost/旧迟到Worker各通过；独立TrialLedger既有迟到结算通过，lost后新reserve/transport拒绝而received仍可记既有结果。
- real-acceptance-faults-07：2pass/31.93秒，阻塞fake I/O时另一HTTP短写完成；真实COMMIT成功后注入丢回复，503 retryable=false，新实例同key原201回执且无重复记录。
- real-budget-dispatch-stop-08：1pass/11.79秒。SQLite核心/Run/schema/Worker/Trial/Live/Workbench：112pass/1skip/115秒。
- SQL worker五键真实并发、Project HTTP、EXPLAIN/JSON及4个真实业务合同均分批通过并冻结；sql-current.json/sql-business-races.json/sql-candidate-files.json为准确来源。保全部初始红和分批边界。
- 全套前稳定全Ruff check/format通过（489格式文件）；全套后仅3文件的必要Ruff通过，不仪式化重跑未变化部分。

## 共享checkout交接：RELEASED

- 切块聊天01a20b9e-66f4-7fd2-afd3-89a79e490602只读此CURRENT，无需回消息。其活跃py/测试均在repo外，repo内非代码证据不计P3，不移动/删除。
- planning/retrieval.py含本轮P3 business_sql适配，SQL worker已冻结；planning/embeddings.py不是P3写文件；tests/planning/test_s3_faults.py的ContractEncoder后续改动同批等待。
- 三共享文件已在Q3限定PASS后明确放行：planning/retrieval.py、planning/embeddings.py、tests/planning/test_s3_faults.py。接入必须保留P3既有business_sql/MySQL/SQLite适配，不用旧整文件草案覆盖；后续改动不计入P3、不更新P3源快照。

## 接续

- P3完成收尾并停止，Astra只读最终审查来源/root/mysql_final_review（2026-11-24，xhigh），限定PASS。原完整3红与最终3+33定点边界不变；不再测试/改源/依赖/库，不开始P4。
- P4、正式历史搬迁、切库、真实provider、恢复旧授权、commit/push/deploy均NOT_RUN；旁路旧SQLite证据读取器不宣称支持MySQL。
- 主聊天上下文最后已知点为2026-11-24北京时间19:06:03：294453/828400约35.55%，仅该时点主聊天值，非本子代理/账户额度；旧.claude监督不是本Codex比例证明。

## 最终放行记录

- **RELEASED / P3终审已通过（限定PASS）**。UTC：2026-11-24T12:27:19.010170+00:00；当地北京时间：2026-11-24T20:27:19.010170+08:00。
- 接收：切块聊天01a20b9e-66f4-7fd2-afd3-89a79e490602，只读查看本CURRENT；无需且未向其发消息。
- 放行：planning/retrieval.py、planning/embeddings.py、tests/planning/test_s3_faults.py；保留已有P3 SQL改动，基于当前源重新接入。
- P3源/测试终审哈希仍以stable-after-fixes.json和final-state-verification.json为准；之后切块自行记录新前置/最终清单，P3快照不会为其更新。
- 终审证据入口：delivery-summary.json、delivery-files.json、post-full-ruff-recovered.json（原工具时间/命令/组合exit及独立check exit未采集说明）。
