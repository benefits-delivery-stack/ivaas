"""Idempotent baseline for an application PostgreSQL database.

Creates (or reconciles):
  * a custom schema owned by a migrator role
  * an app role with CRUD on that schema (incl. default privileges)
  * login users that inherit from those group roles, either
      - IAM users (granted rds_iam) when ENABLE_RDS_IAM=true, or
      - password users with a NULL password (password creation and rotation
        handled elsewhere)
  * optional extensions (EXTENSIONS), created as the master user

--dry-run connects with a read-only transaction, inspects current state, and
prints the exact SQL a real run would execute.

Configuration is read from CLI flags, falling back to environment variables.
See --help.
"""

import argparse
import json
import logging
import os
import re
import sys
import time
from configparser import ConfigParser
from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg import sql

log = logging.getLogger("db_baseline")

# Unquoted-identifier-safe names only.
_IDENT_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
_RESERVED_PREFIXES = ("pg_", "rds")

# Extension names may contain hyphens (e.g. uuid-ossp); they are always quoted.
_EXTENSION_RE = re.compile(r"^[a-z0-9_][a-z0-9_-]{0,62}$")

# Extensions whose library must be in shared_preload_libraries (an RDS parameter
# group setting that needs a reboot).
PRELOAD_REQUIRED_EXTENSIONS = frozenset({"pgaudit", "pg_cron", "pg_stat_statements"})

# libpq sslmode values that can fall back to an unencrypted connection. Accepted
# so the tool can run against a local container without TLS; never use on RDS.
_PLAINTEXT_FALLBACK_SSLMODES = frozenset({"allow", "prefer"})
_VERIFYING_SSLMODES = frozenset({"verify-ca", "verify-full"})

# Stable key for pg_advisory_xact_lock so concurrent task runs serialize.
_LOCK_KEY = "db_baseline:v1"

RDS_IAM_ROLE = "rds_iam"


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return ConfigParser.BOOLEAN_STATES[raw.strip().lower()]
    except KeyError:
        raise SystemExit(f"{name} must be a boolean (true/false), got {raw!r}") from None


def _str2bool(raw: str) -> bool:
    try:
        return ConfigParser.BOOLEAN_STATES[raw.strip().lower()]
    except KeyError:
        raise argparse.ArgumentTypeError(f"expected a boolean, got {raw!r}") from None


@dataclass(frozen=True)
class Names:
    schema: str
    app_role: str
    migrator_role: str
    # Login users: only the pair for the active auth mode is required. The other
    # pair is optional and, when set, only used to warn about leftover users.
    app_iam_user: str | None
    migrator_iam_user: str | None
    app_user: str | None
    migrator_user: str | None

    def login_users(self, iam: bool) -> tuple[str, str]:
        """(app user, migrator user) for the active auth mode."""
        app, migrator = (self.app_iam_user, self.migrator_iam_user) if iam else (self.app_user, self.migrator_user)
        if app is None or migrator is None:
            raise ValueError("login user names for the active auth mode are not set")
        return app, migrator

    def other_mode_users(self, iam: bool) -> list[str]:
        """Login users of the inactive auth mode that were named, if any."""
        pair = (self.app_user, self.migrator_user) if iam else (self.app_iam_user, self.migrator_iam_user)
        return [u for u in pair if u]

    def validate(self) -> None:
        values = {field: value for field, value in vars(self).items() if value is not None}
        for field, value in values.items():
            if not _IDENT_RE.match(value):
                raise SystemExit(
                    f"Invalid {field} {value!r}: use lowercase letters, digits and "
                    "underscores, starting with a letter or underscore (max 63 chars)."
                )
            if value.startswith(_RESERVED_PREFIXES):
                raise SystemExit(f"Invalid {field} {value!r}: 'pg_'/'rds' prefixes are reserved.")
        roles = [v for k, v in values.items() if k != "schema"]
        if len(set(roles)) != len(roles):
            raise SystemExit(f"Role/user names must be distinct, got {roles}")


@dataclass(frozen=True)
class Config:
    host: str
    port: int
    dbname: str
    master_user: str
    master_password: str
    sslmode: str
    sslrootcert: str | None
    enable_rds_iam: bool
    revoke_public_db_access: bool
    names: Names
    connect_retries: int
    dry_run: bool = False
    extensions: tuple[str, ...] = ()
    extension_schema: str = "public"


def _parse_extensions(raw: str) -> tuple[str, ...]:
    items = tuple(x.strip().lower() for x in raw.split(",") if x.strip())
    for name in items:
        if not _EXTENSION_RE.match(name):
            raise SystemExit(f"Invalid extension name {name!r}")
    if len(set(items)) != len(items):
        raise SystemExit(f"Duplicate entries in EXTENSIONS: {list(items)}")
    return items


def _master_credentials() -> tuple[str, str]:
    """Master creds from an RDS-managed / Secrets Manager JSON secret, or discrete vars."""
    secret_json = os.environ.get("DB_MASTER_SECRET")
    if secret_json:
        try:
            data = json.loads(secret_json)
            return data["username"], data["password"]
        except (json.JSONDecodeError, KeyError, TypeError) as exc:
            raise SystemExit("DB_MASTER_SECRET must be JSON with 'username' and 'password' keys") from exc
    user = os.environ.get("DB_MASTER_USER")
    password = os.environ.get("DB_MASTER_PASSWORD")
    if not user or not password:
        raise SystemExit("Set DB_MASTER_SECRET, or both DB_MASTER_USER and DB_MASTER_PASSWORD")
    return user, password


def parse_args(argv: list[str] | None = None) -> Config:
    """Read baseline configuration from CLI options and the environment.
    CLI options take precedence over environment defaults.
    Args:
        argv: CLI arguments.
    Returns:
        The database connection and provisioning settings.
    """
    p = argparse.ArgumentParser(
        prog="db-baseline",
        description="Idempotently provision a schema, group roles and login users in a PostgreSQL database.",
    )
    conn = p.add_argument_group("connection (env: DB_*)")
    conn.add_argument("--host", default=os.environ.get("DB_HOST"))
    conn.add_argument("--port", type=int, default=int(os.environ.get("DB_PORT", "5432")))
    conn.add_argument("--dbname", default=os.environ.get("DB_NAME"))
    conn.add_argument(
        "--sslmode",
        default=os.environ.get("DB_SSLMODE", "verify-full"),
        choices=["allow", "prefer", "require", "verify-ca", "verify-full"],
        help="libpq sslmode (default verify-full). allow/prefer may connect without "
        "TLS and are meant only for local development",
    )
    conn.add_argument("--sslrootcert", default=os.environ.get("DB_SSLROOTCERT"))
    conn.add_argument("--connect-retries", type=int, default=int(os.environ.get("DB_CONNECT_RETRIES", "5")))

    beh = p.add_argument_group("behaviour")
    beh.add_argument("--enable-rds-iam", type=_str2bool, default=_env_bool("ENABLE_RDS_IAM", False))
    beh.add_argument(
        "--revoke-public-db-access",
        type=_str2bool,
        default=_env_bool("REVOKE_PUBLIC_DB_ACCESS", True),
        help="REVOKE ALL ON DATABASE ... FROM PUBLIC (default true)",
    )
    beh.add_argument(
        "--dry-run",
        action=argparse.BooleanOptionalAction,
        default=_env_bool("DRY_RUN", False),
        help="connect read-only and print the SQL a real run would execute, without changing anything (env: DRY_RUN)",
    )
    beh.add_argument(
        "--extensions",
        default=os.environ.get("EXTENSIONS", ""),
        help="comma-separated extensions to create, in dependency order (e.g. pgaudit,pg_trgm) (env: EXTENSIONS)",
    )
    beh.add_argument(
        "--extension-schema",
        default=os.environ.get("EXTENSION_SCHEMA", "public"),
        help="schema for relocatable extensions; created if missing and added to "
        "login users' search_path (default public) (env: EXTENSION_SCHEMA)",
    )

    n = p.add_argument_group("names")
    n.add_argument("--schema", default=os.environ.get("APP_SCHEMA"))
    n.add_argument("--app-role", default=os.environ.get("APP_ROLE"))
    n.add_argument("--migrator-role", default=os.environ.get("MIGRATOR_ROLE"))
    n.add_argument("--app-iam-user", default=os.environ.get("APP_IAM_USER"))
    n.add_argument("--migrator-iam-user", default=os.environ.get("MIGRATOR_IAM_USER"))
    n.add_argument("--app-user", default=os.environ.get("APP_USER"))
    n.add_argument("--migrator-user", default=os.environ.get("MIGRATOR_USER"))

    a = p.parse_args(argv)
    # Checked here rather than with argparse's required=True, which would demand the
    # flag and ignore the environment variable. Login users are required only for
    # the active auth mode.
    required = {
        "host": "DB_HOST/--host",
        "dbname": "DB_NAME/--dbname",
        "schema": "APP_SCHEMA/--schema",
        "app_role": "APP_ROLE/--app-role",
        "migrator_role": "MIGRATOR_ROLE/--migrator-role",
    }
    if a.enable_rds_iam:
        required |= {
            "app_iam_user": "APP_IAM_USER/--app-iam-user",
            "migrator_iam_user": "MIGRATOR_IAM_USER/--migrator-iam-user",
        }
    else:
        required |= {
            "app_user": "APP_USER/--app-user",
            "migrator_user": "MIGRATOR_USER/--migrator-user",
        }
    if a.sslmode in _VERIFYING_SSLMODES:
        # Make the trusted CA explicit: unset, libpq would silently trust ~/.postgresql/root.crt.
        required["sslrootcert"] = "DB_SSLROOTCERT/--sslrootcert"
    missing = [label for attr, label in required.items() if not getattr(a, attr)]
    if missing:
        p.error(f"required but not set: {', '.join(missing)}")

    names = Names(
        schema=a.schema,
        app_role=a.app_role,
        migrator_role=a.migrator_role,
        app_iam_user=a.app_iam_user or None,
        migrator_iam_user=a.migrator_iam_user or None,
        app_user=a.app_user or None,
        migrator_user=a.migrator_user or None,
    )
    names.validate()

    extensions = _parse_extensions(a.extensions)
    ext_schema = a.extension_schema
    if not _IDENT_RE.match(ext_schema) or ext_schema.startswith(_RESERVED_PREFIXES):
        raise SystemExit(f"Invalid extension_schema {ext_schema!r}")
    if ext_schema == names.schema:
        raise SystemExit(
            "extension_schema must differ from the app schema: extension objects are owned by "
            "the master user, while the app schema is owned by the migrator role."
        )

    user, password = _master_credentials()
    # "system" is libpq's keyword for the OS trust store (e.g. RDS Proxy's ACM
    # certificates), not a file path.
    sslrootcert = a.sslrootcert if a.sslmode in _VERIFYING_SSLMODES else None
    if sslrootcert == "system" and a.sslmode != "verify-full":
        p.error("sslrootcert=system requires sslmode=verify-full")
    if sslrootcert and sslrootcert != "system" and not os.path.isfile(sslrootcert):
        raise SystemExit(f"DB_SSLROOTCERT/--sslrootcert file {sslrootcert!r} not found")

    return Config(
        host=a.host,
        port=a.port,
        dbname=a.dbname,
        master_user=user,
        master_password=password,
        sslmode=a.sslmode,
        sslrootcert=sslrootcert,
        enable_rds_iam=a.enable_rds_iam,
        revoke_public_db_access=a.revoke_public_db_access,
        names=names,
        connect_retries=a.connect_retries,
        dry_run=a.dry_run,
        extensions=extensions,
        extension_schema=ext_schema,
    )


# ---------------------------------------------------------------------------
# SQL helpers
# ---------------------------------------------------------------------------
class Runner:
    """Executes reads always; executes writes, or records them in dry-run mode."""

    def __init__(self, cur: psycopg.Cursor, *, dry_run: bool) -> None:
        self.cur = cur
        self.dry_run = dry_run
        self.statements: list[str] = []

    def read(self, query: str, params: tuple[object, ...] = ()) -> psycopg.Cursor[tuple[Any, ...]]:
        self.cur.execute(query, params)
        return self.cur

    def write(self, query: sql.SQL | sql.Composed) -> None:
        text = query.as_string(self.cur)
        self.statements.append(text)
        if self.dry_run:
            return
        log.debug("SQL: %s", text)
        self.cur.execute(query)


def role_exists(run: Runner, name: str) -> bool:
    return run.read("SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = %s", (name,)).fetchone() is not None


def ensure_group_role(run: Runner, name: str) -> None:
    if role_exists(run, name):
        # Reconcile: group roles must never be able to log in.
        run.write(sql.SQL("ALTER ROLE {} NOLOGIN").format(sql.Identifier(name)))
        log.info("group role %s exists; ensuring NOLOGIN", name)
    else:
        run.write(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(name)))
        log.info("creating group role %s", name)


def ensure_login_user(run: Runner, name: str) -> None:
    if role_exists(run, name):
        run.write(sql.SQL("ALTER ROLE {} LOGIN").format(sql.Identifier(name)))
        log.info("login user %s exists; password left untouched", name)
    else:
        run.write(sql.SQL("CREATE ROLE {} LOGIN PASSWORD NULL").format(sql.Identifier(name)))
        log.info("creating login user %s with NULL password", name)


def grant_membership(run: Runner, role: str, member: str, *, inherit: bool, set_: bool) -> None:
    run.write(
        sql.SQL("GRANT {} TO {} WITH INHERIT {}, SET {}").format(
            sql.Identifier(role),
            sql.Identifier(member),
            sql.SQL("TRUE" if inherit else "FALSE"),
            sql.SQL("TRUE" if set_ else "FALSE"),
        )
    )


def configure_user_settings(
    run: Runner, user: str, search_path: tuple[str, ...], dbname: str, set_role: str | None
) -> None:
    """Per-user, per-database session defaults.

    search_path puts the app schema first (where migrations create objects), then
    the extension schema so extension types and functions resolve unqualified.
    For migrator users, `role` makes every session run as the migrator group
    role, so all DDL objects are owned by the group role (not the individual
    user) and default privileges apply.
    """
    run.write(
        sql.SQL("ALTER ROLE {} IN DATABASE {} SET search_path = {}").format(
            sql.Identifier(user),
            sql.Identifier(dbname),
            sql.SQL(", ").join(sql.Identifier(s) for s in search_path),
        )
    )
    if set_role:
        run.write(
            sql.SQL("ALTER ROLE {} IN DATABASE {} SET role = {}").format(
                sql.Identifier(user), sql.Identifier(dbname), sql.Literal(set_role)
            )
        )


@dataclass(frozen=True)
class ExtensionCreate:
    name: str
    schema: str | None  # None: the control file fixes the schema, so omit SCHEMA


def plan_extensions(run: Runner, cfg: Config) -> list[ExtensionCreate]:
    """Validate EXTENSIONS against the server and decide what to create. Read-only."""
    if not cfg.extensions:
        return []

    # pg_settings omits settings the current user may not read (this one needs
    # pg_read_all_settings), where current_setting() would abort the transaction.
    preload_raw: str | None = None
    if PRELOAD_REQUIRED_EXTENSIONS.intersection(cfg.extensions):
        row = run.read("SELECT setting FROM pg_catalog.pg_settings WHERE name = 'shared_preload_libraries'").fetchone()
        if row is None:
            log.warning(
                "cannot read shared_preload_libraries (needs pg_read_all_settings); skipping the preload check for %s",
                ", ".join(sorted(PRELOAD_REQUIRED_EXTENSIONS.intersection(cfg.extensions))),
            )
        else:
            preload_raw = row[0]
    preloaded = {lib.strip().strip('"') for lib in (preload_raw or "").split(",") if lib.strip()}

    def installed(name: str) -> tuple[str, str] | None:
        return run.read(
            """SELECT n.nspname, e.extversion
                 FROM pg_catalog.pg_extension e
                 JOIN pg_catalog.pg_namespace n ON n.oid = e.extnamespace
                WHERE e.extname = %s""",
            (name,),
        ).fetchone()

    creates: list[ExtensionCreate] = []
    planned: set[str] = set()
    for name in cfg.extensions:
        if preload_raw is not None and name in PRELOAD_REQUIRED_EXTENSIONS and name not in preloaded:
            msg = (
                f"extension {name} needs '{name}' in shared_preload_libraries "
                f"(currently {preload_raw!r}); set it in the DB parameter group and reboot"
            )
            if installed(name) is None:
                raise RuntimeError(msg)
            log.warning("%s", msg)

        current = installed(name)
        if current is not None:
            log.info("extension %s %s already installed in schema %s; not modified", name, current[1], current[0])
            if current[0] != cfg.extension_schema:
                log.warning(
                    "extension %s is in schema %s, not %s; it is not moved", name, current[0], cfg.extension_schema
                )
            continue

        avail = run.read(
            """SELECT v.schema, v.requires
                 FROM pg_catalog.pg_available_extensions a
                 JOIN pg_catalog.pg_available_extension_versions v
                   ON v.name = a.name AND v.version = a.default_version
                WHERE a.name = %s""",
            (name,),
        ).fetchone()
        if avail is None:
            raise RuntimeError(f"extension {name} is not available on this server")
        control_schema, requires = avail

        missing = [r for r in (requires or []) if r not in planned and installed(r) is None]
        if missing:
            raise RuntimeError(
                f"extension {name} requires {', '.join(missing)}; list "
                f"{'it' if len(missing) == 1 else 'them'} before {name} in EXTENSIONS"
            )

        if control_schema:
            log.info("creating extension %s in schema %s (fixed by the extension)", name, control_schema)
        else:
            log.info("creating extension %s in schema %s", name, cfg.extension_schema)
        creates.append(ExtensionCreate(name, None if control_schema else cfg.extension_schema))
        planned.add(name)
    return creates


# ---------------------------------------------------------------------------
# Provisioning
# ---------------------------------------------------------------------------
def provision(conn: psycopg.Connection, cfg: Config) -> list[str]:
    """Run (or, with cfg.dry_run, plan) the provisioning. Returns the write statements."""
    n = cfg.names
    if cfg.dry_run:
        conn.read_only = True

    with conn.transaction(), conn.cursor() as cur:
        run = Runner(cur, dry_run=cfg.dry_run)
        run.write(sql.SQL("SELECT pg_advisory_xact_lock(hashtextextended({}, 0))").format(sql.Literal(_LOCK_KEY)))

        row = run.read("SELECT current_setting('server_version_num')::int, current_user, current_database()").fetchone()
        if row is None:
            raise RuntimeError("server returned no row for the version query")
        version_num, current_user, current_db = row
        log.info("connected: server_version_num=%s user=%s db=%s", version_num, current_user, current_db)
        if version_num < 160000:
            raise RuntimeError("PostgreSQL 16+ required (17+ supported); WITH INHERIT/SET grant syntax is used")
        if version_num < 170000:
            log.warning("server is PostgreSQL %s; this tool targets 17+", version_num // 10000)

        # rds_iam pre-check (fail before any change)
        if cfg.enable_rds_iam and not role_exists(run, RDS_IAM_ROLE):
            raise RuntimeError(
                "ENABLE_RDS_IAM=true but the 'rds_iam' role does not exist "
                "(not an RDS/Aurora instance, or IAM DB auth unsupported)."
            )

        # schema owner pre-check (fail before any change)
        row = run.read(
            "SELECT pg_get_userbyid(nspowner) FROM pg_catalog.pg_namespace WHERE nspname = %s",
            (n.schema,),
        ).fetchone()
        schema_owner: str | None = row[0] if row else None
        if schema_owner is not None and schema_owner != n.migrator_role:
            raise RuntimeError(
                f"schema {n.schema} is owned by {schema_owner}, not MIGRATOR_ROLE={n.migrator_role}; "
                "db-baseline doesn't transfer ownership. To rename the role, run "
                f'ALTER ROLE "{schema_owner}" RENAME TO "{n.migrator_role}" and re-run db-baseline.'
            )

        # extension pre-checks (fail before any change)
        extension_creates = plan_extensions(run, cfg)

        # group roles
        ensure_group_role(run, n.migrator_role)
        ensure_group_role(run, n.app_role)

        # The master user is not a superuser on RDS, and CREATEROLE only gives the
        # creator ADMIN OPTION on roles it creates; we also need SET to make the migrator
        # role own the schema and to define its default privileges.
        grant_membership(run, n.migrator_role, current_user, inherit=False, set_=True)

        # database-level privileges
        db = sql.Identifier(current_db)
        if cfg.revoke_public_db_access:
            run.write(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(db))
        run.write(
            sql.SQL("GRANT CONNECT ON DATABASE {} TO {}, {}").format(
                db, sql.Identifier(n.app_role), sql.Identifier(n.migrator_role)
            )
        )
        # Revoked by default in newer PostgreSQL versions; enforce in case of drift.
        run.write(sql.SQL("REVOKE CREATE ON SCHEMA public FROM PUBLIC"))

        # extensions, as the master user
        # On RDS most extensions can only be created by the master (rds_superuser),
        # so this runs before SET ROLE. Extension objects are owned by the master.
        if cfg.extensions:
            ext_schema = sql.Identifier(cfg.extension_schema)
            exists = run.read(
                "SELECT 1 FROM pg_catalog.pg_namespace WHERE nspname = %s", (cfg.extension_schema,)
            ).fetchone()
            if exists is None:
                run.write(sql.SQL("CREATE SCHEMA {}").format(ext_schema))
                log.info("creating extension schema %s owned by %s", cfg.extension_schema, current_user)
            run.write(
                sql.SQL("GRANT USAGE ON SCHEMA {} TO {}, {}").format(
                    ext_schema, sql.Identifier(n.app_role), sql.Identifier(n.migrator_role)
                )
            )
            for ext in extension_creates:
                stmt = sql.SQL("CREATE EXTENSION IF NOT EXISTS {}").format(sql.Identifier(ext.name))
                if ext.schema:
                    stmt = sql.SQL("{} SCHEMA {}").format(stmt, sql.Identifier(ext.schema))
                run.write(stmt)

        # schema
        if schema_owner is None:
            run.write(
                sql.SQL("CREATE SCHEMA {} AUTHORIZATION {}").format(
                    sql.Identifier(n.schema), sql.Identifier(n.migrator_role)
                )
            )
            log.info("creating schema %s owned by %s", n.schema, n.migrator_role)
        else:
            log.info("schema %s exists, owned by %s", n.schema, n.migrator_role)

        # schema + object privileges, as the migrator role
        # The master holds the migrator role WITH INHERIT FALSE, so grants that
        # require ownership must be issued after SET ROLE.
        run.write(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(n.migrator_role)))
        s, app = sql.Identifier(n.schema), sql.Identifier(n.app_role)
        for template in (
            "REVOKE ALL ON SCHEMA {s} FROM PUBLIC",
            "GRANT USAGE ON SCHEMA {s} TO {app}",
            # Future objects created by the migrator role.
            "ALTER DEFAULT PRIVILEGES IN SCHEMA {s} GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {app}",
            "ALTER DEFAULT PRIVILEGES IN SCHEMA {s} GRANT USAGE, SELECT ON SEQUENCES TO {app}",
            "ALTER DEFAULT PRIVILEGES IN SCHEMA {s} GRANT EXECUTE ON ROUTINES TO {app}",
            # Objects that already exist (e.g. re-run after migrations).
            "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA {s} TO {app}",
            "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA {s} TO {app}",
            "GRANT EXECUTE ON ALL ROUTINES IN SCHEMA {s} TO {app}",
        ):
            run.write(sql.SQL(template).format(s=s, app=app))
        run.write(sql.SQL("RESET ROLE"))

        # login users
        app_login, migrator_login = n.login_users(cfg.enable_rds_iam)

        ensure_login_user(run, app_login)
        grant_membership(run, n.app_role, app_login, inherit=True, set_=False)
        search_path = (n.schema, cfg.extension_schema)
        configure_user_settings(run, app_login, search_path, current_db, set_role=None)

        ensure_login_user(run, migrator_login)
        grant_membership(run, n.migrator_role, migrator_login, inherit=True, set_=True)
        configure_user_settings(run, migrator_login, search_path, current_db, set_role=n.migrator_role)

        if cfg.enable_rds_iam:
            for user in (app_login, migrator_login):
                grant_membership(run, RDS_IAM_ROLE, user, inherit=True, set_=False)
                log.info("granting %s to %s", RDS_IAM_ROLE, user)

        # Drift report only
        for user in n.other_mode_users(cfg.enable_rds_iam):
            if role_exists(run, user):
                log.warning("user %s from the other auth mode still exists; not modified", user)

    if cfg.dry_run:
        log.info(
            "dry run complete: %d statements planned, nothing changed (rds_iam=%s)",
            len(run.statements),
            cfg.enable_rds_iam,
        )
    else:
        log.info("provisioning complete (rds_iam=%s)", cfg.enable_rds_iam)
    return run.statements


def render_script(statements: list[str], cfg: Config) -> str:
    """Render planned statements as a psql-runnable script."""
    header = [
        "-- db-baseline dry run",
        f"-- target: {cfg.host}:{cfg.port}/{cfg.dbname} as {cfg.master_user}",
        f"-- enable_rds_iam={str(cfg.enable_rds_iam).lower()}",
        f"-- revoke_public_db_access={str(cfg.revoke_public_db_access).lower()}",
        f"-- extensions={','.join(cfg.extensions) or '(none)'} extension_schema={cfg.extension_schema}",
        "-- Generated from the database's current state; re-run the dry run if that state changes.",
        "BEGIN;",
    ]
    return "\n".join([*header, *(f"{s};" for s in statements), "COMMIT;", ""])


def connect(cfg: Config) -> psycopg.Connection:
    kwargs: dict[str, Any] = {
        "host": cfg.host,
        "port": cfg.port,
        "dbname": cfg.dbname,
        "user": cfg.master_user,
        "password": cfg.master_password,
        "sslmode": cfg.sslmode,
        "connect_timeout": 10,
        "application_name": "db-baseline",
        "options": "-c lock_timeout=15s -c statement_timeout=120s",
    }
    if cfg.sslrootcert:
        kwargs["sslrootcert"] = cfg.sslrootcert

    if cfg.sslmode in _PLAINTEXT_FALLBACK_SSLMODES:
        log.warning(
            "sslmode=%s may connect without TLS and does not verify the server certificate; "
            "use only for local development",
            cfg.sslmode,
        )
    elif cfg.sslmode not in _VERIFYING_SSLMODES:
        log.warning("sslmode=%s encrypts but does not verify the server certificate", cfg.sslmode)

    delay = 2.0
    for attempt in range(1, cfg.connect_retries + 1):
        try:
            return psycopg.connect(**kwargs)
        except psycopg.OperationalError as exc:
            if attempt == cfg.connect_retries:
                raise
            log.warning(
                "connect attempt %d/%d failed (%s); retrying in %.0fs",
                attempt,
                cfg.connect_retries,
                str(exc).splitlines()[0],
                delay,
            )
            time.sleep(delay)
            delay = min(delay * 2, 30)
    raise AssertionError("unreachable")


def main(argv: list[str] | None = None) -> int:
    """Provision the database (or print a dry-run SQL script to stdout)
    Args:
        argv: CLI arguments
    Returns:
        0 on success or 1 if the database connection or provisioning fails.
    """
    # Logs go to stderr so stdout carries only the dry-run SQL.
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        stream=sys.stderr,
    )
    cfg = parse_args(argv)
    try:
        with connect(cfg) as conn:
            if conn.pgconn.ssl_in_use:
                log.info("connection encrypted with TLS (sslmode=%s)", cfg.sslmode)
            else:
                log.warning(
                    "connection is NOT encrypted (sslmode=%s); credentials and SQL are sent in plaintext", cfg.sslmode
                )
            conn.add_notice_handler(lambda d: log.debug("server notice: %s", d.message_primary))
            statements = provision(conn, cfg)
    except Exception:
        log.exception("provisioning failed; transaction rolled back")
        return 1
    if cfg.dry_run:
        sys.stdout.write(render_script(statements, cfg))
    return 0


if __name__ == "__main__":
    sys.exit(main())
