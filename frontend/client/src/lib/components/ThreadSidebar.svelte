<script>
  import { PanelLeftClose, PanelLeftOpen, Plus, MessageSquare } from '@lucide/svelte';

  export let chatThreads = [];
  export let currentThreadId = null;
  export let chatLoadingThreads = false;
  export let newChat = () => {};
  export let openThread = (id) => {};

  let isCollapsed = false;

  function toggleCollapse() {
    isCollapsed = !isCollapsed;
  }
</script>

{#if isCollapsed}
  <!-- Collapsed Sidebar (Thin Strip) -->
  <aside class="w-12 shrink-0 hidden md:flex flex-col items-center py-3 min-h-0 rounded-2xl bg-slate-900/60 border border-slate-800/60 transition-all duration-200 justify-between">
    <div class="flex flex-col items-center gap-3">
      <button
        on:click={toggleCollapse}
        class="p-2 rounded-xl text-slate-400 hover:text-white hover:bg-slate-800 transition-colors cursor-pointer"
        title="Expand History"
      >
        <PanelLeftOpen class="w-4 h-4" />
      </button>

      <button
        on:click={newChat}
        class="p-2 rounded-xl bg-blue-600 hover:bg-blue-500 text-white transition-colors cursor-pointer shadow-md"
        title="New Chat"
      >
        <Plus class="w-4 h-4" />
      </button>
    </div>

    <div class="flex flex-col items-center gap-1" title="{chatThreads.length} saved chats">
      <MessageSquare class="w-4 h-4 text-slate-500" />
      <span class="text-[10px] font-bold text-slate-400">{chatThreads.length}</span>
    </div>
  </aside>
{:else}
  <!-- Expanded Sidebar -->
  <aside class="w-64 shrink-0 hidden md:flex flex-col min-h-0 rounded-2xl bg-slate-900/60 border border-slate-800/60 overflow-hidden transition-all duration-200">
    <div class="p-3 border-b border-slate-800 flex items-center justify-between">
      <div class="flex items-center gap-2">
        <button
          on:click={toggleCollapse}
          class="p-1 text-slate-400 hover:text-white hover:bg-slate-800 rounded-lg transition-colors cursor-pointer"
          title="Collapse History"
        >
          <PanelLeftClose class="w-4 h-4" />
        </button>
        <span class="text-xs font-semibold text-slate-300 uppercase tracking-wider">History</span>
      </div>
      <button on:click={newChat} class="text-[10px] px-2.5 py-1 rounded-lg bg-blue-600 hover:bg-blue-500 text-white font-medium transition-all cursor-pointer shadow-sm">
        New chat
      </button>
    </div>
    <div class="flex-1 overflow-y-auto p-2 space-y-1">
      {#if chatLoadingThreads && chatThreads.length === 0}
        <div class="text-[11px] text-slate-500 text-center py-4">Loading…</div>
      {:else if chatThreads.length === 0}
        <div class="text-[11px] text-slate-500 text-center py-4">No saved chats yet</div>
      {:else}
        {#each chatThreads as thread}
          <button
            on:click={() => openThread(thread.thread_id)}
            class="w-full text-left px-2.5 py-2 rounded-lg transition-all cursor-pointer {currentThreadId === thread.thread_id ? 'bg-blue-600/20 border border-blue-500/40' : 'hover:bg-slate-800 border border-transparent'}"
          >
            <div class="text-xs text-slate-200 truncate">{thread.title || 'Untitled chat'}</div>
            <div class="text-[10px] text-slate-500 truncate mt-0.5">
              {thread.message_count} messages · {new Date(thread.updated_at).toLocaleString()}
            </div>
          </button>
        {/each}
      {/if}
    </div>
  </aside>
{/if}
