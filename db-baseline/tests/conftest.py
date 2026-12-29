"""Test fixtures.

Fixtures:

  * clean_tool_env (autouse): every test starts with the tool's environment
    variables cleared and the test master credentials set.
  * env: a fresh database for tests that run the tool. Needs a real PostgreSQL
    server (16+, for GRANT ... WITH INHERIT/SET), with or without TLS, given by
    DB_BASELINE_TEST_ADMIN_DSN: a superuser DSN used only to set up an RDS-like
    environment:
      - a non-superuser `master` role with CREATEROLE + CREATEDB (like the RDS master user)
      - an `rds_iam` NOLOGIN role that `master` can grant (like RDS)
      - a fresh database per test, owned by `master`
    Without the DSN, these tests are skipped.
  * config_env: names and connection values only, for tests that just parse
    arguments. No database, so these tests run without the DSN.

Each test uses uniquely suffixed role/schema names so tests never collide in the
cluster-wide role namespace.
"""

import os
import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

MASTER_USER = "baseline_test_master"
MASTER_PASSWORD = "baseline_test_master_pw"  # noqa: S105 - deterministic test credential

SSLMODE = "prefer"

# Every environment variable main.py reads. Cleared before each test so settings
# in local shell or CI job can't change what the tests run.
_TOOL_ENV_VARS = (
    # connection and credentials
    "DB_HOST",
    "DB_PORT",
    "DB_NAME",
    "DB_SSLMODE",
    "DB_SSLROOTCERT",
    "DB_CONNECT_RETRIES",
    "DB_MASTER_SECRET",
    "DB_MASTER_USER",
    "DB_MASTER_PASSWORD",
    # behaviour
    "ENABLE_RDS_IAM",
    "REVOKE_PUBLIC_DB_ACCESS",
    "DRY_RUN",
    "EXTENSIONS",
    "EXTENSION_SCHEMA",
    "LOG_LEVEL",
    # names
    "APP_SCHEMA",
    "APP_ROLE",
    "MIGRATOR_ROLE",
    "APP_IAM_USER",
    "MIGRATOR_IAM_USER",
    "APP_USER",
    "MIGRATOR_USER",
)


@dataclass
class Env:
    host: str
    port: int
    dbname: str
    suffix: str
    admin_dsn: str

    def names(self) -> dict[str, str]:
        s = self.suffix
        return {
            "schema": f"app_{s}",
            "app_role": f"app_role_{s}",
            "migrator_role": f"migrator_role_{s}",
            "app_iam_user": f"app_user_iam_{s}",
            "migrator_iam_user": f"migrator_user_iam_{s}",
            "app_user": f"app_user_{s}",
            "migrator_user": f"migrator_user_{s}",
        }

    def argv(self, *extra: str) -> list[str]:
        args = [
            "--host",
            self.host,
            "--port",
            str(self.port),
            "--dbname",
            self.dbname,
            "--sslmode",
            SSLMODE,
            "--connect-retries",
            "1",
        ]
        for key, value in self.names().items():
            args += [f"--{key.replace('_', '-')}", value]
        return [*args, *extra]

    def connect(self, user: str = MASTER_USER, password: str = MASTER_PASSWORD) -> psycopg.Connection:
        return psycopg.connect(
            host=self.host,
            port=self.port,
            dbname=self.dbname,
            user=user,
            password=password,
            sslmode=SSLMODE,
            autocommit=True,
        )

    def admin(self, dbname: str | None = None) -> psycopg.Connection:
        conninfo = make_conninfo(self.admin_dsn, dbname=dbname) if dbname else self.admin_dsn
        return psycopg.connect(conninfo, autocommit=True)


@pytest.fixture(scope="session")
def admin_dsn() -> str:
    dsn = os.environ.get("DB_BASELINE_TEST_ADMIN_DSN")
    if not dsn:
        pytest.skip("DB_BASELINE_TEST_ADMIN_DSN not set")
    with psycopg.connect(dsn, autocommit=True) as conn:

        def ensure(name: str, ddl: sql.SQL | sql.Composed) -> None:
            if conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (name,)).fetchone() is None:
                conn.execute(ddl)

        ensure(
            MASTER_USER,
            sql.SQL("CREATE ROLE {} LOGIN CREATEROLE CREATEDB PASSWORD {}").format(
                sql.Identifier(MASTER_USER), sql.Literal(MASTER_PASSWORD)
            ),
        )
        ensure("rds_iam", sql.SQL("CREATE ROLE rds_iam NOLOGIN"))
        conn.execute(sql.SQL("GRANT rds_iam TO {} WITH ADMIN TRUE").format(sql.Identifier(MASTER_USER)))
    return dsn


@pytest.fixture(autouse=True)
def clean_tool_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Runs for every test: no setting from the shell or CI job can leak in."""
    for var in _TOOL_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("DB_MASTER_USER", MASTER_USER)
    monkeypatch.setenv("DB_MASTER_PASSWORD", MASTER_PASSWORD)


@pytest.fixture
def config_env() -> Env:
    """Names and connection values for tests that only parse arguments; no database."""
    suffix = uuid.uuid4().hex[:8]
    return Env(host="localhost", port=5432, dbname=f"baseline_test_{suffix}", suffix=suffix, admin_dsn="")


@pytest.fixture
def env(admin_dsn: str) -> Iterator[Env]:
    """A fresh database owned by the test master; dropped, with the test's roles, afterwards."""
    info = conninfo_to_dict(admin_dsn)
    suffix = uuid.uuid4().hex[:8]
    e = Env(
        host=str(info.get("host") or "localhost"),
        port=int(info.get("port") or 5432),
        dbname=f"baseline_test_{suffix}",
        suffix=suffix,
        admin_dsn=admin_dsn,
    )

    with e.admin() as conn:
        conn.execute(
            sql.SQL("CREATE DATABASE {} OWNER {}").format(sql.Identifier(e.dbname), sql.Identifier(MASTER_USER))
        )

    yield e

    with e.admin() as conn:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(e.dbname)))
        for role in e.names().values():
            conn.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role)))
