FROM python:3.12-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    curl \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Install uv for fast Python package installation
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

# Node.js runtime — enables stdio MCP servers written in Node/TypeScript to be
# spawned by the MCP runtime (e.g. `npx -y @intuit/quickbooks-mcp-server`).
# Copied from the official node image so the admin can register ANY node-based
# stdio MCP server dynamically at runtime; nothing provider-specific is baked in.
COPY --from=node:20-bookworm-slim /usr/local/bin/node /usr/local/bin/node
COPY --from=node:20-bookworm-slim /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx

# Copy dependency definition files
COPY pyproject.toml uv.lock ./

# Install dependencies using uv
RUN uv sync --frozen || uv sync

# Copy application backend code
COPY backend/admin /app/backend/admin

WORKDIR /app/backend/admin

EXPOSE 8000

ENV PYTHONUNBUFFERED=1
# Defaults match docker-compose; compose overrides these at runtime. Absolute
# paths so they resolve regardless of WORKDIR.
ENV DATABASE_URL="sqlite+aiosqlite:////app/backend/agent_admin.db"
ENV DATABASE_URL_CLIENT="sqlite+aiosqlite:////app/backend/agent_client.db"

CMD ["uv", "run", "python", "run.py"]
