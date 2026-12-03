# P3 测试反馈提速

2026-11-10。用户授权顺序A→B→C，Astra goal_guard已ON_TRACK，由Sol
`/root/p3_recovery`顺序执行协调与唯一writer，无新增执行代理。唯一checkout/branch/HEAD沿用，
全部旧WIP、旧阶段最终包、原真实账本/授权/revision/marker/两UNKNOWN/halt只读保留。
真实仍4trial22HTTP、known338684+reserve4322304micro-CNY，不增加Provider、不减预占，
不提交推送部署、新Goal/worktree或依赖。

A明确开发快测、包相关和正式交付三级入口。使用pytest原生文件/node/@清单，核对collection与
参数化展开；不构建自动选择平台。快测包含新/失败节点、直接影响和旧消费者；包相关覆盖实际
调用链与边界；同批次稳定后仍须完整全库+两Ruff，不隐性skip。全库红灯修复后是否重跑按风险
决定，未重跑必须说明其快照；同快照纯文案不重复全库。当前禁止push覆盖旧通用规则。

B只改test_memory_case_prep.py的scenarios夹具：模块级按key惰性构建，原run及六个独立
临时Git/DB/app生命周期保持；仅缓存完成收尾的静态结果，返回可变对象隔离，不缓存Client/连接/
活动Worker，不跨pytest进程或运行缓存。Mapping.values必须遍历固定六场景，variant独立保持。
先保存原fixture并测单选R03与完整原模块，再同条件比较优化版本及隔离/收尾。节点、断言、
参数矩阵与物理超时全部保留；不拆重写schema全链用例。惰性setup→call迁移必须看总wall/pytest/
phase。单场景净改善且全模块无明确退化才保留；全模块无改善只报告快测收益。

C仅B稳定后审查固定候选文件资源，再测两个普通pytest子进程；各自独立短tmp/cache/log/JUnit，
组间节点无交、并集严格等于相同串行候选。固定路径/端口/账本、共享物理资源及敏感生命周期
用例留独立串行批次，不重叠。计wall含启动/collection/setup/teardown，不能相加组时长冒充并行wall。
不先装xdist、不改默认addopts、不跨进程共享fixture服务；无净收益或不稳就不推广。

比较记录固定源码/node/解释器依赖插件/环境资源条件、wall/pytest/三phase、场景构建次数及结果。
复用现成phase探针，先一组对照，接近波动才反向顺序补一组，仍不明确就报告未证实，不选最好。
历史80项1.39%整轮改善不能当本轮结果；不得按case少或覆盖率单项宣称质量。

最终稳定快照只运行一次正式门禁，原红灯/命令/原日志保留，再交Astra最终只读审查。
证据根 `C:/Users/50469/Documents/Codex/2026-11-10/specflow-p3-test-feedback-speed/`。
本阶段监督实际只得到旧Claude healthy，当前Codex比例未知，不作健康保证。

官方机制依据：[pytest原生选择与@参数文件](https://docs.pytest.org/en/stable/how-to/usage.html)、
[xdist文件分组机制](https://pytest-xdist.readthedocs.io/en/stable/distribution.html)、
[进程资源身份与隔离](https://pytest-xdist.readthedocs.io/en/stable/how-to.html)。
当前实现优先普通两进程，不因文档存在而引入xdist依赖。

用户后续明确目标为可靠变更开始修改至满足交付门禁的总周期，须记录周期/阶段、全库次数与原因、
返工和偶发失败，无匹配周期基线不得宣称总收益。完整回归必须绑定提交或不可变运行指纹；
不能用定向绿替代仍红的必需全库，文档/格式按实际行为验证；证据不足即最终全库待验收。
本阶段最终B候选已按两顺序负结果拒绝并恢复原字节，C仅单组固定91节点观察，不设默认并行。
452个运行源码/测试/输入/配置与既有已绿链匹配，正式门禁复用evidence-investigation/session74357，
不冒称本阶段新全库。C时序敏感40节点独立串行不并入并行样本。

并行新增的P3-UNKNOWN-EVIDENCE经Astra ON_TRACK，只授权现有Sol只读两笔具名UNKNOWN的
最少身份材料及官方公开路径；不写文件/账本、不登录/凭据请求/模型调用/端点试探/联系支持，
只回报本writer归档。权威费用归属与解除halt/新试次授权分开，缺证即保留预占；不得据余额或本地退出结算。
