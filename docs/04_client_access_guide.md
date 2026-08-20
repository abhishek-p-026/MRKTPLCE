# Client Access & Integration Guide

## Overview

This guide explains how external client applications, mobile apps, frontend portals, and AI agents integrate with the MRKTPLCE platform using client credentials, API key authentication, access controls, and the natural language agent gateway.

---

## 1. Generating Client Credentials

Before connecting to the Client Gateway API (`http://localhost:8001`), an administrator must generate a `ClientCredential` API key for your application.

### Via Admin UI (`http://localhost:5173`)
1. Log into the Admin Dashboard.
2. Navigate to **Client Credentials**.
3. Click **Create New Key**.
4. Enter the **Client Name** (e.g. `Mobile App Backend`) and select permitted scopes.
5. Copy the generated raw API key (e.g., `mrktplc_ck_a1b2c3d4e5f67890a1b2c3d4e5f67890`).

> [!IMPORTANT]
> The raw API key is displayed **only once** upon creation. Store it securely in your client app's environment variables or secrets manager.

---

## 2. Authenticating Requests

All Client Gateway requests (`:8001`) must include the client API key in HTTP headers:

```http
X-API-Key: mrktplc_ck_a1b2c3d4e5f67890a1b2c3d4e5f67890
```

*Alternatively, Bearer authentication is supported:*
```http
Authorization: Bearer mrktplc_ck_a1b2c3d4e5f67890a1b2c3d4e5f67890
```

---

## 3. Managing Client MCP Access Controls

Each client credential can independently enable or disable MCP server integrations without affecting other clients.

```mermaid
graph TD
    CC["Client Credential (mrktplc_ck_...)"]
    
    subgraph Client Access Layer
        CA1["QuickBooks MCP (Enabled: true)"]
        CA2["Gmail MCP (Enabled: false)"]
        CA3["Notion MCP (Enabled: true)"]
    end

    CC --> CA1
    CC --> CA2
    CC --> CA3
```

### Checking Available Integrations
To list all integrations and their connection status for your client credential:

```bash
curl -X GET "http://localhost:8001/api/v1/client/mcps" \
  -H "X-API-Key: mrktplc_ck_a1b2c3d4e5f67890a1b2c3d4e5f67890"
```

### Enabling / Disabling an MCP Integration
To disable an integration for your client credential:

```bash
curl -X POST "http://localhost:8001/api/v1/client/mcps/1/access" \
  -H "X-API-Key: mrktplc_ck_a1b2c3d4e5f67890a1b2c3d4e5f67890" \
  -H "Content-Type: application/json" \
  -d '{"enabled": false}'
```

---

## 4. Consuming the Async AI Agent Gateway (`/api/v1/client/chat`)

The primary entrypoint for running AI agent workflows is the async chat endpoint.

### Step-by-Step Workflow

```mermaid
sequenceDiagram
    autonumber
    actor ClientApp as Client App
    participant Gateway as Client Gateway (:8001)
    participant TaskQueue as Async Task Queue
    participant LLM as OpenAI / Gemini LLM
    participant MCP as Provider Execution Engine

    ClientApp->>Gateway: POST /api/v1/client/chat (Prompt)
    Gateway->>TaskQueue: Enqueue task & return task_id
    Gateway-->>ClientApp: 202 Accepted (task_id: "task_123", status: "pending")

    loop Poll task status
        ClientApp->>Gateway: GET /api/v1/client/chat/task_123
        alt Task running
            Gateway-->>ClientApp: 200 OK (status: "processing")
        else Task finished
            TaskQueue->>LLM: Formulate tool calls
            LLM->>MCP: Execute provider tool (QuickBooks / Gmail)
            MCP-->>LLM: Return tool response
            LLM-->>TaskQueue: Final text response
            Gateway-->>ClientApp: 200 OK (status: "completed", response: "...")
        end
    end
```

### Code Example: Python (`httpx`)

```python
import time
import httpx

API_KEY = "mrktplc_ck_a1b2c3d4e5f67890a1b2c3d4e5f67890"
BASE_URL = "http://localhost:8001/api/v1/client"

headers = {
    "X-API-Key": API_KEY,
    "Content-Type": "application/json"
}

# 1. Submit Chat Task
payload = {
    "message": "Summarize my unpaid QuickBooks invoices from this month.",
    "conversation_id": "session-402"
}

with httpx.Client(base_url=BASE_URL, headers=headers) as client:
    res = client.post("/chat", json=payload)
    data = res.json()
    task_id = data["task_id"]
    print(f"Task submitted: {task_id}")

    # 2. Poll for Completion
    while True:
        poll_res = client.get(f"/chat/{task_id}")
        poll_data = poll_res.json()
        status = poll_data.get("status")

        if status == "completed":
            print("\nResponse from Agent:")
            print(poll_data["response"])
            break
        elif status == "failed":
            print(f"Task failed: {poll_data.get('error')}")
            break
        
        time.sleep(1.0)
```

### Code Example: JavaScript (`fetch`)

```javascript
const API_KEY = 'mrktplc_ck_a1b2c3d4e5f67890a1b2c3d4e5f67890';
const BASE_URL = 'http://localhost:8001/api/v1/client';

async function runAgentTask(prompt) {
  // 1. Submit chat request
  const submitRes = await fetch(`${BASE_URL}/chat`, {
    method: 'POST',
    headers: {
      'X-API-Key': API_KEY,
      'Content-Type': 'application/json'
    },
    body: JSON.stringify({ message: prompt })
  });
  
  const { task_id } = await submitRes.json();
  console.log(`Task created: ${task_id}`);

  // 2. Poll status until complete
  while (true) {
    const pollRes = await fetch(`${BASE_URL}/chat/${task_id}`, {
      headers: { 'X-API-Key': API_KEY }
    });
    const task = await pollRes.json();

    if (task.status === 'completed') {
      console.log('Result:', task.response);
      return task.response;
    } else if (task.status === 'failed') {
      throw new Error(`Task failed: ${task.error}`);
    }

    await new Promise(r => setTimeout(r, 1000));
  }
}
```

---

## 5. Connecting WhatsApp Session

To connect WhatsApp for a client credential:
1. Call `GET http://localhost:8001/api/v1/client/mcps/{mcp_id}/whatsapp/qr` with `X-API-Key`.
2. Display the returned QR code image in your application interface.
3. Have the end-user scan the QR code using WhatsApp on their mobile device (Linked Devices).
4. Once paired, the WhatsApp bridge persists session data and allows the AI agent to send and receive WhatsApp messages on behalf of the client.
