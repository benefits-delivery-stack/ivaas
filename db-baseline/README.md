# db-baseline

Idempotent baseline for a PostgreSQL 17+ database: the application schema, group
roles and login users that need to exist before application migrations run.
Intended to run as a one-off containerized job (e.g., ECS Fargate task), and
safe to re-run, for example to add RDS IAM users to a database that was first
provisioned with password users.

It creates or reconciles:

| Object | Default name | Notes |
|---|---|---|
| Schema | `income_verification` | Owned by the migrator role. `PUBLIC` access revoked. |
| Migrator group role | `iv_owner` | `NOLOGIN`. Owns the schema and every object migrations create. |
| App group role | `iv_readwrite` | `NOLOGIN`. `USAGE` on the schema. CRUD on tables, `USAGE`/`SELECT` on sequences, `EXECUTE` on routines, for existing and future objects. |
| IAM login users (`ENABLE_RDS_IAM=true`) | `iv_app_iam`, `iv_migrate_iam` | Granted the matching group role plus `rds_iam`. |
| Password login users (`ENABLE_RDS_IAM=false`) | `iv_app`, `iv_migrate` | Created with a `NULL` password. Passwords are set and rotated by a separate process and are never touched on re-run. |

Optional extensions (`EXTENSIONS`, for example `pgaudit,pg_trgm`) are created
as the master user; see [Extensions](#extensions).

Every login user also gets `search_path = <schema>, <extension schema>` for this
database.  Migrator users additionally get `SET role = <migrator role>`, so each
migration session runs as the group role and the objects it creates are owned by
`migrator_role`, not by an individual user. That ownership is what makes the
default privileges for `app_role` apply.

All statements run in one transaction behind an advisory lock. Re-running is
safe, two concurrent runs serialize, and a failure rolls back completely.

## Configuration

Every option can be passed as a CLI flag or set as an environment variable. CLI flags take precedence.

Consult `src/db_baseline/main.py` or run `uv run db-baseline --help` to review
the available options.

Exit codes: `0` success, `1` provisioning or configuration failure, `2` invalid CLI usage.
Logs go to stderr. Stdout is reserved for dry-run SQL.

## Dry run

```sh
db-baseline --dry-run --enable-rds-iam false > plan.sql
```

A dry run connects in a **read-only transaction** (enforced by the server, so it
cannot write) and reads the current catalog state. It then prints the exact
statements a real run would execute, as a psql-runnable script.

## Extensions

```sh
db-baseline --extensions pgaudit,pg_trgm,citext
```

Each listed extension is created as the master user (on RDS, most extensions
need `rds_superuser`). Extensions are created in the extension schema
(`EXTENSION_SCHEMA`, default `public`), unless the extension's own control file
fixes its schema, in which case that schema is used.

## Running locally

The following commands can be run from this repository's root directory.

To reset the database and run db-baseline against it, run:

```sh
make db-reset
```

To run the db-baseline container job separately, run:

```sh
make run-db-baseline
```

To run the db-baseline container in dry-run mode, run:

```sh
make run-db-baseline-check
```

## Testing

The test suite is a set of integration tests against an ephemeral PostgreSQL container.
Running the tests will launch a new PostgreSQL container on a configurable port
(`5433` by default to avoid conflicting with the postgres service managed by
IVaaS' Docker Compose configuration) and remove the PostgreSQL container on exit.

The tests emulate RDS:

- `master` is a non-superuser with `CREATEROLE`/`CREATEDB`.
- `rds_iam` is a grantable `NOLOGIN` role.
- Each test gets a fresh database and uniquely suffixed role names, which are
  dropped afterwards.

To run the test suite, run the following command from this repository's root
directory:

```sh
make test-db-baseline
```
