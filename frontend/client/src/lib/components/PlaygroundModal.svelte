<script>
  import { Terminal, Play } from '@lucide/svelte';
  import { TOOL_NOTES, WA_TOOL_NOTES } from '../constants/toolExamples.js';

  export let selectedItem = null;
  export let playgroundType = '';
  export let needsProviderConnect = false;
  export let isWhatsapp = false;
  export let provConfig = null;
  export let provCredentials = {};
  export let provEnvironment = '';
  export let provStatus = null;
  export let provConnecting = false;
  export let provMsg = '';
  export let requiresRedirect = false;
  export let waQrUrl = '';
  export let waQrSrc = '';
  export let waLinking = false;
  export let waLinked = false;
  export let waMsg = '';

  export let provDiscoveredTools = [];
  export let selectedProvTool = '';
  export let mcpDiscoveredTools = [];
  export let selectedMcpTool = '';
  export let payloadInput = '{}';
  export let executing = false;
  export let executionResult = null;

  export let closePlayground = () => {};
  export let executePlayground = () => {};
  export let provConnect = () => {};
  export let provRefresh = () => {};
  export let provDisconnect = () => {};
  export let waLink = () => {};
  export let waUnlink = () => {};
  export let syncProvPayload = () => {};
  export let syncMcpPayload = () => {};
  export let examplePayloadForTool = (tool) => null;
  export let mcpToolFields = (tool) => [];
  export let mcpExample = (tool) => ({});
</script>

{#if selectedItem}
  <div class="bg-slate-900 border border-blue-500/30 rounded-2xl p-6 shadow-2xl space-y-4">
    <div class="flex items-center justify-between border-b border-slate-800 pb-4">
      <div>
        <h3 class="text-lg font-bold text-white flex items-center gap-2">
          <Terminal class="w-5 h-5 text-blue-400" />
          Test Execution Playground: {selectedItem.service_name || selectedItem.name}
        </h3>
        <span class="text-xs text-slate-400 capitalize">Type: {playgroundType}</span>
      </div>
      <button 
        on:click={closePlayground}
        class="px-3 py-1 bg-slate-800 hover:bg-slate-700 text-slate-300 text-xs font-semibold rounded-lg cursor-pointer"
      >
        Close Playground
      </button>
    </div>

    <div class="grid grid-cols-1 md:grid-cols-2 gap-6">
      <div>
        {#if needsProviderConnect}
          <!-- Generic Provider Connect Panel -->
          <div class="mb-4 p-4 bg-slate-950/80 border border-slate-800 rounded-xl space-y-3">
            <div class="flex items-center justify-between">
              <span class="text-xs font-semibold text-emerald-400 uppercase tracking-wider">
                {provConfig?.name || provConfig?.provider || 'Provider'} Connection
              </span>
              {#if provStatus?.connected}
                <span class="text-[10px] px-2 py-0.5 bg-emerald-500/10 text-emerald-400 border border-emerald-500/20 rounded">
                  Connected{#if provStatus.environment} · {provStatus.environment}{/if}{#if provStatus.realm_id} · realm {provStatus.realm_id}{/if}
                </span>
              {:else}
                <span class="text-[10px] px-2 py-0.5 bg-slate-800 text-slate-400 border border-slate-700 rounded">Not connected</span>
              {/if}
            </div>

            {#if !provStatus?.connected}
              {#if isWhatsapp}
                <div class="space-y-3">
                  <p class="text-[11px] text-slate-400 leading-relaxed">
                    Link your own WhatsApp number: scan the QR with your phone
                    (WhatsApp → Settings → Linked devices → Link a device).
                  </p>
                  {#if !waQrUrl && !waLinked}
                    <button on:click={waLink} disabled={waLinking}
                      class="w-full py-2 bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-semibold rounded-lg disabled:opacity-50 cursor-pointer">
                      {waLinking ? 'Starting...' : 'Start Linking WhatsApp'}
                    </button>
                  {:else if waQrSrc}
                    <div class="flex flex-col items-center gap-2">
                      <img src={waQrSrc} alt="WhatsApp QR" class="w-44 h-44 bg-white rounded-lg p-2" />
                      <p class="text-[10px] text-slate-500">QR refreshes every ~30s. Waiting for scan…</p>
                    </div>
                  {/if}
                  {#if waMsg}<div class="text-[11px] text-slate-400">{waMsg}</div>{/if}
                </div>
              {:else}
                {#if provConfig}
                  {#each provConfig.credentials_fields as cf}
                    {#if cf.type === 'textarea'}
                      <textarea
                        bind:value={provCredentials[cf.name]}
                        placeholder={cf.label || cf.name}
                        rows="5"
                        class="w-full bg-slate-900 border border-slate-800 rounded-lg px-3 py-2 text-[11px] text-white font-mono focus:outline-none focus:border-emerald-500"></textarea>
                    {:else}
                      <input
                        type={cf.type === 'password' ? 'password' : 'text'}
                        bind:value={provCredentials[cf.name]}
                        placeholder={cf.label || cf.name}
                        class="w-full bg-slate-900 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white font-mono focus:outline-none focus:border-emerald-500" />
                    {/if}
                  {/each}
                  {#if provConfig.environments && provConfig.environments.length > 1}
                    <label class="block text-[10px] font-semibold text-slate-400 uppercase tracking-wider mb-1">Environment</label>
                    <select bind:value={provEnvironment}
                      class="w-full bg-slate-900 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white focus:outline-none focus:border-emerald-500">
                      {#each provConfig.environments as env}
                        <option value={env.name}>{env.name}</option>
                      {/each}
                    </select>
                  {/if}
                {/if}
                <button on:click={provConnect} disabled={provConnecting || !provConfig}
                  class="w-full py-2 bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-semibold rounded-lg disabled:opacity-50 cursor-pointer">
                  {provConnecting ? 'Starting...' : `Connect${provConfig?.name ? ' to ' + provConfig.name : ''}`}
                </button>
              {/if}
            {:else}
              <div class="flex gap-2">
                {#if requiresRedirect}
                  <button on:click={provRefresh} class="flex-1 py-1.5 bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-semibold rounded-lg cursor-pointer">Refresh Token</button>
                {/if}
                {#if isWhatsapp}
                  <button on:click={waUnlink} class="flex-1 py-1.5 bg-rose-600/20 hover:bg-rose-600 text-rose-300 hover:text-white text-xs font-semibold rounded-lg cursor-pointer">Unlink WhatsApp</button>
                {:else}
                  <button on:click={provDisconnect} class="flex-1 py-1.5 bg-rose-600/20 hover:bg-rose-600 text-rose-300 hover:text-white text-xs font-semibold rounded-lg cursor-pointer">Disconnect</button>
                {/if}
              </div>
            {/if}

            {#if provMsg}<div class="text-[11px] text-slate-400">{provMsg}</div>{/if}

            {#if provStatus?.connected && provDiscoveredTools.length}
              <div>
                <label class="block text-[10px] font-semibold text-slate-400 uppercase tracking-wider mb-1">Tool</label>
                <select bind:value={selectedProvTool} on:change={syncProvPayload}
                  class="w-full bg-slate-900 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white focus:outline-none focus:border-emerald-500">
                  {#each provDiscoveredTools as t}
                    <option value={t.name}>{t.name}</option>
                  {/each}
                </select>
                <p class="mt-1 text-[10px] text-slate-500">{provDiscoveredTools.find(t => t.name === selectedProvTool)?.description}</p>
                {#if (isWhatsapp ? WA_TOOL_NOTES[selectedProvTool] : TOOL_NOTES[selectedProvTool])}
                  <div class="mt-2 text-[10px] text-amber-300 bg-amber-500/5 border border-amber-500/20 rounded-lg p-2 leading-relaxed">
                    <span class="font-semibold text-amber-400">How to use: </span>{isWhatsapp ? WA_TOOL_NOTES[selectedProvTool] : TOOL_NOTES[selectedProvTool]}
                  </div>
                {/if}
                {#if examplePayloadForTool(selectedProvTool)}
                  <div class="mt-2 bg-slate-950 border border-emerald-500/20 rounded-lg p-2">
                    <div class="text-[9px] font-semibold text-emerald-400 uppercase tracking-wider mb-1">Example Payload</div>
                    <pre class="text-[10px] text-emerald-300 font-mono whitespace-pre-wrap break-all">{JSON.stringify(examplePayloadForTool(selectedProvTool), null, 2)}</pre>
                  </div>
                {/if}
              </div>
            {/if}
          </div>
        {/if}

        {#if !needsProviderConnect && playgroundType === 'mcp' && mcpDiscoveredTools.length}
          <div class="mb-4">
            <label class="block text-[10px] font-semibold text-slate-400 uppercase tracking-wider mb-1">
              Tool ({mcpDiscoveredTools.length} offered)
            </label>
            <select bind:value={selectedMcpTool} on:change={syncMcpPayload}
              class="w-full bg-slate-900 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white focus:outline-none focus:border-blue-500">
              {#each mcpDiscoveredTools as t}
                <option value={t.name}>{t.name}</option>
              {/each}
            </select>
            <p class="mt-1 text-[10px] text-slate-500">{mcpDiscoveredTools.find(t => t.name === selectedMcpTool)?.description}</p>

            {#if TOOL_NOTES[selectedMcpTool]}
              <div class="mt-2 text-[10px] text-amber-300 bg-amber-500/5 border border-amber-500/20 rounded-lg p-2 leading-relaxed">
                <span class="font-semibold text-amber-400">How to use: </span>{TOOL_NOTES[selectedMcpTool]}
              </div>
            {/if}

            {#if mcpToolFields(selectedMcpTool).length}
              <div class="mt-2 bg-slate-950 border border-slate-800 rounded-lg p-2">
                <div class="flex items-center justify-between mb-1">
                  <span class="text-[9px] font-semibold text-slate-400 uppercase tracking-wider">Fields</span>
                  <span class="text-[9px] text-slate-600">{mcpToolFields(selectedMcpTool).length} · <span class="text-rose-400">*</span>required</span>
                </div>
                <div class="space-y-1 max-h-44 overflow-y-auto pr-1">
                  {#each mcpToolFields(selectedMcpTool) as f}
                    <div class="text-[10px]">
                      <span class="font-mono text-indigo-300">{f.name}</span>{#if f.required}<span class="text-rose-400">*</span>{/if}
                      <span class="font-mono text-slate-500">: {f.type}</span>
                      {#if f.enum}<span class="font-mono text-slate-600"> ({f.enum.join(' | ')})</span>{/if}
                      {#if f.description}<div class="text-slate-500 pl-2 leading-snug">{f.description}</div>{/if}
                    </div>
                  {/each}
                </div>
              </div>
            {/if}

            <div class="mt-2 bg-slate-950 border border-blue-500/20 rounded-lg p-2">
              <div class="text-[9px] font-semibold text-blue-400 uppercase tracking-wider mb-1">Example Payload</div>
              <pre class="text-[10px] text-indigo-300 font-mono whitespace-pre-wrap break-all">{JSON.stringify(mcpExample(selectedMcpTool), null, 2)}</pre>
            </div>
          </div>
        {/if}

        <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-2">Request Payload (JSON)</label>
        <textarea
          bind:value={payloadInput}
          rows="8"
          class="w-full bg-slate-950 border border-slate-800 rounded-xl p-3 font-mono text-xs text-indigo-300 focus:outline-none focus:border-blue-500"
        ></textarea>
        <button 
          on:click={executePlayground}
          disabled={executing}
          class="mt-3 w-full py-2.5 bg-blue-600 hover:bg-blue-500 text-white font-semibold text-xs rounded-xl shadow-lg transition-all flex items-center justify-center gap-2 disabled:opacity-50 cursor-pointer"
        >
          <Play class="w-4 h-4" />
          {executing ? 'Executing Request...' : 'Send Gateway Request'}
        </button>
      </div>

      <div>
        <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-2">Gateway Response</label>
        <div class="w-full h-48 bg-slate-950 border border-slate-800 rounded-xl p-3 font-mono text-xs text-emerald-400 overflow-y-auto">
          {#if executionResult}
            <pre>{JSON.stringify(executionResult, null, 2)}</pre>
          {:else}
            <span class="text-slate-600">Click "Send Gateway Request" to view JSON response...</span>
          {/if}
        </div>
      </div>
    </div>
  </div>
{/if}
