# MCP Integration & Provider Configuration Guide

## Overview

The Model Context Protocol (MCP) in MRKTPLCE allows language models to dynamically discover tools, read resources, and execute functions against remote systems or local processes.

MRKTPLCE supports **dynamic MCP server registration**: servers are registered into the database without needing custom Python handlers or server code modifications.

---

## Step-by-Step MCP Server Registration

```mermaid
sequenceDiagram
    autonumber
    actor Admin as Admin Operator
    participant AdminUI as Admin Frontend (:5173)
    participant AdminAPI as Admin Backend (:8000)
    participant DB as agent_admin.db

    Admin->>AdminUI: Open Tool Registry / MCP Servers
    AdminUI->>AdminAPI: POST /api/v1/mcps/ (or load-preset)
    AdminAPI->>DB: Store MCPServer record
    AdminAPI-->>AdminUI: 201 Created (MCP Registered)
```

### Step 1: Choose Transport Type

1. **`stdio`**: Local command line process.
   - Example: `npx -y @modelcontextprotocol/server-memory`
2. **`sse`**: HTTP Server-Sent Events endpoint.
   - Example: `http://localhost:8080/sse`
3. **`platform_internal`**: Generic, config-driven REST API execution engine.
   - Example: QuickBooks, Gmail, Notion, custom API Key services.

### Step 2: Define Capabilities & Tools JSON

In the `capabilities` field, specify tools and their parameter schemas following JSON Schema standards:

```json
{
  "tools": [
    {
      "name": "get_customer",
      "description": "Fetch customer details by Customer ID",
      "input_schema": {
        "type": "object",
        "properties": {
          "customer_id": { "type": "string", "description": "QuickBooks Customer ID" }
        },
        "required": ["customer_id"]
      }
    }
  ]
}
```

---

## Provider Configuration (`MCPServer.config`) JSON Schema

For `platform_internal` MCP servers, all REST endpoints, authentication rules, header injections, and base URLs are driven by the `MCPServer.config` JSON object.

### Schema Structure

| Field Name | Type | Description |
| :--- | :--- | :--- |
| `provider` | string | Unique identifier slug for the provider (e.g. `quickbooks`, `gmail`, `api_key_example`). |
| `name` | string | Display name of the integration. |
| `auth_scheme` | string | `oauth2_auth_code` \| `api_key` \| `none` |
| `auth` | object | Authentication parameters (OAuth endpoints, scopes, API key header names). |
| `credentials_fields` | array | Form fields required from the user/client when connecting. |
| `environments` | array | Supported environments (`sandbox`, `production`) and base URLs. |
| `tools` | array | Array of tool specs mapped to HTTP methods (`GET`, `POST`, `PUT`, `DELETE`). |

---

## Concrete `MCPServer.config` JSON Examples

### 1. OAuth2 Provider Example (QuickBooks Online)

```json
{
  "provider": "quickbooks",
  "name": "QuickBooks Online",
  "auth_scheme": "oauth2_auth_code",
  "auth": {
    "client_id_field": "client_id",
    "client_secret_field": "client_secret",
    "authorize_url": "https://appcenter.intuit.com/connect/oauth2",
    "token_url": "https://oauth.platform.intuit.com/oauth2/v1/tokens/bearer",
    "scopes": ["com.intuit.quickbooks.accounting"],
    "retry_on_401": true
  },
  "credentials_fields": [
    { "name": "client_id", "label": "Client ID", "type": "text", "secret": false },
    { "name": "client_secret", "label": "Client Secret", "type": "password", "secret": true },
    { "name": "redirect_uri", "label": "Redirect URI", "type": "text", "secret": false }
  ],
  "environments": [
    { "name": "sandbox", "base_url": "https://sandbox-quickbooks.api.intuit.com/v3/company" },
    { "name": "production", "base_url": "https://quickbooks.api.intuit.com/v3/company" }
  ],
  "default_environment": "sandbox",
  "realm_id_source": "query_or_body",
  "tools": [
    {
      "name": "get_company_info",
      "description": "Get company profile and configuration details.",
      "input_schema": {
        "type": "object",
        "properties": {
          "company_id": { "type": "string" }
        },
        "required": ["company_id"]
      },
      "http": {
        "method": "GET",
        "path": "/{company_id}/companyinfo/{company_id}"
      }
    }
  ]
}
```

### 2. API Key Provider Example

```json
{
  "provider": "api_key_example",
  "name": "Custom REST API (API Key)",
  "auth_scheme": "api_key",
  "auth": {
    "header_name": "X-API-Key",
    "header_prefix": "Bearer ",
    "credential_field": "api_key",
    "retry_on_401": false
  },
  "credentials_fields": [
    { "name": "api_key", "label": "API Key", "type": "password", "secret": true }
  ],
  "environments": [
    { "name": "production", "base_url": "https://api.example.com/v1" }
  ],
  "default_environment": "production",
  "realm_id_source": "none",
  "tools": [
    {
      "name": "get_resource",
      "description": "Fetch resource by ID",
      "input_schema": {
        "type": "object",
        "properties": {
          "resource_id": { "type": "string" }
        },
        "required": ["resource_id"]
      },
      "http": {
        "method": "GET",
        "path": "/resources/{resource_id}"
      }
    }
  ]
}
```

---

## OAuth2 Connection Flow & Token Lifecycle

```mermaid
sequenceDiagram
    autonumber
    actor Client as Client User
    participant ClientPortal as Client Frontend (:5174)
    participant ClientBackend as Client Gateway (:8001)
    participant ProviderOAuth as Intuit / Google / Notion OAuth
    participant DB as agent_client.db (Data Plane)

    Client->>ClientPortal: Click "Connect QuickBooks"
    ClientPortal->>ClientBackend: GET /api/v1/providers/oauth/quickbooks/authorize
    ClientBackend-->>ClientPortal: Return authorize_url
    ClientPortal->>ProviderOAuth: Redirect user to authorize_url
    Client->>ProviderOAuth: Approve permissions
    ProviderOAuth-->>ClientBackend: Redirect to GET /callback?code=...
    ClientBackend->>ProviderOAuth: POST token_url (Exchange code for tokens)
    ProviderOAuth-->>ClientBackend: Access Token + Refresh Token
    ClientBackend->>DB: Encrypt (Fernet) & save ProviderConnection row
    ClientBackend-->>ClientPortal: Redirect back with success state
```

### Automatic Token Refresh on 401
1. When a client executes a tool via [provider_executor.py](file:///home/AbhishekPrajapati/Desktop/MRKTPLCE/backend/admin/app/services/provider_executor.py), the gateway attaches the decrypted access token.
2. If the provider REST API returns `HTTP 401 Unauthorized`, `provider_executor` raises `TokenExpiredError`.
3. The gateway catches `TokenExpiredError`, automatically invokes `provider_auth.refresh_oauth2_token()`, updates the encrypted token in `agent_client.db`, and transparently retries the request.
