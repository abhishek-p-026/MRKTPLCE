<script>
  import { Cpu, Zap, Play } from '@lucide/svelte';

  export let mcpsList = [];
  export let toggleMcp = (mcp, action) => {};
  export let openPlayground = (item, type) => {};
</script>

<div>
  <div class="mb-6">
    <h2 class="text-xl font-bold text-white flex items-center gap-2">
      <Cpu class="w-6 h-6 text-purple-400" />
      Available MCP Protocol Integrations
    </h2>
    <p class="text-sm text-slate-400">Model Context Protocol (STDIO & SSE) tools registered by Admin.</p>
  </div>

  <div class="grid grid-cols-1 md:grid-cols-2 gap-5">
    {#if mcpsList.length === 0}
      <div class="col-span-2 p-8 text-center bg-slate-900/60 border border-slate-800 rounded-2xl text-slate-500">
        No MCP protocol servers connected by Admin yet.
      </div>
    {/if}
    {#each mcpsList as mcp}
      <div class="bg-slate-900/70 border border-slate-800 hover:border-purple-500/40 p-6 rounded-2xl space-y-4 transition-all">
        <div class="flex items-center justify-between">
          <div>
            <h3 class="text-lg font-bold text-white">{mcp.name}</h3>
            <span class="text-xs text-purple-400 font-semibold uppercase">{mcp.transport_type === 'websocket' ? 'streamable http' : mcp.transport_type} Protocol</span>
            {#if mcp.requires_credentials}
              <span class="ml-2 text-[10px] px-1.5 py-0.5 bg-blue-500/10 text-blue-400 border border-blue-500/20 rounded uppercase font-semibold">Requires your credential</span>
            {/if}
          </div>
          {#if mcp.enabled === false}
            <span class="px-2.5 py-1 text-xs font-medium text-rose-400 bg-rose-500/10 border border-rose-500/30 rounded-md">
              disconnected
            </span>
          {:else if mcp.requires_credentials && mcp.provider_connected === false}
            <span class="px-2.5 py-1 text-xs font-medium text-amber-400 bg-amber-500/10 border border-amber-500/30 rounded-md">
              needs auth
            </span>
          {:else}
            <span class="px-2.5 py-1 text-xs font-medium text-emerald-400 bg-emerald-500/10 border border-emerald-500/20 rounded-md">
              connected
            </span>
          {/if}
        </div>

        <p class="text-xs text-slate-300">{mcp.description || 'No description'}</p>

        <div class="flex items-center justify-between pt-2">
          <span class="text-xs text-slate-500">Tools: {mcp.capabilities?.tools?.length || 0} offered</span>
          <div class="flex items-center gap-2">
            {#if mcp.enabled === false}
              <button 
                on:click={() => toggleMcp(mcp, 'connect')}
                class="inline-flex items-center gap-1.5 px-3 py-2 bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-semibold rounded-xl transition-all cursor-pointer"
              >
                <Zap class="w-3.5 h-3.5" /> Connect
              </button>
              <button 
                on:click={() => openPlayground(mcp, 'mcp')}
                class="inline-flex items-center gap-1.5 px-3.5 py-2 bg-purple-600 hover:bg-purple-500 text-white text-xs font-semibold rounded-xl transition-all cursor-pointer"
              >
                <Play class="w-3.5 h-3.5" /> Call MCP Tool
              </button>
            {:else if mcp.requires_credentials && mcp.provider_connected === false}
              <button 
                on:click={() => openPlayground(mcp, 'mcp')}
                class="inline-flex items-center gap-1.5 px-3 py-2 bg-amber-600 hover:bg-amber-500 text-white text-xs font-semibold rounded-xl transition-all cursor-pointer"
              >
                <Zap class="w-3.5 h-3.5" /> Connect Account
              </button>
              <button 
                on:click={() => toggleMcp(mcp, 'disconnect')}
                class="inline-flex items-center gap-1.5 px-3.5 py-2 bg-rose-600/80 hover:bg-rose-600 text-white text-xs font-semibold rounded-xl transition-all cursor-pointer"
              >
                Disconnect
              </button>
            {:else}
              <button 
                on:click={() => toggleMcp(mcp, 'disconnect')}
                class="inline-flex items-center gap-1.5 px-3.5 py-2 bg-rose-600/80 hover:bg-rose-600 text-white text-xs font-semibold rounded-xl transition-all cursor-pointer"
              >
                <Zap class="w-3.5 h-3.5" /> Disconnect
              </button>
              <button 
                on:click={() => openPlayground(mcp, 'mcp')}
                class="inline-flex items-center gap-1.5 px-3.5 py-2 bg-purple-600 hover:bg-purple-500 text-white text-xs font-semibold rounded-xl transition-all cursor-pointer"
              >
                <Play class="w-3.5 h-3.5" /> Call MCP Tool
              </button>
            {/if}
          </div>
        </div>
      </div>
    {/each}
  </div>
</div>
