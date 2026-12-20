FROM python:3.13-slim@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534 AS checks
WORKDIR /app
COPY --chmod=644 runner.py checks.py probe.py ./
RUN python -c 'from ctypes import CDLL; CDLL("libseccomp.so.2")'
USER 10001:10001
ENTRYPOINT ["python", "-B", "runner.py", "checks"]

FROM python:3.14-slim@sha256:f184ac0582d6fbb935f7398493e0e2dc0a378afb0ee0ce9fe9cf42529e419f76 AS deps
WORKDIR /opt/hermes
COPY build-ca.crt /tmp/
RUN if [ -s /tmp/build-ca.crt ]; then cat /tmp/build-ca.crt >> /etc/ssl/certs/ca-certificates.crt; fi && \
    pip install --no-cache-dir uv==0.13.9
COPY hermes/ ./
RUN uv sync --locked --no-dev --no-cache --system-certs

FROM python:3.14-slim@sha256:f184ac0582d6fbb935f7398493e0e2dc0a378afb0ee0ce9fe9cf42529e419f76 AS agent
COPY --from=deps /opt/hermes/ /opt/hermes/
WORKDIR /app
COPY --chmod=644 runner.py assistant.py ./
ENV HOME=/tmp HERMES_HOME=/tmp/hermes
USER 10001:10001
ENTRYPOINT ["/opt/hermes/.venv/bin/python", "-B", "runner.py", "agent"]
