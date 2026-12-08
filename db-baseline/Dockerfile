# python:3.14.10-slim-trixie
ARG PYTHON_IMAGE=python@sha256:f57c4c23b985d95deea5bc5249e2f9c8a512b4cc9d5d3fd31900cbd2f5f0a604
# ghcr.io/astral-sh/uv:0.13.6
ARG UV_IMAGE=ghcr.io/astral-sh/uv@sha256:af22a52f5eafef3d78e551599d405c02df61919d18028f0cea8eda93bc9986d0

FROM ${PYTHON_IMAGE} AS base

RUN apt-get update \
  && apt-get install -y --no-install-recommends --only-upgrade \
    libssl3t64=3.5.10-1~deb13u1 \
    libzstd1=1.5.7+dfsg-1+deb13u1 \
    login.defs=1:4.17.4-2+deb13u1 \
    openssl-provider-legacy=3.5.10-1~deb13u1 \
    openssl=3.5.10-1~deb13u1 \
    passwd=1:4.17.4-2+deb13u1 \
  && rm -rf /var/lib/apt/lists/*

FROM ${UV_IMAGE} AS uv

FROM base AS builder

COPY --from=uv /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0

WORKDIR /app

COPY pyproject.toml uv.lock .python-version ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-install-project

COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable

FROM base AS runtime

WORKDIR /app

RUN addgroup --system --gid 1001 app \
    && adduser \
        --system \
        --uid 1001 \
        --ingroup app \
        --home /home/app \
        app

# COPY --from=builder --chown=root:root /app/.venv /app/.venv
COPY --from=builder /app/.venv /app/.venv

ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

USER 1001:1001

ENTRYPOINT ["db-baseline"]
