<script>
  import { Bot, Send, Loader2 } from '@lucide/svelte';

  export let chatMessages = [];
  export let chatInput = '';
  export let chatSending = false;
  export let chatError = '';
  export let chatScrollEl = null;
  export let sendChatMessage = () => {};
  export let handleConnectSuggestion = () => {};
</script>

<div class="flex-1 flex flex-col min-h-0 w-full h-full">
  {#if chatMessages.length === 0}
    <!-- Initial Centered Query View -->
    <div class="flex-1 flex flex-col items-center justify-center max-w-3xl mx-auto text-center px-4 w-full my-auto">
      <div class="w-12 h-12 rounded-2xl bg-gradient-to-tr from-blue-600 to-indigo-600 flex items-center justify-center text-white shadow-xl shadow-blue-500/20 mb-4">
        <Bot class="w-6 h-6" />
      </div>
      <h1 class="text-2xl font-bold text-white tracking-tight mb-2">What would you like to ask?</h1>
      <p class="text-sm text-slate-400 mb-8">Ask anything in plain English — assistant executes connected tools & replies instantly.</p>

      <!-- Centered Query Input Box -->
      <div class="w-full bg-slate-900/40 rounded-2xl p-3 shadow-2xl backdrop-blur-xl border border-slate-800/80 focus-within:border-blue-500/80 transition-all">
        <textarea
          bind:value={chatInput}
          rows="2"
          placeholder="Type your request… (Enter to send, Shift+Enter for newline)"
          class="w-full bg-transparent border-none text-sm text-white placeholder-slate-500 focus:outline-none resize-none px-1"
          on:keydown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendChatMessage(); } }}
        ></textarea>
        <div class="flex justify-end pt-1">
          <button
            on:click={sendChatMessage}
            disabled={chatSending || !chatInput.trim()}
            class="px-4 py-2 bg-blue-600 hover:bg-blue-500 text-white font-semibold text-xs rounded-xl shadow-lg shadow-blue-600/30 transition-all flex items-center gap-2 disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
          >
            <Send class="w-3.5 h-3.5" /> Ask AI
          </button>
        </div>
        {#if chatError}<p class="mt-2 text-xs text-rose-400 text-left px-1">{chatError}</p>{/if}
      </div>
    </div>
  {:else}
    <!-- Active Thread View with Bottom Input -->
    <div class="flex-1 flex flex-col min-h-0 max-w-4xl mx-auto w-full h-full">
      <!-- Messages -->
      <div class="flex-1 min-h-0 overflow-y-auto px-2 py-4 space-y-5" bind:this={chatScrollEl}>
        {#each chatMessages as msg}
          <div class="flex {msg.role === 'user' ? 'justify-end' : 'justify-start'}">
            <div class="max-w-[85%] rounded-2xl px-4 py-3 text-sm shadow-md {msg.role === 'user' ? 'bg-blue-600 text-white rounded-br-xs' : 'bg-slate-900/40 border border-slate-800/80 backdrop-blur-md text-slate-200 rounded-bl-xs'}">
              <div class="whitespace-pre-wrap break-words leading-relaxed">{msg.text}</div>
              {#if msg.suggested_connection}
                <div class="mt-3">
                  <button 
                    on:click={() => handleConnectSuggestion(msg.suggested_connection)}
                    class="inline-flex items-center gap-1.5 px-3 py-1.5 bg-blue-600 hover:bg-blue-500 text-white text-xs font-semibold rounded-lg shadow-md transition-all cursor-pointer"
                  >
                    Connect {msg.suggested_connection}
                  </button>
                </div>
              {/if}
              {#if msg.tool_calls && msg.tool_calls.length}
                <div class="mt-2.5 pt-2 border-t border-slate-800/60 space-y-1">
                  {#each msg.tool_calls as tc, i}
                    <div class="text-[10px] font-mono text-slate-400 flex items-center gap-1.5">
                      <span class="text-slate-500">#{i + 1}</span> ⚙️ {tc.mcp_name} → <span class="text-blue-400">{tc.tool_name}</span>
                    </div>
                  {/each}
                </div>
              {:else if msg.tool_call}
                <div class="mt-2.5 pt-2 border-t border-slate-800/60 text-[10px] font-mono text-slate-400 flex items-center gap-1.5">
                  ⚙️ {msg.tool_call.mcp_name} → <span class="text-blue-400">{msg.tool_call.tool_name}</span>
                </div>
              {/if}
              {#if msg.tool_result}
                <details class="mt-2">
                  <summary class="text-[10px] text-slate-500 hover:text-slate-400 cursor-pointer transition-colors">Raw tool result ({msg.tool_calls?.length || 1} step{(msg.tool_calls?.length || 1) > 1 ? 's' : ''})</summary>
                  <pre class="mt-1 text-[10px] text-emerald-400 font-mono whitespace-pre-wrap break-all max-h-40 overflow-y-auto bg-slate-950/80 p-2 rounded-lg border border-slate-800/50">{msg.tool_result}</pre>
                </details>
              {/if}
            </div>
          </div>
        {/each}
        {#if chatSending}
          <div class="flex justify-start">
            <div class="bg-slate-900/40 border border-slate-800/80 backdrop-blur-md rounded-2xl rounded-bl-xs px-4 py-3 text-sm text-slate-400 flex items-center gap-2.5 shadow-md">
              <Loader2 class="w-4 h-4 animate-spin text-blue-400" /> Thinking…
            </div>
          </div>
        {/if}
      </div>

      <!-- Input at Bottom -->
      <div class="pt-3 pb-2 px-1">
        <div class="bg-slate-900/40 rounded-2xl p-2.5 shadow-2xl backdrop-blur-xl border border-slate-800/80 focus-within:border-blue-500/80 transition-all flex items-center gap-2">
          <textarea
            bind:value={chatInput}
            rows="1"
            placeholder="Type a message…"
            class="flex-1 bg-transparent border-none text-sm text-white placeholder-slate-500 focus:outline-none resize-none px-2 py-1"
            on:keydown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendChatMessage(); } }}
          ></textarea>
          <button
            on:click={sendChatMessage}
            disabled={chatSending || !chatInput.trim()}
            class="p-2.5 bg-blue-600 hover:bg-blue-500 text-white rounded-xl shadow-md transition-all disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer shrink-0"
          >
            <Send class="w-4 h-4" />
          </button>
        </div>
        {#if chatError}<p class="mt-1 text-xs text-rose-400 px-2">{chatError}</p>{/if}
      </div>
    </div>
  {/if}
</div>
