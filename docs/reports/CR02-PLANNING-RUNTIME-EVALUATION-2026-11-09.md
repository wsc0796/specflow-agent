# Planning 独立运行与评分工程包

2026-11-09，Asia/Shanghai。状态：**工程闭环完成，独立QG实质问题闭合，最终门禁通过**。唯一实现者 `/root/planning_runtime_executor`（GPT-6.1 Sol/xhigh）；主owner `01a1bdf2-2703-7e61-b0ee-27c608ba6a0b`。任务：[冻结规格](../tasks/CR02-PLANNING-RUNTIME-EVALUATION.md)。HEAD/branch与旧WIP保留，无提交、推送、部署。真实业务语义仍PENDING/NOT_RUN，真实远程请求0。

## 实际交付

显式 `S3ProviderProfile` 承载 execution_mode、provider_binding 与 policy_binding；旧S1/S2/S3 profile字段、默认prompt和冻结形状保持。注册、应用启动与Worker直接派发均验证身份，plain live adapter不能绕过planning guard。S3实际Worker请求携带由宿主 `S3_ACTION` / `ReviewResult` 生成的完整schema、工具参数、当前规则和允许引用域；schema位于实际user消息，不是旁路产物。

`src/specflow/planning/runtime.py`沿用原SQLite、原单共享Worker及应用资源收尾。`trial_guard.py`仅授权本轮受控MockTransport：每次调用按trial/call/instance/input/profile及原Worker租约核对身份，独立SQLite合成账本先提交预占再进入传输。旧F01 guard、窗口、模型、费率、真实账本和授权均未沿用或放宽。合成单位不是货币；usage未知时settled仍NULL，保留预占并停止后续调用。

`scripts/planning/run_paperless_trial.py`默认prepare，只验证固定Git/请求/显式配置并写零派发receipt。显式 `--offline`启动独立uvicorn子进程，父进程通过127.0.0.1真实HTTP使用项目与planning API；子进程以受控模型和MockTransport驱动实际Git工具、接受、checkpoint、有界Reviewer、发布和查询。普通HTTP传输在子进程内被阻断；继承的模型通道与凭据按环境变量名称隔离，不读取或打印真实凭据值。

`score_planning.py`使用planning方案合同，核对当前/历史plan、input/profile/source/候选/Reviewer/接受/checkpoint/事件/预算及原文blob，不使用旧ReportPayload。错plan/input/hash和归属冲突拒绝，缺证据UNDETERMINED。P0 CONFIG仅C08/C09/C10/N01/N02适用，其他NA；适用项等待独立语义初评，均为U，业务PENDING、人工NOT_RUN，F01—F06保留条件与理由。

## 已获得的证据

证据根：`C:/Users/50469/Documents/Codex/2026-11-09/specflow-planning-runtime-evaluation/`。759文件/7019849bytes首写baseline、RELEASE和EXECUTOR_TAKEOVER可追溯；S4原门禁只作历史起点。

- `runs/offline-01/run-receipt.json`为首轮历史：Popen PID34516与lifecycle PID43988不一致，当时未采集ppid/启动关系；直接归属UNKNOWN，exit0仅证明原Popen对象退出。该归档与首次评分不回填，当前评分应UNDETERMINED。源commit `fc29f3511f427e365a7d6fe19b232c13445b9343`、完整1564路径。
- 首轮历史真实API/Worker共6个资料动作、8次受控Provider调用、checkpoint15、delivered。plan `plan_85f51daa17954fe4a2162b8d64255695`，input `pir_5eb7216f7f704b6fb2d79343b0da2550`。当前/历史JSON与Markdown、原始wire、接受/检查点/事件/累计预算及物理退出均归档。
- `transport-requests.json`每次传输回调从独立SQLite连接读取已提交预占，并核原Worker call/instance租约；同一稳定HTTP Client重复使用。模型只获唯一请求、完整固定Git与当前规则；未注入P0评分表、oracle、精选路径清单或额外documents。
- `runs/offline-01/score.json`保留首次旧评分PASS；QG新校验将其判为UNDETERMINED，不能作为当前合格归档。当前交付评分为 `runs/offline-02/score.json`：结构PASS、业务PENDING、人工NOT_RUN。原判据仅评分侧只读，未发送到模型。
- `compatibility/legacy-restore-result.json`：四份旧profile canonical/hash逐字节相同。旧S4已接受合成S3数据库经只读backup复制，真实应用启动时input/checkpoint/budget/history原样，API pause/resume同input成功；恰新增2次受控模型调用与1版plan，旧input/checkpoint/历史方案不变。原数据库未修改。第一次检查错误地期望pause返回200，实际202；该失败副本保留，修正测试期望后从全新副本通过。

已完成的定向：S1+S3核心29 passed / 38.20秒；新runtime首批10 passed / 18.33秒；扩展runtime和旧Provider/F01兼容108 passed / 76.61秒。最初两项回调测试将ProviderFailure的中文message当作code作正则，已改为核实实际code；原失败记录未视为产品成功。恢复/竞争/S4边界/Provider child-timeout及新runtime专项44 passed / 79.17秒，日志、exit0与JUnit为targeted-final.*。最终Ruff check/format均exit0（382文件）；正确环境的最终全库见下方。

## 独立QG反例及candidate02修复

原candidate01、offline-01和首次score PASS均保留。QG指出的评分缺口已在全新副本实际复现：仅留第一条transport并更新文件hash、账户review_id错误、账户model_calls=999，旧评分仍PASS；见 `qg-reproductions-01/scoring-reproductions.json`。这些是实际红灯，不视为正确结果。

修复后按原Worker calls/entries重算model/tool次数、token已知和未知数、预占及usage_status，UNKNOWN保持None和责任；同时绑定账户review及status。transport与guard必须覆盖模型call全集，丢请求为UNDETERMINED。run trial/configuration_hash、API运行身份、launch_id和pid/ppid关系分别核实；字段缺失UNDETERMINED，已存在但冲突则拒评分。`scoring-reproductions-after.json`记录少7条请求为UNDETERMINED，错账户/累计、同步伪造account+status的usage、错run trial/config、runtime launch及lifecycle pid/ppid全部REJECTED，缺运行身份UNDETERMINED。旧offline-01也由新校验判为UNDETERMINED，未改原score.json。

Windows短进程探针确认venv redirector造成Popen/runtime两PID；没有观察到探针中杀launcher后遗留进程，因此不声称已证实孤儿泄漏。旧34516→43988直接关系仍未知。当前入口直接启动实际解释器，并在该子进程保留已验证的venv身份；通过受鉴权API获取launch/trial/config/pid/ppid握手，再受理业务。只有实际API PID等于自有Popen handle对应PID时才确认进程结束。普通关闭与强停分别记录。

新 `runs/offline-02` 已完成正常闭环：API/Popen/runtime/lifecycle同PID21796、父PID61252、9.14秒、exit0；plan `plan_bd4cd6c98468492897d94513a26b960e`、input `pir_bcbc42b418d840bbaa270a6dae787224`。当前结构评分PASS，业务PENDING、人工NOT_RUN。`forced-api-stop-01`另以本次自有实际API/Worker PID12888、ppid33756和launch/config握手验证父入口强停分支；Worker当时存活，受理前停止，预算call=0，实际进程被kill/wait确认退出。被强停子进程exit1是预期；断言探针 `forced-api-stop.exit=0`，不把强停归档判作成功业务交付。

必要定向15 passed / 29.39秒（`qg-fixes.log/.exit/.xml`），含强停真实进程、调用全集/预算/身份负例与UNKNOWN非零责任。旧冻结兼容仅对新的只读backup03补跑一次，`compatibility/legacy-restore-candidate02.log/.exit=0`及result、`candidate02-source-version.json`完整保留。历史d05b15实际工具回传exit0与原JSON保留，当时没有独立原始stdout/.exit文件，不伪装为已有日志。

## 复现入口

在唯一checkout中使用新的输出目录和trial身份，现有目录不会被覆盖：

```powershell
$env:UV_NO_SYNC = '1'
$env:UV_OFFLINE = '1'
uv run python scripts/planning/run_paperless_trial.py --output C:/Temp/planning-prepare-01 --trial-id PLX-CONFIG-01-prepare-01
uv run python scripts/planning/run_paperless_trial.py --output C:/Temp/planning-offline-01 --trial-id PLX-CONFIG-01-offline-reproduce-01 --offline
uv run python scripts/planning/score_planning.py --archive C:/Temp/planning-offline-01 --output C:/Temp/planning-offline-01/score.json
```

第一条只prepare。后二条分别完成受控离线子进程和独立评分材料，不使用真实Provider配置。默认完整Git与唯一请求路径见脚本常量，也可显式传入 `--repository` / `--request` / `--commit`。case-manifest/template/review-packet只在评分进程读取。实际固定Paperless的默认入口另已运行 `runs/prepare-only-01`，prepare-only.exit=0、model_dispatches=0，未创建Worker或预算DB。

## 能力与授权边界

冻结profile的execution_mode、实际adapter/model/provider/policy绑定及transport/授权分别记录。当前已验证的是带新S3绑定的 `test` 模式经 `GuardedPlanningAdapter` 和真实OpenAI-compatible请求序列化进入MockTransport。`live` profile可严格解析，但本包runtime明确拒绝真实远程授权缺失，不能通过改一个mode或使用plain live adapter开通。

真正P3需要另行冻结模型渠道、政策费率、窗口、预算和停止条件，并完成相应live guard接线与真实验证；本包没有授权或声称完成该能力。Paperless未运行、未配置、未登录、未创建对象，也未执行生成的方案。受控任务/Reviewer不证明真实模型调查质量、业务语义、检索收益或ROI。

## 最终门禁与两次全库记录

同一本轮独立QG正式有条件PASS，调用全集、累计预算/UNKNOWN、run/config/进程身份、正常/强停及旧冻结真实恢复均闭合；门禁前17项候选hash一致，门禁后14核心产品/脚本/测试文件仍与candidate02逐字节相同。最终只做文档/恢复/差异封装。

- Ruff check和format均exit0，382文件；日志为 `final-ruff-check.*`、`final-ruff-format.*`，同一冻结源码回执在环境复验时复用。
- **attempt01：6 failed / 2129 passed / 3 skipped / 10 warnings，1103.39秒，exit1**。执行者门禁脚本错误地将四项宿主LLM变量设为空串；本机保留空timeout，既有配置解析提前返回错误。原 `final-pytest.log/.exit/.xml`不覆盖。
- 仅将四变量从测试子进程环境移除后，原6节点6 passed / 1.34秒、exit0；源码/测试没有修改。`ENVIRONMENT_DIAGNOSIS.json`和 `final-environment-diagnosis.*`保留因果证据，定向结果不替代全库。
- **attempt02：2135 passed / 3 skipped / 10 warnings，1039.45秒，exit0**，北京时间22:00:35实际结束。原始日志/JUnit/exit位于 `final-attempt-02/final-pytest.*`，四项环境存在性均false；累计确为两次全库，不将首轮改写成成功。

10项警告包括既有Starlette弃用1、收集警告2，以及本次启用JUnit时7项record_property与xunit2格式警告。3项跳过均为既有Windows符号链接权限，未新增skip或调整物理timeout。durations保留最慢30个setup/call记录，最长为既有memory_case_prep单项setup26.89秒；没有据此开展优化，也不把总耗时差异归因产品提速。

当前没有在途命令/测试。交付总凭据为本包 `FINAL_GATES.json`、`final-delivery/MANIFEST.json`和 `FINAL_DELIVERY.json`。新增后续参考原则仅 `future-reference-documentation.diff`，未计入当前产品/评分输入。live接口未实跑，未来P3仍需另行授权及政策接线验证；真实业务语义和ROI继续PENDING/NOT_RUN。
