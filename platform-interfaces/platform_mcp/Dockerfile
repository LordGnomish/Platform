# Hardened, non-root, read-only container image for Sovereign Platform MCP Server
# Build from repository root:
#   docker build -f platform-interfaces/platform_mcp/Dockerfile -t sovereign-platform-mcp:1.0.0 .
FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/platform-interfaces \
    PLATFORM_MCP_HOST=127.0.0.1 \
    PLATFORM_MCP_PORT=8790 \
    PLATFORM_MCP_READ_ONLY=false

WORKDIR /app

RUN pip install --no-cache-dir jsonschema==4.23.0

COPY platform-interfaces/portal_core /app/platform-interfaces/portal_core
COPY platform-interfaces/platform_mcp /app/platform-interfaces/platform_mcp

RUN addgroup --gid 65532 --system nonroot \
    && adduser --uid 65532 --gid 65532 --system --no-create-home nonroot \
    && chown -R 65532:65532 /app

USER 65532:65532

EXPOSE 8790

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD ["python3", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8790/healthz', timeout=3)"]

ENTRYPOINT ["python3", "-m", "platform_mcp"]
