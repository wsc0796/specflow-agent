"""用户自有 Tiny Tasks 固定样本，仅按 PEP8 排版；来源见本目录 README。"""

import argparse
import json

from tasks import TaskStore


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--file", default="tasks.json")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("add").add_argument("title")
    commands.add_parser("complete").add_argument("id")
    commands.add_parser("list").add_argument(
        "--status", choices=["all", "open", "done"], default="all"
    )
    args = parser.parse_args()
    store = TaskStore(args.file)
    result = (
        store.add(args.title)
        if args.command == "add"
        else store.complete(args.id)
        if args.command == "complete"
        else store.list(args.status)
    )
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
