# S4 第一版工程整合与接续

2026-11-09，Asia/Shanghai。**S4冻结P2工程范围完成：本轮独立quality_guard三项覆盖缺口补证后定点PASS，最终三门禁全部exit0：2120 passed / 3 skipped / 3 warnings，pytest1060.11s，Ruff格式373文件。** 任务模型/Reviewer为受控替身；固定本地CPU embedding为真实模型。P3业务语义、真实任务质量与ROI仍为NOT_RUN。

唯一checkout `C:/Users/50469/specflow-h04-f03-20261023`，分支 `codex/h04-f03-offline-verification`，HEAD保持 `d2d5a65226ba661ea152c960e37c4c82552d90d4`。主协调 `01a1bdf2-2703-7e61-b0ee-27c608ba6a0b` 实际派发全新Sol/xhigh执行者 `/root/s4_executor`；先核实RELEASE released=true、无在途命令、752份基线副本/6937116bytes一致、361份产品/脚本/测试/配置相对S4基线零变化后接管。全部旧WIP保留，无提交推送、部署、新Goal/worktree、真实远程Provider或旧真实F01试次/账本操作。

## 交付与变更归属

S4复用已有S3 profile和真实API/共享Worker/SQLite账本，完成S1—S3组合验收。**产品行为零改动**；`src/specflow/planning/api.py`仅纠正过期模块说明。README补齐S3装配、知识资料/候选、API及CLI合同：不改默认profile，不新增planning CLI，不以旧API退休为前提。`specflow run`仍为legacy/multi-agent报告流水线。

新增四份测试：`tests/planning/test_s4_integration.py`、`test_s4_boundaries.py`、`test_s4_qg_coverage.py`与`tests/contract_review/test_s4_mixed_history.py`，共29个实际参数化节点。`scripts/planning/demo_s4_offline.py`复用同一驱动，需checkout的dev/retrieval optional依赖，不是生产编排平台。

外部证据根 `C:/Users/50469/Documents/Codex/2026-11-09/specflow-s4-integration/`。`baseline/`不可覆盖；`baseline-relative.diff/.json`区分S4增量与全部既有WIP；`review-candidate-01/02`保留审查版本，最终交付见`final-delivery/MANIFEST.json`。冻结任务和原调度属于S4准备层，不伪称本执行者新增产品能力。

## 实际组合故事

`cpu-story-02/story.json`保存真实API受理→共享Worker→固定Git/授权MD/TXT工具→持久接受/checkpoint→partial/答案/整体复核→有界Reviewer→发布/历史查询。前序请求先实际读原文、提出两条带出处NOT_RUN candidate并交付零WorkItem方案，显式项目规则另经规则API发布。当前请求真正本地混合检索，读取并接受TS、Markdown与TXT原文；一条candidate采用、一条有理由拒绝。

两个政策问题保留独立调查，只有依赖未答政策时进入waiting，Worker随后完成另一个请求。关闭并重开实际应用后，同一SQLite的input/checkpoint/预算保留；先答一个问题形成新input并完成解锁事项，另一问题仍开放、方案诚实partial。第二答案后整体继承复核和Reviewer完整交付；同SHA再变更取消第二任务，全部继承有去向，取消项不复活。

| 阶段 | phase | 累计模型调用 | 累计工具行动 |
|---|---|---:|---:|
| 01-waiting | waiting_user | 8 | 5 |
| 02-partial-answer | waiting_user | 10 | 5 |
| 03-complete | delivered | 13 | 5 |
| 04-revised | delivered | 16 | 5 |

各阶段包含实际input、basis、job、call/instance、接受、checkpoint、candidate/review、plan、事件与预算。四份历史JSON/Markdown保持同一plan身份，跨请求plan ID拒绝。文档受理后磁盘改动仍读固定原文；最后模型调用均quiesced、物理slot为空。真实CPU provider由索引状态断言，不按文件名推断。

candidate不是答案或规则，检索保持not_determined/不自动采用；采用先接受当前出处，拒绝有理由，NOT_RUN不升成功经验。真CPU仅证明当前工程夹具链路，没有改冻结Dev/P0/oracle/Holdout、调优检索或重跑旧Dev/CPU探针。

## 失败、并发、资源与兼容

本轮新增反例及既有测试复验覆盖：迟到结果/失败/Reviewer不覆盖新input；连续输入、并发答案和持久pending；plan/checkpoint/current/event四写入点故障全回滚，同输入恢复单版；一次格式纠错、有界复核失败；循环/悬空依赖/缺原文不得complete；无/外来出处及虚假成功经验拒绝；来源授权收缩、candidate修订/退役、编码中最终fence；Git链接不可读原因及连续文本分页。

规则在waiting/paused/delivered/reviewing均失效，GET不派发；版本竞争一赢家。合法project确认→src局部替代→独立operations切片withdraw后，201/版本递增、旧removal_slices/新src效力、原文历史与显式新input basis均保留。

v9→v10迁移失败原子回滚，升级/兼容只读保留旧waiting/plan/预算并拒写。混库用例通过真实API在同一数据库形成旧Report、Impact、UNKNOWN原调用和新S3方案，同Worker正确路由、跨类型查询拒绝，重开后身份与预算保留。旧replay、v7/v8迁移及兼容合同也在本轮复验；只读保全不冒充完整旧业务回退。

A+B本轮证据包含真实准备取消/关闭/排队和物理收尾、3请求复用1TCP而fresh生命周期为3TCP、每次guard预占/HTTP/用量结算各3次且ID独立、累计预算保留、encoder忙时拒绝及真实finally释放。具体节点和JUnit测量属性在矩阵ABa—ABi，未用仅数据库phase代替物理结束。

## 覆盖与独立审查

`ENG_COVERAGE.md/.json`为**81个原映射＋3个补证映射**，仍对应冻结ENG-01—23及A+B约束，不新增独立业务场景。C/N/R分别标本轮组合、新反例、旧测试本轮复验。`node_result`仅表示实际节点执行；`coverage_status`独立来自审查记录，不由节点PASS自动推出覆盖完整。

本轮全新Sol quality_guard初审有条件PASS、覆盖PARTIAL三项：ENG14c仅测basis_sequence、ENG18b仅测无效重复withdraw、ENG17a未直接证明Git旧commit过滤。初审矩阵与结论保留在`ENG_COVERAGE-pre-QG.*`、`QG_COVERAGE_REVIEW-initial.json`及candidate01。

同一QG对candidate02定点正式PASS，三项全部闭合：原14c→14f补证错误candidate_hash、无accepted review/发布且call/instance/预算保留；原18b→18f补证合法独立切片withdraw及新basis；原17a→17h分别以新请求/显式refresh证明C2只改无关文件、出处blob相同，实际检索仍过滤C1 candidate、强行adopt被KNOWLEDGE_NOT_RETRIEVED拒绝且旧记录可查。三原行当前coverage=PASS并链接补证；这些补证只用ContractEncoder，不重跑CPU或247回归。

## 实际验证与红灯归属

所有命令显式在唯一checkout执行；测试子进程移除四项SPECFLOW_LLM配置，UV_NO_SYNC=1/UV_OFFLINE=1，保留HTTP阻断及原有窄loopback例外，无深basetemp、无依赖同步。每条完整argv、时间、PID、原始log/exit在同名`.json/.log/.exit`，相关批次另有JUnit。

| 批次 | 实际结果与归属 |
|---|---|
| s4-focused-01→02 | 首轮2个新增驱动失败：单项历史无applicability、Seed漏继承去向；修驱动后2 passed/exit0，未放宽产品。首轮日志为原始GBK；运行器末尾解码失败也保留，pytest真实exit已保存。 |
| s4-boundaries-01 | 16 passed，pytest22.99s，exit0。 |
| s4-boundaries-02 | 22 passed，pytest30.04s，exit0。 |
| s4-relevant-01 | 247 passed/1 warning，pytest383.92s，exit0；planning、A+B/HTTP/guard、迁移/混库、Report/Impact/replay、旧CLI/import。 |
| s4-cpu-story-01→02 | 两次exit0；02墙钟12.781s。02因新增CPU provider、quiesced/空slot、跨请求拒绝断言及runtime快照而必要复验，动作/排序未改，此后未重复。 |
| s4-qg-coverage-01→02 | 首轮3 passed/1 failed：NoProposal替身kept旧WI却给0WI，产品正确INHERITANCE_INCOMPLETE；仅修替身保原任务，定向两过滤路径2 passed/exit0（10.69s）。另两已过节点不受helper变更影响，QG已核归属。 |
| 聚焦lint | 两处长SQL E501留红灯，拆相邻字面量后exit0；无SQL语义变化。QG补测lint也exit0。 |
| final-ruff-check | uv run --offline --no-sync ruff check .；exit0。 |
| final-ruff-format | uv run --offline --no-sync ruff format --check .；373 files，exit0。 |
| final-pytest | 唯一一次uv run --offline --no-sync pytest -v；2123 collected，2120 passed/3 skipped/3 warnings，1060.11s，exit0。 |

最终session64401、PID30156已正常结束，包装器记录结束时间19:37:31.925+08，墙钟1068.797s；与pytest内部耗时分别报告。3跳过均为Windows符号链接权限用例，3警告为既有Starlette弃用与两个类收集警告。最终六份源码/脚本/测试文件与candidate02逐字节一致；门禁后仅同步文档和交付证据。没有在途测试，没有重跑全库。

## 固定本地backend复现入口

已准备模型目录为 `C:/Users/50469/Documents/Codex/2026-11-08/specflow-s3-implementation/models/minilm-e8f8c211`，固定官方多语MiniLM revision `e8f8c211226b894fcb81acc59f3b34ba3efd5f42`。复用项目.venv Python3.12.10、ORT1.31.1/tokenizers0.22.2/numpy2.4.5，不重下载/同步依赖或安装Torch/ST；实际LocalEncoder为CPUExecutionProvider、384维mask mean/max128/L2。先在唯一checkout执行，产物目录必须尚不存在：

```powershell
'SPECFLOW_LLM_BASE_URL','SPECFLOW_LLM_API_KEY','SPECFLOW_LLM_MODEL','SPECFLOW_LLM_TIMEOUT_SECONDS' |
  ForEach-Object { Remove-Item "Env:$_" -ErrorAction SilentlyContinue }
$env:UV_NO_SYNC = '1'
$env:UV_OFFLINE = '1'
uv run --offline --no-sync python scripts/planning/demo_s4_offline.py `
  --output '<尚不存在的绝对工程产物目录>' `
  --model 'C:/Users/50469/Documents/Codex/2026-11-08/specflow-s3-implementation/models/minilm-e8f8c211'
```

此为复现说明，本轮收尾未再执行故事。脚本在自身进程阻断真实HTTP，使用实际API/Worker/SQLite及本地encoder；远程任务模型/Reviewer仍为受控替身。装配参数、profile和实际模型状态也保存在story.json/STORY_RECEIPT.json。

## 交付边界

S4仅完成P2工程组合。真实远程任务模型/Reviewer、P3语义评测、真实自主调查、方案业务质量、Paperless实施结果与ROI为NOT_RUN；多人化、部署、旧系统退役未实施，API key不代表多用户身份。没有新增平台、扩大物理并发或隐式重试。

下一步需独立的P3试次授权/冻结判据与预算，不能把本轮工程通过作为真实业务效果证明。上下文监督多次healthy仍指旧Claude be50811d，当前Codex可靠比例未知；恢复状态和最终实物入口保留在ENGINEERING_RECOVERY.md，不编造50%或宣称窗口迁移。

主协调已转回同一S4 QG对原始最终门禁的一次性只读确认：最终三门禁PASS，并确认源码/脚本/测试与candidate02一致。该结论不是测试执行替身；原始执行日志和exit保留。执行者完成本次文档及manifest封装后停止本轮写入，不自动开下一阶段。
