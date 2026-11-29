# S3 资料、正式规则、候选记忆与本地语义检索

2026-11-09，Asia/Shanghai。**状态：冻结S3工程范围完成，同一独立quality_guard定点PASS，最终三门禁全部exit0：2091 passed / 3 skipped / 3 warnings，pytest 1827.83s，Ruff格式368文件。** 远程任务模型/Reviewer业务语义和ROI仍为NOT_RUN，不据此宣称S4或完整业务MVP完成。

唯一checkout为 `C:/Users/50469/specflow-h04-f03-20261023`，分支 `codex/h04-f03-offline-verification`，HEAD仍为 `d2d5a65226ba661ea152c960e37c4c82552d90d4`。当前主协调为 `01a1bdf2-2703-7e61-b0ee-27c608ba6a0b`，唯一工程执行者 `/root/s3_executor`（Sol/xhigh）。没有提交、推送、部署、新Goal或worktree。

冻结任务：[CR02-P2-S3-KNOWLEDGE-RETRIEVAL](../tasks/CR02-P2-S3-KNOWLEDGE-RETRIEVAL.md)。A/B已经独立验收完成，本次保留其准入、HTTP生命周期及全部既有WIP。本次差异按“初期9项准备＋post-AB续作”分段，不能将A/B的API/provider/Worker改动归入S3。

## 实现范围与权威边界

| 接点 | 当前实现 |
|---|---|
| 固定资料 | Git原有固定commit/对象读取保留；本地Markdown/TXT有独立document snapshot、原字节hash、逻辑document_key和显式文件授权。拒绝超限、非UTF-8、其他格式与链接/接合点；读取竞争失败不产生半份快照。原文件改变不改旧input，显式refresh生成新input，恢复前校验所需原文。 |
| 正式规则 | 复用原ruleset/decision表，新增显式project-rule.v2的project/path_prefix范围与可选版本条件；confirm/supersede/withdraw采用确定性包含及移除关系，拒绝跨格式直接替代。旧API维度不足为unresolved；旧接口遇不能完整解释的新格式明确拒绝并指向新入口。 |
| 当前依据 | S3 input冻结rules_basis，领取及全部共享ledger fence检查当前规则版本。waiting/paused/delivered等无活动job也在纯GET投影basis_outdated，旧plan不再显示当前ready；GET不派发，旧basis答案返回冲突并保留客户端文本，显式继续才创建新input并整体复核。 |
| 候选记忆 | 仅从实际接受的原文提议cognition/experience candidate，带project、出处、request/input、适用条件和NOT_RUN。幂等身份、显式修订/旧条目退役、显式退役及历史保留；任务答案不成为正式规则，NOT_RUN不成为成功经验。 |
| 检索与目录 | 保留精确/字面搜索，BM25与固定多语言CPU embedding经RRF融合，不相加原始量纲。项目/输入/授权/版本/状态先过滤，再排序。L0定位、L1有版本的确定性原文摘录、L2显式原文读取；候选logical_path仅作目录位置，真实定位、授权及引用仍来自source_ref。 |
| 使用与后处理 | 每次retrieved/projected/adopted或rejected独立留事件。采用需要当前已接受原文核验，候选/摘要/向量不生成可引用Evidence。提案随业务checkpoint保存，candidate materialization与索引分别可见；失败保留错误和已提交checkpoint/方案，不隐式重试。 |

S3以显式 `planning-engine.s3` profile接入，复用既有 `planning.s2.v1` 状态协议；新S3_ACTION与旧S1/S2动作适配器分开。只追加迁移10，历史1—9 SQL/checksum不变；使用原SQLite、单Worker、job/call/event/预算账本，不建第二通用调度。

HTTP慢准备使用原PreparationGate；Worker资料动作仍经reserve_call、perform_io、执行权和工具期限。每个PlanningService只有一个懒加载encoder，实际encode线程持有非阻塞互斥锁，忙时429 `LOCAL_ENCODER_BUSY`，没有第二编码队列或隐式重试；实际返回/异常后才释放。没有扩大物理模型并发或修改A/B参数。

## 固定24条真实本地Dev

冻结文件 `benchmarks/planning/retrieval-dev-v1.json` 的SHA256仍为 `94B7EF67EC97BA0AD855DB9F9DB9D4E2D858C8791E731257B21BCBBF78185E59`。语料、查询、标签、组、分母和门槛未改；没有调参追满分，也未读取P0/oracle或旧Holdout。

前置setup走真实API/Worker，接受两份合成原文并建立带出处candidate。每份出处只含各自冻结正文，不包含query/qrels，也不补造成功或确认历史。首次Dev推理前，正常index-preview明确 `encoder_called=false`，核对22物理单元、固定目录并集范围内20单元、范围外2份出处。20条的原kind/text/path、行号、版本、canonical source_id及真实source_ref逐条校验并保存在setup-manifest。candidate logical_path不伪装为真实Git文件。

所有查询/三模式共用 `path_prefixes=[src,handbook,notes]`，先形成同一候选集合再排名。此范围仅由冻结corpus根目录决定。**结论只针对该固定scope，未测默认全索引中候选与出处重复对效果的影响。**

| 模式/分组 | Recall@1 | Recall@3 | Recall@5 | MRR@5 |
|---|---:|---:|---:|---:|
| 字面：全部20正例 | .20 | .20 | .20 | .20 |
| BM25：全部20正例 | .25 | .30 | .30 | .2667 |
| 混合：全部20正例 | .65 | .85 | .95 | .7558 |
| 混合：8条同义 | .125 | .625 | .875 | .3896 |
| 混合：8条跨语言 | 1.00 | 1.00 | 1.00 | 1.00 |
| 混合：4条精确 | 1.00 | 1.00 | 1.00 | 1.00 |

13条正例出现BM25@5漏检而混合命中：s02/s03/s04/s06/s08和z01—z08。唯一混合top5 miss为s05，相关c05实际第11；top5为c01、c18、c16、c13、c08。完整排名保留，没有删除失败样本。

4条无答案中，混合4/4均返回不相关候选，候选率100%、空结果0；BM25候选率25%、空结果3；字面空结果4。产品返回 `answer_status=not_determined`、`automatic_adoption=false`，不能把候选解释成有答案、采用成功或ready。开发集未自动采用；另有实际负向adopt尝试验证拒绝边界，不能仅用“评测未请求采用”代替安全合同。

真实模型为固定官方多语言MiniLM revision `e8f8c211226b894fcb81acc59f3b34ba3efd5f42`，ONNX SHA256 `98a01d88b7de996cdea58c32ca71208c09968d143798814b2ea09d3439dc334f`。产品LocalEncoder实际使用384维mask mean、max128、L2与CPUExecutionProvider；项目optional依赖为ORT1.31.1/tokenizers0.22.2/numpy2.4.5，懒加载，不装Torch/ST整包、不改全局Python、不重复下载。

| attempt-01当时版本实际资源 | 数值及口径 |
|---|---|
| 冷索引HTTP | 4.875s |
| 完整本次评测 | 9.328s墙钟，10.547s CPU |
| Windows峰值工作集 | 519122944 bytes，整个Python/API/ORT评测进程，不是模型独占 |
| 原准备下载体积 | 8个固定文件，127537270 bytes；准备阶段hash与许可记录保留 |
| 费用/远程边界 | 本机CPU，无真实远程任务Provider/付费API；任务模型/Reviewer为受控替身 |

原CPU探针首次峰值内存为null的历史不回填。本轮补得的工作集来自实际评测进程。以上不证明真实任务自主调查、业务方案质量、泛化或ROI。

这些时耗和峰值绑定attempt-01当时的评测版本。此后增加了encoder互斥、最终candidate/index fence及当前Git授权校验，排序实现、冻结语料与配置未变；旧时耗不作为最终版本性能验收，没有为性能额外重跑Dev。

## API/Worker完整故事与故障

`s3-real-local-story-01/` 保存真实API受理、单Worker、共享调用账本、真CPU索引/中文检索、读取 `_fixture_provenance/c05.txt` 原文并接受、核验采用candidate、受控Reviewer和持久方案/Markdown。模型侧6次受控调用、3次实际资料工具，规则账本仅1条显式project-rule；candidate没有自动升规则。setup另为5模型＋2工具，共7次调用，不能把7写成模型投影数量。

已完成的专项包括：原文固定及显式refresh；旧S1/S2动作隔离；无job规则失效GET不派发/旧答案文本保留/显式继续；局部替代及跨格式拒绝；旧规则unresolved；candidate出处/幂等/NOT_RUN；候选后处理失败及索引失败分别可见且不回滚已接受checkpoint/已发布方案；未读取当前原文的实际adopt拒绝；读完原文后、采用前退役的实际adopt拒绝；修订后旧条目退役/历史保留/逻辑目录和索引失效；缺正文resume在派发前拒绝；encoder竞争下忙时无第二物理调用并在真实返回/异常后恢复可用。

| 验证批次 | 原始结果 |
|---|---|
| slice1-01 | 39 passed / 2 failed，114.86s。旧S1/S2/迁移通过；新测试CRLF预期与S3上下文project_id接点失败。 |
| slice1-fixes-02 | 4 passed，8.45s。测试保留Windows原字节语义，project_id从RuntimeContext补齐。 |
| faults-01 | 3 passed / 1 failed，13.04s。新旧Scope夹具缺必需维度，旧验证器正确拒绝。 |
| scope-faults-02 | 10 passed，18.27s。合法旧夹具与scope/逻辑位置合同通过。 |
| lifecycle-01 | 8 passed，22.87s。完整受控Worker采用与无原文拒绝、显式退役/index stale及故障通过。 |
| edges-01 | 4 passed，15.68s。修订/退役竞争/缺原文恢复/编码器竞争通过。 |
| dev-setup-01 / dev-attempt-01 | 两者exit0，setup无推理；真实24Dev达到冻结门槛，全部72次返回保留。 |
| real-local-story-01 | exit0，真本地embedding产品完整链路；远程任务语义仍NOT_RUN。 |
| related-regression-01 | 140 passed / 3 failed，329.45s。两项实际旧v8/S1 GET错误依赖新S3表；一项新跨项目夹具重复repository_path被旧API正确拒绝。原日志保留。 |
| compat-source-fixes-02 | 8 passed / 2 failed，40.71s。新表兼容与项目/文档版本/授权过滤已通过；两项走到旧S2用例尾部硬编码max(version)==9，实际合法迁移后为10。 |
| migration-expectation-fix-03 | 2 passed / 2 failed，19.21s。版本期望已正确；过宽backup glob纳入初次建库空v8备份，原升级断言正确拒绝。 |
| migration-expectation-fix-04 | 4 passed，16.90s，exit0。仅收窄为v9及当前target_version升级备份，保留逐份旧v8数据/检查和全部原断言；产品未改。 |
| qg-counterexamples-01 | 2 failed，9.02s。冻结候选上实证重复key刷新受理及encode期间退役仍返回；原产品未改时留红灯。 |
| qg-fixes-auth-red-02 | 4 passed / 1 failed，16.46s。上述两修复及literal/keyword最终fence通过；重启后Git授权收缩仍泄露cached snippet/directory的第三项反例成立。 |
| qg-fixes-green-03 | 23 passed，65.12s，exit0。三项修复及全部S3专项通过；原排序/冻结Dev不改，无全库重跑。 |
| 唯一最终三门禁 | Ruff check exit0；format exit0/368文件；pytest 2091 passed / 3 skipped / 3 warnings，1827.83s，exit0，session33074正常结束。 |

普通pytest使用合同encoder替身，不声称语义有效。真实语义结果仅来自明确专项脚本；没有让普通pytest下载模型或建立大索引。测试命令清四项SPECFLOW_LLM配置、保留HTTP阻断、使用已准备的项目.venv/UV_NO_SYNC，无深basetemp。

## 证据入口与未完成项

统一根目录：`C:/Users/50469/Documents/Codex/2026-11-08/specflow-s3-implementation/`。

- `resume-post-ab-baseline/MANIFEST.json`、48文件副本与 `AB_FINAL/`：未覆盖的post-AB起点；`initial-preparation.diff`另存9项初期准备。
- `retrieval-product-dev-01/setup-manifest.json`、`preview.json`、`attempt-01/report.json`、`attempt-01/api-trajectory.json`：22/20/2、固定语料映射、全部指标/排名及72次真实产品查询。
- `s3-real-local-story-01/story-report.json`、`story-events.json`、`story-projections.json`、`story-plan.md`：实际产品完整链路，合成资料与受控模型边界明确。
- `logs/`：各轮失败/修复、实际命令结果和独立.exit文件；不覆盖红灯记录。
- `ENGINEERING_RECOVERY.md`：最新写入所有权、运行会话和恢复步骤。

当前planning源码/脚本/测试的定向Ruff check已通过（ruff-qg-focused-12.exit=0）；这是聚焦静态检查，不是最终全库三门禁。

独立Sol quality_guard已由主协调实际启动，产品冻结于 `review-candidate-01/`。该28文件增量只含post-AB续作；旧S2迁移测试的期望修正另以followup diff交审，不混成产品修复。Dev资源及指标属于attempt-01实测，随后补互斥/兼容与目录摘要边界，没有改变排序或冻结配置，没有为追满分复跑Dev。

## 独立审查反例与收口候选

同一Sol quality_guard初审正式为FAIL，最初确认两项P2；按其限定再实证第三项授权收缩缺口。真实反例为：

1. 同一document_key指向两份不同正文的refresh返回202，原文按key只能读第一份，第二份却进入检索。Refresh现直接复用CreatePlanning的唯一键校验，重复键在受理前422拒绝。
2. 检索取候选集合后，encode期间显式retire；旧实现仍200返回该已退役ID。现所有mode在最终事件事务内重新校验当前candidate指纹、index状态及版本；变化409，不返回旧候选，不隐式重试。采用端独立重检继续保留，不能替代检索过滤。
3. 仅Git的同一SQLite，原授权建索引后关闭app，以排除该repo的roots重启、无任务adapter；当前路径校验403，旧cached keyword/directory仍200并含snippet。现S3 Retrieval.context核对固定catalog/hash并验证repository当前授权，覆盖三种排名模式、目录及缓存路径；历史Sources未改。

`qg-fixes-green-03` 的23项已实际覆盖以上修复，含literal/keyword排名期间变化与hybrid encode期间变化，授权收缩后cached检索和目录均403。**原attempt-01的静态scope零违规不能扩写为旧实现对竞争和授权收缩也零违规；上述真实红灯保留。** 原生恶意文件TOCTOU句柄级审计未在此次QG限定修复内，不将路径组件检查夸成该级证明。

最新可审状态为 `review-candidate-02/`，包含相对post-AB和相对01两份差异、变更清单及当前文件副本；同一QG已定点确认三项和证据归属PASS。没有重新打开全部架构研究或调效果。

## 最终门禁与冻结一致性

按主协调要求先静态、后唯一全库，实际命令均使用项目环境且不重同步optional依赖：

| 命令 | 原始结果 |
|---|---|
| `uv run --no-sync ruff check .` | exit0，11:06:10+08:00结束 |
| `uv run --no-sync ruff format --check .` | exit0，368 files already formatted，11:06:11结束 |
| `uv run --no-sync pytest -v` | 2091 passed / 3 skipped / 3 warnings，1827.83s，exit0，11:36:58结束；命令墙钟1831.734s |

唯一全库为session33074，11:06:27启动，已正常结束；子pid30264已退出。原始 `logs/final-pytest.log`、`final-pytest.exit`、两项 `final-ruff-*.log/.exit` 及 `final-gates.json` 保留。四项LLM配置移除、UV_NO_SYNC=1/UV_OFFLINE=1、HTTP阻断、无深basetemp保持，未启动第二次全库。3项skip均是既有Windows symlink权限场景，真实本地Dev与故事另有实际执行证据。主协调转达同一Sol QG于11:38:30只读核对最终门禁通过；执行者接续后再次读回相同原始结果，没有重跑测试。

最终28份产品/脚本/测试文件与 `review-candidate-02/files/` **逐字节一致**。门禁后仅更新本报告、CR02-CURRENT及架构调度/外部恢复和交付证据，没有改产品或测试。HEAD与分支保持开头所列值，全部旧WIP保留，无提交推送/部署。最终差异与一致性凭据位于 `final-delivery/`，同时保留初期准备、post-AB和review01/02各层，未混归A/B。

S3冻结范围无待执行工程或测试；主协调完成最后文档/证据归档核对即可交付。S4/P3、真实远程LLM业务评测、生产/多用户及旧系统退役均未实施。

## 本地backend复现入口

实际backend是 `src/specflow/planning/embeddings.py` 的LocalEncoder，经正常Retrieval服务使用。应用配置参数为 `create_app(planning_embedding_directory=Path(...), planning_profiles=...)`，profile显式 `engine_version=planning-engine.s3`、`protocol_version=planning.s2.v1`；未配置本地目录/extra时明确报缺能力，不下载或替换假向量。

本次实际模型目录：`C:/Users/50469/Documents/Codex/2026-11-08/specflow-s3-implementation/models/minilm-e8f8c211/`。精确依赖和官方revision/hash见前文；基础入口懒加载。复现脚本为 `scripts/planning/evaluate_retrieval.py`（setup先核22/20/2、不推理，evaluate走实际HTTP产品检索）与 `scripts/planning/demo_s3_offline.py`（真本地CPU＋受控任务模型的完整Worker故事）。

在唯一checkout中可用下列命令复现。`--root`必须换成新的产物目录，脚本拒绝覆盖；下面只是复现说明，本次收尾没有再执行：

```powershell
$env:UV_NO_SYNC = '1'
$env:UV_OFFLINE = '1'
uv run --no-sync python scripts/planning/evaluate_retrieval.py setup --root 'C:/Users/50469/Documents/Codex/2026-11-08/specflow-s3-implementation/retrieval-reproduce-new' --model 'C:/Users/50469/Documents/Codex/2026-11-08/specflow-s3-implementation/models/minilm-e8f8c211'
uv run --no-sync python scripts/planning/evaluate_retrieval.py evaluate --root 'C:/Users/50469/Documents/Codex/2026-11-08/specflow-s3-implementation/retrieval-reproduce-new' --model 'C:/Users/50469/Documents/Codex/2026-11-08/specflow-s3-implementation/models/minilm-e8f8c211' --attempt attempt-01
```

脚本只写冻结corpus正文作为夹具，query/qrels不入索引，远程HTTP被阻断；任务模型/Reviewer为受控替身。这里的复现不构成远程Provider、P0/oracle/旧Holdout或新业务试次授权。

QG前上下文监督2026-11-09 10:32:28返回healthy，指向旧Claude `be50811d`，不证明当前Codex上下文比例；执行者当前可靠比例unknown。
