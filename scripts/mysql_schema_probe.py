"""P2 explicit new-database registration/migration; never enables business MySQL.

Use an ACL-restricted parent directory. All outputs refuse existing files and
are claimed exclusively before Docker writes or database Engine creation.
"""

import argparse
import csv
import json
import os
import secrets
import subprocess
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4

from sqlalchemy.engine import URL

from specflow.database_connections import create_probe_capable_engine
from specflow.mysql_migrations import MigrationRefusal, migrate_schema, validate_registration

IMAGE = "sha256:b3b90af2a6552ae30c266fdb7d5dd55f3afb72404bb78d37fe8a23eb857fd3fb"


def _docker(*args, sql=None):
    result = subprocess.run(
        ["docker", *args],
        input=sql,
        capture_output=True,
        text=True,
        timeout=60,
    )
    if result.returncode:
        # MySQL syntax diagnostics can quote SQL fragments. Never print them.
        raise RuntimeError("P2_DOCKER_OPERATION_FAILED_STATE_RETAINED")
    return result.stdout.strip()


def _root_sql(container, sql):
    # Password is read inside the container from the already-created P1 secret;
    # neither its value nor the SQL body appears in process arguments/output.
    return _docker(
        "exec",
        "-i",
        container,
        "sh",
        "-c",
        'MYSQL_PWD="$(cat /run/secrets/root-password)" '
        "exec mysql --user=root --batch --skip-column-names --raw",
        sql=sql,
    )


def _secure(directory):
    if os.name != "nt":
        directory.chmod(0o700)
        return
    sid_output = subprocess.check_output(["whoami", "/user", "/fo", "csv", "/nh"], text=True)
    user_sid = next(csv.reader([sid_output.strip()]))[1]
    subprocess.run(
        [
            "icacls",
            str(directory),
            "/inheritance:r",
            "/grant:r",
            f"*{user_sid}:(OI)(CI)F",
            "*S-1-5-18:(OI)(CI)F",
            "*S-1-5-32-544:(OI)(CI)F",
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )


def register_database(directory, source_reference):
    directory.mkdir()  # Refuse reuse, including a previous failed registration.
    _secure(directory)
    with ExitStack() as stack:
        outputs = {
            name: stack.enter_context((directory / name).open("x", encoding="utf-8"))
            for name in ["connection.json", "registration.json", "allocation.jsonl"]
        }
        source = json.loads(source_reference.read_text("utf-8"))
        if source.get("host") != "127.0.0.1" or source.get("image_id") != IMAGE:
            raise MigrationRefusal("SOURCE_ENVIRONMENT_NOT_REGISTERED")
        container = source["container"]
        # Inspect only a whitelist, never Config.Env or full container metadata.
        actual = _docker("inspect", container, "--format", "{{.Image}} {{.State.Running}}")
        if actual != IMAGE + " true":
            raise MigrationRefusal("SOURCE_ENVIRONMENT_MISMATCH")
        server_uuid = _root_sql(container, "SELECT @@server_uuid;").strip()
        suffix = secrets.token_hex(6)
        database, username = "specflow_p2_" + suffix, "sfp2_" + suffix
        password = secrets.token_urlsafe(36)
        registration = {
            "purpose": "specflow-mysql-p2-schema-tests",
            "registered_empty": True,
            "registration_id": uuid4().hex,
            "server_uuid": server_uuid,
            "database": database,
        }
        validate_registration(registration)
        config = {
            "host": "127.0.0.1",
            "port": source["port"],
            "database": database,
            "username": username,
            "password": password,
        }
        json.dump(config, outputs["connection.json"])
        outputs["connection.json"].flush()
        journal = outputs["allocation.jsonl"]
        journal.write(
            json.dumps(
                {
                    "phase": "planned",
                    "database": database,
                    "username": username,
                    "server_uuid": server_uuid,
                    "container": container,
                }
            )
            + "\n"
        )
        journal.flush()
        # Only fresh unpredictable names; no IF EXISTS, DROP, REPLACE or cleanup.
        response = _root_sql(
            container,
            (
                f"CREATE DATABASE `{database}` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin;\n"
                f"CREATE USER '{username}'@'%' IDENTIFIED "
                f"WITH caching_sha2_password BY '{password}';\n"
                f"GRANT ALL PRIVILEGES ON `{database}`.* TO '{username}'@'%';\n"
                "SELECT COUNT(*) FROM information_schema.TABLES "
                f"WHERE TABLE_SCHEMA='{database}';\n"
            ),
        )
        if response != "0":
            raise MigrationRefusal("REGISTERED_DATABASE_NOT_EMPTY")
        json.dump(registration, outputs["registration.json"], indent=2)
        journal.write(json.dumps({"phase": "registered_empty", "database": database}) + "\n")
    return registration


def registered_engine(directory):
    registration = json.loads((directory / "registration.json").read_text("utf-8"))
    validate_registration(registration)
    config = json.loads((directory / "connection.json").read_text("utf-8"))
    if config.get("host") != "127.0.0.1" or config.get("database") != registration["database"]:
        raise MigrationRefusal("DATABASE_CONFIG_MISMATCH")
    engine = create_probe_capable_engine(
        URL.create(
            "mysql+pymysql",
            username=config["username"],
            password=config["password"],
            host=config["host"],
            port=config["port"],
            database=config["database"],
        )
    )
    return engine, registration


def migrate_registered(directory, output):
    with output.open("x", encoding="utf-8") as stream:
        engine, registration = registered_engine(directory)
        try:
            result = migrate_schema(engine, registration)
            json.dump({"passed": True, **result}, stream, indent=2)
        finally:
            engine.dispose()
    print(json.dumps({"passed": True, "evidence": str(output)}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    setup = subs.add_parser("register")
    setup.add_argument("directory", type=Path)
    setup.add_argument("--source-reference", type=Path, required=True)
    migrate = subs.add_parser("migrate")
    migrate.add_argument("directory", type=Path)
    migrate.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "register":
            registration = register_database(args.directory, args.source_reference)
            print(
                json.dumps(
                    {
                        "registered": True,
                        "database": registration["database"],
                        "registration": str(args.directory / "registration.json"),
                    }
                )
            )
        else:
            migrate_registered(args.directory, args.output)
    except MigrationRefusal as error:
        print(json.dumps({"passed": False, "error_code": error.code}))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
