# SPDX-License-Identifier: MPL-2.0
FROM dhi.io/python:3.13-dev@sha256:5e3256de9b2752db25f3432b7be761cef508fe97e70fed6184bc528100ace7ea AS builder

# One Python for every image: the -dev variant of the runtime base, with uv copied in.
COPY --from=ghcr.io/astral-sh/uv:0.13.5@sha256:32a7bb39b496babbd997b0a39a4d66c126bdaf5661b302bf6f06abda8deca6ff /uv /uvx /bin/
ENV UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy

WORKDIR /app

COPY pyproject.toml uv.lock README.md ./
COPY src/ src/

# dagster-postgres isn't imported by any project code, but the code server still
# needs it importable: launching a run means it deserializes the platform's
# DagsterInstance, which references Postgres-backed storage.
RUN uv sync --locked --no-dev --no-editable --extra ducklake --extra dlt --extra platform --extra dagster-postgres --extra openlineage \
    && mkdir -p /opt/dagster/dagster_home /app/compute_logs /var/lib/dlt

# DuckDB extensions are baked in, so no container downloads code at start.
RUN /app/.venv/bin/python -m srdp.io.extensions /opt/duckdb/extensions

COPY projects/hr/ projects/hr/

# The same packages plus pytest, for the stage parity.
FROM builder AS parity-builder
RUN uv sync --locked --no-dev --no-editable --extra ducklake --extra dlt --extra platform --extra dagster-postgres --extra openlineage --group test \
    && mkdir -p /var/lib/parity

# The runtime stage doesn't need uv.
FROM dhi.io/python:3.13@sha256:43b01c42d91a2e2ae676f974778518661c2fa97cb2b85c3fc737f75545524eb9 AS runtime

WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
COPY --from=builder /opt/duckdb/extensions /opt/duckdb/extensions
COPY --from=builder /app/projects/hr/src projects/hr/src
COPY --from=builder --chown=65532:65532 /opt/dagster/dagster_home /opt/dagster/dagster_home
# Dagster captures step output with `tail`, which the runtime image does not have.
COPY --from=builder /usr/bin/tail /usr/bin/tail
# The run launcher captures step output here, and Compose mounts the shared volume over it.
COPY --from=builder --chown=65532:65532 /app/compute_logs /app/compute_logs
# dlt keeps the pipeline state here, and Compose mounts a named volume over it.
COPY --from=builder --chown=65532:65532 /var/lib/dlt /var/lib/dlt

ENV DAGSTER_HOME=/opt/dagster/dagster_home
ENV PYTHONPATH="/app/projects/hr/src"
# The venv is on PATH so the k8s chart can exec `dagster` directly.
ENV PATH="/app/.venv/bin:${PATH}" \
    DUCKLAKE_EXTENSION_DIRECTORY=/opt/duckdb/extensions \
    ICEBERG_EXTENSION_DIRECTORY=/opt/duckdb/extensions

EXPOSE 3031

CMD ["dagster", "code-server", "start", "-h", "0.0.0.0", "-p", "3031", "-m", "etl.definitions"]

# The comparison of both lake formats, only for the service parity of docker-compose.lake-compare.yml.
FROM runtime AS parity
COPY --from=parity-builder /app/.venv /app/.venv
COPY pyproject.toml ./
COPY tests/parity/ tests/parity/
# The report of a run goes here, and Compose mounts a volume over it.
COPY --from=parity-builder --chown=65532:65532 /var/lib/parity /var/lib/parity
# A long traceback shows arguments, such as the DSN of the source with its password.
CMD ["python", "-m", "pytest", "-m", "parity", "tests/parity", "-q", "--tb=short", "-p", "no:cacheprovider"]

# A build without a target makes the last stage, which must stay the code server.
FROM runtime
