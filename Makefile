API_DIR := income-verification-api
DOCKER_API_NAME := income-verification-api
DOCKER_BASE_STAGE_TAG := ivaas-$(DOCKER_API_NAME):base
E2E_IMAGE ?= ivaas-e2e-test-client:local

# Both paths are relative to $(API_DIR)/deployment/.
ADAPTERS_ENV ?= .envs/.local/.adapters# IVaaS CI sets ADAPTERS_ENV to .envs/.ci/.adapters.
SECRETS_ENV := .envs/.local/.secrets
ENV := \
	--env-file .envs/.local/.django \
	--env-file .envs/.local/.postgres \
	--env-file deployment/$(ADAPTERS_ENV) \
	$(if $(wildcard $(API_DIR)/deployment/$(SECRETS_ENV)),--env-file deployment/$(SECRETS_ENV))

COMPOSE := docker compose
UV := cd $(API_DIR) && uv
SYNC := $(UV) sync
# --no-sync: adapter wheels are not in the lockfile. A plain `uv run` syncs first and would uninstall them.
# The sync targets are the explicit synchronization points.
RUN_NO_SYNC := $(UV) run --no-sync
LOCAL_RUN := $(RUN_NO_SYNC) $(ENV)
MANAGE := $(LOCAL_RUN) python manage.py
DB_BASELINE_UV_RUN := cd db-baseline && uv run

# To use nested, adapter-specific Makefile commands, add them here:
include $(API_DIR)/packages/adapters/dpw-vmi/Makefile

# ============================================================================
# Custom adapters.
#
# For live adapter-app development, adapters must be checked out to the following directory
ADAPTERS_CHECKOUT ?= ../iv-colorado-adapters
ADAPTERS_DIRECTORY := $(abspath $(ADAPTERS_CHECKOUT))/adapters
# Otherwise, adapters are installed via `make adapters-install`
# ============================================================================

.DEFAULT_GOAL := help

.PHONY: help
help: ## print the help documentation
	@grep -hE '^[/a-zA-Z0-9_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-30s\033[0m %s\n", $$1, $$2}'

.PHONY: setup
setup: sync install-hooks ## set up the local development environment

.PHONY: install-hooks
install-hooks: ## install pre-commit hooks
	$(RUN_NO_SYNC) pre-commit install --install-hooks

.PHONY: pre-commit
pre-commit: ## run pre-commit hooks on all files
	$(RUN_NO_SYNC) pre-commit run --all-files

.PHONY: sync
sync: ## set up .venv and dependencies, including any adapter wheels
	$(SYNC)
	@$(MAKE) --no-print-directory adapters-install

.PHONY: sync-ci
sync-ci: ## set up .venv and dependencies for CI, requiring pyproject.toml and uv.lock to be consistent
	$(SYNC) --locked
	@$(MAKE) --no-print-directory adapters-install

.PHONY: sync-e2e
sync-e2e: ## install only E2E test dependencies on a dedicated test runner
	$(SYNC) --locked --only-group test

.PHONY: adapters-install
adapters-install: ## install landing-zone adapter wheels into the venv (no-op when empty)
	@cd $(API_DIR) && custom-adapters/install.sh

.PHONY: dev-adapters
dev-adapters: ## live-develop adapters from the sibling checkout (cleanup: make sync)
	cd $(API_DIR) && custom-adapters/install.sh --editable-directory "$(ADAPTERS_DIRECTORY)"

.PHONY: db-up
db-up: ## start the local docker PostgreSQL database
	$(COMPOSE) up --wait postgres

.PHONY: fakecloud-up
fakecloud-up: ## start the local FakeCloud AWS emulator
	$(COMPOSE) up --detach --wait fakecloud

.PHONY: local-services-up
local-services-up: ## start local PostgreSQL and OAuth/JWKS services
	$(COMPOSE) up --detach --wait postgres mock-oauth2-server

.PHONY: db-reset
db-reset: ## recreate the local docker PostgreSQL database
	$(COMPOSE) down --volumes
	@$(MAKE) --no-print-directory db-bootstrap

.PHONY: db-bootstrap
db-bootstrap: db-up ## provision the local database schema and logins
	@$(MAKE) --no-print-directory db-baseline
	$(COMPOSE) exec postgres psql -U postgres -v ON_ERROR_STOP=1 \
		-c "ALTER ROLE migrate_user PASSWORD 'migrate_user_localdev';" -c "ALTER ROLE app_user PASSWORD 'app_user_localdev';"

.PHONY: db-baseline
db-baseline: ## run db-baseline container
	$(COMPOSE) run --build --rm db-baseline

.PHONY: db-baseline-check
db-baseline-check: ## run db-baseline container (dry-run mode)
	$(COMPOSE) run --build --rm -e DRY_RUN=true db-baseline

.PHONY: up
up: docker-migrate ## start the local containerized application
	$(COMPOSE) up --build --detach --wait --remove-orphans

.PHONY: down
down: ## stop the local containerized application
	$(COMPOSE) down

.PHONY: docker-migrate
docker-migrate: db-bootstrap ## apply migrations from a separate api container
	$(COMPOSE) run --rm --build --env-from-file income-verification-api/.envs/.local/.postgres-migrate $(DOCKER_API_NAME) python manage.py migrate

.PHONY: run
run: local-services-up ## run the local development server
	$(LOCAL_RUN) uvicorn config.asgi:application \
		--reload \
		--host 127.0.0.1 \
		--port 8000

.PHONY: shell
shell: db-up ## Django shell with local env files
	$(MANAGE) shell

.PHONY: migrate
migrate: db-bootstrap ## apply database migrations from the host
	$(LOCAL_RUN) --env-file .envs/.local/.postgres-migrate python manage.py migrate

.PHONY: migrations
migrations: ## generate database migrations
	$(MANAGE) makemigrations

.PHONY: test
# pytest-django needs a login that can create the test database.
test test-vmi-integration: LOCAL_RUN += --env-file .envs/.local/.postgres-admin
test: db-up ## run tests
	$(LOCAL_RUN) pytest

.PHONY: test-e2e
test-e2e: ## run HTTP E2E tests against E2E_BASE_URL (application must already be running)
	PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 uv run --project $(API_DIR) --no-sync $(E2E_ENV) python -m pytest -c e2e_tests/pytest.ini e2e_tests/test_api.py $(E2E_TEST_ARGS)

.PHONY: build-e2e-test-client-image
build-e2e-test-client-image: ## build the E2E test client image (override E2E_IMAGE to set its tag)
	docker build --file e2e_tests/Dockerfile --tag $(E2E_IMAGE) .

.PHONY: test-e2e-local
test-e2e-local: E2E_ENV := --env-file e2e_tests/local.env
test-e2e-local: test-e2e ## run E2E tests against the running local application and mock OAuth server

.PHONY: test-db-baseline
test-db-baseline: ## run db-baseline tests
	cd db-baseline && ./run-tests.sh

.PHONY: quality-fix
quality-fix: ## Apply available automatic fixes for python package quality violations
	$(RUN_NO_SYNC) ruff format . ../e2e_tests
	$(RUN_NO_SYNC) ruff check --fix . ../e2e_tests
	$(DB_BASELINE_UV_RUN) ruff check --fix .
	$(DB_BASELINE_UV_RUN) ruff format .

.PHONY: quality-check
quality-check: ## run all required checks
	$(RUN_NO_SYNC) ruff format --check . ../e2e_tests
	$(RUN_NO_SYNC) ruff check . ../e2e_tests
	$(DB_BASELINE_UV_RUN) ruff format --check .
	$(DB_BASELINE_UV_RUN) ruff check .
	$(MANAGE) check
	$(MANAGE) makemigrations --check --dry-run
	$(LOCAL_RUN) mypy .
	$(LOCAL_RUN) mypy ../e2e_tests
	$(DB_BASELINE_UV_RUN) mypy .

.PHONY: django-secret-key
django-secret-key: ## generate string for DJANGO_SECRET_KEY
	$(UV) run python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"

.PHONY: api-key
api-key: ## print a 32-character UUIDv4 hex API key
	$(RUN_NO_SYNC) python -c "import secrets, uuid; print(uuid.UUID(bytes=secrets.token_bytes(16), version=4).hex)"

.PHONY: docker-base-image-update-check
docker-base-image-update-check: ## check for available updates in base docker image
	docker image build --no-cache --target base --tag $(DOCKER_BASE_STAGE_TAG) $(API_DIR)
	docker container run --rm -it $(DOCKER_BASE_STAGE_TAG) sh -c "apt-get update -qq && apt list --upgradable"
