<script>
  import { Bot, Cpu, Key } from '@lucide/svelte';

  export let activeTab = 'chat';
  export let mcpsList = [];
  export let openChat = () => {};
  export let selectTab = (tab) => {};
</script>

<div class="absolute top-4 right-6 z-40">
  <!-- Gateway Connected pill with hover dropdown -->
  <div class="relative group">
    <button class="flex items-center gap-2 px-3.5 py-1.5 bg-emerald-500/10 border border-emerald-500/30 rounded-full text-xs font-semibold text-emerald-400 hover:bg-emerald-500/20 transition-all cursor-pointer shadow-lg backdrop-blur-md">
      <span class="w-2 h-2 rounded-full bg-emerald-400 animate-pulse"></span>
      Gateway Connected
      <span class="text-[10px] text-slate-400 ml-1">▼</span>
    </button>

    <!-- Hover Dropdown Menu for Navigation & Endpoint Info -->
    <div class="absolute right-0 top-full mt-2 w-72 bg-slate-900 border border-slate-800 rounded-2xl shadow-2xl p-3 hidden group-hover:block transition-all z-50">
      <!-- Gateway Endpoint Info Inside Dropdown -->
      <div class="p-2.5 mb-2 bg-slate-950 rounded-xl border border-slate-800 space-y-1">
        <div class="text-[10px] font-bold uppercase tracking-wider text-emerald-400 flex items-center gap-1.5">
          <span class="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse"></span>
          Gateway Connected
        </div>
        <div class="text-[10px] text-slate-400">Access Endpoint:</div>
        <div class="text-[10px] font-mono text-blue-400 bg-blue-500/10 p-1.5 rounded-lg border border-blue-500/20 break-all select-all">
          {window.location.protocol}//{window.location.hostname}:8001/api/v1/client/
        </div>
      </div>

      <div class="text-[10px] font-bold uppercase tracking-wider text-slate-500 px-2 py-1">Navigation Tabs</div>
      <button 
        on:click={openChat}
        class="w-full flex items-center justify-between px-3 py-2 rounded-xl text-xs font-medium transition-all {activeTab === 'chat' ? 'bg-blue-600 text-white' : 'text-slate-300 hover:bg-slate-800'}"
      >
        <span class="flex items-center gap-2.5"><Bot class="w-4 h-4" /> Ask AI</span>
        <span class="text-[9px] px-1.5 py-0.5 rounded-full bg-blue-500/20 text-blue-300 font-bold">AI</span>
      </button>
      <button
        on:click={() => selectTab('mcps')}
        class="w-full flex items-center justify-between px-3 py-2 rounded-xl text-xs font-medium transition-all {activeTab === 'mcps' ? 'bg-purple-600 text-white' : 'text-slate-300 hover:bg-slate-800'}"
      >
        <span class="flex items-center gap-2.5"><Cpu class="w-4 h-4" /> MCP Integrations</span>
        <span class="text-[10px] font-bold text-purple-400">{mcpsList.length}</span>
      </button>
      <button
        on:click={() => selectTab('key_info')}
        class="w-full flex items-center gap-2.5 px-3 py-2 rounded-xl text-xs font-medium transition-all {activeTab === 'key_info' ? 'bg-blue-600 text-white' : 'text-slate-300 hover:bg-slate-800'}"
      >
        <Key class="w-4 h-4" /> My Credentials
      </button>
    </div>
  </div>
</div>
