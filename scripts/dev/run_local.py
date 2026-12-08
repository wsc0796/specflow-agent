"""Explicit controlled or guarded real-provider local workbench."""

import argparse
from pathlib import Path

import uvicorn

from specflow.planning.dev_runtime import PROFILE_ID, SYNTHETIC_KEY, controlled_app


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["controlled", "workbench"], required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--host", choices=["127.0.0.1", "localhost"], default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--embedding-directory", type=Path)
    parser.add_argument("--web-directory", type=Path)
    parser.add_argument("--repository-root", action="append", type=Path, default=[])
    parser.add_argument("--authorization", type=Path)
    parser.add_argument("--preflight", action="store_true")
    args = parser.parse_args()
    if args.mode == "workbench":
        import json

        from specflow.planning.workbench_runtime import preflight, workbench_app

        if args.preflight:
            print(
                json.dumps(
                    preflight(
                        args.workspace,
                        args.repository_root,
                        args.authorization or args.workspace / "authorization.json",
                    ),
                    ensure_ascii=False,
                )
            )
            return
        app = workbench_app(
            args.workspace,
            repository_roots=args.repository_root,
            policy_path=args.authorization,
            web_directory=args.web_directory,
        )
        print(
            "LIVE WORKBENCH | no startup model dispatch | local access key file: "
            + str(args.workspace / "local-api-key.txt"),
            flush=True,
        )
        uvicorn.run(app, host=args.host, port=args.port, access_log=False)
        return
    app = controlled_app(
        args.workspace,
        embedding_directory=args.embedding_directory,
        web_directory=args.web_directory,
    )
    print(
        f"CONTROLLED ONLY | profile={PROFILE_ID} | synthetic key={SYNTHETIC_KEY} | "
        f"fixture={app.state.controlled_fixture['repository_path']}",
        flush=True,
    )
    uvicorn.run(app, host=args.host, port=args.port, access_log=False)


if __name__ == "__main__":
    main()
