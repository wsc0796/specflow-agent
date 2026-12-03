# A资料准备容量隔离与B同步HTTP连接复用

2026-11-08，Asia/Shanghai。状态：用户明确授权，GG-AB实际ON_TRACK，主窗口实际Goal active（thread 01a1ba96-a5a4-7f52-ab43-1005034214ae，无独立Goal ID、无token预算）。唯一checkout C:/Users/50469/specflow-h04-f03-20261023，分支codex/h04-f03-offline-verification，HEAD d2d5a65226ba661ea152c960e37c4c82552d90d4。

Sol/xhigh独占工程/文件/命令/测试和任务调度，Astra仅架构验收，不扩派。S1/S2/WIP及S3已准备的9文件、固定模型、optional依赖和冻结24Dev保留。本Goal仅A+B，A先定向验证，再独立B；结束后接回原S3授权，不假报S3完成。

## A合同

app级AnyIO慢准备准入，默认max_running=2/max_waiting=4/queue_timeout_seconds=2.0，可配置的工程保守默认，不是SLA或独立物理线程池。不调整默认40当修复，不新造DB池、业务队列/账本或模型槽位。

覆盖planning create、review create、变来源review revision、impact create、采用转create/revise；同步revision路由不能先在默认线程中等准入。GET/S2纯答案需求修订控制/短规则发布/记录型采用保留轻通道。准入前认证、归属和已提交幂等重放；复用准确作用域/规范化哈希，业务事务重查。合法S2新input/pending不因队列满回滚。

等待不占默认线程，等待人数有界。超限PREPARATION_BUSY/429，排队超时独立码/503且仅未开始生效；未开始取消不执行业务，已开始调用方取消不能提前释放占额。关闭停止准入、唤醒未开始等待；grace超时只记录draining，不假称物理停止，不提前关所属HTTP/锁/engine。真实quiesced后才释放；任意不可中断同步函数不承诺固定毫秒强杀。不造进程或工作流平台。

## B合同

按adapter/公开配置隔离的同步长生命周期HTTPX Client及Limits：max_connections=1/max_keepalive_connections=1/keepalive_expiry=30s，pool timeout<=5s且<=调用timeout。无隐式POST重试、trust_env=False、redirect禁用、128KiB体限/响应释放/profile与model绑定/usage及UNKNOWN原身份保留；Set-Cookie不跨请求自动传播。

自有资源只关一次，外部client/transport所有权明确，不必添加不需要的注入模式。停止Worker派发并收尾原调用后关所属HTTP资源，再锁/engine；独立adapter支持close/上下文。GuardedFlashAdapter逐次wire/派发/响应记账必须实际触发，不能基类缓存Client就忽略每请求wrapper；稳定底层transport与逐请求guard上下文分开。禁止改旧真实试次/账本/费率/授权或跑F01，旧F01仅离线回归。

## 验收与证据

A真实API/真实认证幂等DB，仅慢I/O可用Event替身；保留默认容量饱和对照红灯，slow held时GET/必要控制先完成。覆盖所有慢分支、满额/等待超时、等待/执行取消、关闭draining及资源保留、异常后可用、同键快返/异内容冲突、S2pending。使用屏障/有界等待，不把对照当生产性能基准。

B仅窄放行已绑定loopback host+port的受控HTTP/1.1；同adapter顺序三请求=一次TCP accept，fresh-client等价旧生命周期=三次，明确不是旧全版本基准。测异常/超限/断连后的合法重建、配置/Set-Cookie/ownership/close顺序和guard逐次记账。MockTransport不冒充TCP；其余HTTP仍阻断。

测试子进程清四项SPECFLOW_LLM配置，不读打印值；合成凭据，不触真实Provider。A/B候选与原始红绿/容量/TCP/guard证据经实际独立Sol QG，实质问题闭合后一次pytest -v和Ruff两门禁，不深basetemp。Goal由主窗口仅在全部验收达标后完成。

允许窄准入/配置模块、相关API及domain轻预检、app_factory、provider/worker及必要GuardedFlash/装配、相关测试/最小脚本/README、必要AnyIO直接依赖；报告docs/reports/CR02-RESOURCE-ISOLATION-HTTP-REUSE-2026-11-08.md及CURRENT/调度/恢复。禁止提交推送/部署/新聊天worktreegoal自动任务、真实Provider/付费API、全局env/DB池改造、S3广泛接线。产物 C:/Users/50469/Documents/Codex/2026-11-08/specflow-resource-isolation-http-reuse/。
