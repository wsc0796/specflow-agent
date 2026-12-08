"""固定子进程入口：只观测异常，不拦截或改写原 CLI 的退出行为。"""

import json
import sys
from pathlib import Path


def main():
    observation = Path(sys.argv[1])
    observation.write_text(json.dumps({"exception": None}), encoding="utf-8")
    original_hook = sys.excepthook

    def record_exception(kind, value, traceback):
        # 只有真正未捕获的异常才调用此 hook；SystemExit(2) 不调用。
        # 独立文件与 stdout/stderr 分开，错误文本中出现 ValueError 不算证据。
        observation.write_text(json.dumps({"exception": kind.__name__}), encoding="utf-8")
        original_hook(kind, value, traceback)

    sys.excepthook = record_exception
    # -P 不添加脚本目录；只把固定受信夹具目录加回，不接受计划传入的路径。
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import cli

    sys.argv = ["cli.py", *sys.argv[2:]]
    cli.main()


if __name__ == "__main__":
    main()
