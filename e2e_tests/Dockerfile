# python:3.14.11-slim-trixie
ARG PYTHON_IMAGE=python@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0
# ghcr.io/astral-sh/uv:0.13.17
ARG UV_IMAGE=ghcr.io/astral-sh/uv@sha256:8378047194bd6f361220fb1a9af9cebb3f348ae967f2c7d5997d47fc3dd64fe9

FROM ${UV_IMAGE} AS uv

FROM ${PYTHON_IMAGE} AS base

# RUN apt-get update \
#   && apt-get install -y --no-install-recommends --only-upgrade \
#   && rm -rf /var/lib/apt/lists/*

FROM base AS builder

COPY --from=uv /uv /bin/uv
ENV UV_PYTHON_DOWNLOADS=0 UV_LINK_MODE=copy
WORKDIR /e2e
COPY income-verification-api/pyproject.toml income-verification-api/uv.lock income-verification-api/.python-version ./
# Frozen uses the existing lock without needing application or workspace source.
RUN uv sync --frozen --only-group test --no-editable

FROM base AS runtime

ENV PATH="/e2e/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTEST_DISABLE_PLUGIN_AUTOLOAD=1

WORKDIR /e2e
COPY --from=builder /e2e/.venv /e2e/.venv
COPY e2e_tests/test_api.py e2e_tests/conftest.py e2e_tests/e2e_test_client.py e2e_tests/pytest.ini ./e2e_tests/
RUN mkdir /results && chown 1001:1001 /results
USER 1001:1001

ENTRYPOINT ["python", "-m", "pytest", "-c", "e2e_tests/pytest.ini", "e2e_tests/test_api.py", "-p", "no:cacheprovider"]
CMD ["--junitxml=/results/e2e-results.xml"]
