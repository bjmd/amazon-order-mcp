FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    MCP_TRANSPORT=streamable-http \
    MCP_HOST=0.0.0.0 \
    MCP_PORT=8000

RUN useradd --create-home --uid 1000 app

WORKDIR /app
COPY pyproject.toml README.md amazon_order_mcp.py ./
RUN pip install --no-cache-dir ".[browser]" && chown app:app /app

# Headless Chromium for Amazon's JavaScript login challenges. The server only
# ever launches it headless, so the smaller headless shell is enough.
# Playwright's bundled Node needs libatomic from 1.64, which the slim image lacks.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 \
    && playwright install --with-deps --only-shell chromium \
    && rm -rf /var/lib/apt/lists/*

# amazon-orders keeps its cookie jar here; mount a volume to stay logged in
# across restarts.
RUN mkdir -p /home/app/.config/amazonorders && chown -R app:app /home/app/.config
VOLUME /home/app/.config/amazonorders

USER app
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen(f\"http://127.0.0.1:{os.environ['MCP_PORT']}/health\", timeout=3)"]

CMD ["amazon-order-mcp"]
