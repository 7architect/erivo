FROM node:24-alpine AS frontend
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json frontend/
RUN --mount=type=secret,id=ca,target=/run/secrets/ca \
    cd frontend && if [ -f /run/secrets/ca ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/ca; fi && npm ci --no-audit --no-fund
COPY frontend frontend
RUN cd frontend && ERIVO_FRONTEND_DIST=dist npm run build

FROM python:3.13-slim AS build
RUN --mount=type=secret,id=ca,target=/run/secrets/ca \
    if [ -f /run/secrets/ca ]; then export PIP_CERT=/run/secrets/ca; fi && pip install --no-cache-dir uv==0.13.9
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
COPY pyproject.toml uv.lock ./
RUN --mount=type=secret,id=ca,target=/run/secrets/ca \
    if [ -f /run/secrets/ca ]; then export SSL_CERT_FILE=/run/secrets/ca; fi && uv sync --locked --no-dev --no-install-project

FROM python:3.13-slim AS runtime
RUN groupadd -g 10001 app && useradd -u 10001 -g app -m app && mkdir -p /data /app && chown app:app /data /app
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY --chown=app:app erivo erivo
COPY --chown=app:app deploy/autofix/*.yaml deploy/autofix/
COPY --chown=app:app migrations migrations
COPY --chown=app:app scripts scripts
COPY --from=frontend /src/frontend/dist /app/erivo/static
COPY --chown=app:app alembic.ini pyproject.toml ./
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 FILE_STORAGE_PATH=/data
ENV LITE_DATA_DIR=/data
USER app
EXPOSE 8000
CMD ["python", "-m", "erivo", "run"]
