<script>
  import { PanelLeftClose, PanelLeftOpen, Plus, MessageSquare, Trash2 } from '@lucide/svelte';

  export let chatThreads = [];
  export let currentThreadId = null;
  export let chatLoadingThreads = false;
  export let newChat = () => {};
  export let openThread = (id) => {};
  export let deleteThread = (id) => {};

  let isCollapsed = false;

  function toggleCollapse() {
    isCollapsed = !isCollapsed;
  }

  function handleDelete(e, threadId) {
    e.stopPropagation();
    if (confirm("Delete this chat session history?")) {
      deleteThread(threadId);
    }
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
          <div class="group relative flex items-center justify-between rounded-lg transition-all {currentThreadId === thread.thread_id ? 'bg-blue-600/20 border border-blue-500/40' : 'hover:bg-slate-800 border border-transparent'}">
            <button
              on:click={() => openThread(thread.thread_id)}
              class="flex-1 min-w-0 text-left px-2.5 py-2 cursor-pointer"
            >
              <div class="text-xs text-slate-200 truncate">{thread.title || 'Untitled chat'}</div>
              <div class="text-[10px] text-slate-500 truncate mt-0.5">
                {thread.message_count} messages · {new Date(thread.updated_at).toLocaleString()}
              </div>
            </button>
            <button
              on:click={(e) => handleDelete(e, thread.thread_id)}
              class="p-1.5 opacity-0 group-hover:opacity-100 text-slate-500 hover:text-rose-400 hover:bg-rose-500/10 rounded-md transition-all mr-1 cursor-pointer"
              title="Delete chat thread"
            >
              <Trash2 class="w-3.5 h-3.5" />
            </button>
          </div>
        {/each}
      {/if}
    </div>
  </aside>
{/if}
