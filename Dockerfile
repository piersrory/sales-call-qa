# One image for every part of the deployed system; each Container App picks its command:
#   webhook (the default)   uvicorn on port 8000
#   worker                  uv run worker
#   MCP server              uv run mcp-server --http
FROM python:3.13-slim

# uv, pinned to the version that wrote uv.lock
COPY --from=ghcr.io/astral-sh/uv:0.11.26 /uv /bin/uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH"

# Dependencies first, in their own layer, so a code change doesn't reinstall them
# (the spaCy language model alone is 440 MB)
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

# Then the code. Installed in place (editable), so REPO_ROOT is /app as on a laptop
COPY src ./src
RUN uv sync --frozen --no-dev

# Don't run as root
RUN useradd --create-home app
USER app

EXPOSE 8000
CMD ["uvicorn", "sales_call_qa.toolkit.api:app", "--host", "0.0.0.0", "--port", "8000"]
