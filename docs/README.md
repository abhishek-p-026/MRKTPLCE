# MRKTPLCE Documentation

Welcome to the official documentation directory for the MRKTPLCE platform.

## Documentation Index

1. **[01_system_architecture.md](file:///home/AbhishekPrajapati/Desktop/MRKTPLCE/docs/01_system_architecture.md)**
   - High-level platform architecture & technology stack.
   - 6 microservices table and roles.
   - Database split (`agent_admin.db` control plane vs. `agent_client.db` data plane).
   - Data models & Fernet security encryption architecture.
   - MCP transport execution modes (`stdio`, `sse`, `platform_internal`).

2. **[02_api_reference.md](file:///home/AbhishekPrajapati/Desktop/MRKTPLCE/docs/02_api_reference.md)**
   - Admin Backend API specification (`http://localhost:8000`).
   - Client Gateway API specification (`http://localhost:8001`).
   - Request and response JSON formats, HTTP headers, authentication methods.
   - Async NLP chat task submission and status polling routes.

3. **[03_mcp_integration_guide.md](file:///home/AbhishekPrajapati/Desktop/MRKTPLCE/docs/03_mcp_integration_guide.md)**
   - Step-by-step guide for registering MCP servers without hardcoding.
   - Full `MCPServer.config` JSON schema documentation.
   - Complete JSON examples for OAuth2 providers (QuickBooks), API key providers, and stdio MCP servers.
   - OAuth token authorization flow & token refresh behavior on 401.

4. **[04_client_access_guide.md](file:///home/AbhishekPrajapati/Desktop/MRKTPLCE/docs/04_client_access_guide.md)**
   - Creating client credentials (`ClientCredential`) and API keys (`mrktplc_ck_...`).
   - Multi-tenant client isolation & per-client MCP access controls (`ClientMCPAccess`).
   - How client apps interact with the async `/api/v1/client/chat` gateway.
   - Code examples in Python (`httpx`) and JavaScript (`fetch`).
   - Linking WhatsApp accounts via the Go bridge QR code endpoint.
