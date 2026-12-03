# S3检索与记忆能力需求登记

**2026-11-08实施授权更新：** 用户已授权继续S3，GG-S3实际ON_TRACK，当前聚焦实施以[CR02-P2-S3-KNOWLEDGE-RETRIEVAL](CR02-P2-S3-KNOWLEDGE-RETRIEVAL.md)为准。已选固定本地多语言量化MiniLM与项目optional CPU依赖，公开准备/本地真推理获准；远程真实Provider/付费API仍禁止。下方“未冻结/未授权”保留为需求登记历史，不再阻断新任务；P0/P1原文不改。

状态：**需求登记，实施范围/选型未冻结，未授权S3开工**。日期：2026-11-08（Asia/Shanghai）。本文件按主协调转来的用户明确要求登记后续能力，不是执行规格；不授权S3代码、新依赖、真实Provider、付费embedding、并行worker或新试次。当前工程仍仅执行S2。

## 已明确的目标

后续S3需具备语义检索能力，处理业务术语与代码不同表达、中文需求查英文代码/文档、同义经验复用。精确符号、路径和配置键搜索继续保留。相关性不能升级为事实、规则效力或业务接受。

检索单元保留可理解的代码/文档上下文、文件及符号或章节、行号和固定版本，并能读取周边原文。索引只是可重建的派生数据，不等于Agent已读或宿主已接受，不替代原始证据、正式规则和执行/费用账本。

所有检索路径均需项目、授权、版本和状态约束，过滤过期/撤回内容与越权材料。正式规则效力继续由确定性范围及版本判断，不由相关性分数决定。记录retrieved→projected→adopted或rejected及其来源版本、用途和理由。

## 升级稿候选，尚未选型

候选为关键词/BM25与多语言embedding双路检索，再以RRF等排序融合方法整合；不得直接相加不同量纲的原始分数。具体embedding型号、向量后端及部署方式均未定。reranker是否加入，依据实际排序缺陷决定，不强制首轮引入。

没有证据要求迁移LangGraph、整套Mem0/OpenViking，或引入Redis/PostgreSQL。Langfuse仅为后续实验管理候选，不能替代业务判据或正式评测责任。

## 待S3冻结的验收

开发用例覆盖同义改写、中英跨语言、精确标识符、过期/撤回记忆、跨项目隔离和无答案。对比字面、关键词、混合方案的Recall@k、排序质量、错误采用、时延与成本。具体数据、阈值、样本和成本上限由S3实施规格冻结；真实embedding语义能力必须实测，mock仅证明接线。

新开发用例必须与冻结P0/oracle、旧Holdout隔离；不修改既有评分，不看结果后扩充样本或改分母。S2的可控替身工程通过不证明上述语义效果。

## Mem0思想对应的机制责任

S3从已经接受的调查内容或明确阶段结果提炼项目认知/调查经验**候选**，记录project、条目类型、来源版本、产生的request/input和适用条件。沿P1规划，在现有进度动作上承载候选提案；具体字段在S3实施时冻结，不声称S2现已实现记忆提案。默认不每轮总结整份聊天。

候选保存需要幂等身份、修订/退役与变化历史。NOT_RUN不能变成成功经验；冲突候选必须在当前来源下核验，不能按高相似度自动合并，任务答案不自动升级项目规则。不把某一版本Mem0的add实现泛称为必然自动完成ADD/UPDATE/DELETE裁决。

未来确定性验收包括重复提案不重复生效、修订与退役历史保留、跨项目过滤、冲突不自动胜出、未运行经验不升级为成功。作用域字段需要映射到SpecFlow项目与输入授权，不能把第三方user/agent/run过滤直接等同于业务权限。

## OpenViking思想对应的机制责任

可按项目→固定快照→模块/资料组织目录，提供L0定位、L1概览、L2原文视图。摘要必须绑定来源版本，过期/缺失可查；摘要层级不成为新的证据权威，最终方案引用仍只能来自实际读取并被接受的原文。

目录导航结合混合召回，两者均检查项目、授权与版本。目录缩窄错误时允许扩大查询，未搜索范围必须显式保留，不能声称全仓完成。未来验收覆盖过期摘要、错目录后扩大召回、跨项目命中过滤和原文追溯。不会复制viking://协议或技能平台，不增加资料种类，不用18份P0 oracle制作预装定位摘要。

## 阶段保存、后处理与业务效力

方案/checkpoint提交成功与记忆提炼/索引完成分别可查。后处理失败保留提案与错误，不回滚已经发布的方案；accepted不等于记忆已经可用。沿现有单宿主和执行/费用账本做最小接线，不建立第二套通用调度。额外模型提炼的触发、预算与失败策略需S3冻结，不默认无限调用。

原始资料、checkpoint、正式规则和候选记忆各自承担不同责任。业务效力仍由SpecFlow正式规则的confirm/supersede/withdraw及scope/version决定；规则与新需求冲突时公开澄清，相似度、提炼结果或最新写入时间不能自动决定胜者。

retrieved、projected、adopted或rejected记录**每次使用事件**，不是记忆条目的全局生命周期状态。未来场景包含重复提案、过期摘要、跨项目命中、冲突候选、未运行经验、提炼失败和检索后未采用；语义效果使用真实embedding实测，mock仍只证明接线。后处理故障必须能与主交付成功同时如实展示。

若测独立记忆收益，固定正式规则、当前答案和源码条件，只改变前序认知/经验的可用性；记录错误采用、重复调查及维护成本。整体Agent ROI不能直接归功于Mem0/OpenViking思想，也不能把检索命中等同正确采用。

## 侧聊证据转述与待核验资料

以下是主协调转述的侧聊只读观察，**本文件未重新运行探测或独立复验**：当前planning/sources是`query in line`字面搜索；旧ruleset已有version/scope/supersede/withdraw；旧score_review绑定F01/B1与旧ReportPayload，规划协议的评测接线留后续。侧聊在SQLite3.49.1做FTS5内存探测，默认分词/trigram不能命中两字“权限”，trigram能命中“权限继承”；不能据此宣称中文或语义检索已解决。

实施前待核验的参考资料：

- [SQLite FTS5](https://www.sqlite.org/fts5.html)
- [Qdrant hybrid queries](https://qdrant.tech/documentation/hybrid-queries/)
- [Sentence Transformers retrieve and rerank](https://www.sbert.net/examples/sentence_transformer/applications/retrieve_rerank/README.html)

记忆机制参考沿用 [P1参考研究§10](C:/Users/50469/Documents/Codex/2026-11-08/specflow-p1-business-state/reference-study/REFERENCE_FINDINGS.md)。以下官方资料由侧聊于2026-11-08核对，本登记仅转述其来源入口，本轮未重新研究；直接集成前仍须固定具体版本复核：

- [Mem0 OSS overview](https://docs.mem0.ai/open-source/overview)
- [Mem0 memory/main.py](https://github.com/mem0ai/mem0/blob/main/mem0/memory/main.py)
- [OpenViking官方仓库](https://github.com/volcengine/OpenViking)
- [OpenViking sessions](https://docs.openviking.ai/en/api/05-sessions)：accepted/task_id与提炼完成分开，具体版本行为待实施前核验。

本登记不改冻结P0/P1、S2检索代码或本轮验收口径；后续须另行冻结实施范围与取得开工授权。
