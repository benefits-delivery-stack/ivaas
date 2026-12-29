from collections.abc import Iterator

import psycopg
import pytest
from psycopg import sql

from db_baseline import main as baseline_main
from db_baseline.main import main, parse_args, provision

from .conftest import MASTER_USER, SSLMODE, Env


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def memberships(conn: psycopg.Connection, member: str) -> dict[str, tuple[bool, bool]]:
    # pg_auth_members keeps one row per grantor (e.g. the implicit CREATEROLE grant
    # plus an explicit one), so aggregate to the effective options per granted role.
    rows = conn.execute(
        """SELECT g.rolname, bool_or(m.inherit_option), bool_or(m.set_option)
             FROM pg_auth_members m
             JOIN pg_roles g ON g.oid = m.roleid
             JOIN pg_roles u ON u.oid = m.member
            WHERE u.rolname = %s
            GROUP BY g.rolname""",
        (member,),
    ).fetchall()
    return {r[0]: (r[1], r[2]) for r in rows}


def role(conn: psycopg.Connection, name: str) -> tuple[bool, bool] | None:
    """(can_login, has_password) or None if absent. pg_authid needs superuser -> admin conn."""
    row = conn.execute(
        "SELECT rolcanlogin, rolpassword IS NOT NULL FROM pg_authid WHERE rolname = %s", (name,)
    ).fetchone()
    return None if row is None else (row[0], row[1])


def catalog_snapshot(env: Env) -> tuple[object, ...]:
    """Everything db-baseline could touch, for before/after comparison."""
    with env.admin(env.dbname) as conn:
        names = list(env.names().values())
        return (
            conn.execute(
                "SELECT rolname, rolcanlogin FROM pg_roles WHERE rolname = ANY(%s) ORDER BY 1", (names,)
            ).fetchall(),
            conn.execute("SELECT nspname, nspowner, nspacl::text FROM pg_namespace ORDER BY 1").fetchall(),
            conn.execute("SELECT datacl::text FROM pg_database WHERE datname = %s", (env.dbname,)).fetchall(),
            conn.execute(
                "SELECT roleid, member, inherit_option, set_option FROM pg_auth_members ORDER BY 1, 2"
            ).fetchall(),
            conn.execute("SELECT setrole, setconfig FROM pg_db_role_setting ORDER BY 1").fetchall(),
            conn.execute(
                "SELECT defaclrole, defaclnamespace, defaclobjtype, defaclacl::text "
                "FROM pg_default_acl ORDER BY 1, 2, 3"
            ).fetchall(),
            conn.execute("SELECT extname, extnamespace FROM pg_extension ORDER BY 1").fetchall(),
        )


def plan(env: Env, *extra: str) -> list[str]:
    cfg = parse_args(env.argv("--dry-run", *extra))
    with env.connect() as conn:
        conn.autocommit = False
        return provision(conn, cfg)


def set_password(env: Env, user: str, password: str) -> None:
    with env.connect() as conn:
        conn.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(user), sql.Literal(password)))


# ---------------------------------------------------------------------------
# real runs
# ---------------------------------------------------------------------------
def test_password_mode_creates_expected_roles_and_is_idempotent(env: Env) -> None:
    n = env.names()
    assert main(env.argv("--enable-rds-iam", "false")) == 0
    assert main(env.argv("--enable-rds-iam", "false")) == 0

    with env.admin(env.dbname) as conn:
        assert role(conn, n["app_role"]) == (False, False)
        assert role(conn, n["migrator_role"]) == (False, False)
        assert role(conn, n["app_user"]) == (True, False)
        assert role(conn, n["migrator_user"]) == (True, False)
        assert role(conn, n["app_iam_user"]) is None
        assert role(conn, n["migrator_iam_user"]) is None

        assert memberships(conn, n["app_user"]) == {n["app_role"]: (True, False)}
        assert memberships(conn, n["migrator_user"]) == {n["migrator_role"]: (True, True)}

        owner = conn.execute(
            "SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname = %s", (n["schema"],)
        ).fetchone()
        assert owner == (n["migrator_role"],)


def test_iam_mode_grants_rds_iam_and_is_idempotent(env: Env) -> None:
    n = env.names()
    assert main(env.argv("--enable-rds-iam", "true")) == 0
    assert main(env.argv("--enable-rds-iam", "true")) == 0

    with env.admin(env.dbname) as conn:
        assert role(conn, n["app_user"]) is None
        assert memberships(conn, n["app_iam_user"]) == {n["app_role"]: (True, False), "rds_iam": (True, False)}
        assert memberships(conn, n["migrator_iam_user"]) == {n["migrator_role"]: (True, True), "rds_iam": (True, False)}


def test_iam_mode_fails_without_rds_iam_and_changes_nothing(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(baseline_main, "RDS_IAM_ROLE", "role_that_does_not_exist")
    before = catalog_snapshot(env)
    assert main(env.argv("--enable-rds-iam", "true")) == 1
    assert catalog_snapshot(env) == before


def test_rotated_password_survives_rerun(env: Env) -> None:
    n = env.names()
    assert main(env.argv()) == 0
    set_password(env, n["app_user"], "rotated-pw")
    assert main(env.argv()) == 0
    with env.connect(n["app_user"], "rotated-pw") as conn:
        assert conn.execute("SELECT current_user").fetchone() == (n["app_user"],)


def test_migrator_ddl_is_group_owned_and_app_gets_crud_only(env: Env) -> None:
    n = env.names()
    assert main(env.argv()) == 0
    set_password(env, n["migrator_user"], "mig-pw")
    set_password(env, n["app_user"], "app-pw")

    with env.connect(n["migrator_user"], "mig-pw") as conn:
        # Per-user settings: session runs as the group role; app schema first, then extensions.
        assert conn.execute("SELECT current_user, current_setting('search_path')").fetchone() == (
            n["migrator_role"],
            f"{n['schema']}, public",
        )
        conn.execute("CREATE TABLE widgets (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, name text)")

    with env.connect(n["app_user"], "app-pw") as conn:
        conn.execute("INSERT INTO widgets (name) VALUES ('a')")
        conn.execute("UPDATE widgets SET name = 'b'")
        assert conn.execute("SELECT name FROM widgets").fetchall() == [("b",)]
        conn.execute("DELETE FROM widgets")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("CREATE TABLE nope (i int)")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("DROP TABLE widgets")

    with env.admin(env.dbname) as conn:
        assert conn.execute("SELECT tableowner FROM pg_tables WHERE tablename = 'widgets'").fetchone() == (
            n["migrator_role"],
        )


def test_existing_tables_get_grants_on_rerun(env: Env) -> None:
    """A table created outside default privileges (e.g. by the master) is covered on re-run."""
    n = env.names()
    assert main(env.argv()) == 0
    with env.connect() as conn:
        conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(n["migrator_role"])))
        conn.execute(
            sql.SQL("ALTER DEFAULT PRIVILEGES IN SCHEMA {} REVOKE ALL ON TABLES FROM {}").format(
                sql.Identifier(n["schema"]), sql.Identifier(n["app_role"])
            )
        )
        conn.execute(sql.SQL("CREATE TABLE {}.legacy (i int)").format(sql.Identifier(n["schema"])))
    assert main(env.argv()) == 0
    with env.admin(env.dbname) as conn:
        assert conn.execute(
            "SELECT has_table_privilege(%s, %s, 'INSERT')", (n["app_role"], f"{n['schema']}.legacy")
        ).fetchone() == (True,)


def test_changed_migrator_role_fails_before_changes(env: Env, caplog: pytest.LogCaptureFixture) -> None:
    """Schema and tables owned by the old migrator role: stop with a fix, change nothing."""
    n = env.names()
    assert main(env.argv()) == 0
    set_password(env, n["migrator_user"], "mig-pw")
    with env.connect(n["migrator_user"], "mig-pw") as conn:
        conn.execute("CREATE TABLE widgets (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY)")

    new_role = f"migrator_role_new_{env.suffix}"
    before = catalog_snapshot(env)
    for extra in ((), ("--dry-run",)):
        caplog.clear()
        assert main(env.argv("--migrator-role", new_role, *extra)) == 1
        assert f"schema {n['schema']} is owned by {n['migrator_role']}, not MIGRATOR_ROLE={new_role}" in caplog.text
        assert f'ALTER ROLE "{n["migrator_role"]}" RENAME TO "{new_role}"' in caplog.text
    assert catalog_snapshot(env) == before
    with env.admin(env.dbname) as conn:
        assert role(conn, new_role) is None


def test_renamed_migrator_role_is_picked_up_on_rerun(env: Env) -> None:
    """The fix the error suggests: rename the role, then re-run with the new name."""
    n = env.names()
    assert main(env.argv()) == 0
    set_password(env, n["migrator_user"], "mig-pw")
    with env.connect(n["migrator_user"], "mig-pw") as conn:
        conn.execute("CREATE TABLE widgets (i int)")

    new_role = f"migrator_role_new_{env.suffix}"
    with env.connect() as conn:
        conn.execute(
            sql.SQL("ALTER ROLE {} RENAME TO {}").format(sql.Identifier(n["migrator_role"]), sql.Identifier(new_role))
        )
    try:
        assert main(env.argv("--migrator-role", new_role)) == 0
        with env.connect(n["migrator_user"], "mig-pw") as conn:
            assert conn.execute("SELECT current_user").fetchone() == (new_role,)
        with env.admin(env.dbname) as conn:
            assert conn.execute("SELECT tableowner FROM pg_tables WHERE tablename = 'widgets'").fetchone() == (
                new_role,
            )
    finally:
        with env.admin() as conn:  # the env fixture only drops the original names
            conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(env.dbname)))
            conn.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(new_role)))


def test_schema_owned_by_another_role_fails_before_changes(env: Env, caplog: pytest.LogCaptureFixture) -> None:
    """A schema pre-created by someone else (here the master) is not taken over."""
    n = env.names()
    with env.connect() as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(n["schema"])))
    before = catalog_snapshot(env)
    assert main(env.argv()) == 1
    assert f"schema {n['schema']} is owned by {MASTER_USER}" in caplog.text
    assert catalog_snapshot(env) == before


# ---------------------------------------------------------------------------
# required names
# ---------------------------------------------------------------------------
def argv_with(env: Env, *names: str, extra: tuple[str, ...] = ()) -> list[str]:
    """Connection flags plus only the given name fields (Env.names() keys)."""
    args = ["--host", env.host, "--port", str(env.port), "--dbname", env.dbname, "--sslmode", SSLMODE]
    for key in names:
        args += [f"--{key.replace('_', '-')}", env.names()[key]]
    return [*args, *extra]


@pytest.mark.parametrize(
    ("iam", "expected", "not_expected"),
    [
        ("false", ["APP_USER", "MIGRATOR_USER"], ["APP_IAM_USER", "MIGRATOR_IAM_USER"]),
        ("true", ["APP_IAM_USER", "MIGRATOR_IAM_USER"], ["APP_USER", "MIGRATOR_USER"]),
    ],
)
def test_missing_names_are_reported_together(
    config_env: Env, capsys: pytest.CaptureFixture[str], iam: str, expected: list[str], not_expected: list[str]
) -> None:
    with pytest.raises(SystemExit) as exc:
        parse_args(argv_with(config_env, extra=("--enable-rds-iam", iam)))
    assert exc.value.code == 2
    err = capsys.readouterr().err
    for var in ["APP_SCHEMA", "APP_ROLE", "MIGRATOR_ROLE", *expected]:
        assert f"{var}/" in err
    for var in not_expected:
        assert f"{var}/" not in err


def test_names_can_come_from_environment(config_env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    n = config_env.names()
    for var, key in [
        ("APP_SCHEMA", "schema"),
        ("APP_ROLE", "app_role"),
        ("MIGRATOR_ROLE", "migrator_role"),
        ("APP_USER", "app_user"),
        ("MIGRATOR_USER", "migrator_user"),
    ]:
        monkeypatch.setenv(var, n[key])
    cfg = parse_args(argv_with(config_env))
    assert (cfg.names.schema, cfg.names.app_user) == (n["schema"], n["app_user"])


def test_empty_required_name_is_rejected(config_env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_SCHEMA", "")
    with pytest.raises(SystemExit):
        parse_args(argv_with(config_env, "app_role", "migrator_role", "app_user", "migrator_user"))


@pytest.mark.parametrize(
    ("iam", "users"),
    [("false", ("app_user", "migrator_user")), ("true", ("app_iam_user", "migrator_iam_user"))],
)
def test_inactive_mode_users_are_optional(
    env: Env, caplog: pytest.LogCaptureFixture, iam: str, users: tuple[str, str]
) -> None:
    n = env.names()
    args = argv_with(env, "schema", "app_role", "migrator_role", *users, extra=("--enable-rds-iam", iam))
    assert main(args) == 0
    assert main(args) == 0
    assert "other auth mode" not in caplog.text
    with env.admin(env.dbname) as conn:
        for key in users:
            assert role(conn, n[key]) is not None


# ---------------------------------------------------------------------------
# extensions
# ---------------------------------------------------------------------------
def extensions(env: Env) -> dict[str, str]:
    """extension name -> schema."""
    with env.admin(env.dbname) as conn:
        rows = conn.execute("SELECT extname, extnamespace::regnamespace::text FROM pg_extension").fetchall()
    return dict(rows)


def test_extensions_created_usable_and_idempotent(env: Env) -> None:
    n = env.names()
    args = env.argv("--extensions", "pg_trgm, citext")
    assert main(args) == 0
    assert main(args) == 0
    assert {"pg_trgm": "public", "citext": "public"}.items() <= extensions(env).items()
    assert not [s for s in plan(env, "--extensions", "pg_trgm,citext") if "CREATE EXTENSION" in s]

    # Login users resolve extension types and functions unqualified via search_path.
    set_password(env, n["migrator_user"], "mig-pw")
    set_password(env, n["app_user"], "app-pw")
    with env.connect(n["migrator_user"], "mig-pw") as conn:
        conn.execute("CREATE TABLE people (email citext PRIMARY KEY)")
    with env.connect(n["app_user"], "app-pw") as conn:
        conn.execute("INSERT INTO people VALUES ('A@Example.com')")
        assert conn.execute("SELECT count(*) FROM people WHERE email = 'a@example.com'").fetchone() == (1,)
        assert conn.execute("SELECT similarity('word', 'words') > 0").fetchone() == (True,)


def test_extensions_in_custom_schema(env: Env) -> None:
    n = env.names()
    assert main(env.argv("--extensions", "pg_trgm", "--extension-schema", "ext")) == 0
    assert extensions(env)["pg_trgm"] == "ext"
    with env.admin(env.dbname) as conn:
        assert conn.execute("SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname = 'ext'").fetchone() == (
            MASTER_USER,
        )
        for r in (n["app_role"], n["migrator_role"]):
            assert conn.execute("SELECT has_schema_privilege(%s, 'ext', 'USAGE')", (r,)).fetchone() == (True,)
    set_password(env, n["app_user"], "app-pw")
    with env.connect(n["app_user"], "app-pw") as conn:
        assert conn.execute("SELECT current_setting('search_path')").fetchone() == (f"{n['schema']}, ext",)
        conn.execute("SELECT similarity('a', 'b')")


@pytest.fixture
def master_is_superuser(env: Env) -> Iterator[None]:
    """Stand-in for rds_superuser: earthdistance is not a trusted extension."""
    with env.admin() as conn:
        conn.execute(sql.SQL("ALTER ROLE {} SUPERUSER").format(sql.Identifier(MASTER_USER)))
    try:
        yield
    finally:
        with env.admin() as conn:
            conn.execute(sql.SQL("ALTER ROLE {} NOSUPERUSER").format(sql.Identifier(MASTER_USER)))


def test_missing_extension_dependency_fails_before_changes(env: Env) -> None:
    before = catalog_snapshot(env)
    assert main(env.argv("--extensions", "earthdistance")) == 1
    assert main(env.argv("--dry-run", "--extensions", "earthdistance")) == 1
    assert catalog_snapshot(env) == before


@pytest.mark.usefixtures("master_is_superuser")
def test_extension_dependencies_listed_first_succeed(env: Env) -> None:
    assert main(env.argv("--extensions", "cube,earthdistance")) == 0
    assert main(env.argv("--extensions", "cube,earthdistance")) == 0
    assert {"cube", "earthdistance"} <= extensions(env).keys()


def test_unavailable_extension_fails_before_changes(env: Env) -> None:
    before = catalog_snapshot(env)
    assert main(env.argv("--extensions", "no_such_extension")) == 1
    assert main(env.argv("--dry-run", "--extensions", "no_such_extension")) == 1
    assert catalog_snapshot(env) == before


@pytest.fixture
def master_reads_all_settings(env: Env) -> Iterator[None]:
    with env.admin() as conn:
        conn.execute(sql.SQL("GRANT pg_read_all_settings TO {}").format(sql.Identifier(MASTER_USER)))
    try:
        yield
    finally:
        with env.admin() as conn:
            conn.execute(sql.SQL("REVOKE pg_read_all_settings FROM {}").format(sql.Identifier(MASTER_USER)))


@pytest.mark.usefixtures("master_reads_all_settings")
def test_unpreloaded_extension_fails_before_changes(env: Env) -> None:
    """pg_stat_statements is available locally but not in shared_preload_libraries."""
    before = catalog_snapshot(env)
    assert main(env.argv("--dry-run", "--extensions", "pg_stat_statements")) == 1
    assert main(env.argv("--extensions", "pg_stat_statements")) == 1
    assert catalog_snapshot(env) == before


def test_preload_check_is_skipped_when_setting_is_unreadable(env: Env, caplog: pytest.LogCaptureFixture) -> None:
    assert main(env.argv("--dry-run", "--extensions", "pg_stat_statements")) == 0
    assert "cannot read shared_preload_libraries" in caplog.text


@pytest.mark.parametrize("sslmode", ["verify-ca", "verify-full"])
def test_sslrootcert_required_for_verifying_modes(
    config_env: Env, capsys: pytest.CaptureFixture[str], sslmode: str
) -> None:
    with pytest.raises(SystemExit) as exc:
        parse_args(config_env.argv("--sslmode", sslmode))
    assert exc.value.code == 2
    assert "DB_SSLROOTCERT/--sslrootcert" in capsys.readouterr().err


def test_sslrootcert_system_rejects_verify_ca(config_env: Env, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        parse_args(config_env.argv("--sslmode", "verify-ca", "--sslrootcert", "system"))
    assert exc.value.code == 2
    assert "sslrootcert=system requires sslmode=verify-full" in capsys.readouterr().err


def test_sslrootcert_system_is_not_a_file_path(config_env: Env) -> None:
    cfg = parse_args(config_env.argv("--sslmode", "verify-full", "--sslrootcert", "system"))
    assert cfg.sslrootcert == "system"


@pytest.mark.parametrize("sslmode", ["allow", "prefer", "require"])
def test_sslrootcert_not_needed_for_other_modes(config_env: Env, sslmode: str) -> None:
    cfg = parse_args(config_env.argv("--sslmode", sslmode))
    assert cfg.sslrootcert is None


@pytest.mark.parametrize("value", ["pg_trgm,pg_trgm", "bad name", "Pg_Trgm;drop"])
def test_invalid_extension_lists_are_rejected(config_env: Env, value: str) -> None:
    with pytest.raises(SystemExit):
        parse_args(config_env.argv("--extensions", value))


def test_extension_schema_must_differ_from_app_schema(config_env: Env) -> None:
    with pytest.raises(SystemExit):
        parse_args(config_env.argv("--extension-schema", config_env.names()["schema"]))


# ---------------------------------------------------------------------------
# dry run
# ---------------------------------------------------------------------------
def test_dry_run_changes_nothing(env: Env) -> None:
    before = catalog_snapshot(env)
    assert main(env.argv("--dry-run")) == 0
    assert main(env.argv("--dry-run", "--enable-rds-iam", "true")) == 0
    assert catalog_snapshot(env) == before


@pytest.mark.parametrize("iam", ["false", "true"])
@pytest.mark.parametrize("extensions", ["", "pg_trgm,citext"])
def test_dry_run_plan_matches_real_run(env: Env, iam: str, extensions: str) -> None:
    planned = plan(env, "--enable-rds-iam", iam, "--extensions", extensions)
    cfg = parse_args(env.argv("--enable-rds-iam", iam, "--extensions", extensions))
    with env.connect() as conn:
        conn.autocommit = False
        executed = provision(conn, cfg)
    assert planned == executed


def test_dry_run_reflects_existing_state(env: Env) -> None:
    n = env.names()
    fresh = plan(env)
    assert f'CREATE SCHEMA "{n["schema"]}" AUTHORIZATION "{n["migrator_role"]}"' in fresh
    assert f'CREATE ROLE "{n["app_user"]}" LOGIN PASSWORD NULL' in fresh

    assert main(env.argv()) == 0
    rerun = plan(env)
    assert not [s for s in rerun if s.startswith("CREATE ")]
    assert f'ALTER ROLE "{n["app_user"]}" LOGIN' in rerun


def test_dry_run_output_is_a_runnable_script(env: Env, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(env.argv("--dry-run")) == 0
    script = capsys.readouterr().out
    assert script.splitlines()[0] == "-- db-baseline dry run"
    assert "BEGIN;" in script
    assert script.rstrip().endswith("COMMIT;")

    # Applying the printed script produces the same end state as a real run.
    with env.connect() as conn:
        conn.execute(script)
    with env.admin(env.dbname) as conn:
        assert memberships(conn, env.names()["app_user"]) == {env.names()["app_role"]: (True, False)}
        assert memberships(conn, MASTER_USER)[env.names()["migrator_role"]] == (False, True)
