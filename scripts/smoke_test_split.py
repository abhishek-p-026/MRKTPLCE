"""End-to-end smoke test for the two-engine DB split. Runs on the host against
the live docker stack (localhost:8000 admin, :8001 client).

Reads the client API key from backend/agent_admin.db WITHOUT printing it, then:
  1. Admin login (exercises agent_admin.db: users).
  2. Client gateway /client/mcps on :8001 (exercises agent_admin.db: MCPServer
     via `db` + agent_client.db: ClientMCPAccess via `client_db`).
  3. Admin gateway /client/mcps on :8000 (same two engines, admin app).
  4. Client chat on :8001 (exercises both planes via nlp_chat dual-session).
"""
import json
import sqlite3
import urllib.request

ADMIN_DB = "backend/agent_admin.db"


def get_client_key():
    c = sqlite3.connect(ADMIN_DB)
    row = c.execute("SELECT api_key_raw FROM client_credentials ORDER BY id LIMIT 1").fetchone()
    c.close()
    if not row:
        raise SystemExit("no client credential in agent_admin.db")
    return row[0]  # never printed


def http(method, url, headers=None, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()
    except Exception as e:  # noqa: BLE001
        return -1, str(e)


def main():
    print("== 1. admin login (control plane: users) ==")
    st, body = http("POST", "http://localhost:8000/api/v1/auth/login",
                    body={"email": "admin@mrktplc.com", "password": "Admin@123456"})
    print(f"  status={st}")
    ok = st == 200 and "access_token" in body
    print(f"  token returned: {ok}")
    assert ok, f"admin login failed: {body}"

    key = get_client_key()
    hdr = {"X-Client-Key": key}

    print("\n== 2. client gateway /client/mcps on :8001 (two engines) ==")
    st, body = http("GET", "http://localhost:8001/api/v1/client/mcps", headers=hdr)
    print(f"  status={st}")
    if st == 200:
        mcps = json.loads(body)
        print(f"  mcps listed: {len(mcps)} (names: {[m.get('name') for m in mcps]})")
    else:
        print(f"  body: {body[:300]}")
    assert st == 200, f"client gateway :8001 failed: {body}"

    print("\n== 3. admin gateway /client/mcps on :8000 (two engines, admin app) ==")
    st, body = http("GET", "http://localhost:8000/api/v1/client/mcps", headers=hdr)
    print(f"  status={st}")
    if st == 200:
        mcps = json.loads(body)
        print(f"  mcps listed: {len(mcps)}")
    else:
        print(f"  body: {body[:300]}")
    assert st == 200, f"admin gateway :8000 failed: {body}"

    print("\n== 4. client chat on :8001 (nlp_chat dual-session) ==")
    st, body = http("POST", "http://localhost:8001/api/v1/client/chat",
                    headers=hdr, body={"message": "hello"})
    print(f"  status={st}")
    if st == 200:
        print(f"  task_id returned: {'task_id' in body}")
    else:
        print(f"  body: {body[:300]}")
    assert st == 200, f"chat failed: {body}"

    print("\nSMOKE TEST PASSED")


if __name__ == "__main__":
    main()