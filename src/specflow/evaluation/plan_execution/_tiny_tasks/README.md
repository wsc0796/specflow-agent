# 固定受信 Tiny Tasks

cli.py 和 tasks.py 来自用户自有 Tiny Tasks commit
`c9e51e7390bfa189748b7085f15fdaac5ef3d007`，仅做 PEP8 排版及说明性注释。
原始快照为 2026-11-12 live-onboarding/sample-repo；不读取后续工作目录版本。
保留 argparse choices、默认 tasks.json、TaskStore 异常及数据读写原样语义。

runner.py 是本任务新增的固定观测入口，通过 sys.excepthook 记录未捕获异常，
再调用原 hook；不会把 argparse SystemExit(2) 改成 ValueError。
夹具不是通用执行引擎；仅由父模块固定参数语法和临时目录驱动。
