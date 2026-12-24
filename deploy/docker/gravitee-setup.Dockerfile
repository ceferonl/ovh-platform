# SPDX-License-Identifier: MPL-2.0
# Build from the repo root: docker build -f deploy/docker/gravitee-setup.Dockerfile .
FROM dhi.io/python:3.13-dev@sha256:5e3256de9b2752db25f3432b7be761cef508fe97e70fed6184bc528100ace7ea AS builder

COPY --from=ghcr.io/astral-sh/uv:0.13.5@sha256:32a7bb39b496babbd997b0a39a4d66c126bdaf5661b302bf6f06abda8deca6ff /uv /uvx /bin/
ENV UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy

WORKDIR /app

COPY pyproject.toml uv.lock README.md ./
COPY src/ src/
RUN uv sync --locked --no-dev --no-editable --extra ducklake --extra api

COPY projects/hr/src/api/ api/
COPY projects/hr/src/etl/__init__.py projects/hr/src/etl/rules.py projects/hr/src/etl/ods.py etl/

# The OpenAPI document of the router. The settings are synthetic, only let the app load and are not in the document.
RUN mkdir /out \
    && OEAPI_ISSUER=https://auth.example.test \
       OEAPI_PROJECT_ID=project-1 \
       OEAPI_JWKS_URL=https://auth.example.test/oauth/v2/keys \
       ODS_PG_USER=ods_reader \
       ODS_PG_PASSWORD=synthetic \
       /app/.venv/bin/python -c "import json; from api.app import app; json.dump(app.openapi(), open('/out/openapi.json', 'w'))"

# The script needs the standard library only, so no virtual environment moves to the runtime stage.
FROM dhi.io/python:3.13@sha256:43b01c42d91a2e2ae676f974778518661c2fa97cb2b85c3fc737f75545524eb9

COPY --from=builder /out/openapi.json /opt/gravitee-setup/openapi.json
COPY scripts/gravitee_setup.py /opt/gravitee-setup/gravitee_setup.py

ENTRYPOINT ["python3", "/opt/gravitee-setup/gravitee_setup.py"]
