# python:3.14.11-slim-trixie
ARG PYTHON_IMAGE=python@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0
# ghcr.io/astral-sh/uv:0.13.17
ARG UV_IMAGE=ghcr.io/astral-sh/uv@sha256:8378047194bd6f361220fb1a9af9cebb3f348ae967f2c7d5997d47fc3dd64fe9

FROM ${PYTHON_IMAGE} AS base

# RUN apt-get update \
#   && apt-get install -y --no-install-recommends --only-upgrade \
#   && rm -rf /var/lib/apt/lists/*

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

COPY --from=builder /app/.venv /app/.venv

ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

USER 1001:1001

ENTRYPOINT ["db-baseline"]
