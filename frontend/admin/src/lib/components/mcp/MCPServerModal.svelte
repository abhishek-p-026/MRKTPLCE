<script>
  import Modal from '../Modal.svelte';

  export let isModalOpen = false;
  export let editingMcpId = null;
  export let errorMsg = "";
  export let loading = false;

  export let formName = "";
  export let formDesc = "";
  export let formTransport = "websocket";
  export let formUrlOrCmd = "";
  export let formStatus = "active";

  export let formAuthType = "none";
  export let formHeaderName = "Authorization";
  export let formHeaderPrefix = "Bearer ";
  export let formAuthorizeUrl = "";
  export let formTokenUrl = "";
  export let formScope = "";
  export let formOrchestrationMetadata = "{}";

  export let credFields = [];
  export let formEnvVarsJson = "{}";

  export let mcpJsonInput = "";
  export let mcpJsonError = "";
  export let mcpJsonApplied = "";

  export let showAdvancedAuth = false;
  export let discovering = false;
  export let discoverResult = null;

  export let onClose = () => {};
  export let onSave = () => {};
  export let onAutoDiscover = () => {};
  export let onTransportChange = () => {};
  export let onAuthTypeChange = () => {};
  export let autoApplyMcpJson = () => {};
  export let applyMcpJson = () => {};
  export let addCredField = () => {};
  export let removeCredField = (i) => {};

  $: isStdio = formTransport === "stdio";
  $: isPlatformInternal = formTransport === "platform_internal";
  $: isOAuth = formAuthType === "oauth2_auth_code";
  $: needsEndpoint = !isPlatformInternal;
</script>

<Modal isOpen={isModalOpen} title={editingMcpId ? "Edit MCP Server" : "Add MCP Server"} {onClose}>
  {#if errorMsg}
    <div class="p-3 bg-rose-500/10 border border-rose-500/30 rounded-xl text-rose-400 text-sm">
      {errorMsg}
    </div>
  {/if}

  <div class="space-y-4">
    <!-- Paste the JSON block every MCP server's README ships with -->
    <div class="p-3 bg-blue-500/5 border border-blue-500/20 rounded-xl">
      <label class="block text-xs font-semibold text-blue-400 uppercase tracking-wider mb-1">
        Paste the server's MCP config JSON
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
          <option value="platform_internal">Platform-Internal (direct REST)</option>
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
              on:click={onAutoDiscover}
              disabled={discovering}
              class="px-3 py-2 bg-purple-600 hover:bg-purple-500 text-white text-xs font-semibold rounded-xl shrink-0 transition-colors flex items-center gap-1 disabled:opacity-50 cursor-pointer"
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

    <div>
      <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Orchestration Metadata (Auto-generated via LLM)</label>
      <textarea
        bind:value={formOrchestrationMetadata}
        rows="4"
        class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-xs font-mono text-emerald-300 focus:outline-none focus:border-purple-500"
      ></textarea>
      <p class="mt-1 text-[11px] text-slate-500">
        Leave empty on creation to have the backend LLM auto-generate an <code class="text-emerald-300">agent_persona</code> and <code class="text-emerald-300">routing_rules</code> automatically based on discovered tools. After saving, you can review and tweak the generated JSON here to fine-tune how the multi-agent router invokes this server.
      </p>
    </div>

    <!-- What the client will be asked for -->
    <div class="p-3 bg-slate-950/40 border border-slate-800 rounded-xl">
      <div class="flex items-center justify-between">
        <span class="text-xs font-semibold text-slate-300 uppercase tracking-wider">What each client supplies</span>
        <button type="button" on:click={() => showAdvancedAuth = !showAdvancedAuth}
          class="text-[11px] text-slate-400 hover:text-white underline cursor-pointer">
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

    {#if showAdvancedAuth}
    <div class="p-3 bg-slate-950/40 border border-slate-800 rounded-xl">
      <div class="flex items-center justify-between mb-2">
        <span class="text-xs font-semibold text-slate-300 uppercase tracking-wider">Credential Fields (client fills these in to connect)</span>
        <button type="button" on:click={addCredField} class="text-xs px-2 py-1 bg-purple-600/30 hover:bg-purple-600 text-purple-200 rounded cursor-pointer">+ Add field</button>
      </div>
      <p class="text-[11px] text-slate-500 mb-2">
        Leave empty for a public/no-auth server. Secret values are Fernet-encrypted at rest and never sent back to any UI.
      </p>
      {#each credFields as cf, i}
        <div class="grid grid-cols-12 gap-2 mb-1.5">
          <input type="text" bind:value={cf.name} placeholder="name (e.g. token)"
            class="col-span-3 bg-slate-950 border border-slate-800 rounded-lg px-2 py-1 text-xs text-white font-mono" />
          <input type="text" bind:value={cf.label} placeholder="label (e.g. GitHub Token)"
            class="{isStdio ? 'col-span-3' : 'col-span-5'} bg-slate-950 border border-slate-800 rounded-lg px-2 py-1 text-xs text-white" />
          {#if isStdio}
            <input type="text" bind:value={cf.env} placeholder="ENV_VAR"
              class="col-span-2 bg-slate-950 border border-slate-800 rounded-lg px-2 py-1 text-xs text-emerald-300 font-mono" />
          {/if}
          <select bind:value={cf.type}
            class="col-span-2 bg-slate-950 border border-slate-800 rounded-lg px-2 py-1 text-xs text-white">
            <option value="text">text</option>
            <option value="password">password</option>
            <option value="textarea">textarea</option>
          </select>
          <label class="col-span-1 flex items-center justify-center gap-1 text-[10px] text-slate-300" title="secret">
            <input type="checkbox" bind:checked={cf.secret} /> secret
          </label>
          <button type="button" on:click={() => removeCredField(i)} class="col-span-1 px-2 text-rose-400 hover:bg-slate-800 rounded cursor-pointer">✕</button>
        </div>
        {#if cf.type === 'textarea' && isStdio}
          <div class="flex flex-col gap-1 mb-2 px-1">
            <input type="text" bind:value={cf.file} placeholder="/mcp-servers/.../{client_id}/credentials.json"
              class="bg-slate-950 border border-slate-800 rounded-lg px-2 py-1 text-[11px] text-purple-300 font-mono focus:outline-none focus:border-purple-500" />
            <p class="text-[10px] text-slate-500">
              Paste-a-file field: the client's value is written to this per-client path
              (<code class="text-purple-300">{"{client_id}"}</code> expands) and the <b>Env var</b> above
              receives the file path.
            </p>
          </div>
        {/if}
      {/each}
    </div>
    {/if}
  </div>

  <div class="flex justify-end gap-3 pt-4 border-t border-slate-800">
    <button
      on:click={onClose}
      class="px-4 py-2 bg-slate-800 text-slate-300 text-sm font-semibold rounded-xl cursor-pointer"
    >
      Cancel
    </button>
    <button
      on:click={onSave}
      disabled={loading}
      class="px-5 py-2 bg-purple-600 hover:bg-purple-500 text-white text-sm font-semibold rounded-xl shadow-lg disabled:opacity-50 cursor-pointer"
    >
      {loading ? "Saving..." : (editingMcpId ? "Save Changes" : "Add Server")}
    </button>
  </div>
</Modal>
