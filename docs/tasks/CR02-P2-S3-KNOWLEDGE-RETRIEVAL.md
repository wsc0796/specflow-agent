# S3资料、规则、候选记忆与本地真实语义检索

2026-11-08，Asia/Shanghai。状态：用户已授权S3实施，GG-S3实际ON_TRACK。唯一checkout `C:/Users/50469/specflow-h04-f03-20261023`，分支codex/h04-f03-offline-verification，HEAD d2d5a65226ba661ea152c960e37c4c82552d90d4。全部S1/S2和既有WIP作为S3基线保留。

本任务覆盖旧需求登记中的“未授权开工”，保留原登记历史和冻结P0/P1原文。Astra/xhigh仅协调验收，Sol/xhigh独占文件/命令/代码/测试/任务调度；不扩派、不新聊天/worktree/goal/自动化、不提交推送或部署。

## 固定范围

1. 授权本地Markdown/TXT与Git来源明确分型、不可变原文/版本/权限引用；显式刷新生成新input，越权/链接/格式拒绝，缺正文恢复明确失败。
2. 复用原ruleset/decision表和scope/version效力，显式project/path_prefix规则与旧API规则隔离。confirm/supersede/withdraw确定性、跨格式直接替代拒绝；旧缺维度为unresolved。旧接口不能静默过滤不兼容新格式。
3. 领取/接受/发布和纯读GET比较basis；无job的waiting/paused/delivered也basis_outdated，旧plan不再current ready。GET不派发，显式继续才同步为新input整体复核；旧basis答案冲突且保留文本。规则冲突公开澄清。
4. 从已接受内容提出项目认知/经验候选，带project/type/source版本/request/input/适用条件，幂等、修订退役、变化历史。NOT_RUN不能变成功经验，任务答案不升正式规则，冲突需当前来源核验。
5. 保留精确搜索，关键词/BM25与真实本地多语言向量用RRF秩融合；两路过滤项目/授权/版本/状态。目录L0/L1/L2分层、摘要版本及失效可查，摘要/索引/向量不等于已读证据；最终引用仍须实际原文读取并接受。
6. retrieved/projected/adopted或rejected为逐次使用事件；采用须当前原文核验，不用有理由。业务提交与候选处理/索引可用分离，失败留提案/错误，不回滚方案；单宿主有界维护，不造第二通用调度。

不安装整套Mem0/OpenViking/LangGraph、Redis/Postgres或常驻外部服务；不加来源种类、首轮不强制reranker。S4/P3真实LLM业务评测和旧系统退役不在范围。远程任务模型/Reviewer继续替身，禁止远程真实Provider、付费API或旧F01；公开权重下载与本机真实CPU embedding明确获准。

## 模型及可选依赖准备授权

官方sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2固定revision `e8f8c211226b894fcb81acc59f3b34ba3efd5f42`。模型文件onnx/model_quint8_avx2.onnx，118453870bytes，SHA256 `98a01d88b7de996cdea58c32ca71208c09968d143798814b2ea09d3439dc334f`；tokenizer.json9081518bytes与六小配置总计127537270bytes。仅下载明确文件到产物models目录，不提交权重，不读token/凭据、不执行远端代码、不隐式auto-download。

项目optional retrieval依赖精确onnxruntime1.31.1/tokenizers0.22.2/numpy2.4.5并锁uv.lock；懒加载，基础入口不强制加载，未装extra明确报缺能力而不伪造semantic。不改全局Python、不混sys.path、不用跨解释器桥接、Torch/ST整包。

先校验size/hash/许可，再核真实ORT端口/类型/形状，按384维attention-mask mean与有效max_seq_length128、L2规范化，核有限输出和批次一致性。必须通过产品检索入口使用真实backend；不能独立跑真模型后在产品用fake/hash向量。

## 首次推理前冻结的新Dev

`benchmarks/planning/retrieval-dev-v1.json`：24查询，8同义/业务词代码表达、8中英跨语言、4精确标识符、4无答案；20正例单相关目标，4无答案。语料、query/qrels、组/分母、k和基线配置在首次推理前冻结并保存hash，query/qrels不入索引。独立于P0/oracle/旧20Dev/10Holdout。

k=1/3/5报告Recall与MRR。RRF混合同义与跨语言Recall@5各至少0.75，全部20正例Recall@5不低于字面/关键词；精确组top1全命中；至少2条关键词@5未命中、混合命中的正例。无答案报告不相关候选率/空结果及置信处理，不隐藏候选伪造0错误；硬门槛为不自动adopt/有答案/ready。确定性项目/授权/版本/状态过滤和错误采用0违规。性能/资源/下载成本实测，不假称泛化或ROI。

算法配置可调但每次留痕，不改冻结query/qrels、删失败或扩样本；真embedding门槛未过不能称完整S3通过。

## 验证交付

ENG16/17/18/23、基础来源/发布/历史/迁移与S1/S2回归；真实API/Worker贯通资料→检索→实际原文接受→规则/记忆使用→方案。mock合同与真实本地语义结果分别保存，普通pytest不重复下载或跑大索引。明确专项本地模型前提，本轮必须实际跑，不能skip称完成。

产物根 `C:/Users/50469/Documents/Codex/2026-11-08/specflow-s3-implementation/`，持续ENGINEERING_RECOVERY、首写基线、原始命令/日志/退出码、固定开发集/所有尝试/故事及本轮diff。实际Sol quality_guard初审实质问题闭合后再一次最终pytest -v和Ruff两门禁。测试子进程清四项配置并保留HTTP阻断，模型准备独立受控下载，不设深basetemp。
