# syntax=docker/dockerfile:1.7
# One image for the API, the MCP server and the UI; docker-compose picks the command.

FROM python:3.12-slim AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
WORKDIR /build
COPY pyproject.toml README.md ./
COPY app ./app
# Extras: azure (Azure SDKs), ui (Streamlit). Add local-rerank for the cross-encoder (+~2 GB, PyTorch).
ARG EXTRAS=azure,ui
RUN pip install ".[${EXTRAS}]"

FROM python:3.12-slim AS runtime
RUN groupadd --system --gid 10001 aegis \
 && useradd --system --uid 10001 --gid aegis --home-dir /app --shell /usr/sbin/nologin aegis
WORKDIR /app
COPY --from=build /opt/venv /opt/venv
COPY --chown=root:root app ./app
COPY --chown=root:root frontend ./frontend
COPY --chown=root:root data ./data
COPY --chown=root:root scripts ./scripts
RUN mkdir -p /var/lib/aegis && chown aegis:aegis /var/lib/aegis
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOME=/tmp \
    AEGIS_DATA_DIR=/var/lib/aegis \
    AEGIS_EVALUATION_RESULTS_DIR=/var/lib/aegis/evaluation_results
USER aegis
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status == 200 else 1)"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--no-server-header"]
