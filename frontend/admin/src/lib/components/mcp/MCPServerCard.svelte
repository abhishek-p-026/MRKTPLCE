<script>
  import { ShieldCheck, Activity, Edit, Trash2 } from '@lucide/svelte';

  export let mcp;
  export let pingResult = null;
  export let onPing = (id) => {};
  export let onEdit = (m) => {};
  export let onDelete = (id) => {};

  $: hasCredentials = Array.isArray(mcp?.config?.credentials_fields) && mcp.config.credentials_fields.length > 0;
</script>

<div class="bg-slate-900/70 border border-slate-800 hover:border-slate-700 rounded-2xl p-5 flex flex-col justify-between space-y-4 shadow-xl">
  <div>
    <div class="flex items-start justify-between gap-2">
      <div>
        <span class="px-2 py-0.5 text-[10px] font-semibold text-purple-400 bg-purple-500/10 border border-purple-500/20 rounded uppercase">
          {mcp.transport_type === 'websocket' ? 'streamable http' : mcp.transport_type}
        </span>
        {#if hasCredentials}
          <span class="ml-1 inline-flex items-center gap-1 px-2 py-0.5 text-[10px] font-semibold text-blue-400 bg-blue-500/10 border border-blue-500/20 rounded uppercase">
            <ShieldCheck class="w-3 h-3" /> per-client credential
          </span>
        {/if}
        <h3 class="mt-2 text-base font-bold text-white">{mcp.name}</h3>
      </div>
      <span class="text-xs px-2 py-1 bg-emerald-500/10 text-emerald-400 border border-emerald-500/20 rounded font-medium">
        {mcp.status}
      </span>
    </div>

    <p class="mt-3 text-xs text-slate-300">
      {mcp.description}
    </p>

    <div class="mt-3 p-2 bg-slate-950 rounded-lg border border-slate-800 font-mono text-[11px] text-purple-300 truncate">
      {mcp.server_url_or_cmd}
    </div>

    {#if mcp.capabilities && mcp.capabilities.tools}
      <div class="mt-3">
        <span class="text-[11px] font-semibold text-slate-400 uppercase tracking-wider">Tools:</span>
        <span class="ml-1 text-[11px] text-slate-300">
          {(mcp.capabilities.tools || []).length} offered
        </span>
      </div>
    {/if}
  </div>

  <div class="flex items-center justify-between pt-3 border-t border-slate-800 text-xs">
    <button
      on:click={() => onPing(mcp.id)}
      class="px-3 py-1.5 bg-purple-600/20 hover:bg-purple-600 text-purple-300 hover:text-white rounded-lg transition-colors flex items-center gap-1.5 font-semibold cursor-pointer"
    >
      <Activity class="w-3.5 h-3.5" /> Ping
    </button>

    {#if pingResult}
      <span class="text-xs text-emerald-400 font-mono">
        {pingResult.latency_ms}ms
      </span>
    {/if}

    <div class="flex items-center gap-1">
      <button
        on:click={() => onEdit(mcp)}
        class="p-1.5 text-slate-400 hover:text-purple-400 hover:bg-slate-800 rounded-lg transition-colors cursor-pointer"
        title="Edit MCP configuration"
      >
        <Edit class="w-4 h-4" />
      </button>
      <button
        on:click={() => onDelete(mcp.id)}
        class="p-1.5 text-slate-400 hover:text-rose-400 hover:bg-slate-800 rounded-lg transition-colors cursor-pointer"
        title="Delete MCP server"
      >
        <Trash2 class="w-4 h-4" />
      </button>
    </div>
  </div>
</div>
