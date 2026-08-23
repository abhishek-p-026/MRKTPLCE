<script>
  import { Plus, Cpu } from '@lucide/svelte';
  import MCPServerGrid from './mcp/MCPServerGrid.svelte';
  import MCPServerModal from './mcp/MCPServerModal.svelte';
  import {
    OAUTH_BASE_FIELDS,
    slugify,
    shellQuote,
    splitEnvIntoSharedAndCredentials,
    applyKnownOAuthDefaults
  } from '../utils/mcpParser.js';

  export let mcps = [];
  export let token = "";
  export let onRefresh = () => {};

  let isModalOpen = false;
  let editingMcpId = null;
  let formName = "";
  let formDesc = "";
  let formTransport = "websocket";
  let formUrlOrCmd = "";
  let formStatus = "active";
  let errorMsg = "";
  let loading = false;
  let pingResults = {};

  let formAuthType = "none";
  let formHeaderName = "Authorization";
  let formHeaderPrefix = "Bearer ";
  let credFields = [];
  let formEnvVarsJson = "{}";
  let formAuthorizeUrl = "";
  let formTokenUrl = "";
  let formScope = "";
  let formOrchestrationMetadata = "{}";

  let mcpJsonInput = "";
  let mcpJsonError = "";
  let mcpJsonApplied = "";
  let lastPastedEnv = null;
  let derivedOAuthEnv = {};
  let showAdvancedAuth = false;
  let discovering = false;
  let discoverResult = null;

  function onAuthTypeChange() {
    if (lastPastedEnv) {
      applyEnvDerivation();
      return;
    }
    if (formAuthType === "oauth2_auth_code") {
      const existing = new Set(credFields.map(f => f.name));
      credFields = [...OAUTH_BASE_FIELDS.filter(f => !existing.has(f.name)), ...credFields];
      formHeaderPrefix = "Bearer ";
      formHeaderName = "Authorization";
    }
  }

  function applyEnvDerivation() {
    if (!lastPastedEnv) return;
    const { shared, creds, oauthEnv } = splitEnvIntoSharedAndCredentials(
      lastPastedEnv, { oauth: formAuthType === "oauth2_auth_code" }
    );
    formEnvVarsJson = JSON.stringify(shared, null, 2);
    credFields = creds;
    derivedOAuthEnv = oauthEnv;
  }

  function onTransportChange() {
    discoverResult = null;
  }

  function openCreateModal() {
    editingMcpId = null;
    formName = "";
    formDesc = "";
    formTransport = "websocket";
    formUrlOrCmd = "";
    formStatus = "active";
    formAuthType = "none";
    formHeaderName = "Authorization";
    formHeaderPrefix = "Bearer ";
    formAuthorizeUrl = "";
    formTokenUrl = "";
    formScope = "";
    formOrchestrationMetadata = "{}";
    credFields = [];
    formEnvVarsJson = "{}";
    mcpJsonInput = "";
    mcpJsonError = "";
    mcpJsonApplied = "";
    lastPastedEnv = null;
    derivedOAuthEnv = {};
    showAdvancedAuth = false;
    discoverResult = null;
    errorMsg = "";
    isModalOpen = true;
  }

  function openEditModal(m) {
    editingMcpId = m.id;
    formName = m.name;
    formDesc = m.description || "";
    formTransport = m.transport_type;
    formUrlOrCmd = m.server_url_or_cmd || "";
    formStatus = m.status || "active";
    formEnvVarsJson = JSON.stringify(m.env_vars || {}, null, 2);
    formOrchestrationMetadata = JSON.stringify(m.orchestration_metadata || {}, null, 2);
    
    const cfg = m.config || {};
    formAuthType = cfg.auth_scheme || "none";
    const auth = cfg.auth || {};
    formHeaderName = auth.header_name || "Authorization";
    formHeaderPrefix = auth.header_prefix ?? "Bearer ";
    formAuthorizeUrl = auth.authorize_url || "";
    formTokenUrl = auth.token_url || "";
    formScope = auth.scope || "";
    
    credFields = (cfg.credentials_fields || []).map(f => ({
      name: f.name,
      label: f.label || f.name,
      type: f.type || "text",
      secret: !!f.secret,
      env: f.env || ""
    }));
    
    derivedOAuthEnv = {};
    if (cfg.auth_scheme === "oauth2_auth_code") {
      for (const k of ["refresh_token_env", "access_token_env", "realm_id_env", "token_store_env", "keys_file_field", "tokens_file", "refresh_expires_in_field", "extra_authorize_params"]) {
        if (auth[k] !== undefined) derivedOAuthEnv[k] = auth[k];
      }
    }
    
    try {
      const reconstructed = {};
      if (m.transport_type === "stdio") {
        const cmdParts = m.server_url_or_cmd.trim().match(/(?:[^\s"']+|"[^"]*"|'[^']*')+/g) || [];
        if (cmdParts.length > 0) {
          reconstructed.command = cmdParts[0].replace(/^["']|["']$/g, "");
          reconstructed.args = cmdParts.slice(1).map(p => p.replace(/^["']|["']$/g, ""));
        } else {
          reconstructed.command = "";
          reconstructed.args = [];
        }
        
        reconstructed.env = { ...(m.env_vars || {}) };
        for (const f of (cfg.credentials_fields || [])) {
          if (f.env) {
            reconstructed.env[f.env] = `your_${f.name}_placeholder`;
          }
        }
      } else {
        reconstructed.url = m.server_url_or_cmd;
        reconstructed.type = m.transport_type;
      }
      
      if (cfg.credentials_fields && cfg.credentials_fields.length > 0) {
        reconstructed.credentials_fields = cfg.credentials_fields;
      }
      
      mcpJsonInput = JSON.stringify(reconstructed, null, 2);
      mcpJsonApplied = "Current configuration reconstructed as JSON.";
    } catch (e) {
      mcpJsonInput = "";
      mcpJsonApplied = "";
    }
    
    mcpJsonError = "";
    lastPastedEnv = null;
    showAdvancedAuth = (formAuthType !== "none");
    discoverResult = null;
    errorMsg = "";
    isModalOpen = true;
  }

  function autoApplyMcpJson() {
    if (!(mcpJsonInput || "").trim()) { mcpJsonError = ""; mcpJsonApplied = ""; return; }
    applyMcpJson({ quiet: true });
  }

  function applyMcpJson(opts = {}) {
    const quiet = opts.quiet === true;
    const fail = (msg) => { if (!quiet) mcpJsonError = msg; };
    mcpJsonError = "";
    mcpJsonApplied = "";
    const raw = (mcpJsonInput || "").trim();
    if (!raw) { fail("Paste a config first"); return; }

    let parsed;
    try { parsed = JSON.parse(raw); }
    catch (e) { fail(`Not valid JSON — ${e.message}`); return; }
    if (!parsed || typeof parsed !== "object") { fail("Expected a JSON object"); return; }

    let name = "";
    let cfg = parsed;
    const isServerCfg = (o) => o && typeof o === "object" && (o.command || o.url);
    if (parsed.mcpServers && typeof parsed.mcpServers === "object") {
      const keys = Object.keys(parsed.mcpServers);
      if (!keys.length) { fail('"mcpServers" is empty'); return; }
      name = keys[0];
      cfg = parsed.mcpServers[name];
    } else if (!isServerCfg(parsed)) {
      const key = Object.keys(parsed).find(k => isServerCfg(parsed[k]));
      if (key) { name = key; cfg = parsed[key]; }
    }

    if (!isServerCfg(cfg)) {
      fail('Could not find a server config — it needs "command" (local) or "url" (remote)');
      return;
    }

    const declaredFields = []
      .concat(Array.isArray(cfg.credentials_fields) ? cfg.credentials_fields : [])
      .concat(Array.isArray(cfg.credentialsFields) ? cfg.credentialsFields : [])
      .filter((f) => f && f.name && f.name.trim())
      .map((f) => ({
        name: f.name.trim(),
        label: f.label || f.name,
        type: f.type || "text",
        secret: !!f.secret,
        env: f.env || f.name.trim(),
      }));

    const isGmailCfg = (o) =>
      o?.command === "npx" &&
      Array.isArray(o?.args) &&
      o.args.some((a) => String(a).includes("@gongrzhe/server-gmail-autoauth-mcp"));

    const GMAIL_PATH_FIELDS = isGmailCfg(cfg)
      ? [
          {
            name: "GMAIL_OAUTH_KEYS_JSON",
            label: "Gmail OAuth keys (gcp-oauth.keys.json from Google Cloud Console)",
            type: "textarea",
            secret: true,
            env: "GMAIL_OAUTH_PATH",
            file: "/mcp-servers/gmail-mcp/{client_id}/gcp-oauth.keys.json",
          },
        ]
      : [];

    const perClientEnvNames = new Set(
      [...declaredFields, ...GMAIL_PATH_FIELDS].map((f) => f.env).filter(Boolean)
    );
    const envForClassify = {};
    if (cfg.env && typeof cfg.env === "object") {
      for (const [k, v] of Object.entries(cfg.env)) {
        if (!perClientEnvNames.has(k)) envForClassify[k] = v;
      }
    }

    const notes = [];
    if (cfg.command) {
      formTransport = "stdio";
      const args = Array.isArray(cfg.args) ? [...cfg.args] : [];
      for (const f of declaredFields) {
        if (f.env && !args.some((a) => String(a).includes("{"))) {
          args.push(`{${f.env}}`);
        }
      }
      formUrlOrCmd = [cfg.command, ...args].map(shellQuote).join(" ");
      notes.push("STDIO command");
    } else {
      const kind = String(cfg.type || cfg.transport || "").toLowerCase();
      formTransport = kind === "sse" ? "sse" : "websocket";
      formUrlOrCmd = cfg.url;
      notes.push(kind === "sse" ? "SSE endpoint" : "Streamable HTTP endpoint");
    }

    if (Object.keys(envForClassify).length) {
      lastPastedEnv = envForClassify;
      const probe = splitEnvIntoSharedAndCredentials(envForClassify, { oauth: true });
      const wantsOAuth = Boolean(
        probe.oauthEnv.refresh_token_env || probe.oauthEnv.access_token_env
      );
      formAuthType = wantsOAuth ? "oauth2_auth_code" : (probe.creds.length ? "api_key" : "none");
      applyEnvDerivation();
      const shared = Object.keys(JSON.parse(formEnvVarsJson || "{}"));
      if (shared.length) notes.push(`${shared.length} shared env var(s)`);
      if (credFields.length) notes.push(`${credFields.length} client credential(s)`);
      if (wantsOAuth) {
        const knownRes = applyKnownOAuthDefaults(envForClassify, formAuthorizeUrl, formTokenUrl, formScope);
        if (knownRes && knownRes.match) {
          formAuthorizeUrl = knownRes.authorize_url;
          formTokenUrl = knownRes.token_url;
          formScope = knownRes.scope;
          showAdvancedAuth = true;
          notes.push(`${knownRes.match.label} endpoints pre-filled`);
        }
        notes.push("OAuth-supplied token + realm");
      }
    } else {
      lastPastedEnv = null;
      derivedOAuthEnv = {};
      credFields = [];
      formAuthType = "none";
    }

    for (const f of [...declaredFields, ...GMAIL_PATH_FIELDS]) {
      if (!credFields.some((c) => c.name === f.name)) credFields.push(f);
    }
    if (declaredFields.length) notes.push(`${declaredFields.length} credential field(s) from JSON`);
    if (isGmailCfg(cfg)) {
      formAuthType = "oauth2_auth_code";
      if (!formAuthorizeUrl.trim()) formAuthorizeUrl = "https://accounts.google.com/o/oauth2/auth";
      if (!formTokenUrl.trim()) formTokenUrl = "https://oauth2.googleapis.com/token";
      if (!formScope.trim()) formScope = "https://www.googleapis.com/auth/gmail.modify";
      Object.assign(derivedOAuthEnv, {
        keys_file_field: "GMAIL_OAUTH_KEYS_JSON",
        tokens_file: "/mcp-servers/gmail-mcp/{client_id}/credentials.json",
        refresh_expires_in_field: "refresh_token_expires_in",
        extra_authorize_params: {
          access_type: "offline",
          prompt: "consent",
          include_granted_scopes: "true",
        },
      });
      const envJson = (() => { try { return JSON.parse(formEnvVarsJson || "{}"); } catch (_) { return {}; } })();
      if (!envJson.GMAIL_CREDENTIALS_PATH) {
        envJson.GMAIL_CREDENTIALS_PATH = "/mcp-servers/gmail-mcp/{client_id}/credentials.json";
      }
      formEnvVarsJson = JSON.stringify(envJson, null, 2);
      showAdvancedAuth = true;
      notes.push("Gmail: OAuth flow (paste keys) configured");
    }
    if ((declaredFields.length || GMAIL_PATH_FIELDS.length) && formAuthType !== "oauth2_auth_code") {
      formAuthType = "api_key";
      showAdvancedAuth = true;
    }

    if (!formName && name) formName = name;

    onTransportChange();
    mcpJsonApplied = `Applied ${notes.join(" + ")}. Review below, then Add Server.`;
  }

  async function handleAutoDiscover() {
    if (!formUrlOrCmd) {
      errorMsg = "Please enter an endpoint URL or command first";
      return;
    }
    discovering = true;
    errorMsg = "";
    discoverResult = null;
    try {
      const res = await fetch('/api/v1/mcps/discover', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Authorization': `Bearer ${token}`
        },
        body: JSON.stringify({
          server_url_or_cmd: formUrlOrCmd,
          transport_type: formTransport,
          env_vars: (() => { try { return JSON.parse(formEnvVarsJson || "{}"); } catch (e) { return {}; } })(),
        })
      });
      const data = await res.json();
      if (!res.ok) {
        discoverResult = { ok: false, detail: data.detail || `HTTP ${res.status}` };
        return;
      }
      discoverResult = { ok: true, tools: (data.capabilities?.tools || []).map(t => t.name) };
      if (data.orchestration_metadata && Object.keys(data.orchestration_metadata).length > 0) {
        formOrchestrationMetadata = JSON.stringify(data.orchestration_metadata, null, 2);
      }
    } catch (err) {
      discoverResult = { ok: false, detail: err.message };
    } finally {
      discovering = false;
    }
  }

  async function handleSave() {
    loading = true;
    errorMsg = "";
    try {
      if (!formName.trim()) throw new Error("Server name is required");
      const isStdio = formTransport === "stdio";
      const isPlatformInternal = formTransport === "platform_internal";
      const isOAuth = formAuthType === "oauth2_auth_code";
      const needsEndpoint = !isPlatformInternal;

      if (needsEndpoint && !formUrlOrCmd.trim()) {
        throw new Error(isStdio ? "Command is required" : "MCP endpoint URL is required");
      }

      let parsedEnv = {};
      if (isStdio && formEnvVarsJson.trim()) {
        try { parsedEnv = JSON.parse(formEnvVarsJson); } catch (e) { throw new Error("Invalid Env Vars JSON"); }
      }

      let parsedOrchestrationMetadata = {};
      if (formOrchestrationMetadata.trim()) {
        try { parsedOrchestrationMetadata = JSON.parse(formOrchestrationMetadata); } catch (e) { throw new Error("Invalid Orchestration Metadata JSON"); }
      }

      const cleanCredFields = credFields
        .filter(f => f.name && f.name.trim())
        .map(f => {
          const out = { name: f.name.trim(), label: f.label || f.name, type: f.type || "text", secret: !!f.secret };
          if (isStdio && f.env && f.env.trim()) out.env = f.env.trim();
          if (isStdio && f.file && String(f.file).trim()) out.file = String(f.file).trim();
          return out;
        });

      if (isOAuth && (!formAuthorizeUrl.trim() || !formTokenUrl.trim())) {
        throw new Error("OAuth 2.0 requires both an Authorize URL and a Token URL");
      }
      if (isOAuth) {
        const names = new Set(cleanCredFields.map(f => f.name));
        if (!derivedOAuthEnv.keys_file_field && (!names.has("client_id") || !names.has("client_secret"))) {
          throw new Error("OAuth 2.0 needs 'client_id' and 'client_secret' credential fields");
        }
      }
      if (isStdio && formAuthType !== "none") {
        const missing = cleanCredFields.filter(f => !f.env);
        if (missing.length) {
          throw new Error(
            `stdio servers pass credentials as env vars — set an "Env var" for: ${missing.map(f => f.name).join(", ")}`
          );
        }
      }

      let auth = {};
      if (formAuthType === "api_key") {
        auth = { header_name: formHeaderName || "Authorization", header_prefix: formHeaderPrefix || "" };
      } else if (isOAuth) {
        auth = {
          authorize_url: formAuthorizeUrl.trim(),
          token_url: formTokenUrl.trim(),
          header_name: formHeaderName || "Authorization",
          header_prefix: formHeaderPrefix ?? "Bearer ",
          refresh: true,
          auth_style: "http_basic",
        };
        if (formScope.trim()) auth.scope = formScope.trim();
      }
      Object.assign(auth, derivedOAuthEnv);

      const config = {
        provider: slugify(formName),
        auth_scheme: formAuthType,
        auth,
        credentials_fields: cleanCredFields,
        tools: [],
      };
      if (isOAuth && derivedOAuthEnv.realm_id_env) {
        config.realm_id_source = "callback_query";
      }

      const body = {
        name: formName,
        description: formDesc,
        transport_type: formTransport,
        server_url_or_cmd: needsEndpoint ? formUrlOrCmd : "",
        provider: config.provider || "custom",
        base_url: null,
        config,
        env_vars: isStdio ? parsedEnv : {},
        capabilities: {},
        orchestration_metadata: parsedOrchestrationMetadata,
        status: formStatus,
      };

      const url = editingMcpId ? `/api/v1/mcps/${editingMcpId}` : '/api/v1/mcps';
      const method = editingMcpId ? 'PUT' : 'POST';
      const errorLabel = editingMcpId ? "Failed to save MCP server" : "Failed to add MCP server";

      const res = await fetch(url, {
        method,
        headers: {
          'Content-Type': 'application/json',
          'Authorization': `Bearer ${token}`
        },
        body: JSON.stringify(body)
      });

      if (!res.ok) {
        const data = await res.json();
        throw new Error(data.detail || errorLabel);
      }

      isModalOpen = false;
      await onRefresh();
    } catch (err) {
      errorMsg = err.message;
    } finally {
      loading = false;
    }
  }

  async function pingMCP(mcpId) {
    pingResults[mcpId] = { status: 'pinging' };
    try {
      const res = await fetch(`/api/v1/mcps/${mcpId}/ping`, {
        method: 'POST',
        headers: { 'Authorization': `Bearer ${token}` }
      });
      const data = await res.json();
      pingResults[mcpId] = data;
    } catch (err) {
      pingResults[mcpId] = { status: 'failed', error: err.message };
    }
  }

  async function handleDelete(mcpId) {
    if (!confirm("Remove MCP Server integration?")) return;
    try {
      await fetch(`/api/v1/mcps/${mcpId}`, {
        method: 'DELETE',
        headers: { 'Authorization': `Bearer ${token}` }
      });
      await onRefresh();
    } catch (err) {
      alert("Failed to delete MCP server");
    }
  }

  function addCredField() { credFields = [...credFields, { name: "", label: "", type: "text", secret: true, env: "" }]; }
  function removeCredField(i) { credFields = credFields.filter((_, idx) => idx !== i); }
</script>

<div class="space-y-6">
  <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
    <div>
      <h2 class="text-xl font-bold text-white flex items-center gap-2">
        <Cpu class="w-6 h-6 text-purple-400" />
        Model Context Protocol (MCP) Servers
      </h2>
      <p class="text-sm text-slate-400">Register an MCP server once; each client connects with their own credentials.</p>
    </div>
    <button
      on:click={openCreateModal}
      class="inline-flex items-center gap-2 px-4 py-2.5 bg-purple-600 hover:bg-purple-500 text-white text-sm font-semibold rounded-xl shadow-lg transition-all cursor-pointer"
    >
      <Plus class="w-4 h-4" />
      Add MCP Server
    </button>
  </div>

  <MCPServerGrid
    {mcps}
    {pingResults}
    onPing={pingMCP}
    onEdit={openEditModal}
    onDelete={handleDelete}
  />
</div>

<MCPServerModal
  {isModalOpen}
  {editingMcpId}
  {errorMsg}
  {loading}
  bind:formName
  bind:formDesc
  bind:formTransport
  bind:formUrlOrCmd
  bind:formStatus
  bind:formAuthType
  bind:formHeaderName
  bind:formHeaderPrefix
  bind:formAuthorizeUrl
  bind:formTokenUrl
  bind:formScope
  bind:formOrchestrationMetadata
  bind:credFields
  bind:formEnvVarsJson
  bind:mcpJsonInput
  {mcpJsonError}
  {mcpJsonApplied}
  bind:showAdvancedAuth
  {discovering}
  {discoverResult}
  onClose={() => isModalOpen = false}
  onSave={handleSave}
  onAutoDiscover={handleAutoDiscover}
  {onTransportChange}
  {onAuthTypeChange}
  {autoApplyMcpJson}
  {applyMcpJson}
  {addCredField}
  {removeCredField}
/>
