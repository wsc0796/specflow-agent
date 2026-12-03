"""Explicit local-only P1 provisioning/probe. Never opens a historical business DB.

Run with --help. Configuration contains secrets: keep its parent ACL restricted.
The provision command creates fresh named resources and never removes resources.
"""

import argparse
import hashlib
import json
import os
import secrets
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from threading import Event

from sqlalchemy import text
from sqlalchemy.engine import URL
from sqlalchemy.exc import DBAPIError

from specflow.database_connections import create_probe_capable_engine, safe_database_failure

IMAGE = "sha256:b3b90af2a6552ae30c266fdb7d5dd55f3afb72404bb78d37fe8a23eb857fd3fb"


def docker(*args):
    result = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=60)
    if result.returncode:
        raise RuntimeError("Docker 操作失败；保留资源，先核对实际状态。")
    return result.stdout.strip()


def provision(directory):
    environment = directory.parent / "environment.json"
    if environment.exists():
        raise FileExistsError(environment)
    # mkdir without exist_ok prevents accidental reuse/overwrite of secret files.
    directory.mkdir()
    # Claim the output before Docker operations. Exclusive creation also rejects
    # a file created by another writer after the existence check above.
    with environment.open("x", encoding="utf-8") as stream:
        public = _provision(directory, stream)
    print(json.dumps(public))


def _provision(directory, environment_stream):
    if os.name != "nt":
        directory.chmod(0o700)
    else:
        sid = subprocess.check_output(["whoami", "/user", "/fo", "csv", "/nh"], text=True)
        import csv

        user_sid = next(csv.reader([sid.strip()]))[1]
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
    suffix = secrets.token_hex(5)
    name = f"specflow-mysql-p1-{suffix}"
    volume = name + "-data"
    with socket.socket() as port_socket:
        port_socket.bind(("127.0.0.1", 0))
        port = port_socket.getsockname()[1]
    password = secrets.token_urlsafe(36)
    (directory / "root-password").write_text(secrets.token_urlsafe(48), "utf-8")
    (directory / "probe-password").write_text(password, "utf-8")
    config = {
        "image_id": IMAGE,
        "container": name,
        "volume": volume,
        "host": "127.0.0.1",
        "port": port,
        "database": "specflow_p1_probe",
        "username": "specflow_probe",
        "password": password,
    }
    (directory / "connection.json").write_text(json.dumps(config), "utf-8")
    docker("image", "inspect", IMAGE, "--format", "{{.Id}}")
    docker("volume", "create", "--label", "specflow.scope=mysql-p1", volume)
    docker(
        "run",
        "-d",
        "--name",
        name,
        "--label",
        "specflow.scope=mysql-p1",
        "--publish",
        f"127.0.0.1:{port}:3306",
        "--mount",
        f"type=volume,source={volume},target=/var/lib/mysql",
        "--mount",
        f"type=bind,source={directory.resolve()},target=/run/secrets,readonly",
        "--env",
        "MYSQL_ROOT_PASSWORD_FILE=/run/secrets/root-password",
        "--env",
        "MYSQL_PASSWORD_FILE=/run/secrets/probe-password",
        "--env",
        "MYSQL_DATABASE=specflow_p1_probe",
        "--env",
        "MYSQL_USER=specflow_probe",
        IMAGE,
        "--character-set-server=utf8mb4",
        "--collation-server=utf8mb4_0900_bin",
    )
    public = {k: v for k, v in config.items() if k != "password"}
    json.dump(public, environment_stream, indent=2)
    return public


def probe(config_path, output):
    # Refuse an existing result before reading configuration or creating Engine.
    with output.open("x", encoding="utf-8") as stream:
        _probe(config_path, stream)
    print(json.dumps({"passed": True, "evidence": str(output)}))


def _probe(config_path, output_stream):
    config = json.loads(config_path.read_text("utf-8"))
    if config["host"] != "127.0.0.1" or config["database"] != "specflow_p1_probe":
        raise ValueError("只允许本机专用基础探针库。")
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
    result = {"scope": "P1 connection foundations only", "checks": {}}
    deadline = time.monotonic() + 90
    while True:
        try:
            with engine.connect() as conn:
                conn.exec_driver_sql("SELECT 1")
            break
        except DBAPIError as error:
            if time.monotonic() >= deadline:
                raise RuntimeError(json.dumps(safe_database_failure(error))) from None
            time.sleep(1)
    # Unique fresh table names allow reruns without overwriting previous evidence.
    table = "p1_" + secrets.token_hex(8)
    with engine.begin() as conn:
        result["server"] = (
            conn.exec_driver_sql(
                "SELECT VERSION(), @@transaction_isolation, @@character_set_connection, "
                "@@collation_connection, @@sql_mode, @@session.time_zone"
            )
            .first()
            ._asdict()
        )
        assert (
            conn.exec_driver_sql("SELECT @@transaction_isolation").scalar_one() == "READ-COMMITTED"
        )
        assert (
            conn.exec_driver_sql("SELECT @@collation_connection").scalar_one() == "utf8mb4_0900_bin"
        )
        assert conn.exec_driver_sql("SELECT @@session.time_zone").scalar_one() == "+00:00"
        conn.exec_driver_sql(
            f"CREATE TABLE {table} (id INT PRIMARY KEY, n INT NOT NULL, "
            "body LONGTEXT COLLATE utf8mb4_0900_bin, raw_body LONGBLOB, "
            "stamp DATETIME(6)) ENGINE=InnoDB"
        )
        conn.exec_driver_sql(f"INSERT INTO {table}(id,n) VALUES (1,0)")
    with engine.connect() as conn:
        conn.exec_driver_sql(f"UPDATE {table} SET n=99 WHERE id=1")
        conn.rollback()
        assert conn.exec_driver_sql(f"SELECT n FROM {table} WHERE id=1").scalar_one() == 0
    result["checks"]["commit_and_rollback"] = True

    held, contender_started, contender_done = Event(), Event(), Event()

    def contender():
        assert held.wait(5)
        with engine.begin() as conn:
            contender_started.set()
            value = conn.exec_driver_sql(
                f"SELECT n FROM {table} WHERE id=1 FOR UPDATE"
            ).scalar_one()
            conn.exec_driver_sql(f"UPDATE {table} SET n=n+1 WHERE id=1")
        contender_done.set()
        return value

    with ThreadPoolExecutor(max_workers=1) as pool:
        with engine.begin() as conn:
            conn.exec_driver_sql(f"SELECT n FROM {table} WHERE id=1 FOR UPDATE")
            held.set()
            future = pool.submit(contender)
            assert contender_started.wait(5)
            assert not contender_done.wait(0.2)
            conn.exec_driver_sql(f"UPDATE {table} SET n=n+1 WHERE id=1")
        assert future.result(timeout=10) == 1
    with engine.begin() as conn:
        assert conn.exec_driver_sql(f"SELECT n FROM {table} WHERE id=1").scalar_one() == 2
        unchanged = conn.exec_driver_sql(f"UPDATE {table} SET n=n WHERE id=1").rowcount
        changed = conn.exec_driver_sql(f"UPDATE {table} SET n=n+1 WHERE id=1").rowcount
    result["checks"]["mutex_two_connections"] = True
    result["rowcount_sqlalchemy"] = {"unchanged": unchanged, "changed": changed}
    assert unchanged == changed == 1  # SQLAlchemy enables CLIENT_FOUND_ROWS.

    import pymysql

    raw = pymysql.connect(
        host=config["host"],
        port=config["port"],
        user=config["username"],
        password=config["password"],
        database=config["database"],
        charset="utf8mb4",
        connect_timeout=5,
        read_timeout=10,
        write_timeout=10,
    )
    try:
        with raw.cursor() as cursor:
            native_unchanged = cursor.execute(f"UPDATE {table} SET n=n WHERE id=1")
            native_changed = cursor.execute(f"UPDATE {table} SET n=n+1 WHERE id=1")
        raw.rollback()
    finally:
        raw.close()
    result["rowcount_native_default"] = {"unchanged": native_unchanged, "changed": native_changed}
    assert native_unchanged == 0 and native_changed == 1

    body = "中文🙂Aa 尾空格  " * 10000
    raw_body = body.encode("utf-8") + bytes(range(256))
    stamp = datetime(2026, 11, 24, 1, 2, 3, 123456)
    with engine.begin() as conn:
        conn.execute(
            text(f"INSERT INTO {table} VALUES (2,0,:body,:raw,:stamp)"),
            {"body": body, "raw": raw_body, "stamp": stamp},
        )
        row = conn.exec_driver_sql(f"SELECT body,raw_body,stamp FROM {table} WHERE id=2").one()
        assert tuple(row) == (body, raw_body, stamp)
        case_equal, space_equal = conn.exec_driver_sql(
            "SELECT _utf8mb4'A' COLLATE utf8mb4_0900_bin = _utf8mb4'a', "
            "_utf8mb4'A' COLLATE utf8mb4_0900_bin = _utf8mb4'A '"
        ).one()
        assert case_equal == space_equal == 0
    result["checks"]["large_binary_unicode_microseconds"] = True
    result["roundtrip"] = {
        "text_utf8_bytes": len(body.encode("utf-8")),
        "blob_bytes": len(raw_body),
        "text_sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
        "blob_sha256": hashlib.sha256(raw_body).hexdigest(),
        "case_equal": case_equal,
        "trailing_space_equal": space_equal,
    }
    with engine.connect() as killed:
        connection_id = killed.exec_driver_sql("SELECT CONNECTION_ID()").scalar_one()
        with engine.connect() as killer:
            killer.exec_driver_sql(f"KILL CONNECTION {int(connection_id)}")
        try:
            killed.exec_driver_sql("SELECT 1")
        except DBAPIError as error:
            diagnostic = safe_database_failure(error)
            assert diagnostic["connection_invalidated"]
            result["disconnect"] = diagnostic
            killed.rollback()
        else:
            raise AssertionError("断连没有被检测")
    with engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT 1").scalar_one() == 1
    result["checks"]["disconnect_and_fresh_checkout"] = True
    result["table"] = table
    result["passed"] = True
    json.dump(result, output_stream, ensure_ascii=False, indent=2, default=str)
    engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    setup = subs.add_parser("provision")
    setup.add_argument("directory", type=Path, help="不存在的新凭据目录（限制 ACL）")
    check = subs.add_parser("probe")
    check.add_argument("config", type=Path)
    check.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "provision":
            provision(args.directory)
        else:
            probe(args.config, args.output)
    except DBAPIError as error:
        print(json.dumps({"passed": False, "failure": safe_database_failure(error)}))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
