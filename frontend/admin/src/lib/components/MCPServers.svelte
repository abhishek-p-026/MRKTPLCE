<script>
  import { Plus, Cpu, Activity, Trash2, Server } from '@lucide/svelte';
  import Modal from './Modal.svelte';

  export let mcps = [];
  export let token = "";
  export let onRefresh = () => {};

  let isModalOpen = false;
  let formName = "";
  let formDesc = "";
  let formTransport = "stdio";
  let formUrlOrCmd = "";
  let formProvider = "";
  let formEnvVarsJson = '{"PATH": "/usr/bin"}';
  let formCapsJson = '{"tools": []}';
  let errorMsg = "";
  let loading = false;
  let pingResults = {};
  let unlinkState = {}; // {mcpId: {busy, done, error, message}}
  $: isWhatsAppBridge = (m) => (m.server_url_or_cmd || '').includes('whatsapp-mcp');

  // --- Structured provider-config form state (platform_internal only) ---
  let formAuthScheme = "none";
  // oauth2 auth fields
  let formAuthorizeUrl = "";
  let formTokenUrl = "";
  let formRevokeUrl = "";
  let formScope = "";
  let formRefresh = true;
  let formTokenRotates = false;
  let formAuthStyle = "http_basic";
  let formRefreshExpiresInField = "x_refresh_token_expires_in";
  let formRedirectUri = "";
  let formExtraQuery = []; // [{k, v}]
  let formExtraAuthorizeParams = []; // [{k, v}] — merged into the authorize URL
  let formRetryOn401 = true;
  // api_key auth fields
  let formHeaderName = "X-API-Key";
  let formHeaderPrefix = "";
  let formCredentialField = "";
  // credential fields
  let credFields = []; // [{name, label, type, secret}]
  // environments
  let environments = []; // [{name, base_url}]
  let defaultEnvironment = "";
  let realmIdSource = "none";
  // tools
  let tools = []; // [{name, description, method, path, query:[{k,v}], body, headers:[{k,v}], input_schema}]

  // Preset loader
  let presetNames = [];
  let selectedPreset = "";
  let loadingPresets = false;

  $: isPlatformInternal = formTransport === "platform_internal";
  $: configName = (() => {
    // best-effort display name from current form state
    return formName;
  })();

  function openCreateModal() {
    formName = "";
    formDesc = "";
    formTransport = "stdio";
    formUrlOrCmd = "";
    formProvider = "";
    formEnvVarsJson = '{}';
    formCapsJson = '{"tools": []}';
    errorMsg = "";
    resetProviderForm();
    isModalOpen = true;
  }

  function resetProviderForm() {
    formAuthScheme = "none";
    formAuthorizeUrl = "";
    formTokenUrl = "";
    formRevokeUrl = "";
    formScope = "";
    formRefresh = true;
    formTokenRotates = false;
    formAuthStyle = "http_basic";
    formRefreshExpiresInField = "x_refresh_token_expires_in";
    formRedirectUri = "";
    formExtraQuery = [];
    formExtraAuthorizeParams = [];
    formRetryOn401 = true;
    formHeaderName = "X-API-Key";
    formHeaderPrefix = "";
    formCredentialField = "";
    credFields = [];
    environments = [];
    defaultEnvironment = "";
    realmIdSource = "none";
    tools = [];
    selectedPreset = "";
  }

  async function loadPresetNames() {
    if (presetNames.length) return;
    loadingPresets = true;
    try {
      const res = await fetch('/api/v1/presets', {
        headers: { 'Authorization': `Bearer ${token}` }
      });
      if (res.ok) presetNames = await res.json();
    } catch (e) { /* ignore */ }
    finally { loadingPresets = false; }
  }

  async function applyPreset() {
    if (!selectedPreset) return;
    errorMsg = "";
    try {
      const res = await fetch(`/api/v1/presets/${encodeURIComponent(selectedPreset)}`, {
        headers: { 'Authorization': `Bearer ${token}` }
      });
      if (!res.ok) throw new Error("Could not load preset");
      const cfg = await res.json();
      configToFormState(cfg);
      // Suggest the preset name if the form name is empty.
      if (!formName && cfg.name) formName = cfg.name;
    } catch (err) {
      errorMsg = err.message;
    }
  }

  function kvToObject(rows) {
    const out = {};
    for (const r of (rows || [])) {
      if (r && r.k != null && r.k !== "" && r.v != null) out[r.k] = r.v;
    }
    return out;
  }

  function objectToKv(obj) {
    return Object.entries(obj || {}).map(([k, v]) => ({ k, v: String(v) }));
  }

  function formStateToConfig() {
    const cfg = { provider: formProvider || "" };
    if (formName) cfg.name = formName;
    cfg.auth_scheme = formAuthScheme;

    const auth = {};
    if (formAuthScheme === "oauth2_auth_code") {
      auth.authorize_url = formAuthorizeUrl;
      auth.token_url = formTokenUrl;
      if (formRevokeUrl) auth.revoke_url = formRevokeUrl;
      if (formScope) auth.scope = formScope;
      auth.refresh = formRefresh;
      auth.token_rotates = formTokenRotates;
      auth.auth_style = formAuthStyle;
      auth.refresh_expires_in_field = formRefreshExpiresInField;
      auth.retry_on_401 = formRetryOn401;
      const eq = kvToObject(formExtraQuery);
      auth.extra_query = eq;
      auth.extra_authorize_params = kvToObject(formExtraAuthorizeParams);
      if (formRedirectUri) cfg.redirect_uri = formRedirectUri;
    } else if (formAuthScheme === "api_key") {
      auth.header_name = formHeaderName;
      auth.header_prefix = formHeaderPrefix;
      if (formCredentialField) auth.credential_field = formCredentialField;
      auth.retry_on_401 = formRetryOn401;
      auth.extra_query = kvToObject(formExtraQuery);
    }
    cfg.auth = auth;

    cfg.credentials_fields = credFields.map(f => {
      const out = { name: f.name, label: f.label, type: f.type || "text", secret: !!f.secret };
      return out;
    }).filter(f => f.name);

    cfg.environments = environments.map(e => ({ name: e.name, base_url: e.base_url })).filter(e => e.name);
    if (defaultEnvironment) cfg.default_environment = defaultEnvironment;
    cfg.realm_id_source = realmIdSource;

    cfg.tools = tools.map(t => {
      const tool = {
        name: t.name,
        description: t.description || "",
      };
      try { tool.input_schema = t.input_schema ? JSON.parse(t.input_schema) : { type: "object", properties: {} }; }
      catch (e) { tool.input_schema = { type: "object", properties: {} }; }
      const http = { method: (t.method || "GET").toUpperCase(), path: t.path || "" };
      const q = kvToObject(t.query);
      if (Object.keys(q).length) http.query = q;
      if (t.body && t.body.trim()) http.body = t.body.trim();
      const h = kvToObject(t.headers);
      if (Object.keys(h).length) http.headers = h;
      tool.http = http;
      return tool;
    }).filter(t => t.name);

    return cfg;
  }

  function configToFormState(cfg) {
    formProvider = cfg.provider || "";
    formAuthScheme = cfg.auth_scheme || "none";
    const auth = cfg.auth || {};
    formAuthorizeUrl = auth.authorize_url || "";
    formTokenUrl = auth.token_url || "";
    formRevokeUrl = auth.revoke_url || "";
    formScope = auth.scope || "";
    formRefresh = auth.refresh !== false;
    formTokenRotates = !!auth.token_rotates;
    formAuthStyle = auth.auth_style || "http_basic";
    formRefreshExpiresInField = auth.refresh_expires_in_field || "x_refresh_token_expires_in";
    formRedirectUri = cfg.redirect_uri || "";
    formExtraQuery = objectToKv(auth.extra_query || {});
    formExtraAuthorizeParams = objectToKv(auth.extra_authorize_params || {});
    formRetryOn401 = auth.retry_on_401 !== false;
    formHeaderName = auth.header_name || "X-API-Key";
    formHeaderPrefix = auth.header_prefix || "";
    formCredentialField = auth.credential_field || "";

    credFields = (cfg.credentials_fields || []).map(f => ({
      name: f.name || "", label: f.label || "", type: f.type || "text", secret: !!f.secret
    }));
    environments = (cfg.environments || []).map(e => ({ name: e.name || "", base_url: e.base_url || "" }));
    defaultEnvironment = cfg.default_environment || "";
    realmIdSource = cfg.realm_id_source || "none";

    tools = (cfg.tools || []).map(t => {
      const http = t.http || {};
      return {
        name: t.name || "",
        description: t.description || "",
        method: http.method || "GET",
        path: http.path || "",
        query: objectToKv(http.query || {}),
        body: typeof http.body === "string" ? http.body : (http.body ? JSON.stringify(http.body) : ""),
        headers: objectToKv(http.headers || {}),
        input_schema: t.input_schema ? JSON.stringify(t.input_schema, null, 2) : "",
      };
    });
  }

  let discovering = false;

  async function handleAutoDiscover() {
    if (isPlatformInternal) {
      errorMsg = "Platform-internal servers expose an admin-defined catalog — no discovery needed";
      return;
    }
    if (!formUrlOrCmd) {
      errorMsg = "Please enter a Command or SSE URL first";
      return;
    }
    discovering = true;
    errorMsg = "";
    try {
      const res = await fetch('/api/v1/mcps/discover', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Authorization': `Bearer ${token}`
        },
        body: JSON.stringify({
          server_url_or_cmd: formUrlOrCmd,
          transport_type: formTransport
        })
      });
      if (!res.ok) throw new Error("Discovery failed");
      const data = await res.json();
      formCapsJson = JSON.stringify(data.capabilities, null, 2);
    } catch (err) {
      errorMsg = "Failed to auto-discover capabilities from MCP server";
    } finally {
      discovering = false;
    }
  }

  async function handleSave() {
    loading = true;
    errorMsg = "";
    try {
      let parsedEnv = {};
      let parsedCaps = {};
      try { parsedEnv = JSON.parse(formEnvVarsJson); } catch (e) { throw new Error("Invalid Env Vars JSON"); }
      try { parsedCaps = JSON.parse(formCapsJson); } catch (e) { throw new Error("Invalid Capabilities JSON"); }

      const config = isPlatformInternal ? formStateToConfig() : {};
      const toolNames = (config.tools || []).map(t => t.name);
      const body = {
        name: formName,
        description: formDesc,
        transport_type: formTransport,
        server_url_or_cmd: isPlatformInternal ? "" : formUrlOrCmd,
        provider: isPlatformInternal ? (formProvider || "custom") : "custom",
        base_url: null,
        config,
        env_vars: isPlatformInternal ? {} : parsedEnv,
        capabilities: isPlatformInternal ? { tools: toolNames } : parsedCaps,
        status: "active"
      };

      const res = await fetch('/api/v1/mcps', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Authorization': `Bearer ${token}`
        },
        body: JSON.stringify(body)
      });

      if (!res.ok) {
        const data = await res.json();
        throw new Error(data.detail || "Failed to add MCP server");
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

  async function handleUnlinkDevice(mcpId) {
    if (!confirm("Unlink WhatsApp device?\n\nSession (whatsapp.db) delete hoga aur bridge restart hoga — naya QR dikhega. Phone pe bhi Linked Devices se remove ho jayega.")) return;
    unlinkState = { ...unlinkState, [mcpId]: { busy: true, done: false, error: '', message: '' } };
    try {
      const res = await fetch(`/api/v1/mcps/${mcpId}/unlink-device`, {
        method: 'POST',
        headers: { 'Authorization': `Bearer ${token}` }
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Unlink failed');
      unlinkState = { ...unlinkState, [mcpId]: { busy: false, done: true, error: '', message: data.message } };
    } catch (err) {
      unlinkState = { ...unlinkState, [mcpId]: { busy: false, done: false, error: err.message, message: '' } };
    }
  }

  // --- small array helpers ---
  function addCredField() { credFields = [...credFields, { name: "", label: "", type: "text", secret: false }]; }
  function removeCredField(i) { credFields = credFields.filter((_, idx) => idx !== i); }
  function addEnv() { environments = [...environments, { name: "", base_url: "" }]; }
  function removeEnv(i) { environments = environments.filter((_, idx) => idx !== i); }
  function addTool() { tools = [...tools, { name: "", description: "", method: "GET", path: "", query: [], body: "", headers: [], input_schema: "" }]; }
  function removeTool(i) { tools = tools.filter((_, idx) => idx !== i); }
  function addKv(arr) { arr.push({ k: "", v: "" }); }
  function removeKv(arr, i) { arr.splice(i, 1); }
</script>

<div class="space-y-6">
  <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
    <div>
      <h2 class="text-xl font-bold text-white flex items-center gap-2">
        <Cpu class="w-6 h-6 text-purple-400" />
        Model Context Protocol (MCP) Integrations
      </h2>
      <p class="text-sm text-slate-400">Connect any third-party provider or STDIO/SSE MCP server. Nothing is hardcoded — every platform-internal provider is defined by its config.</p>
    </div>
    <button
      on:click={openCreateModal}
      class="inline-flex items-center gap-2 px-4 py-2.5 bg-purple-600 hover:bg-purple-500 text-white text-sm font-semibold rounded-xl shadow-lg transition-all"
    >
      <Plus class="w-4 h-4" />
      Connect MCP Server
    </button>
  </div>

  <!-- MCP List Cards -->
  <div class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-5">
    {#each mcps as m}
      <div class="bg-slate-900/70 border border-slate-800 hover:border-slate-700 rounded-2xl p-5 flex flex-col justify-between space-y-4 shadow-xl">
        <div>
          <div class="flex items-start justify-between gap-2">
            <div>
              <span class="px-2 py-0.5 text-[10px] font-semibold text-purple-400 bg-purple-500/10 border border-purple-500/20 rounded uppercase">
                {m.transport_type}
              </span>
              {#if m.provider && m.provider !== 'custom'}
                <span class="ml-1 px-2 py-0.5 text-[10px] font-semibold text-emerald-400 bg-emerald-500/10 border border-emerald-500/20 rounded uppercase">
                  {m.provider}
                </span>
              {/if}
              <h3 class="mt-2 text-base font-bold text-white">{m.name}</h3>
            </div>
            <span class="text-xs px-2 py-1 bg-emerald-500/10 text-emerald-400 border border-emerald-500/20 rounded font-medium">
              {m.status}
            </span>
          </div>

          <p class="mt-3 text-xs text-slate-300">
            {m.description}
          </p>

          {#if m.transport_type === 'platform_internal'}
            <div class="mt-3 p-2 bg-slate-950 rounded-lg border border-slate-800 font-mono text-[11px] text-emerald-300 truncate">
              Platform-Internal{#if m.config?.name} · {m.config.name}{/if}
            </div>
          {:else}
            <div class="mt-3 p-2 bg-slate-950 rounded-lg border border-slate-800 font-mono text-[11px] text-purple-300 truncate">
              {m.server_url_or_cmd}
            </div>
          {/if}

          {#if m.capabilities && m.capabilities.tools}
            <div class="mt-3">
              <span class="text-[11px] font-semibold text-slate-400 uppercase tracking-wider">Tools:</span>
              <span class="ml-1 text-[11px] text-slate-300">
                {(m.capabilities.tools || []).length} offered
              </span>
            </div>
          {/if}
        </div>

        <div class="flex items-center justify-between pt-3 border-t border-slate-800 text-xs">
          <button
            on:click={() => pingMCP(m.id)}
            class="px-3 py-1.5 bg-purple-600/20 hover:bg-purple-600 text-purple-300 hover:text-white rounded-lg transition-colors flex items-center gap-1.5 font-semibold"
          >
            <Activity class="w-3.5 h-3.5" /> Ping
          </button>

          {#if pingResults[m.id]}
            <span class="text-xs text-emerald-400 font-mono">
              {pingResults[m.id].latency_ms}ms
            </span>
          {/if}

          {#if isWhatsAppBridge(m)}
            {#if unlinkState[m.id]?.busy}
              <span class="text-xs text-amber-400 animate-pulse">Unlinking…</span>
            {:else}
              <button
                on:click={() => handleUnlinkDevice(m.id)}
                class="px-3 py-1.5 bg-rose-600/20 hover:bg-rose-600 text-rose-300 hover:text-white rounded-lg transition-colors font-semibold"
                title="Delete whatsapp.db session + restart bridge → naya QR"
              >
                Unlink Device
              </button>
            {/if}
          {/if}

          <button
            on:click={() => handleDelete(m.id)}
            class="p-1.5 text-slate-400 hover:text-rose-400 hover:bg-slate-800 rounded-lg transition-colors"
          >
            <Trash2 class="w-4 h-4" />
          </button>
        </div>

        {#if unlinkState[m.id]?.message}
          <div class="text-[11px] text-emerald-400 bg-emerald-500/10 border border-emerald-500/20 rounded-lg p-2 leading-relaxed">
            {unlinkState[m.id].message}
          </div>
        {/if}
        {#if unlinkState[m.id]?.error}
          <div class="text-[11px] text-rose-400 bg-rose-500/10 border border-rose-500/20 rounded-lg p-2 leading-relaxed">
            {unlinkState[m.id].error}
          </div>
        {/if}
      </div>
    {/each}
  </div>
</div>

<!-- Add MCP Modal -->
<Modal isOpen={isModalOpen} title="Connect Model Context Protocol (MCP) Server" onClose={() => isModalOpen = false}>
  {#if errorMsg}
    <div class="p-3 bg-rose-500/10 border border-rose-500/30 rounded-xl text-rose-400 text-sm">
      {errorMsg}
    </div>
  {/if}

  <div class="space-y-4">
    <div>
      <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">MCP Server Name</label>
      <input
        type="text"
        bind:value={formName}
        placeholder="e.g. QuickBooks Online"
        class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-sm text-white focus:outline-none focus:border-purple-500"
      />
    </div>

    <div>
      <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Description</label>
      <textarea
        bind:value={formDesc}
        rows="2"
        placeholder="What capabilities does this provider expose?"
        class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-sm text-white focus:outline-none focus:border-purple-500"
      ></textarea>
    </div>

    <div class="grid grid-cols-2 gap-4">
      <div>
        <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Transport Protocol</label>
        <select
          bind:value={formTransport}
          class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-sm text-white focus:outline-none focus:border-purple-500"
        >
          <option value="stdio">STDIO (Process Execution)</option>
          <option value="sse">SSE (Server-Sent Events HTTP)</option>
          <option value="websocket">WebSocket / Streamable HTTP</option>
          <option value="platform_internal">Platform-Internal (Direct API)</option>
        </select>
      </div>

      {#if !isPlatformInternal}
        <div>
          <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Command or SSE URL</label>
          <div class="flex gap-2">
            <input
              type="text"
              bind:value={formUrlOrCmd}
              placeholder="e.g. npx -y @my-org/mcp-server or http://..."
              class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-sm text-white focus:outline-none focus:border-purple-500 font-mono"
            />
            <button
              type="button"
              on:click={handleAutoDiscover}
              disabled={discovering}
              class="px-3 py-2 bg-purple-600 hover:bg-purple-500 text-white text-xs font-semibold rounded-xl shrink-0 transition-colors flex items-center gap-1 disabled:opacity-50"
              title="Auto-discover tools and capabilities"
            >
              {discovering ? '...' : '🔍 Discover'}
            </button>
          </div>
        </div>
      {/if}
    </div>

    {#if isPlatformInternal}
      <!-- Preset loader -->
      <div class="p-3 bg-slate-950/60 border border-slate-800 rounded-xl">
        <div class="flex items-end gap-2">
          <div class="flex-1">
            <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Load Preset (optional)</label>
            <select
              bind:value={selectedPreset}
              on:change={loadPresetNames}
              class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-sm text-white focus:outline-none focus:border-purple-500"
            >
              <option value="">— Select a preset —</option>
              {#each presetNames as p}
                <option value={p}>{p}</option>
              {/each}
            </select>
          </div>
          <button
            type="button"
            on:click={applyPreset}
            disabled={!selectedPreset}
            class="px-4 py-2.5 bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-white text-sm font-semibold rounded-xl transition-colors"
          >
            Load
          </button>
        </div>
        <p class="mt-2 text-[11px] text-slate-500">Loading a preset fills the form below with a known-good provider config; you can edit anything before saving.</p>
      </div>

      <!-- Provider + auth scheme -->
      <div class="grid grid-cols-2 gap-4">
        <div>
          <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Provider (free text)</label>
          <input
            type="text"
            bind:value={formProvider}
            placeholder="e.g. quickbooks, stripe, my-api"
            class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-sm text-white focus:outline-none focus:border-purple-500 font-mono"
          />
        </div>
        <div>
          <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Auth Scheme</label>
          <select
            bind:value={formAuthScheme}
            class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-sm text-white focus:outline-none focus:border-purple-500"
          >
            <option value="none">None</option>
            <option value="api_key">API Key (header)</option>
            <option value="oauth2_auth_code">OAuth2 Authorization Code</option>
          </select>
        </div>
      </div>

      <!-- OAuth2 auth fields -->
      {#if formAuthScheme === 'oauth2_auth_code'}
        <div class="p-3 bg-slate-950/40 border border-slate-800 rounded-xl space-y-3">
          <div class="text-xs font-semibold text-slate-300 uppercase tracking-wider">OAuth2 Settings</div>
          <div class="grid grid-cols-2 gap-3">
            <input type="text" bind:value={formAuthorizeUrl} placeholder="Authorize URL" class="col-span-2 bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white font-mono focus:outline-none focus:border-purple-500" />
            <input type="text" bind:value={formTokenUrl} placeholder="Token URL" class="col-span-2 bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white font-mono focus:outline-none focus:border-purple-500" />
            <input type="text" bind:value={formRevokeUrl} placeholder="Revoke URL (optional)" class="col-span-2 bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white font-mono focus:outline-none focus:border-purple-500" />
            <input type="text" bind:value={formScope} placeholder="Scope" class="bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white font-mono focus:outline-none focus:border-purple-500" />
            <input type="text" bind:value={formRefreshExpiresInField} placeholder="refresh_expires_in_field" class="bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white font-mono focus:outline-none focus:border-purple-500" />
            <input type="text" bind:value={formRedirectUri} placeholder="Redirect URI (optional override)" class="col-span-2 bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white font-mono focus:outline-none focus:border-purple-500" />
          </div>
          <div class="grid grid-cols-3 gap-3 text-xs text-slate-300">
            <label class="flex items-center gap-2"><input type="checkbox" bind:checked={formRefresh} /> refresh</label>
            <label class="flex items-center gap-2"><input type="checkbox" bind:checked={formTokenRotates} /> token_rotates</label>
            <label class="flex items-center gap-2"><input type="checkbox" bind:checked={formRetryOn401} /> retry_on_401</label>
          </div>
          <div>
            <label class="block text-[11px] text-slate-400 mb-1">Auth Style</label>
            <select bind:value={formAuthStyle} class="bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white focus:outline-none focus:border-purple-500">
              <option value="http_basic">HTTP Basic (client_id:secret)</option>
              <option value="body">Body (form fields)</option>
            </select>
          </div>
          <div>
            <div class="flex items-center justify-between mb-1">
              <span class="text-[11px] text-slate-400">Extra authorize params</span>
              <button type="button" on:click={() => addKv(formExtraAuthorizeParams)} class="text-[10px] px-1.5 py-0.5 bg-slate-700 hover:bg-slate-600 text-slate-200 rounded">+ add</button>
            </div>
            <p class="text-[10px] text-slate-500 mb-1">Merged into the authorize URL (e.g. Google's access_type / prompt).</p>
            {#each formExtraAuthorizeParams as aprow, api_i}
              <div class="flex gap-1 mb-1">
                <input type="text" bind:value={aprow.k} placeholder="key" class="flex-1 bg-slate-950 border border-slate-800 rounded px-2 py-1 text-[11px] text-white font-mono" />
                <input type="text" bind:value={aprow.v} placeholder="value" class="flex-1 bg-slate-950 border border-slate-800 rounded px-2 py-1 text-[11px] text-white font-mono" />
                <button type="button" on:click={() => removeKv(formExtraAuthorizeParams, api_i)} class="px-1.5 text-rose-400 hover:bg-slate-800 rounded">✕</button>
              </div>
            {/each}
          </div>
        </div>
      {:else if formAuthScheme === 'api_key'}
        <div class="p-3 bg-slate-950/40 border border-slate-800 rounded-xl space-y-3">
          <div class="text-xs font-semibold text-slate-300 uppercase tracking-wider">API Key Settings</div>
          <div class="grid grid-cols-3 gap-3">
            <input type="text" bind:value={formHeaderName} placeholder="Header name" class="bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white font-mono focus:outline-none focus:border-purple-500" />
            <input type="text" bind:value={formHeaderPrefix} placeholder="Prefix (e.g. Bearer)" class="bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white font-mono focus:outline-none focus:border-purple-500" />
            <input type="text" bind:value={formCredentialField} placeholder="Cred field (default first secret)" class="bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white font-mono focus:outline-none focus:border-purple-500" />
          </div>
          <label class="flex items-center gap-2 text-xs text-slate-300"><input type="checkbox" bind:checked={formRetryOn401} /> retry_on_401</label>
        </div>
      {/if}

      <!-- Extra query params (shared by oauth2 + api_key) -->
      {#if formAuthScheme !== 'none'}
        <div class="p-3 bg-slate-950/40 border border-slate-800 rounded-xl">
          <div class="flex items-center justify-between mb-2">
            <span class="text-xs font-semibold text-slate-300 uppercase tracking-wider">Extra Query Params (every call)</span>
            <button type="button" on:click={() => addKv(formExtraQuery)} class="text-xs px-2 py-1 bg-purple-600/30 hover:bg-purple-600 text-purple-200 rounded">+ Add</button>
          </div>
          {#each formExtraQuery as row, i}
            <div class="flex gap-2 mb-1.5">
              <input type="text" bind:value={row.k} placeholder="key" class="flex-1 bg-slate-950 border border-slate-800 rounded-lg px-2 py-1 text-xs text-white font-mono" />
              <input type="text" bind:value={row.v} placeholder="value" class="flex-1 bg-slate-950 border border-slate-800 rounded-lg px-2 py-1 text-xs text-white font-mono" />
              <button type="button" on:click={() => removeKv(formExtraQuery, i)} class="px-2 text-rose-400 hover:bg-slate-800 rounded">✕</button>
            </div>
          {/each}
        </div>
      {/if}

      <!-- Credential fields -->
      <div class="p-3 bg-slate-950/40 border border-slate-800 rounded-xl">
        <div class="flex items-center justify-between mb-2">
          <span class="text-xs font-semibold text-slate-300 uppercase tracking-wider">Credential Fields (client supplies at connect)</span>
          <button type="button" on:click={addCredField} class="text-xs px-2 py-1 bg-purple-600/30 hover:bg-purple-600 text-purple-200 rounded">+ Add field</button>
        </div>
        <p class="text-[11px] text-slate-500 mb-2">Secrets are Fernet-encrypted at rest; the admin never sees client-supplied secret values.</p>
        {#each credFields as cf, i}
          <div class="grid grid-cols-12 gap-2 mb-1.5">
            <input type="text" bind:value={cf.name} placeholder="name" class="col-span-3 bg-slate-950 border border-slate-800 rounded-lg px-2 py-1 text-xs text-white font-mono" />
            <input type="text" bind:value={cf.label} placeholder="label" class="col-span-4 bg-slate-950 border border-slate-800 rounded-lg px-2 py-1 text-xs text-white" />
            <select bind:value={cf.type} class="col-span-3 bg-slate-950 border border-slate-800 rounded-lg px-2 py-1 text-xs text-white">
              <option value="text">text</option>
              <option value="password">password</option>
              <option value="select">select</option>
            </select>
            <label class="col-span-1 flex items-center justify-center gap-1 text-[10px] text-slate-300" title="secret">
              <input type="checkbox" bind:checked={cf.secret} /> secret
            </label>
            <button type="button" on:click={() => removeCredField(i)} class="col-span-1 px-2 text-rose-400 hover:bg-slate-800 rounded">✕</button>
          </div>
        {/each}
      </div>

      <!-- Environments + realm_id source -->
      <div class="p-3 bg-slate-950/40 border border-slate-800 rounded-xl">
        <div class="flex items-center justify-between mb-2">
          <span class="text-xs font-semibold text-slate-300 uppercase tracking-wider">Environments (base URL templates)</span>
          <button type="button" on:click={addEnv} class="text-xs px-2 py-1 bg-purple-600/30 hover:bg-purple-600 text-purple-200 rounded">+ Add env</button>
        </div>
        <p class="text-[11px] text-slate-500 mb-2">Use <code class="text-emerald-300">{`{realm_id}`}</code> in base_url to substitute the connection's realm.</p>
        {#each environments as env, i}
          <div class="flex gap-2 mb-1.5">
            <input type="text" bind:value={env.name} placeholder="name (e.g. sandbox)" class="w-1/3 bg-slate-950 border border-slate-800 rounded-lg px-2 py-1 text-xs text-white font-mono" />
            <input type="text" bind:value={env.base_url} placeholder="base_url template" class="flex-1 bg-slate-950 border border-slate-800 rounded-lg px-2 py-1 text-xs text-white font-mono" />
            <button type="button" on:click={() => removeEnv(i)} class="px-2 text-rose-400 hover:bg-slate-800 rounded">✕</button>
          </div>
        {/each}
        <div class="grid grid-cols-2 gap-3 mt-2">
          <div>
            <label class="block text-[11px] text-slate-400 mb-1">Default environment</label>
            <input type="text" bind:value={defaultEnvironment} placeholder="sandbox" class="w-full bg-slate-950 border border-slate-800 rounded-lg px-2 py-1 text-xs text-white font-mono" />
          </div>
          <div>
            <label class="block text-[11px] text-slate-400 mb-1">realm_id source</label>
            <select bind:value={realmIdSource} class="w-full bg-slate-950 border border-slate-800 rounded-lg px-2 py-1 text-xs text-white">
              <option value="none">none</option>
              <option value="callback_query">callback_query (OAuth callback)</option>
              <option value="credentials_field">credentials_field (specify below)</option>
            </select>
          </div>
        </div>
      </div>

      <!-- Tools -->
      <div class="p-3 bg-slate-950/40 border border-slate-800 rounded-xl">
        <div class="flex items-center justify-between mb-2">
          <span class="text-xs font-semibold text-slate-300 uppercase tracking-wider">Tools (HTTP request templates)</span>
          <button type="button" on:click={addTool} class="text-xs px-2 py-1 bg-purple-600/30 hover:bg-purple-600 text-purple-200 rounded">+ Add tool</button>
        </div>
        <p class="text-[11px] text-slate-500 mb-2">Use <code class="text-emerald-300">{`{arg_name}`}</code> / <code class="text-emerald-300">{`{realm_id}`}</code> in path, query, body, headers.</p>
        {#each tools as t, i}
          <div class="mb-3 p-2 bg-slate-900/60 border border-slate-800 rounded-lg space-y-2">
            <div class="flex gap-2">
              <input type="text" bind:value={t.name} placeholder="tool name" class="flex-1 bg-slate-950 border border-slate-800 rounded px-2 py-1 text-xs text-white font-mono" />
              <select bind:value={t.method} class="bg-slate-950 border border-slate-800 rounded px-2 py-1 text-xs text-white">
                <option value="GET">GET</option>
                <option value="POST">POST</option>
                <option value="PUT">PUT</option>
                <option value="PATCH">PATCH</option>
                <option value="DELETE">DELETE</option>
              </select>
              <button type="button" on:click={() => removeTool(i)} class="px-2 text-rose-400 hover:bg-slate-800 rounded">✕</button>
            </div>
            <input type="text" bind:value={t.description} placeholder="description" class="w-full bg-slate-950 border border-slate-800 rounded px-2 py-1 text-xs text-white" />
            <input type="text" bind:value={t.path} placeholder="path (e.g. /customer/{customer_id})" class="w-full bg-slate-950 border border-slate-800 rounded px-2 py-1 text-xs text-white font-mono" />
            <!-- query rows -->
            <div>
              <div class="flex items-center justify-between mb-1">
                <span class="text-[10px] text-slate-400 uppercase">query</span>
                <button type="button" on:click={() => addKv(t.query)} class="text-[10px] px-1.5 py-0.5 bg-slate-700 hover:bg-slate-600 text-slate-200 rounded">+ add</button>
              </div>
              {#each t.query as qrow, qi}
                <div class="flex gap-1 mb-1">
                  <input type="text" bind:value={qrow.k} placeholder="key" class="flex-1 bg-slate-950 border border-slate-800 rounded px-2 py-1 text-[11px] text-white font-mono" />
                  <input type="text" bind:value={qrow.v} placeholder="value (template)" class="flex-1 bg-slate-950 border border-slate-800 rounded px-2 py-1 text-[11px] text-white font-mono" />
                  <button type="button" on:click={() => removeKv(t.query, qi)} class="px-1.5 text-rose-400 hover:bg-slate-800 rounded">✕</button>
                </div>
              {/each}
            </div>
            <!-- body -->
            <input type="text" bind:value={t.body} placeholder="body (template string, e.g. {body})" class="w-full bg-slate-950 border border-slate-800 rounded px-2 py-1 text-xs text-white font-mono" />
            <!-- headers rows -->
            <div>
              <div class="flex items-center justify-between mb-1">
                <span class="text-[10px] text-slate-400 uppercase">headers</span>
                <button type="button" on:click={() => addKv(t.headers)} class="text-[10px] px-1.5 py-0.5 bg-slate-700 hover:bg-slate-600 text-slate-200 rounded">+ add</button>
              </div>
              {#each t.headers as hrow, hi}
                <div class="flex gap-1 mb-1">
                  <input type="text" bind:value={hrow.k} placeholder="header" class="flex-1 bg-slate-950 border border-slate-800 rounded px-2 py-1 text-[11px] text-white font-mono" />
                  <input type="text" bind:value={hrow.v} placeholder="value (template)" class="flex-1 bg-slate-950 border border-slate-800 rounded px-2 py-1 text-[11px] text-white font-mono" />
                  <button type="button" on:click={() => removeKv(t.headers, hi)} class="px-1.5 text-rose-400 hover:bg-slate-800 rounded">✕</button>
                </div>
              {/each}
            </div>
            <!-- input schema -->
            <textarea bind:value={t.input_schema} rows="2" placeholder='input_schema JSON (optional)' class="w-full bg-slate-950 border border-slate-800 rounded px-2 py-1 text-[11px] text-emerald-300 font-mono"></textarea>
          </div>
        {/each}
      </div>
    {:else}
      <div>
        <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Environment Variables (JSON)</label>
        <textarea
          bind:value={formEnvVarsJson}
          rows="2"
          class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-xs font-mono text-purple-300 focus:outline-none focus:border-purple-500"
        ></textarea>
      </div>
      <div>
        <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Offered Capabilities (JSON)</label>
        <textarea
          bind:value={formCapsJson}
          rows="2"
          class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-xs font-mono text-emerald-300 focus:outline-none focus:border-purple-500"
        ></textarea>
      </div>
    {/if}
  </div>

  <div class="flex justify-end gap-3 pt-4 border-t border-slate-800">
    <button
      on:click={() => isModalOpen = false}
      class="px-4 py-2 bg-slate-800 text-slate-300 text-sm font-semibold rounded-xl"
    >
      Cancel
    </button>
    <button
      on:click={handleSave}
      disabled={loading}
      class="px-5 py-2 bg-purple-600 hover:bg-purple-500 text-white text-sm font-semibold rounded-xl shadow-lg disabled:opacity-50"
    >
      {loading ? "Connecting..." : "Connect Server"}
    </button>
  </div>
</Modal>