# 规划检索切块预算修正（2026-11-24，冻结规格）

目标：消除旧切块与固定本地编码器 128 token 上限不一致造成的静默丢尾；保留原文范围、来源身份和原文取证边界。不承诺未经评测的语义召回提升。

## 授权与归属

- 唯一源码：`C:/Users/50469/specflow-h04-f03-20261023`。本任务执行者为 GPT-6.1 Sol / xhigh；Astra 负责规划和终审。
- 允许新建分块模块、新测试、专项离线夹具/评测脚本、本规格与本轮独立报告/证据。允许交接后局部修改 `planning/embeddings.py` 与 `planning/retrieval.py`。
- MySQL P3 正在接入 Database / 应用 / Worker；保留所有既有 WIP。`retrieval.py` 和 `embeddings.py` 在主代理获得交接前不写；不启动第二套完整 pytest。
- 禁止真实远端模型、下载/安装、读秘密、修改运行库/迁移库、Docker、提交/推送/部署、新 worktree、面试稿或学习 CURRENT。与迁移聊天的协调仅由主代理负责。
- 只读输入：适用 AGENTS、`docs/00-SPEC-BASELINE.md`、MySQL P3 CURRENT/规格、当前 embeddings/retrieval、相关 S3 测试、既有冻结 Dev（不读 Holdout）。HEAD 不能代表未跟踪的 planning WIP。

## 固定策略：planning-chunks.v2

1. 所有文档块必须用固定模型的独立非截断、非填充分词视图计数，含特殊 token，最多 128 token。查询继续沿既有 128 token 截断契约独立编码。
2. 块正文始终是输入原文切片，不用 tokenizer.decode 重建。`start_offset` / `end_offset` 是 Python 字符索引（Unicode code point），半开区间；行号从 1 开始且含末行，与 `splitlines(keepends=True)` 一致。CRLF 不归一化。
3. Python 优先函数/类边界，其次语句、行边界；Markdown 优先标题/段落/围栏，超长围栏仍可切开，不伪造完整围栏。解析失败或其他语言回退到行与有界字符分割。不能把启发式边界称完整语义解析。
4. 不重叠。这样可以精确证明原文覆盖，避免重复 token 与额外单位；跨块条件仍需通过原文扩读核对，本轮不自动扩窗。
5. 纯空白可不产生单位；其余成功读取文本不得静默遗漏。每一输出块需通过预算校验；无法容纳的最小字符、截止或单元超限显式失败，不返回“完整”索引。
6. 生成中检查期限与最多 10000 单元，保留现有 2000 文件 / 8 MiB / 20 秒限制。读取仍遵守 64 KiB / 200 行；内部可缩小页，单行超限显式报告 missing，不修改 sources 协议。
7. 新策略版本使旧索引显式 stale；不能暗中复用旧截断向量。project/input/source 版本、权限、候选用途和正式原文证据边界保持。
8. preview 只加载/校验 tokenizer，不加载 ONNX、不推理。缺真实 tokenizer 明确报能力不可用；测试替身只证明工程契约。

## 文件计划与阶段门槛

- C0：本规格、`docs/reports/PLANNING-CHUNK-CURRENT.md` 与 `docs/reports/planning-chunk-20261124/`。
- C1：`src/specflow/planning/chunking.py`、`tests/planning/test_chunking.py`。
- C2（共享文件交接后）：`src/specflow/planning/embeddings.py`、`tests/planning/test_embedding_budget.py`；独立 tokenizer/encoder 生命周期，文档编码拒绝超长。
- 专项证据：`scripts/planning/evaluate_chunking.py`、`tests/planning/fixtures/chunking-v2/`，固定源码文本/查询和原始范围，不用 chunk ID 作为相关性真值。
- C3（主代理明确放行后）：`src/specflow/planning/retrieval.py`、`tests/planning/test_chunking_integration.py`，保留并行 SQL 接线。
- C4：新模块与分词测试、接线后 S3 直接消费者、修改文件 Ruff；不重复全套。记录旧超长比例/实际 token 覆盖、新块比例、单位增长、耗时和 missing。固定本地模型可用时再跑既有冻结 Dev；不改 query/qrels，不碰 Holdout。

并行验收隔离补充：主代理 2026-11-24 通知 P3 先完成其快照全套与终审。正式路径暂不落盘；活跃代码与测试存仓库外 `C:/Users/50469/Documents/Codex/2026-11-24/specflow-chunk-budget/draft/`，显式 pytest 文件名为 `*_checks.py`，避免 P3 的全库 pytest / Ruff 收集。仓库内只存本规格、CURRENT 和非 Python 证据。主代理确认交接后再移动到上述正式路径，并记录实际时间和新接线基线。

C3交接：P3 CURRENT于北京时间2026-11-24 20:27:19记录 RELEASED，Astra限定PASS；主代理已放行本任务接线。本任务独占上述三共享文件，`tests/planning/test_s3_faults.py` 仅补 ContractEncoder 的显式预算和文档编码接口。接线基线与原文副本见 `docs/reports/planning-chunk-20261124/c3-baseline.json` / `c3-preimage/`；不覆盖P3适配、不修改P3快照/CURRENT。新增正式模块/测试开始落盘，冻结夹具不改，必要时只适配既有Dev评测的单元到固定原文身份映射，不改query/qrels。定向验收不启动全套。

## 验收

涵盖相邻函数、跨条件、Markdown 围栏、超长单行、中英文、CRLF、无尾换行、空白、非法 Python、deadline/unit 及时截止；每块正文与原文 offset 精确一致，非空白原文全部覆盖，新块含 specials 均不超预算。前后结果保留红项，fake 不证明真实分词或语义改善。共享接线未放行或完整 Dev 未跑时，报告明确未完成范围。
