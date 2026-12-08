# Planning Checkpoint 存储实验

1. **测到的增长**　每条任务以 8 行 Checkpoint 持续保存已读取的摘录，累计正文 27,412 B，终态正文 5,718 B。
2. **引用省下的空间**　两条配对任务的累计正文均降至 12,852 B（−53.1%），终态正文降至 2,771 B（−51.5%）。SQLite 主文件各少 12,288 B。
3. **付出的代价**　终态每次还原两份摘录增加 6 次 SQL 查询，写入前还要校验原件。还原后的 State 和最终 Prompt Token 保持原值。
4. **恢复及证据**　两条配对任务与旧格式恢复均发布完整方案，证据对照固定 Git 一致。十一组故障校验无新派发，原工具回执只生效一次。
5. **采用判断**　暂缓接入产品默认路径。实测收益集中在 Checkpoint，原件保留期限和生产读取成本还需验证。

日期为 2026-12-08，范围为单宿主 SQLite、Planning 可观测性与证据表示。

开工基线为审查分支 `codex/h04-f03-offline-verification` 的 `200d74309af23d994ff9e5216408ad5a5ec07761`。原工作树有 25 个跟踪文件已修改、48 个未跟踪状态项，暂存区为空。开工清单保存在本机实验输出目录的 `initial-git-status.txt`。工作树中的历史记录、检索诊断及调用链接线已有独立改动，实验文件采用新增路径。

## 预注册与改动边界

1. **问题与验收**。连续读取固定 Git 证据后，业务接受在每个新 Checkpoint 重写仍保留的摘录。先走真实 Planning HTTP、Worker、SQLite 和发布链采集基线，再测试能否删去持久 Checkpoint 里的重复摘录。正常和故障恢复用例都必须发布完整方案，覆盖预先规定的两处源码事实，并对照固定 Git 验证摘录、路径和散列。等待用户、预算耗尽与证据校验失败分别记录。
2. **预期效果**。使用相同冻结输入、工具输出、预算与成功标准做配对。比较当前 State 的规范 JSON、当前与累计 Checkpoint 正文、已经保存的原件、SQLite 文件、读回开销、实际派发及最终请求的本地 Prompt Token。只有 SQLite 实际存储的正文变小，才计为快照收益。
3. **消费者与兼容**。运行场景由临时应用装配，对业务快照序列化和读取注入实验实现。检查 Worker 领取、运行、同输入恢复及发布。旧完整快照须能通过同一实验读链，可重开的库须证明调用与接受身份保留。
4. **架构**。保留 SQLite 内原有的调用结果、接受回执与 Checkpoint 写入事务。唯一可省略字段是冻结 Git `read_file` 观察内已存在原件的 `excerpt`。沿用证据 ID、路径、行号、blob 身份和摘录散列。
5. **耦合与依赖**。实验沿用已有配对恢复夹具、固定 Git reader 与来源证明。运行时默认存储格式和部署保持原样，迁移与分布式设计留待独立决策。Tokenizer 沿用仓库冻结工件，无模型推理。
6. **真值与失败判据**。发布内容和必要证据用独立 Git 读取核验。中断点要求工具已捕获响应、未提交接受回执。恢复须保持已捕获调用身份，恢复指令重放返回同一响应，接受仅生效一次。引用缺失、正文校验失败、输入归属变化与授权撤回须有可观察拒绝证据。供应方用量、固定本地分词器、Mock usage 与预算预留分别计量，缺失保留未知。

## 外部机制与项目适配

- SQLite 文档说明同一数据库事务的原子提交边界。实验让压缩后的正文继续走 `PlanningService.append_checkpoint` 的既有 SQL 写入，完好的接受回执、快照与指针继续随事务提交。SQLite 自身没有 Planning 的证据、权限或同输入合约，故代码仍通过既有业务入口执行。 [SQLite 原子提交](https://www.sqlite.org/atomiccommit.html)
- Git 2.53.0 的 `cat-file blob <oid>` 按 Git 对象身份读固定正文。项目的 `PlanningSources.execute` 叠加授权目录、快照会员身份、内容散列、行段切分和摘录身份。实验沿用上述表示，容量门仍随原有正文及快照写入生效。 [Git 对象读取](https://git-scm.com/docs/git-cat-file/2.53.0)
- Redis Saver v0.6.0 按 LangGraph 的 `thread_id / checkpoint_ns` 管理图检查点，并提供保存历史或仅保存最近记录的选择。该接口的提交与恢复合同属于 LangGraph，SpecFlow 此次保留同一 SQL 事务与全部历史行。 [Redis Saver v0.6.0](https://github.com/redis-developer/langgraph-redis/blob/v0.6.0/README.md)
- Prompt 计数以实际交给 Mock adapter 的文本消息为输入，沿用仓库的 Qwen ChatML 模板与 Tokenizers 0.22.2。OpenAI Chat Completions 的供应方 usage 属另一测量口径。 [固定 Qwen 工件](https://huggingface.co/Qwen/Qwen2.5-Coder-0.5B-Instruct/tree/ea3f2471cf1b1f0db85067f1ef93848e38e88c25) · [Tokenizers v0.22.2](https://github.com/huggingface/tokenizers/blob/v0.22.2/bindings/python/src/tokenizer.rs#L607) · [Chat Completions API](https://developers.openai.com/api/reference/resources/chat)
- Git LFS v3.6.1 的指针存版本、对象散列与原件大小。可以借鉴它先核对身份再还原字节的做法。这里沿用 SpecFlow 已有的接受调用和摘录元数据，原始证据仍走项目的授权和完整性校验。LFS 的对象传输与存储协议没有接入。 [Git LFS v3.6.1 指针规范](https://github.com/git-lfs/git-lfs/blob/v3.6.1/docs/spec.md#the-pointer)

## 项目源码核对

1. Planning HTTP 创建入口冻结 Git、执行策略和输入版本。共享 ReviewWorker 领到任务后校验 lease、当前输入、快照序号和资料目录，再进入 Planning 循环。 [API](../../src/specflow/planning/api.py#L65) · [创建](../../src/specflow/planning/service.py#L387) · [领取上下文](../../src/specflow/planning/context.py#L40) · [Worker 路由](../../src/specflow/contract_review/worker.py#L641)
2. 工具响应由 `PlanningRunner.tool` 先捕获到持久调用账本。接受器把完整观察放入 State，在同一业务事务内写入新 Checkpoint、当前指针、事件和接受回执。写入的 `canonical(state)` 是 SQLite 正文尺寸的来源。恢复已有同意图响应时使用原调用，不重派工具。 [工具与恢复](../../src/specflow/planning/runner.py#L223) · [接受事务](../../src/specflow/planning/acceptance.py#L41) · [快照读写](../../src/specflow/planning/service.py#L348)
3. 同输入恢复校验 Checkpoint 和来源。循环读取新一轮当前 State，从其观察重建投影，Worker 再组装最终角色消息和请求参数并派发；已捕获模型回包的续接也须沿原记录查找。 [恢复](../../src/specflow/planning/inputs.py#L619) · [控制循环](../../src/specflow/planning/workflow.py#L867) · [模型请求](../../src/specflow/contract_review/worker.py#L417)
4. 固定原件可以从 Git 对象读取，工具按需把原始 blob 保存到 `contract_review_source_blobs`，已接受调用也保留工具响应中的摘录。公开原文接口先校验项目路径授权和已接受身份，再验证摘录散列。现有分支按容量拒绝额外写入。本次未找到可对外承诺的原件或调用账本保留期限，重开试验以同一 SQLite 文件保有原件为前提。 [Git 原文读取](../../src/specflow/planning/sources.py#L174) · [正式证据读取](../../src/specflow/planning/evidence.py#L11) · [容量检查](../../src/specflow/contract_review/store.py#L259)

SQL 正文计量使用 `length(CAST(body AS BLOB))`。SQLite 对 TEXT 的 `length` 计算字符数，对 BLOB 计算字节数。主数据库文件以应用关闭后的文件大小另计。实验未测 WAL 写入量、SQLite 页写入次数或进程内存。 [SQLite length](https://www.sqlite.org/lang_corefunc.html#length)

## 第一阶段｜固定输入基线

正常任务连续读取 `settings.ts` 与 `readme.md`，再形成候选、复核和发布。恢复任务在第二次工具返回已落账、接受事务尚未提交时注入 SQLite COMMIT 故障。两条任务都要求正式方案覆盖 `adminRequired: true` 和 `configuration permission`，发布后用独立 `git show` 对照两处原件与摘录哈希。

| 任务及采样点 | 快照行数 | 当前 State / 快照正文 B | 累计正文 B | 关闭后 SQLite 文件 B | 模型 / 工具派发 | Qwen 本地输入 / 输出正文 Token |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 正常发布 | 8 | 5,718 | 27,412 | 774,144 | 4 / 2 | 6,406 / 1,139 |
| 故障回滚后，重开前 | 4 | 2,516 | 5,746 | 见结构化数据 | 2 / 2 | 1,417 / 57 |
| 同输入恢复后发布 | 8 | 5,718 | 27,412 | 778,240 | 4 / 2 | 6,350 / 1,104 |

两条任务各自的 Checkpoint 正文序列均为 339、511、2,380、2,516、4,502、5,704、5,742、5,718 B。第一次和第二次接受工具后，快照分别增加 1,869 和 1,986 B，后续候选与复核继续携带两份摘录。当前快照可在发布时略微缩小，累计仍因新行增加。每条任务另有 2,936 B 唯一原始 Git blob、37,460 B 调用正文和 7,554 B 步骤正文。

任务 grant 为 36 次模型、60 次工具和 900 秒。两条任务各实际派发 4 次模型和 2 次工具，Mock 用量各为输入 12、输出 16，终态未结 Token 和执行时间预留均为 0。模型预占时的输入字段合计 20,044 B，是最终 payload 的 UTF-8 字节，输出字段合计预留 4,096 Token。供应方用量为 `unknown`。恢复故障后另派发 2 次模型和 0 次工具，本地输入 4,933 Token、输出正文 1,047 Token；两次模型分别承担原流程的后续分析和复核。恢复任务的总模型与工具派发数和正常任务相同。

每次最终请求保存在 `baseline.json` 的 `wires_by_call_id`。正常任务在 Checkpoint 序号 0、2、4、5 派发的本地 Prompt Token 依次为 338、1,078、1,798、3,192，恢复任务为 337、1,080、1,794、3,139。每次附 Planning、输入、Job、step/call、投影散列及实际载荷。两条基线任务各自持有独立标识；存储表示引起的 Prompt 变化以第二阶段同任务配对为准。

顺利发布和中断后恢复均通过预注册业务判据，基线完成率 **2/2**。恢复使用原输入、原工具调用、原 step、原 Job 和原工具意图。原响应的接受回执最终只有一条，直接重放返回 `duplicate=true`，未增加接受、快照或事件记录。

## 第二阶段｜SQLite 持久快照引用原型

原型只对受控库中已接受、属于冻结 Git 输入且有缓存原件的 `read_file` 观察去掉重复的 `excerpt`。持久表示保留原观察的调用和意图 ID，沿用证据 ID、路径、行范围、blob OID、来源 ID 和摘录散列。夹具版本标记让读取端区分原型正文与旧完整正文。其他工具和模型原始响应保持现有账本表示。

写入前先核对同输入已接受的调用结果，并在同一事务内从冻结目录和缓存复读原件，再省略摘录。读取时校验当前输入、冻结 Git 目录和项目授权，还原结果须与同一任务和输入的接受调用、意图和回执吻合。两处均通过只读缓存视图调用 `PlanningSources.execute`，复用已有 blob 校验和摘录算法。缓存缺失时返回错误。公开原文 API 与发布仍经项目原有入口。配对实验在同一 pytest 进程内关闭并新建 FastAPI 应用和 Worker，继续打开同一 SQLite 文件。故障通过 SQLAlchemy 提交钩子注入，模型返回使用离线夹具。

| 配对任务 | 表示 | 终态快照 B | 累计快照 B | 还原后 State B | 关闭后 SQLite 文件 B | Qwen 本地 Prompt / 输出正文 Token |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 正常发布 | 完整正文 | 5,718 | 27,412 | 5,718 | 774,144 | 6,406 / 1,139 |
| 正常发布 | 引用原型 | 2,771 | 12,852 | 5,718 | 761,856 | 6,406 / 1,139 |
| 重开恢复发布 | 完整正文 | 5,718 | 27,412 | 5,718 | 778,240 | 6,350 / 1,104 |
| 重开恢复发布 | 引用原型 | 2,771 | 12,852 | 5,718 | 765,952 | 6,350 / 1,104 |
| 重开时才启用原型 | 旧前缀 + 引用 | 2,771 | 15,624 | 5,718 | 770,048 | 6,350 / 1,104 |

正常和恢复各自的配对臂从同一已受理的库种子复制，使用同一冻结输入和确定性测试 ID。两组对照的最终适配器请求逐字节一致，各派发 4 次模型、2 次工具。恢复阶段各新增 2 次原业务模型调用和 0 次工具派发。新旧路径各保有 8 行快照，2,936 B 的唯一 Git 原始 blob 已在两臂存在，引用原型没有另存一份。调用和步骤账本仍占 37,460 B、7,554 B。

恢复任务回滚后，引用臂的 4 行前缀共 2,974 B，完整臂为 5,746 B。旧格式兼容臂以真正的完整正文前缀重开，继续写引用格式，历史前缀逐字节保留。正常及恢复均从正式证据接口读到同一摘录，发布引用覆盖预注册的两个路径，并与固定 Git 重新计算的正文及散列一致。

终态单次还原额外执行 6 次 SQL 查询，包含当前输入、冻结目录各 1 次，两份 blob 各 1 次，两条接受记录各 1 次。全流程读取次数随 HTTP 轮询变化，结构化数据区分两种口径。写入端单列用于确认调用、冻结目录和 blob 的查询数。正常引用臂共 10 / 6 / 10 次，恢复引用臂 12 / 7 / 12 次（含回滚尝试），旧格式兼容臂 8 / 4 / 8 次。干净归档最终复验中，从发起 resume 到轮询观测到发布，完整臂 0.525 秒、引用臂 0.678 秒、旧格式兼容臂 0.556 秒。这是一次受控实测，包含正常分析和复核，未测生产恢复延迟。

### 故障处理与业务结局

| 引用故障 | 结果 |
| --- | --- |
| 缓存原件缺失，或仅有已捕获响应且无接受回执 | HTTP 409 `CHECKPOINT_REFERENCE_MISSING` |
| 原始 blob 散列、摘录散列或冻结输入的 Git 提交与目录不一致 | HTTP 409 `SOURCE_INTEGRITY_INVALID` |
| 两份引用中一份缺少摘录散列，或快照版本标记丢失 | HTTP 409 `SOURCE_INTEGRITY_INVALID`，结构检查在读取原件前拒绝 |
| 夹具引用版本未知 | HTTP 409 `PLANNING_CONTEXT_INVALID` |
| 项目 Git 目录移出允许范围 | HTTP 403 `REPOSITORY_PATH_FORBIDDEN` |
| resume 已入队，领单前原件消失 | Worker 领取报 `CHECKPOINT_REFERENCE_MISSING`，已有 Job 记录为失败 |
| 第二次响应已捕获、接受前丢失其原件 | resume 返回 HTTP 202，Worker 以 `CHECKPOINT_REFERENCE_MISSING` 停止，接受事务回滚 |

上述十一组故障均新增 0 次模型或工具派发、0 条接受、0 行 Checkpoint。最后一种故障多 1 个显式恢复 Job，原 call、step 与捕获的响应均在账本保留，其余十组在故障测量期间新增 Job 为 0。输入版本错配通过修改冻结输入里的 Git 提交制造，授权变化通过把项目目录指向允许范围外制造。未纳入的文档与其他工具响应在原型编解码测试中保持原内容。

| 基线外的对照任务 | 业务结局 | 模型 / 工具 | 发布检查 |
| --- | --- | ---: | --- |
| 需要用户决定范围 | `waiting_user` | 4 / 1 | 有 partial，尚未完整发布 |
| 单 Job 模型上限设为 2 | `blocked_runtime / BUDGET_EXHAUSTED` | 2 / 2 | 无正式方案 |
| 提交未经接受的证据 ID | `blocked_runtime / PLAN_EVIDENCE_INVALID` | 4 / 2 | 无正式方案 |

预注册要求完成的两条任务均交付完整方案。若计入三个专为分类运行的未完成任务，完整发布为 **2/5**，其中各有 1 条等待、预算耗尽和证据失败。第二阶段的 4 个同条件执行及 1 个旧格式兼容执行全部满足完整发布判据，各覆盖 2/2 个必要来源。

## 决策与证据边界

暂缓在产品运行路径采用此次表示。两条任务均显示快照正文降幅超过一半，关闭后主库文件只缩小约 1.6%，调用、步骤及证据原件仍保留。读回会重复查询并重新装载正文，当前实验尚无生产容量、读取频率或保留周期数据。持久正文缩小、运行 State 缩小、Prompt 缩短是三个独立结果。本次实测成立的是第一项。

代码只在离线 pytest 夹具安装。两个实验臂使用各自的临时库，已经写出的引用库依赖同版本读路径。实验范围止于当前单宿主表示，默认格式切换和历史迁移另行决策。引用原件的保留周期至少要覆盖引用快照的可恢复周期，仍需产品层明确。业务结论限于单宿主、两份固定 Git 摘录、这组预算及所列故障。

## 复跑与数据

在仓库根目录运行下列 PowerShell，已存在的输出目录可用新目录替换。路径中的固定 tokenizer 目录需包含上文 Qwen 版本的 `config.json`、`tokenizer.json` 与 `tokenizer_config.json`，项目校验文件和模板哈希。此命令读取本地工件，模型使用 Mock。

```powershell
& {
    $probeRoot = Join-Path $env:USERPROFILE 'Documents/Codex/2026-12-08/SpecFlow存储层学习/planning-storage-run'
    $env:SPECFLOW_TOKENIZER_DIR = Join-Path $probeRoot 'qwen-ea3f2471'
    $env:SPECFLOW_STORAGE_PROBE_DIR = Join-Path $probeRoot ("rerun-" + [guid]::NewGuid())
    $testModule = 'tests/planning/test_checkpoint_storage_probe.py'
    $env:SPECFLOW_STORAGE_PROBE_PHASE = 'baseline'
    & .venv/Scripts/python.exe -B -m pytest -q -p no:cacheprovider "${testModule}::test_checkpoint_storage_probe"
    if ($LASTEXITCODE -ne 0) { throw 'Planning storage probe failed in baseline' }
    $env:SPECFLOW_STORAGE_PROBE_PHASE = 'reference'
    & .venv/Scripts/python.exe -B -m pytest -q -p no:cacheprovider $testModule
    if ($LASTEXITCODE -ne 0) { throw 'Planning storage probe failed in reference' }
    $env:SPECFLOW_STORAGE_PROBE_DIR
}
```

本轮首次基线保存在 `planning-storage-run/baseline.json`。最终双阶段复验输出位于 `planning-storage-run/rerun-dc9f3562-049a-48e6-a3cf-652da1d596ed/`。其中 `baseline.json` 和 `reference.json` 包含逐任务 SQL、预算、接受回执、实际 adapter 请求和配对明细，`reference-negative.json` 与 `ending-*.json` 分别记录引用故障与三类业务结局，`preregister-*.json` 保存运行前确定的判据和输入信息。结构化数据保留在本机。Git 提交包含复跑代码和本报告。

## 验证结果

| 检查 | 本轮结果 |
| --- | --- |
| 第一阶段首次基线 | 1 通过，5.48 秒 |
| 终审修复后，按报告命令在固定提交的 Git 归档复跑 | 基线 1 通过，8.88 秒；引用与分类 5 通过，32.00 秒 |
| 固定提交 Git 归档的既有恢复、预算和分词相关定向回归 | 27 通过，95.26 秒 |
| 两个新 Python 文件的 Ruff 检查与格式检查 | 通过 |

归档复验通过显式的 `PYTHONPATH` 从固定提交载入项目代码，隔离工作树原有的未提交改动。既有 27 项定向回归涵盖 S2、版本迁移、摘要事务回滚、完整重跑与恢复配对、子进程强制终止，以及固定 Token 预算。最终两阶段终端和 Ruff 记录在本机 `tracked-snapshot-recheck/`。测试出现已知的 Starlette TestClient 弃用警告。由于改动只在离线测试与报告，本轮验证覆盖受影响的链路，未运行全仓门禁。
