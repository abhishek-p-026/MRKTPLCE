FROM ghcr.io/astral-sh/uv:latest AS uv
FROM python:3.12-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    curl \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Copy uv binary
COPY --from=uv /uv /uvx /bin/

# Node.js runtime — enables stdio MCP servers written in Node/TypeScript to be
# spawned by the MCP runtime (e.g. `npx -y @intuit/quickbooks-mcp-server`).
# The client backend runs discover/call, so it must be able to launch the server.
COPY --from=node:20-bookworm-slim /usr/local/bin/node /usr/local/bin/node
COPY --from=node:20-bookworm-slim /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx

# Copy dependency files
COPY pyproject.toml uv.lock ./

# Install python dependencies
RUN uv sync --frozen || uv sync

# Copy application source code
COPY backend /app/backend

WORKDIR /app/backend/client

EXPOSE 8001

CMD ["uv", "run", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8001"]
