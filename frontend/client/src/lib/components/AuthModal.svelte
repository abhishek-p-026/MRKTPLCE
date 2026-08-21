<script>
  import { Key, ShieldCheck } from '@lucide/svelte';

  export let loginKeyInput = '';
  export let loginError = '';
  export let loginLoading = false;
  export let handleClientLogin = () => {};
</script>

<div class="min-h-screen flex items-center justify-center p-4 bg-[radial-gradient(ellipse_at_top,_var(--tw-gradient-stops))] from-blue-950 via-slate-950 to-black">
  <div class="w-full max-w-md bg-slate-900/80 border border-slate-800 rounded-3xl p-8 shadow-2xl backdrop-blur-xl">
    <div class="text-center mb-8">
      <div class="inline-flex p-3 rounded-2xl bg-blue-500/10 text-blue-400 border border-blue-500/20 mb-3">
        <Key class="w-8 h-8" />
      </div>
      <h1 class="text-2xl font-bold text-white tracking-tight">Agent Client Portal</h1>
      <p class="text-xs text-slate-400 mt-1">Authenticate with your issued Client API Key to access Services, MCPs & Tools</p>
    </div>

    {#if loginError}
      <div class="mb-4 p-3 bg-rose-500/10 border border-rose-500/30 rounded-xl text-rose-400 text-xs text-center">
        {loginError}
      </div>
    {/if}

    <form on:submit|preventDefault={handleClientLogin} class="space-y-4">
      <div>
        <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Client API Key Header</label>
        <input 
          type="password" 
          bind:value={loginKeyInput}
          placeholder="mrktplc_ck_..."
          required
          class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-3 text-sm text-indigo-300 font-mono focus:outline-none focus:border-blue-500"
        />
      </div>

      <button 
        type="submit"
        disabled={loginLoading}
        class="w-full py-3 bg-blue-600 hover:bg-blue-500 text-white font-semibold text-sm rounded-xl shadow-lg shadow-blue-600/20 transition-all disabled:opacity-50 flex items-center justify-center gap-2"
      >
        <ShieldCheck class="w-4 h-4" />
        {loginLoading ? 'Authenticating...' : 'Enter Client Portal'}
      </button>
    </form>
  </div>
</div>
