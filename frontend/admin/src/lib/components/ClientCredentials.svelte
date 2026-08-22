<script>
  import { Plus, Key, Copy, Check, Trash2, ShieldCheck, ExternalLink } from '@lucide/svelte';
  import Modal from './Modal.svelte';

  export let credentials = [];
  export let token = "";
  export let onRefresh = () => {};

  let isModalOpen = false;
  let formClientName = "";
  let generatedRawKey = "";
  let errorMsg = "";
  let loading = false;
  let copiedKey = false;
  let copiedRowId = null;

  async function copyRowKey(c) {
    if (!c.api_key_raw) return;
    try {
      await navigator.clipboard.writeText(c.api_key_raw);
      copiedRowId = c.id;
      setTimeout(() => copiedRowId = null, 2000);
    } catch (err) {
      alert("Could not copy API key");
    }
  }

  function openCreateModal() {
    formClientName = "";
    generatedRawKey = "";
    errorMsg = "";
    copiedKey = false;
    isModalOpen = true;
  }

  async function handleGenerateKey() {
    if (!formClientName) {
      errorMsg = "Please enter a Client / Application Name";
      return;
    }
    loading = true;
    errorMsg = "";
    try {
      const res = await fetch('/api/v1/credentials', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Authorization': `Bearer ${token}`
        },
        body: JSON.stringify({
          client_name: formClientName,
          scopes: { tools: ["*"], mcps: ["*"], services: ["*"] }
        })
      });

      if (!res.ok) {
        const data = await res.json();
        throw new Error(data.detail || "Failed to generate Client Key");
      }

      const data = await res.json();
      generatedRawKey = data.api_key_raw;
      await onRefresh();
    } catch (err) {
      errorMsg = err.message;
    } finally {
      loading = false;
    }
  }

  function copyToClipboard(text) {
    navigator.clipboard.writeText(text);
    copiedKey = true;
    setTimeout(() => copiedKey = false, 2000);
  }

  async function handleRevoke(credId, name) {
    if (!confirm(`Revoke Client Credential for "${name}"? Client apps using this key will be blocked immediately.`)) return;
    try {
      await fetch(`/api/v1/credentials/${credId}`, {
        method: 'DELETE',
        headers: { 'Authorization': `Bearer ${token}` }
      });
      await onRefresh();
    } catch (err) {
      alert("Error revoking credential");
    }
  }
</script>

<div class="space-y-6">
  <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
    <div>
      <h2 class="text-xl font-bold text-white flex items-center gap-2">
        <Key class="w-6 h-6 text-indigo-400" />
        Client API Credentials & Keys
      </h2>
      <p class="text-sm text-slate-400">Issue client API keys for external applications, agents, and developers to use Admin-created services.</p>
    </div>
    <button 
      on:click={openCreateModal}
      class="inline-flex items-center gap-2 px-4 py-2.5 bg-indigo-600 hover:bg-indigo-500 text-white text-sm font-semibold rounded-xl shadow-lg transition-all"
    >
      <Plus class="w-4 h-4" />
      Generate Client API Key
    </button>
  </div>

  <!-- Client Keys Table -->
  <div class="bg-slate-900/70 border border-slate-800 rounded-2xl overflow-hidden shadow-xl">
    <div class="overflow-x-auto">
      <table class="w-full text-left text-sm text-slate-300">
        <thead class="bg-slate-950/80 text-xs font-semibold uppercase tracking-wider text-slate-400 border-b border-slate-800">
          <tr>
            <th class="px-6 py-4">Client / Application Name</th>
            <th class="px-6 py-4">API Key</th>
            <th class="px-6 py-4">Status</th>
            <th class="px-6 py-4">Created</th>
            <th class="px-6 py-4 text-right">Actions</th>
          </tr>
        </thead>
        <tbody class="divide-y divide-slate-800/60">
          {#if credentials.length === 0}
            <tr>
              <td colspan="5" class="px-6 py-8 text-center text-slate-500">
                No Client API keys issued yet. Click "Generate Client API Key" to issue a credential.
              </td>
            </tr>
          {/if}
          {#each credentials as c}
            <tr class="hover:bg-slate-800/40 transition-colors">
              <td class="px-6 py-4 font-medium text-white">
                <div class="font-semibold text-white">{c.client_name}</div>
                <div class="text-xs text-slate-400">ID: #{c.id}</div>
              </td>
              <td class="px-6 py-4 font-mono text-xs text-indigo-300">
                <div class="flex items-center gap-2">
                  <span>{c.api_key_masked}</span>
                  {#if c.api_key_raw}
                    <button
                      on:click={() => copyRowKey(c)}
                      class="p-1.5 text-slate-400 hover:text-indigo-300 hover:bg-slate-800 rounded-lg transition-colors"
                      title="Copy API key"
                    >
                      {#if copiedRowId === c.id}
                        <Check class="w-3.5 h-3.5 text-emerald-400" />
                      {:else}
                        <Copy class="w-3.5 h-3.5" />
                      {/if}
                    </button>
                  {/if}
                </div>
              </td>
              <td class="px-6 py-4">
                {#if c.is_active}
                  <span class="inline-flex items-center gap-1.5 px-2.5 py-1 text-xs font-medium text-emerald-400 bg-emerald-500/10 border border-emerald-500/20 rounded-md">
                    <ShieldCheck class="w-3.5 h-3.5" /> Active
                  </span>
                {:else}
                  <span class="inline-flex items-center gap-1.5 px-2.5 py-1 text-xs font-medium text-rose-400 bg-rose-500/10 border border-rose-500/20 rounded-md">
                    Revoked
                  </span>
                {/if}
              </td>
              <td class="px-6 py-4 text-xs text-slate-400">
                {new Date(c.created_at).toLocaleDateString()}
              </td>
              <td class="px-6 py-4 text-right">
                <button 
                  on:click={() => handleRevoke(c.id, c.client_name)}
                  class="p-1.5 text-slate-400 hover:text-rose-400 hover:bg-slate-800 rounded-lg transition-colors"
                  title="Revoke key"
                >
                  <Trash2 class="w-4 h-4" />
                </button>
              </td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  </div>
</div>

<!-- Generate Key Modal -->
<Modal isOpen={isModalOpen} title="Generate Client API Credential" onClose={() => isModalOpen = false}>
  {#if errorMsg}
    <div class="p-3 bg-rose-500/10 border border-rose-500/30 rounded-xl text-rose-400 text-sm">
      {errorMsg}
    </div>
  {/if}

  <div class="space-y-4">
    {#if !generatedRawKey}
      <div>
        <label for="cred-client-name" class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Client / App Name</label>
        <input id="cred-client-name"
          type="text" 
          bind:value={formClientName}
          placeholder="e.g. Agent Client App #1"
          class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-sm text-white focus:outline-none focus:border-indigo-500"
        />
      </div>
      <p class="text-xs text-slate-400">
        Clients will send this API key in the <span class="font-mono text-indigo-300">X-Client-Key</span> HTTP header to authenticate with <span class="font-mono text-indigo-300">/api/v1/client/...</span>.
      </p>
    {:else}
      <div class="p-4 bg-emerald-500/10 border border-emerald-500/30 rounded-2xl space-y-3">
        <div class="flex items-center gap-2 text-emerald-400 font-semibold text-sm">
          <ShieldCheck class="w-5 h-5" /> Client API Key Generated!
        </div>
        <p class="text-xs text-slate-300">
          Make sure to copy your API key now. You will not be able to see the full key again!
        </p>

        <div class="flex items-center gap-2 bg-slate-950 p-3 rounded-xl border border-slate-800 font-mono text-xs text-indigo-300">
          <span class="truncate flex-1">{generatedRawKey}</span>
          <button 
            on:click={() => copyToClipboard(generatedRawKey)}
            class="px-3 py-1.5 bg-indigo-600 hover:bg-indigo-500 text-white rounded-lg transition-colors flex items-center gap-1 font-sans text-xs"
          >
            {#if copiedKey}<Check class="w-3.5 h-3.5" /> Copied{:else}<Copy class="w-3.5 h-3.5" /> Copy Key{/if}
          </button>
        </div>
      </div>
    {/if}
  </div>

  <div class="flex justify-end gap-3 pt-4 border-t border-slate-800">
    <button 
      on:click={() => isModalOpen = false}
      class="px-4 py-2 bg-slate-800 text-slate-300 text-sm font-semibold rounded-xl"
    >
      {generatedRawKey ? "Done" : "Cancel"}
    </button>
    {#if !generatedRawKey}
      <button 
        on:click={handleGenerateKey}
        disabled={loading}
        class="px-5 py-2 bg-indigo-600 hover:bg-indigo-500 text-white text-sm font-semibold rounded-xl shadow-lg disabled:opacity-50"
      >
        {loading ? "Generating..." : "Generate Key"}
      </button>
    {/if}
  </div>
</Modal>
