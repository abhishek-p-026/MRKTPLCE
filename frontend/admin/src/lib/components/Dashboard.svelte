<script>
  import { onMount } from 'svelte';
  import { Users, Wrench, Network, Cpu, Key, CheckCircle2, RefreshCw, Zap } from '@lucide/svelte';

  export let stats = {
    users: { total: 0 },
    tools: { total: 0 },
    mcp_servers: { total: 0 },
    third_party_apis: { total: 0 },
    client_credentials: { total: 0 },
    system_status: "operational"
  };

  export let onRefresh = () => {};
  export let onNavigate = (tab) => {};

  let loading = false;

  async function handleRefresh() {
    loading = true;
    await onRefresh();
    loading = false;
  }
</script>

<div class="space-y-8">
  <!-- Header Banner -->
  <div class="relative overflow-hidden rounded-2xl bg-gradient-to-r from-blue-900/40 via-indigo-900/30 to-purple-900/40 border border-slate-700/50 p-6 md:p-8">
    <div class="relative z-10 flex flex-col md:flex-row md:items-center justify-between gap-4">
      <div>
        <h1 class="text-2xl md:text-3xl font-bold text-white tracking-tight flex items-center gap-3">
          Agent Orchestration Admin
          <span class="inline-flex items-center gap-1.5 px-3 py-1 text-xs font-semibold text-emerald-400 bg-emerald-500/10 border border-emerald-500/20 rounded-full">
            <span class="w-2 h-2 rounded-full bg-emerald-400 animate-pulse"></span>
            Operational
          </span>
        </h1>
        <p class="mt-2 text-slate-300 text-sm md:text-base max-w-2xl">
          Manage Open Source Tools, Model Context Protocol (MCP) integrations, 3rd Party APIs, and Client Credentials from a single unified control plane.
        </p>
      </div>

      <button 
        on:click={handleRefresh}
        disabled={loading}
        class="inline-flex items-center gap-2 px-4 py-2 bg-indigo-600 hover:bg-indigo-500 text-white text-sm font-medium rounded-xl shadow-lg transition-all disabled:opacity-50"
      >
        <RefreshCw class="w-4 h-4 {loading ? 'animate-spin' : ''}" />
        Refresh Overview
      </button>
    </div>
  </div>

  <!-- Metric Cards Grid -->
  <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-4">
    <!-- Users Card -->
    <div 
      on:click={() => onNavigate('users')}
      class="group cursor-pointer bg-slate-900/70 border border-slate-800 hover:border-indigo-500/50 p-5 rounded-2xl transition-all duration-200 hover:shadow-xl hover:shadow-indigo-500/5 hover:-translate-y-0.5"
    >
      <div class="flex items-center justify-between">
        <span class="text-xs font-semibold text-slate-400 uppercase tracking-wider">Total Users</span>
        <div class="p-2.5 rounded-xl bg-indigo-500/10 text-indigo-400 group-hover:bg-indigo-500 group-hover:text-white transition-colors">
          <Users class="w-5 h-5" />
        </div>
      </div>
      <div class="mt-4">
        <span class="text-3xl font-extrabold text-white tracking-tight">{stats.users.total}</span>
        <p class="text-xs text-slate-400 mt-1">Admin & Developer accounts</p>
      </div>
    </div>

    <!-- Open Source Tools Card -->
    <div 
      on:click={() => onNavigate('tools')}
      class="group cursor-pointer bg-slate-900/70 border border-slate-800 hover:border-emerald-500/50 p-5 rounded-2xl transition-all duration-200 hover:shadow-xl hover:shadow-emerald-500/5 hover:-translate-y-0.5"
    >
      <div class="flex items-center justify-between">
        <span class="text-xs font-semibold text-slate-400 uppercase tracking-wider">Open Tools</span>
        <div class="p-2.5 rounded-xl bg-emerald-500/10 text-emerald-400 group-hover:bg-emerald-500 group-hover:text-white transition-colors">
          <Wrench class="w-5 h-5" />
        </div>
      </div>
      <div class="mt-4">
        <span class="text-3xl font-extrabold text-white tracking-tight">{stats.tools.total}</span>
        <p class="text-xs text-slate-400 mt-1">Python & Docker tools</p>
      </div>
    </div>

    <!-- MCP Servers Card -->
    <div 
      on:click={() => onNavigate('mcps')}
      class="group cursor-pointer bg-slate-900/70 border border-slate-800 hover:border-purple-500/50 p-5 rounded-2xl transition-all duration-200 hover:shadow-xl hover:shadow-purple-500/5 hover:-translate-y-0.5"
    >
      <div class="flex items-center justify-between">
        <span class="text-xs font-semibold text-slate-400 uppercase tracking-wider">MCP Servers</span>
        <div class="p-2.5 rounded-xl bg-purple-500/10 text-purple-400 group-hover:bg-purple-500 group-hover:text-white transition-colors">
          <Cpu class="w-5 h-5" />
        </div>
      </div>
      <div class="mt-4">
        <span class="text-3xl font-extrabold text-white tracking-tight">{stats.mcp_servers.total}</span>
        <p class="text-xs text-slate-400 mt-1">STDIO & SSE Protocols</p>
      </div>
    </div>

    <!-- 3rd Party APIs Card -->
    <div 
      on:click={() => onNavigate('third_party')}
      class="group cursor-pointer bg-slate-900/70 border border-slate-800 hover:border-amber-500/50 p-5 rounded-2xl transition-all duration-200 hover:shadow-xl hover:shadow-amber-500/5 hover:-translate-y-0.5"
    >
      <div class="flex items-center justify-between">
        <span class="text-xs font-semibold text-slate-400 uppercase tracking-wider">3rd Party APIs</span>
        <div class="p-2.5 rounded-xl bg-amber-500/10 text-amber-400 group-hover:bg-amber-500 group-hover:text-white transition-colors">
          <Network class="w-5 h-5" />
        </div>
      </div>
      <div class="mt-4">
        <span class="text-3xl font-extrabold text-white tracking-tight">{stats.third_party_apis.total}</span>
        <p class="text-xs text-slate-400 mt-1">OpenAI, Gemini & Custom</p>
      </div>
    </div>

    <!-- Client Credentials Card -->
    <div 
      on:click={() => onNavigate('credentials')}
      class="group cursor-pointer bg-slate-900/70 border border-slate-800 hover:border-blue-500/50 p-5 rounded-2xl transition-all duration-200 hover:shadow-xl hover:shadow-blue-500/5 hover:-translate-y-0.5"
    >
      <div class="flex items-center justify-between">
        <span class="text-xs font-semibold text-slate-400 uppercase tracking-wider">Client Keys</span>
        <div class="p-2.5 rounded-xl bg-blue-500/10 text-blue-400 group-hover:bg-blue-500 group-hover:text-white transition-colors">
          <Key class="w-5 h-5" />
        </div>
      </div>
      <div class="mt-4">
        <span class="text-3xl font-extrabold text-white tracking-tight">{stats.client_credentials?.total || 0}</span>
        <p class="text-xs text-slate-400 mt-1">Active Client API Keys</p>
      </div>
    </div>
  </div>

  <!-- Quick Management Action Shortcuts -->
  <div class="bg-slate-900/70 border border-slate-800 rounded-2xl p-6">
    <h2 class="text-lg font-semibold text-white mb-4 flex items-center gap-2">
      <Zap class="w-5 h-5 text-amber-400" />
      Quick Admin Actions
    </h2>
    <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
      <button 
        on:click={() => onNavigate('tools')}
        class="flex items-center gap-3 p-4 bg-slate-800/60 hover:bg-slate-800 border border-slate-700/60 rounded-xl text-left transition-colors"
      >
        <Wrench class="w-6 h-6 text-emerald-400" />
        <div>
          <div class="text-sm font-semibold text-white">Add Open Source Tool</div>
          <div class="text-xs text-slate-400">Register new Python/Docker script</div>
        </div>
      </button>

      <button 
        on:click={() => onNavigate('mcps')}
        class="flex items-center gap-3 p-4 bg-slate-800/60 hover:bg-slate-800 border border-slate-700/60 rounded-xl text-left transition-colors"
      >
        <Cpu class="w-6 h-6 text-purple-400" />
        <div>
          <div class="text-sm font-semibold text-white">Configure MCP Server</div>
          <div class="text-xs text-slate-400">Add stdio/sse protocol server</div>
        </div>
      </button>

      <button 
        on:click={() => onNavigate('third_party')}
        class="flex items-center gap-3 p-4 bg-slate-800/60 hover:bg-slate-800 border border-slate-700/60 rounded-xl text-left transition-colors"
      >
        <Network class="w-6 h-6 text-amber-400" />
        <div>
          <div class="text-sm font-semibold text-white">Add 3rd Party API</div>
          <div class="text-xs text-slate-400">Configure LLM / Search API Keys</div>
        </div>
      </button>

      <button 
        on:click={() => onNavigate('credentials')}
        class="flex items-center gap-3 p-4 bg-slate-800/60 hover:bg-slate-800 border border-slate-700/60 rounded-xl text-left transition-colors"
      >
        <Key class="w-6 h-6 text-blue-400" />
        <div>
          <div class="text-sm font-semibold text-white">Generate Client Key</div>
          <div class="text-xs text-slate-400">Issue API Key for Client Apps</div>
        </div>
      </button>
    </div>
  </div>
</div>
