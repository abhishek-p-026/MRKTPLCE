<script>
  import MCPServerCard from './MCPServerCard.svelte';

  export let mcps = [];
  export let pingResults = {};
  export let onPing = (id) => {};
  export let onEdit = (m) => {};
  export let onDelete = (id) => {};
</script>

<div class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-5">
  {#if mcps.length === 0}
    <div class="col-span-full p-8 text-center bg-slate-900/60 border border-slate-800 rounded-2xl text-slate-500">
      No Model Context Protocol (MCP) servers registered yet. Click "Add MCP Server" to configure one.
    </div>
  {:else}
    {#each mcps as m (m.id)}
      <MCPServerCard
        mcp={m}
        pingResult={pingResults[m.id]}
        {onPing}
        {onEdit}
        {onDelete}
      />
    {/each}
  {/if}
</div>
