# SPDX-License-Identifier: MPL-2.0
FROM dhi.io/python:3.13-dev@sha256:5e3256de9b2752db25f3432b7be761cef508fe97e70fed6184bc528100ace7ea AS builder
COPY --from=ghcr.io/astral-sh/uv:0.13.5@sha256:32a7bb39b496babbd997b0a39a4d66c126bdaf5661b302bf6f06abda8deca6ff /uv /bin/
ENV UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy
RUN uv venv /opt/venv && uv pip install --python /opt/venv/bin/python "psycopg[binary]==3.3.10"

FROM dhi.io/python:3.13@sha256:43b01c42d91a2e2ae676f974778518661c2fa97cb2b85c3fc737f75545524eb9
COPY --from=builder /opt/venv /opt/venv
COPY receiver.py /app/receiver.py
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1
ENTRYPOINT ["/opt/venv/bin/python", "/app/receiver.py"]
