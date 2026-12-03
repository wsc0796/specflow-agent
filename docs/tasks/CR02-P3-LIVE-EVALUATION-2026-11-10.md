# P3 真实 CONFIG 业务评测与独立测试提速

2026-11-10，Asia/Shanghai。状态：授权两试次均已执行并失败、零plan、业务UNSCORABLE；
已停止真实调用，不自动追加第三试次。联合全库2152passed/3skip/10warn、999.51s及Ruff通过；
全库后最后通用L2说明仅经5项定向验证和Ruff，未重新全库或真实复测。下方冻结原契约保留。

唯一 checkout 为 `C:/Users/50469/specflow-h04-f03-20261023`，分支
`codex/h04-f03-offline-verification`，HEAD `d2d5a65226ba661ea152c960e37c4c82552d90d4`。
协调 owner 为 `01a1c36c-2a75-7b10-8146-16964a8596c9`（Astra/xhigh），
`/root/p3_recovery`（Sol/xhigh）独占 P3 实现、公共文档和真实派发。
独立提速 Sol 只写 contract_review 测试夹具与独立性能证据，不写这些文件。
保留全部旧 WIP，不提交、推送、部署，不新建 Goal/worktree，不复活旧 F01。

交接依据为 `C:/Users/50469/Documents/Codex/2026-11-10/specflow-p3-handoff/` 两恢复文件。
原方已登记本新 owner 并释放产品写入及真实派发权。已审计工具轨迹支持本指定 P3 尚未派发，
旧声称的 P3 目录不存在；不把未来文件当作已保存账本，不无限寻找该文件，也不据此声称账号
无其他调用。旧 offline01 的直接进程归属 UNKNOWN 与评分 UNDETERMINED 继续保留。

用户预算原文为“5 元，最多 2 个试次、合计 24 次请求”。固定授权身份
`P3-20261110-DEEPSEEK-5CNY-2T24R` 绑定唯一绝对路径
`C:/Users/50469/Documents/Codex/2026-11-10/specflow-p3-live-evaluation/batch-budget.sqlite`。
整批请求包括任务、Reviewer、格式纠错及失败，跨进程/job/input/window 持久累计。
任何上限到即停，不充值、不自动第二试次取最优；首轮结束保留全部结果后独立初评，
再由协调者根据已有授权决定是否做最小修正及第二试次。

货币以整数 micro-CNY 记录。每个实际 HTTP 前校验冻结身份与 Worker 物理槽位，提交请求槽及
1,048,576 输入 token、8,000 输出 token 的高峰未命中预占 **2.161152 元**。
该输入 bound 覆盖官方 1M context，不以字符估值充当硬 token 上界。
正常响应依据 Provider usage/cache 明细和官方费率计算成本，向上取整至微元；跨峰谷取较高价。
这些成本不是账号实际扣款证明，本轮不增加账单查询系统。
缺失/矛盾 usage、陌生模型、网络/物理结果未知均保留占额并阻止后续派发。
单向初始化标记防止 DB 丢失后重建空账本；同试次不可重开，前试次未物理收尾不可开始新试次。

官方 DeepSeek profile 固定请求 `deepseek-v4-flash`、允许记录实际响应 `deepseek-flash`，
base `https://api.deepseek.com`。Task/Reviewer 同 profile，json_object、max_tokens=8000、
thinking enabled/high；HTTPTransport retries=0、trust_env=false、无重定向。
凭据仅运行时使用显式 `DEEPSEEK_API_KEY`，不读 `.env`/认证文件，不输出值，不回落至其他变量。
官方价格和时段由协调者在 2026-11-10 03:07:53 UTC 核验，派发前再次核对。

实际输入复用 Paperless 固定裸库与 SHA `fc29f3511f427e365a7d6fe19b232c13445b9343`、完整1564路径，
模型唯一需求为 P0 `agent-inputs/CONFIG_CONTROL_REQUEST.md`。不运行/配置/登录 Paperless，
不执行生成方案；来源一律不可信，不向上下文、工具根或索引注入 oracle/评分规则/精选答案。
归档复用现有 schema、call/instance/输入/plan/hash 绑定和独立评分，只适用
`review-v0.2` 的 C08/C09/C10/N01/N02；其他 NA，fatal 按原适用条件核验。
独立 GPT 初评后由用户最终确认，无人工主对照时间不宣称 ROI。

主要修改边界：planning/live_guard.py、runtime.py、必要 scoring 分支、独立运行脚本与必要测试。
旧 offline policy、旧 profile 字节/hash、旧 guard/旧 F01 不放宽；不增加平台、采集层或依赖。
先测预算、重复身份、UNKNOWN、费用重算反例及旧 runtime 回归，边界复核后真实首试次。
产品稳定后与提速改动合并做一次最终全库及 Ruff check/format，不重复既有完成包。

独立提速仅固定80项 impact_discovery+replay，在有 setup/call/Git进程证据后做一个 Git夹具优化，
同条件对照，不删除断言、不压物理超时、不先装 xdist。setup 与整轮收益分别报告。
