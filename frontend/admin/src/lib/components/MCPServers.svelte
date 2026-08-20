<script>
  import { Plus, Cpu, Activity, Trash2, Server, ShieldCheck } from '@lucide/svelte';
  import Modal from './Modal.svelte';

  export let mcps = [];
  export let token = "";
  export let onRefresh = () => {};

  let isModalOpen = false;
  let formName = "";
  let formDesc = "";
  let formTransport = "websocket";
  let formUrlOrCmd = "";
  let formStatus = "active";
  let errorMsg = "";
  let loading = false;
  let pingResults = {};
  let unlinkState = {}; // {mcpId: {busy, done, error, message}}
  $: isWhatsAppBridge = (m) => (m.server_url_or_cmd || '').includes('whatsapp-mcp');
  $: hasCredentials = (m) => Array.isArray(m.config?.credentials_fields) && m.config.credentials_fields.length > 0;

  // --- Simple form state ---
  let formAuthType = "none"; // 'none' | 'api_key' | 'oauth2_auth_code'
  let formHeaderName = "Authorization";
  let formHeaderPrefix = "Bearer ";
  let credFields = []; // [{name, label, type, secret, env}] — what the client fills in to connect
  let formEnvVarsJson = "{}"; // stdio only: admin-shared process env vars
  // OAuth 2.0 (authorization code) settings
  let formAuthorizeUrl = "";
  let formTokenUrl = "";
  let formScope = "";

  // --- Preset state (platform_internal REST providers: QuickBooks, Gmail, …) ---
  let presetNames = [];
  let selectedPreset = "";
  let loadedPresetConfig = null; // full preset JSON, saved verbatim when present

  $: isStdio = formTransport === "stdio";
  $: isPlatformInternal = formTransport === "platform_internal";
  $: isOAuth = formAuthType === "oauth2_auth_code";
  $: needsEndpoint = !isPlatformInternal;

  // OAuth2 needs the client's own app credentials to run the code exchange
  // (provider_auth reads client_id/client_secret by exactly these names).
  const OAUTH_BASE_FIELDS = [
    { name: "client_id", label: "Client ID", type: "text", secret: false },
    { name: "client_secret", label: "Client Secret", type: "password", secret: true },
  ];

  function onAuthTypeChange() {
    if (lastPastedEnv) {
      // Which env vars are client-typed vs OAuth-supplied depends on the scheme,
      // so re-derive rather than leaving a stale split behind.
      applyEnvDerivation();
      return;
    }
    if (formAuthType === "oauth2_auth_code") {
      // Seed the required OAuth app fields (keep anything the admin already added).
      const existing = new Set(credFields.map(f => f.name));
      credFields = [...OAUTH_BASE_FIELDS.filter(f => !existing.has(f.name)), ...credFields];
      formHeaderPrefix = "Bearer ";
      formHeaderName = "Authorization";
    }
  }

  // Re-run the env split for the currently selected auth scheme.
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

  function slugify(s) {
    return (s || "").trim().toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/(^-|-$)/g, "") || "custom";
  }

  function openCreateModal() {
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
    credFields = [];
    formEnvVarsJson = "{}";
    selectedPreset = "";
    loadedPresetConfig = null;
    mcpJsonInput = "";
    mcpJsonError = "";
    mcpJsonApplied = "";
    lastPastedEnv = null;
    derivedOAuthEnv = {};
    showAdvancedAuth = false;
    discoverResult = null;
    errorMsg = "";
    isModalOpen = true;
    loadPresetNames();
  }

  async function loadPresetNames() {
    if (presetNames.length) return;
    try {
      const res = await fetch('/api/v1/presets', { headers: { 'Authorization': `Bearer ${token}` } });
      if (res.ok) presetNames = await res.json();
    } catch (e) { /* presets are optional — ignore */ }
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
      // A preset carries a complete, known-good provider contract (auth URLs,
      // environments, HTTP tool templates). Keep it verbatim rather than
      // round-tripping it through the simplified fields, which would lose the
      // parts this form does not model.
      loadedPresetConfig = cfg;
      formTransport = "platform_internal";
      if (!formName) formName = cfg.name || selectedPreset;
      if (!formDesc) formDesc = `${cfg.name || selectedPreset} integration`;
      formAuthType = cfg.auth_scheme || "none";
      credFields = (cfg.credentials_fields || []).map(f => ({
        name: f.name || "", label: f.label || f.name, type: f.type || "text", secret: !!f.secret, env: f.env || ""
      }));
    } catch (err) {
      errorMsg = err.message;
    }
  }

  // --- "Paste MCP config JSON" ------------------------------------------
  // Every MCP server documents itself with the same JSON block, so accepting
  // it verbatim means an admin can add any server by copy-paste instead of
  // hand-translating it into these fields.
  let mcpJsonInput = "";
  let mcpJsonError = "";
  let mcpJsonApplied = "";
  let lastPastedEnv = null;      // raw env block, re-split when the scheme changes
  let derivedOAuthEnv = {};      // config.auth.<key> -> env var the platform fills
  // The credential schema is derived from the pasted config; this only reveals
  // the manual editors for the rare server whose README doesn't spell it out.
  let showAdvancedAuth = false;

  function shellQuote(s) {
    const str = String(s);
    return /^[A-Za-z0-9_\/.:=@,+-]+$/.test(str) ? str : `'${str.replace(/'/g, `'\\''`)}'`;
  }

  // A README's env block already documents what the server needs, and marks
  // per-user values with placeholders ("your_client_id") while leaving real
  // defaults in place ("sandbox"). That's enough to work out which vars each
  // client must supply and which are shared — so the admin never has to
  // declare a credential schema by hand.
  const PLACEHOLDER_RE = /^(your[_ -]|<.+>$|\.\.\.$|x{3,}$|change[_ -]?me|replace[_ -]?me|placeholder|enter[_ -]|insert[_ -]|todo)/i;
  const SECRET_KEY_RE = /(SECRET|TOKEN|PASSWORD|PASSWD|APIKEY|API_KEY|_KEY$|CREDENTIAL|PRIVATE)/i;
  const PER_CLIENT_KEY_RE = /(CLIENT_ID|ACCOUNT|REALM|TENANT|ORG_ID|WORKSPACE|USER_?ID|EMAIL)/i;

  function looksLikePlaceholder(v) {
    if (typeof v !== "string") return false;
    const s = v.trim();
    return !s || PLACEHOLDER_RE.test(s);
  }

  function humanizeEnvKey(key, prefix) {
    const bare = prefix && key.startsWith(prefix) ? key.slice(prefix.length) : key;
    return bare.split("_").filter(Boolean)
      .map(w => (w.length <= 2 ? w.toUpperCase() : w[0].toUpperCase() + w.slice(1).toLowerCase()))
      .join(" ");
  }

  // Longest leading "PROVIDER_" segment shared by every key, so labels read
  // "Client ID" rather than "QUICKBOOKS Client ID".
  function commonEnvPrefix(keys) {
    if (keys.length < 2) return "";
    const first = keys[0].split("_");
    let n = 0;
    while (n < first.length - 1 && keys.every(k => k.split("_")[n] === first[n])) n++;
    return n ? first.slice(0, n).join("_") + "_" : "";
  }

  // Values a client cannot possibly type, because they only exist after the
  // provider's OAuth flow has run: the refresh/access token it issues, and the
  // tenant id it returns on the callback. Registering an app gets you a client
  // id and secret and nothing else.
  const OAUTH_OUTPUT_RE = {
    refresh_token_env: /REFRESH_TOKEN/i,
    access_token_env: /ACCESS_TOKEN/i,
    realm_id_env: /(REALM|TENANT|COMPANY)_?ID/i,
  };
  const TOKEN_STORE_RE = /TOKEN_STORE|TOKEN_PATH|CREDENTIALS_FILE/i;

  function classifyOAuthEnv(key) {
    for (const [configKey, re] of Object.entries(OAUTH_OUTPUT_RE)) {
      if (re.test(key)) return configKey;
    }
    return null;
  }

  function splitEnvIntoSharedAndCredentials(env, { oauth = false } = {}) {
    const keys = Object.keys(env);
    const prefix = commonEnvPrefix(keys);
    const shared = {};
    const creds = [];
    const oauthEnv = {};   // config.auth.<key> -> env var name
    for (const key of keys) {
      const value = env[key];
      const isSecret = SECRET_KEY_RE.test(key);

      // Where the server persists its own rotated tokens — platform-managed,
      // never something a client supplies.
      if (TOKEN_STORE_RE.test(key)) {
        oauthEnv.token_store_env = key;
        shared[key] = value;
        continue;
      }

      // Under OAuth the platform obtains these and injects them; asking the
      // client for them would mean sending them off to run a CLI auth script.
      const oauthSlot = oauth ? classifyOAuthEnv(key) : null;
      if (oauthSlot) {
        oauthEnv[oauthSlot] = key;
        continue;
      }

      const perClient = looksLikePlaceholder(value) || isSecret || PER_CLIENT_KEY_RE.test(key);
      if (!perClient) {
        shared[key] = value;
        continue;
      }
      const bare = prefix && key.startsWith(prefix) ? key.slice(prefix.length) : key;
      creds.push({
        name: bare.toLowerCase(),
        label: humanizeEnvKey(key, prefix),
        type: isSecret ? "password" : "text",
        secret: isSecret,
        env: key,
      });
    }
    return { shared, creds, oauthEnv };
  }

  // Applied automatically as soon as the pasted text parses, so the config
  // can't silently sit there unapplied while the form still looks empty.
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

    // Accept all three shapes people copy: the full {"mcpServers": {...}}
    // wrapper, a bare {"name": {...}} entry, or just the config itself.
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

    const notes = [];
    if (cfg.command) {
      formTransport = "stdio";
      const args = Array.isArray(cfg.args) ? cfg.args : [];
      // The backend splits this back apart with shlex, so quote anything that
      // would not survive the round trip.
      formUrlOrCmd = [cfg.command, ...args].map(shellQuote).join(" ");
      notes.push("STDIO command");
    } else {
      const kind = String(cfg.type || cfg.transport || "").toLowerCase();
      formTransport = kind === "sse" ? "sse" : "websocket";
      formUrlOrCmd = cfg.url;
      notes.push(kind === "sse" ? "SSE endpoint" : "Streamable HTTP endpoint");
    }

    if (cfg.env && typeof cfg.env === "object" && Object.keys(cfg.env).length) {
      lastPastedEnv = cfg.env;
      // A README that lists a refresh token / realm id is describing a server
      // whose credentials come out of an OAuth flow — the client can't type
      // those, so the platform must run the flow and inject the results.
      const probe = splitEnvIntoSharedAndCredentials(cfg.env, { oauth: true });
      const wantsOAuth = Boolean(
        probe.oauthEnv.refresh_token_env || probe.oauthEnv.access_token_env
      );
      formAuthType = wantsOAuth ? "oauth2_auth_code" : (probe.creds.length ? "api_key" : "none");
      applyEnvDerivation();
      const shared = Object.keys(JSON.parse(formEnvVarsJson || "{}"));
      if (shared.length) notes.push(`${shared.length} shared env var(s)`);
      if (credFields.length) notes.push(`${credFields.length} client credential(s)`);
      if (wantsOAuth) notes.push("OAuth-supplied token + realm");
    } else {
      lastPastedEnv = null;
      derivedOAuthEnv = {};
      credFields = [];
      formAuthType = "none";
    }
    if (!formName && name) formName = name;

    onTransportChange();
    mcpJsonApplied = `Applied ${notes.join(" + ")}. Review below, then Add Server.`;
  }

  function clearPreset() {
    loadedPresetConfig = null;
    selectedPreset = "";
    credFields = [];
    formAuthType = "none";
    formTransport = "websocket";
  }

  let discovering = false;
  let discoverResult = null; // {ok, tools?, detail?}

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
        // Show what the server actually said (bad command, npm 404, missing
        // credential, …) instead of a generic "discovery failed".
        discoverResult = { ok: false, detail: data.detail || `HTTP ${res.status}` };
        return;
      }
      discoverResult = { ok: true, tools: (data.capabilities?.tools || []).map(t => t.name) };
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
      if (needsEndpoint && !formUrlOrCmd.trim()) {
        throw new Error(isStdio ? "Command is required" : "MCP endpoint URL is required");
      }

      let parsedEnv = {};
      if (isStdio && formEnvVarsJson.trim()) {
        try { parsedEnv = JSON.parse(formEnvVarsJson); } catch (e) { throw new Error("Invalid Env Vars JSON"); }
      }

      const cleanCredFields = credFields
        .filter(f => f.name && f.name.trim())
        .map(f => {
          const out = { name: f.name.trim(), label: f.label || f.name, type: f.type || "text", secret: !!f.secret };
          // stdio servers receive credentials as process env vars, not headers.
          if (isStdio && f.env && f.env.trim()) out.env = f.env.trim();
          return out;
        });

      let config;
      if (loadedPresetConfig) {
        // Preset carries its own complete contract — save it verbatim.
        config = { ...loadedPresetConfig };
      } else {
        if (isOAuth && (!formAuthorizeUrl.trim() || !formTokenUrl.trim())) {
          throw new Error("OAuth 2.0 requires both an Authorize URL and a Token URL");
        }
        if (isOAuth) {
          const names = new Set(cleanCredFields.map(f => f.name));
          if (!names.has("client_id") || !names.has("client_secret")) {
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
        // Env vars the platform fills from the OAuth result (refresh token,
        // realm id) and the path the server rotates its own tokens into.
        Object.assign(auth, derivedOAuthEnv);

        config = {
          provider: slugify(formName),
          auth_scheme: formAuthType,
          auth,
          credentials_fields: cleanCredFields,
          tools: [],
        };
        // The tenant id arrives as a query param on the OAuth callback, which is
        // the only way to learn it — the client never sees it.
        if (isOAuth && derivedOAuthEnv.realm_id_env) {
          config.realm_id_source = "callback_query";
        }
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
        status: formStatus,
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

  // --- credential field row helpers ---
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
      class="inline-flex items-center gap-2 px-4 py-2.5 bg-purple-600 hover:bg-purple-500 text-white text-sm font-semibold rounded-xl shadow-lg transition-all"
    >
      <Plus class="w-4 h-4" />
      Add MCP Server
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
                {m.transport_type === 'websocket' ? 'streamable http' : m.transport_type}
              </span>
              {#if hasCredentials(m)}
                <span class="ml-1 inline-flex items-center gap-1 px-2 py-0.5 text-[10px] font-semibold text-blue-400 bg-blue-500/10 border border-blue-500/20 rounded uppercase">
                  <ShieldCheck class="w-3 h-3" /> per-client credential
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

          <div class="mt-3 p-2 bg-slate-950 rounded-lg border border-slate-800 font-mono text-[11px] text-purple-300 truncate">
            {m.server_url_or_cmd}
          </div>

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
<Modal isOpen={isModalOpen} title="Add MCP Server" onClose={() => isModalOpen = false}>
  {#if errorMsg}
    <div class="p-3 bg-rose-500/10 border border-rose-500/30 rounded-xl text-rose-400 text-sm">
      {errorMsg}
    </div>
  {/if}

  <div class="space-y-4">
    <!-- Preset loader: known-good REST providers (QuickBooks, Gmail, Notion, …) -->
    <div class="p-3 bg-emerald-500/5 border border-emerald-500/20 rounded-xl">
      <label class="block text-xs font-semibold text-emerald-400 uppercase tracking-wider mb-1">
        Start from a preset (optional)
      </label>
      <div class="flex items-end gap-2">
        <select
          bind:value={selectedPreset}
          class="flex-1 bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-sm text-white focus:outline-none focus:border-emerald-500"
        >
          <option value="">— Build it manually —</option>
          {#each presetNames as p}
            <option value={p}>{p}</option>
          {/each}
        </select>
        <button type="button" on:click={applyPreset} disabled={!selectedPreset}
          class="px-4 py-2.5 bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 text-white text-sm font-semibold rounded-xl transition-colors">
          Load
        </button>
      </div>
      {#if loadedPresetConfig}
        <div class="mt-2 flex items-center justify-between text-[11px]">
          <span class="text-emerald-300">
            ✓ Loaded <b>{loadedPresetConfig.name || selectedPreset}</b> —
            {(loadedPresetConfig.tools || []).length} tools, {loadedPresetConfig.auth_scheme} auth.
            Clients connect with their own account.
          </span>
          <button type="button" on:click={clearPreset} class="text-slate-400 hover:text-rose-400 underline">clear</button>
        </div>
      {:else}
        <p class="mt-1 text-[11px] text-slate-500">
          Presets are ready-made REST providers with their tools and OAuth already configured.
        </p>
      {/if}
    </div>

    {#if !loadedPresetConfig}
      <!-- Paste the JSON block every MCP server's README ships with -->
      <div class="p-3 bg-blue-500/5 border border-blue-500/20 rounded-xl">
        <label class="block text-xs font-semibold text-blue-400 uppercase tracking-wider mb-1">
          Or paste the server's MCP config JSON
        </label>
        <textarea
          bind:value={mcpJsonInput}
          on:input={autoApplyMcpJson}
          on:blur={() => applyMcpJson()}
          rows="4"
          placeholder={'{\n  "command": "node",\n  "args": ["/mcp-servers/foo/dist/index.js"],\n  "env": { "FOO_ENV": "sandbox" }\n}'}
          class="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs font-mono text-blue-200 focus:outline-none focus:border-blue-500"
        ></textarea>
        <p class="mt-2 text-[11px] text-slate-500">
          Copy it straight from the server's README — the <code class="text-blue-300">mcpServers</code> wrapper is fine too.
          Applied as soon as it's valid: fills in transport, command/URL and env vars below.
        </p>
        {#if mcpJsonError}
          <div class="mt-2 p-2 bg-rose-500/10 border border-rose-500/25 rounded-lg text-[11px] text-rose-300">{mcpJsonError}</div>
        {/if}
        {#if mcpJsonApplied}
          <div class="mt-2 p-2 bg-emerald-500/10 border border-emerald-500/25 rounded-lg text-[11px] text-emerald-300">
            ✓ {mcpJsonApplied}
            <div class="mt-1 text-slate-400">
              Anything in <code class="text-emerald-300">env</code> is shared by every client. Per-client secrets belong in
              Credential Fields below, not here.
            </div>
          </div>
        {/if}
      </div>
    {/if}

    <div>
      <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Server Name</label>
      <input
        type="text"
        bind:value={formName}
        placeholder="e.g. GitHub"
        class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-sm text-white focus:outline-none focus:border-purple-500"
      />
    </div>

    <div>
      <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Description</label>
      <textarea
        bind:value={formDesc}
        rows="2"
        placeholder="e.g. GitHub repository management"
        class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-sm text-white focus:outline-none focus:border-purple-500"
      ></textarea>
    </div>

    <div class="grid grid-cols-2 gap-4">
      <div>
        <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Transport</label>
        <select
          bind:value={formTransport}
          on:change={onTransportChange}
          class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-sm text-white focus:outline-none focus:border-purple-500"
        >
          <option value="websocket">Streamable HTTP (recommended)</option>
          <option value="sse">SSE</option>
          <option value="stdio">STDIO (local command)</option>
          <option value="platform_internal">Platform-Internal (direct REST — presets)</option>
        </select>
      </div>

      <div>
        <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Status</label>
        <select
          bind:value={formStatus}
          class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-sm text-white focus:outline-none focus:border-purple-500"
        >
          <option value="active">Active (available to all clients)</option>
          <option value="inactive">Inactive (hidden from clients)</option>
        </select>
      </div>
    </div>

    {#if needsEndpoint}
      <div>
        <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">
          {isStdio ? 'Command' : 'MCP Endpoint URL'}
        </label>
        <div class="flex gap-2">
          <input
            type="text"
            bind:value={formUrlOrCmd}
            placeholder={isStdio ? 'e.g. node /mcp-servers/my-server/dist/index.js' : 'e.g. https://github-mcp.example.com/mcp'}
            class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-sm text-white focus:outline-none focus:border-purple-500 font-mono"
          />
          {#if formAuthType === 'none'}
            <button
              type="button"
              on:click={handleAutoDiscover}
              disabled={discovering}
              class="px-3 py-2 bg-purple-600 hover:bg-purple-500 text-white text-xs font-semibold rounded-xl shrink-0 transition-colors flex items-center gap-1 disabled:opacity-50"
              title="Check the server is reachable and list its tools"
            >
              {discovering ? '...' : '🔍 Discover'}
            </button>
          {/if}
        </div>

        <p class="mt-1.5 text-[11px] text-slate-500">
          {#if isStdio}
            The server runs here as a process — this is the command that starts it.
          {:else}
            The address of a server running somewhere else, which the platform connects to over HTTP.
            For a server that runs here instead, switch Transport to STDIO and give a command.
          {/if}
          {#if formAuthType !== 'none'}
            No Discover — this server needs a client's own credentials, which the admin doesn't hold;
            its tools are listed the moment a client connects.
          {/if}
        </p>

        {#if discoverResult}
          {#if discoverResult.ok}
            <div class="mt-2 p-2.5 bg-emerald-500/10 border border-emerald-500/25 rounded-lg text-[11px] text-emerald-300">
              ✓ Reachable — {discoverResult.tools.length} tool{discoverResult.tools.length === 1 ? '' : 's'} found
              {#if discoverResult.tools.length}
                <div class="mt-1 text-emerald-400/80 font-mono break-all">
                  {discoverResult.tools.slice(0, 8).join(', ')}{discoverResult.tools.length > 8 ? ` +${discoverResult.tools.length - 8} more` : ''}
                </div>
              {/if}
            </div>
          {:else}
            <div class="mt-2 p-2.5 bg-rose-500/10 border border-rose-500/25 rounded-lg text-[11px] text-rose-300">
              <div class="font-semibold mb-1">✕ Could not reach this server</div>
              <pre class="whitespace-pre-wrap break-all font-mono text-rose-300/90 max-h-40 overflow-y-auto">{discoverResult.detail}</pre>
              <div class="mt-1 text-slate-400">
                You can still save it — clients will discover its tools once they connect.
              </div>
            </div>
          {/if}
        {/if}
      </div>
    {/if}

    {#if isStdio}
      <div>
        <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Environment Variables (JSON, optional)</label>
        <textarea
          bind:value={formEnvVarsJson}
          rows="2"
          placeholder={'{"API_KEY": "..."}'}
          class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-xs font-mono text-purple-300 focus:outline-none focus:border-purple-500"
        ></textarea>
        <p class="mt-1 text-[11px] text-slate-500">
          Shared by every client — not a per-client credential. Values may contain
          <code class="text-emerald-300">{'{client_id}'}</code>, which is replaced with the connecting client's id.
          Use it for anything that must not be shared, e.g.
          <code class="text-emerald-300">{'{"QUICKBOOKS_TOKEN_STORE_PATH": "/tmp/qbo/{client_id}.env"}'}</code> —
          servers that persist rotated tokens to disk would otherwise let one client clobber another's.
        </p>
      </div>
    {/if}

    {#if loadedPresetConfig}
      <div class="p-3 bg-slate-950/40 border border-slate-800 rounded-xl text-[11px] text-slate-400 space-y-1">
        <div class="text-xs font-semibold text-slate-300 uppercase tracking-wider">Preset contract (saved as-is)</div>
        <div>Auth: <span class="text-emerald-300 font-mono">{loadedPresetConfig.auth_scheme}</span></div>
        <div>Client supplies: <span class="text-emerald-300 font-mono">{(loadedPresetConfig.credentials_fields || []).map(f => f.name).join(', ') || '—'}</span></div>
        <div>Tools: <span class="text-emerald-300 font-mono">{(loadedPresetConfig.tools || []).length}</span></div>
        {#if (loadedPresetConfig.environments || []).length}
          <div>Environments: <span class="text-emerald-300 font-mono">{loadedPresetConfig.environments.map(e => e.name).join(', ')}</span></div>
        {/if}
      </div>
    {:else}
    <!-- What the client will be asked for. Worked out from the pasted config,
         so adding a server needs nothing but the config itself. -->
    <div class="p-3 bg-slate-950/40 border border-slate-800 rounded-xl">
      <div class="flex items-center justify-between">
        <span class="text-xs font-semibold text-slate-300 uppercase tracking-wider">What each client supplies</span>
        <button type="button" on:click={() => showAdvancedAuth = !showAdvancedAuth}
          class="text-[11px] text-slate-400 hover:text-white underline">
          {showAdvancedAuth ? 'Hide' : 'Edit'}
        </button>
      </div>
      {#if credFields.length}
        <div class="mt-2 flex flex-wrap gap-1.5">
          {#each credFields as cf}
            <span class="px-2 py-1 bg-blue-500/10 border border-blue-500/25 rounded text-[11px] text-blue-200">
              {cf.label || cf.name}{#if cf.secret}<span class="ml-1 text-blue-400/70">secret</span>{/if}
            </span>
          {/each}
        </div>
        <p class="mt-2 text-[11px] text-slate-500">
          Taken from the config's <code class="text-blue-300">env</code> placeholders. Each client enters their own
          values on connect; they're encrypted at rest and{#if isStdio} passed only to that client's own process{:else} sent only on that client's requests{/if}.
        </p>
        {#if isOAuth && (derivedOAuthEnv.refresh_token_env || derivedOAuthEnv.realm_id_env)}
          <p class="mt-2 text-[11px] text-emerald-300/90">
            ✓ Handled for the client by the OAuth flow, so they're never asked:
            <span class="font-mono">{[derivedOAuthEnv.refresh_token_env, derivedOAuthEnv.realm_id_env].filter(Boolean).join(', ')}</span>.
            They authorize in a popup and the platform stores what comes back.
          </p>
        {/if}
      {:else}
        <p class="mt-2 text-[11px] text-slate-500">
          Nothing — this server needs no per-client credentials. Every client can use it as soon as it's active.
        </p>
      {/if}
    </div>

    {#if showAdvancedAuth}
    <div class="p-3 bg-slate-950/40 border border-slate-800 rounded-xl">
      <div class="grid grid-cols-2 gap-4">
        <div>
          <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Authentication</label>
          <select
            bind:value={formAuthType}
            on:change={onAuthTypeChange}
            class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-sm text-white focus:outline-none focus:border-purple-500"
          >
            <option value="none">None</option>
            <option value="api_key">
              {isStdio ? 'Client credentials (env vars)' : 'API Key / Token (header)'}
            </option>
            <option value="oauth2_auth_code">OAuth 2.0 (authorization code)</option>
          </select>
        </div>
        {#if formAuthType !== 'none' && !isStdio}
          <div>
            <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Header</label>
            <div class="flex gap-2">
              <input type="text" bind:value={formHeaderName} placeholder="Authorization" class="w-1/2 bg-slate-950 border border-slate-800 rounded-lg px-2 py-2 text-xs text-white font-mono" />
              <input type="text" bind:value={formHeaderPrefix} placeholder="Bearer " class="w-1/2 bg-slate-950 border border-slate-800 rounded-lg px-2 py-2 text-xs text-white font-mono" />
            </div>
          </div>
        {/if}
      </div>

      {#if isOAuth}
        <div class="mt-3 pt-3 border-t border-slate-800 space-y-2">
          <div class="text-[11px] font-semibold text-slate-400 uppercase tracking-wider">OAuth 2.0 endpoints</div>
          <input type="text" bind:value={formAuthorizeUrl} placeholder="Authorize URL — e.g. https://github.com/login/oauth/authorize"
            class="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white font-mono focus:outline-none focus:border-purple-500" />
          <input type="text" bind:value={formTokenUrl} placeholder="Token URL — e.g. https://github.com/login/oauth/access_token"
            class="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white font-mono focus:outline-none focus:border-purple-500" />
          <input type="text" bind:value={formScope} placeholder="Scope (optional) — e.g. repo read:org"
            class="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white font-mono focus:outline-none focus:border-purple-500" />
          <p class="text-[11px] text-slate-500">
            Each client supplies their own <code class="text-emerald-300">client_id</code> / <code class="text-emerald-300">client_secret</code> below,
            then authorizes in a popup. The access token is stored encrypted and auto-refreshed before it expires.
          </p>
        </div>
      {/if}

      {#if isStdio && formAuthType !== 'none'}
        <div class="mt-3 pt-3 border-t border-slate-800">
          <p class="text-[11px] text-slate-400">
            STDIO servers can't take headers — each client's credentials are passed to <b>their own</b> spawned
            process as environment variables. Set the <b>Env var</b> for every credential field below.
          </p>
        </div>
      {/if}
    </div>
    {/if}
    {/if}

    {#if loadedPresetConfig || showAdvancedAuth}
    <div class="p-3 bg-slate-950/40 border border-slate-800 rounded-xl">
      <div class="flex items-center justify-between mb-2">
        <span class="text-xs font-semibold text-slate-300 uppercase tracking-wider">Credential Fields (client fills these in to connect)</span>
        {#if !loadedPresetConfig}
          <button type="button" on:click={addCredField} class="text-xs px-2 py-1 bg-purple-600/30 hover:bg-purple-600 text-purple-200 rounded">+ Add field</button>
        {/if}
      </div>
      <p class="text-[11px] text-slate-500 mb-2">
        {#if loadedPresetConfig}
          Defined by the preset — shown read-only.
        {:else}
          Leave empty for a public/no-auth server. Secret values are Fernet-encrypted at rest and never sent back to any UI.
        {/if}
      </p>
      {#each credFields as cf, i}
        <div class="grid grid-cols-12 gap-2 mb-1.5">
          <input type="text" bind:value={cf.name} placeholder="name (e.g. token)" disabled={!!loadedPresetConfig}
            class="col-span-3 bg-slate-950 border border-slate-800 rounded-lg px-2 py-1 text-xs text-white font-mono disabled:opacity-60" />
          <input type="text" bind:value={cf.label} placeholder="label (e.g. GitHub Token)" disabled={!!loadedPresetConfig}
            class="{isStdio ? 'col-span-3' : 'col-span-5'} bg-slate-950 border border-slate-800 rounded-lg px-2 py-1 text-xs text-white disabled:opacity-60" />
          {#if isStdio}
            <input type="text" bind:value={cf.env} placeholder="ENV_VAR" disabled={!!loadedPresetConfig}
              class="col-span-2 bg-slate-950 border border-slate-800 rounded-lg px-2 py-1 text-xs text-emerald-300 font-mono disabled:opacity-60" />
          {/if}
          <select bind:value={cf.type} disabled={!!loadedPresetConfig}
            class="col-span-2 bg-slate-950 border border-slate-800 rounded-lg px-2 py-1 text-xs text-white disabled:opacity-60">
            <option value="text">text</option>
            <option value="password">password</option>
          </select>
          <label class="col-span-1 flex items-center justify-center gap-1 text-[10px] text-slate-300" title="secret">
            <input type="checkbox" bind:checked={cf.secret} disabled={!!loadedPresetConfig} /> secret
          </label>
          {#if !loadedPresetConfig}
            <button type="button" on:click={() => removeCredField(i)} class="col-span-1 px-2 text-rose-400 hover:bg-slate-800 rounded">✕</button>
          {/if}
        </div>
      {/each}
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
      {loading ? "Saving..." : "Add Server"}
    </button>
  </div>
</Modal>
