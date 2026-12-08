# Planning 上下文超限时保留证据定位

日期为 2026-12-08。入场分支为 `codex/h04-f03-offline-verification`，HEAD 为 `d63c71471fda1cd605bf0c67c1faeb6b9ce322f5`。入场有 25 个修改过的跟踪文件、48 项未跟踪内容，暂存区为空。

## 冻结任务与验收

1. **问题。** 在已有治理 S3 的 28,000 字符实验中，检索结果已被宿主接受。模型下一次请求放不下整条结果，失去后续回源所需的路径和范围，最终没有取得两份必要原文。目标是让同预算内的后续读取得以发生。
2. **预期行为。** 整条结果可放入时沿用原请求。遇到整条溢出时，仅尝试保留可回源的候选定位信息，具体路径、来源版本、行范围和调用身份沿用现有字段。模型据此调用既有工具，再由宿主验证并接受正式原文。所有发往适配器的封装仍过原有字符及适用的 Token 门。
3. **配对口径。** 固定工作任务、Git、文档版本、候选与排序、角色响应规则、字符窗口和派发预算。记录基线实际请求、失去候选的调用和 JSON 位置、原型实际载荷、模型与工具派发、原文回执、必需证据覆盖和业务终态。既有场景明确需要用户决定时，按原任务记录合法等待；完整交付用有明确终态条件的配对轨验证。
4. **接口和兼容。** 路径只进入治理 S3 的分析投影，候选正式采用仍由完整 L2、当前授权、证据完整性与适用性检查决定。Ready 的原始检索观察、冻结输入和业务 State 仍由原事务保存。既有普通请求、正文证据保留和不足容量处理须通过定向回归。
5. **风险。** 定位信息能塞进首次请求，后续完整 L2 和原文仍可能触及同一上限。前一步恢复、证据收齐、终态交付分别判定。测量暴露第二道门槛时，报告实际失败阶段与剩余额度，保留现有完整治理条件。
6. **变更门槛。** 只在同条件验证有收益且安全回归通过后建议受限接入。用干净 Git 归档复验最终批次，隔离历史 WIP。范围限于投影和离线回归，拒绝直接把候选定位当成正式证据。

## 已核实的起点与参考

- 工作树已有的历史压力实验记录在 `docs/reports/evidence-acquisition-20261206/product/README.md`。首个消费请求为 25,140 字符，只容纳完整 retrieve 观察也要 30,393 字符。旧回放放入定位信息并省去较早的建索引观察后得到 26,860 字符，此数据仅来自载荷复算。本轮的实发和业务结果单列。
- LangChain Core 0.3.79 的 `ToolMessage.content` 可有选择地发送工具结果，`artifact` 供宿主保留完整材料。SpecFlow 的完整响应已经有存储和接受账本，新增适配点是分析角色的选材，沿用现有 `retrieve` 候选位置和正式读取器，无新增运行依赖。 [LangChain Core 0.3.79](https://github.com/langchain-ai/langchain/blob/langchain-core==0.3.79/libs/core/langchain_core/messages/tool.py) · [项目选材](../../src/specflow/planning/selection.py#L47)
- SWE-agent v0.7.0 在指定源文件按行号展示窗口。SpecFlow 已有按路径与闭区间读取的能力，实验沿用现成读取合同，定位信息只用于触发下一次读取。 [SWE-agent v0.7.0 文件窗口](https://raw.githubusercontent.com/princeton-nlp/SWE-agent/v0.7.0/config/commands/defaults.sh) · [固定 Git 读取](../../src/specflow/planning/sources.py#L274)

## 本轮基线

使用既有离线探针重跑四轨。模型走 MockTransport，资料索引用已有固定本地 MiniLM，适配器实际请求用固定 Qwen ChatML 分词器另行计数。预算固定为每个 Job 最多 10 次模型调用和 8 次工具动作。原始结果为本机 `planning-locator-run/pressure-baseline.json` 与 `pressure-baseline.log`。

| 对照任务 | 字符上限 | 模型 / 工具派发 | 当前原文 | 业务终态 |
| --- | ---: | ---: | --- | --- |
| Top5 正常轨 | 65,000 | 7 / 5 | 2/2 个精确行段 | 采用后 `waiting_user` |
| Top20 正常轨 | 65,000 | 7 / 5 | 2/2 个精确行段 | 采用后 `waiting_user` |
| 只读命中单行 | 65,000 | 7 / 5 | 接受两次读回，原有完整行段匹配 0/2 | `KNOWLEDGE_CURRENT_SOURCE_REQUIRED` |
| Top5 压力轨 | 28,000 | 4 / 4 | 0/2，零次正式回源 | `NO_PROGRESS` |

基线压力轨首个应消费检索的实发请求为 25,141 字符、7,596 本地 Prompt Token，清单明确省略已接受的 retrieve 观察。用同一封装复算，即便只保留完整 retrieve 观察也需 30,394 字符。两个正常轨到达用户确认环节，业务状态是等待用户。

## 同预算配对｜旧动作顺序

同任务数据库种子在两个臂中使用相同的冻结输入、候选原始字段与排序、28,000 字符上限及角色动作。原先尝试重新编码正文时，两臂在建索引阶段均超时，未到候选选材。复跑按完全相同的正文复用历史真实 MiniLM 向量，查询仍用原 MiniLM。两臂都成功建索引，进入同一产品选材和真实 Worker 路径。

| 配对臂 | Checkpoint 4 首次消费请求 | 接受的回源动作 | 模型 / 工具派发 | 正式原文 | 业务终态 |
| --- | --- | --- | ---: | ---: | --- |
| 当前选材 | 25,140 字符，省略 retrieve | 无 | 4 / 4 | 0/2 | `NO_PROGRESS` |
| 定位原型 | 26,769 字符，包含候选定位 | 完整记忆 L2 一次 | 5 / 5 | 0/2 | `CONTEXT_REQUIRED_SET_TOO_LARGE` |

原型接受 L2 之后还有两份实际发出的请求，分别为 27,935 和 27,975 字符。旧受控动作每次都要求再次看到检索结果；这两次请求均没附上 retrieve，动作回到重复检索，后来被必选上下文门拦住。旧动作轨的实证收益止于**候选可见并成功取得完整 L2**，还未提高正确原文读回率。固定样本的两份原件仍未被此次业务任务正式接受。

## 同预算配对｜先读原文

用固定 HEAD 归档与最终提交的离线包装复测。适配器只根据它收到的候选位置与当前已读证据决定下一步，先请求精确的 Git 和文档行段，再请求完整 L2。两个臂使用同一套受控动作、同一冻结任务、28,000 字符上限和相同派发上限。

| 配对臂 | 正式原文 | 模型 / 工具派发 | 业务终态 |
| --- | ---: | ---: | --- |
| 当前选材 | 0/2 | 4 / 4 | `NO_PROGRESS` |
| 定位原型 | **2/2** | 6 / 6 | `CONTEXT_REQUIRED_SET_TOO_LARGE`，未采用、未发布 |

首个消费请求由 25,140 字符、7,621 本地 Prompt Token 变为 27,974 字符、9,288 Token，携带 5 个定位候选。随后在 27,646 字符的请求里选择 `read_document`。两份第 4–6 行原文通过独立 Git 读取及文档版本和摘要校验，且有对应的当前输入接受回执。最后一次请求为 27,967 字符，用于请求完整 L2。此后的必要材料超过容量，业务没有完成。此轨用 2 次额外模型调用和 2 次额外工具动作取得两份正式证据，累计输入为 29,786 → 51,422 本地 Prompt Token。这里的 Mock 动作证明受控工作流行为，真实模型利用与线上完成率仍需另测。

## 独立任务｜两份原文进入正式方案

独立任务要求依据同一 Git 和授权文档形成配置方案，无需采用历史记忆。固定 HEAD 和最终包装的两个臂使用同一任务 ID、输入、候选和排序，采用一致的受控模型动作，空间与派发上限仍为 28,000 字符、10 次模型、8 次工具。复核与发布走宿主既有事务。

| 配对臂 | 正式原文 | 模型 / 工具派发 | 累计本地 Prompt Token | 业务终态 |
| --- | ---: | ---: | ---: | --- |
| 当前选材 | 0/2 | 4 / 4 | 29,765 | `NO_PROGRESS` |
| 定位原型 | **2/2** | 6 / 4 | 51,844 | `delivered`，正式方案引用 2/2 |

原型的单次峰值为 27,983 字符，复核请求为 21,637 字符。基线与原型各派发四次工具。基线重复检索，原型分别读取 `rules/main.md` 和 `handbook/exception.md` 的第 1–6 行，使用两份已接受的当前证据完成计划、复核和发布。累计输入差包含更多有效步骤和一次必要复核。供应方真实用量未知。发布路径的历史记忆采用事件为零。

## 结论

保留离线原型，暂缓默认启用。定位信息能解决第一次消费请求缺材料，在独立任务中也能支持完整交付。但原来的压力任务在取齐原文后仍面临完整 L2 和必要正文的容量限制。若后续考虑接入，应以失败样本的最终交付为主要指标，同时记录实际派发和证据错误采用。现有结果支持受控回源与一组独立交付，生产任务分布、模型决策和实际费用尚待验证。

## 验证与复跑

离线候选在 `tests/planning/retrieval_locator_experiment.py`，只在试验中装配。它先走正式 `select_context`，当同输入、同目录的最新有效 retrieve 被省略时，再用保序定位清单试跑同一正式选材。完整原文、完整 L2、请求预算和发布规则仍走已有验证。两组实发请求均与调用账本独立核对。

固定 HEAD 归档加两个新测试文件，**20 项通过，19.30 秒**（新增 7 项，既有 13 项），Ruff 检查和格式检查通过。新增定向测试覆盖正常容量、固定压力、候选排序、旧输入、异目录、摘要覆盖、复核路径、必选内容和无空间的情形。由于变更限于离线原型与报告，本轮采用定向回归。

在仓库根目录可直接跑新增定向测试，不依赖本机历史材料或模型工件：

```powershell
& .venv/Scripts/python.exe -B -m pytest -q -p no:cacheprovider tests/planning/test_retrieval_locator.py
```

实际 Worker 两组配对留在本机 `planning-locator-run/locator-tracked-wrapper.json` 和 `locator-tracked-wrapper.log`。逐臂的 `pair-cache-*-tracked-*.json` 与 SQLite 含实发请求、原文、回执与终态。旧动作轨原始结果见 `pair-cache-historical-*.sqlite`，基线四轨见 `pressure-baseline.json`。双配对复跑需使用该本机目录中现成的冻结数据库种子、Git 和文档夹具、基线索引及固定分词器：

```powershell
$run = Join-Path $env:USERPROFILE 'Documents/Codex/2026-12-08/SpecFlow存储层学习/planning-locator-run'
$tracked = Join-Path $run 'tracked-snapshot'
$env:LOCATOR_TRACKED_ONLY = '1'
$env:LOCATOR_OUTPUT_TAG = 'rerun-' + [guid]::NewGuid().ToString('N')
$env:LOCATOR_MINILM = Join-Path $env:USERPROFILE 'Documents/Codex/2026-11-08/specflow-s3-implementation/models/minilm-e8f8c211'
$env:LOCATOR_QWEN = Join-Path (Split-Path $run) 'planning-storage-run/qwen-ea3f2471'
$env:PYTHONPATH = "$tracked/src;$tracked/tests/planning;$run"
$env:PYTHONHASHSEED = '0'
$env:PYTHONUTF8 = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:HF_HUB_OFFLINE = '1'
$env:TRANSFORMERS_OFFLINE = '1'
Push-Location $tracked
try {
    & "$env:USERPROFILE/specflow-h04-f03-20261023/.venv/Scripts/python.exe" -B "$run/run_locator_pair.py"
    if ($LASTEXITCODE -ne 0) { throw 'Planning locator replay failed' }
} finally { Pop-Location }
```

脚本会从保留的实验种子重置临时执行库，并为新增输出使用独立文件名。立刻复现产品架构行为不需要发起付费模型调用。Git 提交包含离线选择器、定向测试及此报告。
