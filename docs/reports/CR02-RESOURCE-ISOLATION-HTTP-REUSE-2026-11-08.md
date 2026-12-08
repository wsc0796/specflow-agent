# A准备容量隔离与B HTTP连接复用工程报告

任务于2026-11-08冻结，实际实现/验证跨至2026-11-09（Asia/Shanghai）。状态：最终独立QG-AB PASS，唯一最终三门禁全部退出0；主窗口已实际将A+B Goal标记complete。唯一checkout C:/Users/50469/specflow-h04-f03-20261023，分支codex/h04-f03-offline-verification，HEAD d2d5a65226ba661ea152c960e37c4c82552d90d4。全部S1/S2/WIP及S3准备保留，未提交推送。

用户Goal仅A+B，主窗口已实际get_goal核对后update_goal(status=complete)成功，无token预算；GG-AB实际ON_TRACK。Astra仅协调验收，Sol/xhigh独占操作；详见[冻结任务](../tasks/CR02-RESOURCE-ISOLATION-HTTP-REUSE.md)。本报告不将S3模型准备、写规格或历史2042项通过当作Goal完成。完成回执在产物goal-completion-receipt.json；工具累计tokensUsed1902036/timeUsedSeconds41532是Goal统计，不是当前上下文比例。

## 需求与已复现问题

A：慢资料准备与同步GET/control共享默认AnyIO容量。实际认证/SQLite/API下，测试将默认容量设为2并用Event持有两个planning准备，GET和S2 pause均不能先完成，真实2项红灯已保留。此为相对事件顺序反例，非生产延迟基准，测试结束恢复默认limiter。

B：原complete每次新建/关闭HTTPX Client，不能跨请求复用连接。GuardedFlashAdapter还会逐次替换transport wrapper，直接缓存某次wrapper会漏记后续wire/派发/响应；关闭和外部transport所有权也需明确。

## 机制与取舍

A新增窄app级PreparationGate，默认2运行/4等待/2秒排队。异步等待不先占默认线程，实际执行用独立limiter配额，但仍使用AnyIO工作线程机制，不自造物理线程池。满额PREPARATION_BUSY/429和未开始排队超时PREPARATION_QUEUE_TIMEOUT/503分开；异常后配额回收，等待/执行取消分别处理。

planning/review/impact create、变来源review revision、采用转create/revise走该gate；同步revision改成async入口，只有需要重新准备来源时等待慢配额。记录型采用、未变来源revision、GET/S2答案/需求修订/control/短规则发布保留轻路径。domain轻预检复用准确规范化payload/hash/scope，先认证/归属/已提交同键重放，事务仍重查；不新建业务队列/账本、模型槽位或DB池，旧Git准备锁保留。

关闭先停止新慢准入并唤醒未开始等待，grace超时返回draining事实；已有工作真实结束后自动完成资源清理，不把取消await当线程停止。app只有准备quiesced、Worker收尾及所属adapter closed后才释放锁/engine。独立adapter并发close同样保留active_call资源，到真实返回后只关闭一次；外部transport保持调用方所有权。自定义owned adapter若报告未关闭，需具备wait_closed支持，不能伪报closed。

B由adapter持有单个同步HTTPX Client，官方Limits为1连接/1保活/30秒，pool timeout至多5秒且不超当前调用剩余timeout。使用稳定底层transport；请求级guard上下文独立，每次仍校验wire、登记HTTP派发和观察响应。Client不持久接受/发送Set-Cookie，认证headers按请求设置；不按每请求wrapper身份新建Client，不增加POST自动重试或模型并发。trust_env=False、redirect禁用、128KiB响应限、profile/model、usage/UNKNOWN及原call身份保持。

app默认不接管外部adapter，专属资源显式owned；review_runtime默认接管其实例，可显式关闭接管。独立adapter提供close/上下文/lifecycle/wait_closed，不新增外部Client注入模式。

## 实测效果与原始证据

产物根 C:/Users/50469/Documents/Codex/2026-11-08/specflow-resource-isolation-http-reuse/。测试子进程清四项SPECFLOW_LLM配置，未读打印值；仅合成凭据与绑定loopback host+port被窄放行，其余HTTP仍阻断。

| 检查 | 实际结果 | 原始文件 |
|---|---|---|
| A默认容量反例 | 2 failed，GET/control排队；原红灯保留 | logs/a-shared-capacity-red.log |
| A同一事件条件修复 | 2 passed，3.00s，exit0 | logs/a-isolation-first-green.log |
| A边界首轮 | 6 passed/1 failed；清理断言错误要求已过排队时限仍202 | logs/a-boundaries-01.log |
| A完整定向+S2pending | 12 passed，48.65s，exit0 | logs/a-directed-green.log |
| B真实TCP/异常/隔离 | 8 passed，10.56s，exit0 | logs/b-tcp-and-ownership.log |
| B旧Provider/F01离线guard/runtime | 117 passed，99.34s，exit0 | logs/b-protocol-first.log |
| A/B+旧协议及S1/S2相关 | 182 passed，148.26s，exit0；XML record_property产生两条兼容提示 | logs/ab-related-regression.log、ab-directed.xml |
| 资源关闭补充/具名guard/TCP | 19 passed，1 warning，15.07s，exit0；使用xunit1记录属性 | logs/ab-resource-close.log、ab-resource-evidence.xml |
| QG关闭/取消/子deadline反例 | 实际4红→4 passed，2.83s，exit0 | logs/quality-counterexamples-red.log、quality-counterexamples-green.log |
| 修后合并暴露取消通知卡住 | session48589用该会话Ctrl+C结束，exit1；原日志保留 | logs/ab-quality-fixed-regression.log |
| 取消通知定点诊断 | 运行中AnyIO取消用例复现；Windows fatal access violation，退出3221225477 | logs/quality-notification-diagnostic.log |
| 通知shield中间验证 | 11 passed，7.07s，exit0；下行新增反例证明仍需解耦 | logs/quality-cancellation-regression-green.log |
| 物理结束不等待loop反例与最终修复 | 1红；取消/关闭/期限合并12 passed，6.30s，exit0 | logs/quality-physical-notification-red.log、quality-physical-notification-green.log |
| 通知解耦后完整相关回归 | 188 passed，135.99s，exit0；发生在排队截止小修前 | logs/ab-quality-fixed-regression-02.log、ab-quality-fixed-evidence.xml |
| 排队截止精确边界 | 1红；最终门控/取消/关闭/期限13 passed，6.09s，exit0 | logs/quality-queue-deadline-red.log、quality-queue-deadline-green.log |
| 截止小修后慢路由及S2pending | 5 passed，22.93s，exit0 | logs/a-routes-final-related.log |
| 最终全库pytest -v | **2068 passed、3 skipped、3 warnings**；964.78s，墙钟968.2851274s，exit0 | logs/full-pytest-final.log、final-gates.json |
| 最终Ruff check/format | 均exit0；format核355文件 | logs/ruff-check-final.log、logs/ruff-format-final.log |
| 交付差异检查 | git diff --check exit0；分支/HEAD保持 | logs/git-diff-check-final.log、HEAD-current.txt |
| 本轮独立QG与Goal | 定点及最终日志/文档读回均PASS；主窗口实际Goal complete | goal-completion-receipt.json；源码稳定后的唯一最终门禁 |

真实HTTP/1.1计数：同adapter同配置顺序3请求为**1次TCP accept**；fresh-client等价旧Client生命周期为**3次**。对照执行当前协议但每请求新Client，不是运行旧全版本或生产性能基准；不外推时延/CPU提速。Junit属性保存实际pooled_requests=3/pooled_tcp_accepts=1/fresh_equivalent_lifecycle_tcp_accepts=3。

新guard具名回归保存3个不同wire hash和3个不同call身份，reserved/http_entered/usage_accounted均为3，证明复用Client没有复用上次guard上下文。MockTransport用于该协议/账本证明，TCP证据单独使用实际socket，二者不混称。

独立QG发现原AnyIO盾不能保证asyncio.Task.cancel的edge cancellation安全；Uvicorn graceful超时确会调用Task.cancel。实际红灯证实运行中的票据提前回收，已改为每票据started/aborted握手、真实wrapper finally唯一回收；未开始原子撤销，已开始native取消后仍占额/physical_active=1直到实际结束，close如实draining。

同轮另三项也实际红绿：owned adapter的wait_closed=False不能触发锁/engine关闭，等待确认True后自动且仅一次清理；shutdown入口在任何准备drain前非阻塞stop/wake Worker，held期间不新增adapter调用；HTTP timeout与perform_io共用min(parent,child)期限。具名回归在test_ab_review_fixes.py和test_provider_child_timeout.py，未发真实请求或创建子代理。

修后合并回归又暴露运行中AnyIO取消与同步跨线程通知互等。先给通知加shield虽通过11项，新增“loop正被同步宿主收尾占用”反例仍失败，因此最终移除wrapper到loop的同步握手：真实finally只维护物理票据和线程安全quiescent事件。异步准入与close最多每50ms观察真实完成状态，关闭仍立即唤醒排队者，原始排队截止和grace不延长；这增加最多一个观察周期的名额可见延迟，换取物理工作不依赖已退出或阻塞的loop收尾。原始卡住、诊断异常和中间验证均保留，不以12项定向代替修后完整相关回归；Windows原生异常的根因未单独证明，不扩大因果结论。

通知解耦版本已完整通过188项相关回归。随后新增反例证实：物理结束只在排队截止时被观察到时，必须先拒绝过期等待，不能因running已下降就开始执行。截止小修在188项结束后落盘，最终13项门控/取消/关闭/期限与5项路由/S2竞争补验均通过；188项准确归属前一版本，不把它当作截止小修后的整批结果。同一QG已定点确认实质问题闭合；随后唯一最终全库覆盖稳定代码，2068项通过，未再修改产品或重复测试。

A清理断言修正只允许至少两个实际运行请求202，其余只能202或精确QUEUE_TIMEOUT503；缓存快返、异内容409、饱和429、只2个已开始工作等主断言均保留，未把任意503当成功。完整关闭回归观察held→grace/draining且占额/锁/engine未释放→真实结束→锁/engine仅一次清理；另测HTTP adapter活动时app保留engine至资源closed。

## 边界与恢复

不承诺强杀任意不可中断同步函数，grace是等待预算而非已停止证明；draining和未确认关闭如实保留。A未解决SQLite写锁/CPU饱和，未更改DB池。B配置来源有限为每adapter构造配置，不跨实例共享认证或无限缓存；没有真实Provider、付费API、旧F01运行或历史账本/费率修改。

S3广泛接线未继续，9文件/固定模型/optional依赖/24Dev与探针保留。为使全库Ruff可执行，仅对停留点3个Python文件作机械格式修正，s3-style-only-proof.json证明AST与AB基线完全相同；无模型重跑、样本/权重/optional版本改变。该差异单列，不计A/B功能效果。AB结束后才接回既有S3任务。

用户另行要求的[多人化后续需求登记](../tasks/CR02-MULTIUSER-EVOLUTION-REQUIREMENTS.md)已承接指定Obsidian笔记来源、候选A/B/C及8类未来验收。仅文档登记，未授权实施或冻结选型，不计入AB Goal或S3/S4第一版；Vault/实例页未修改，未导入产品数据或检索开发集。

2026-11-09 08:56:09再跑上下文监督healthy仍指旧Claude会话，不能替代Codex；精确主rollout仅提取到00:55:02.154Z last_total_tokens390216/window828400=47.1048%。本执行子代理比例unknown。ENGINEERING_RECOVERY记录当前归属/会话/下一步。

最终三门禁session33426已结束，当前无本轮运行中测试。三个skip均为Windows创建symlink权限限制；三个warning为既有FastAPI/HTTPX弃用和两个TestStrategy类收集提示，原样保留。30文件增量相对AB首写WIP，其中3项S3机械格式、1项多人后续登记单列。无提交/推送，HEAD未变。S3恢复前将另存post-AB续作基线，后续S3分初期准备与AB后续作，不混算AB API/provider改动。
