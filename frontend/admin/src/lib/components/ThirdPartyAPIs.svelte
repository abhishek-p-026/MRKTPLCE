<script>
  import { Plus, Network, Key, Trash2, Send, Check } from '@lucide/svelte';
  import Modal from './Modal.svelte';

  export let apis = [];
  export let token = "";
  export let onRefresh = () => {};

  let isModalOpen = false;
  let isTestModalOpen = false;
  let selectedApiForTest = null;
  let testResult = null;

  let formName = "";
  let formSlug = "";
  let formProvider = "OpenAI";
  let formBaseUrl = "https://api.openai.com/v1";
  let formAuthType = "bearer";
  let formHeaderKey = "Authorization";
  let formApiKey = "";
  let formRpm = 60;
  let errorMsg = "";
  let loading = false;

  function openCreateModal() {
    formName = "";
    formSlug = "";
    formProvider = "OpenAI";
    formBaseUrl = "https://api.openai.com/v1";
    formAuthType = "bearer";
    formHeaderKey = "Authorization";
    formApiKey = "";
    formRpm = 60;
    errorMsg = "";
    isModalOpen = true;
  }

  async function handleSave() {
    loading = true;
    errorMsg = "";
    try {
      if (!formApiKey) throw new Error("API Key is required");

      const body = {
        service_name: formName,
        slug: formSlug || formName.toLowerCase().replace(/\s+/g, '-'),
        provider: formProvider,
        base_url: formBaseUrl,
        auth_type: formAuthType,
        auth_header_key: formHeaderKey,
        api_key: formApiKey,
        rate_limit_rpm: Number(formRpm),
        status: "active"
      };

      const res = await fetch('/api/v1/third-party-apis', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Authorization': `Bearer ${token}`
        },
        body: JSON.stringify(body)
      });

      if (!res.ok) {
        const data = await res.json();
        throw new Error(data.detail || "Failed to register Third-Party API");
      }

      isModalOpen = false;
      await onRefresh();
    } catch (err) {
      errorMsg = err.message;
    } finally {
      loading = false;
    }
  }

  function openTestModal(apiObj) {
    selectedApiForTest = apiObj;
    testResult = null;
    isTestModalOpen = true;
  }

  async function handleTestAPI() {
    if (!selectedApiForTest) return;
    loading = true;
    try {
      const res = await fetch(`/api/v1/third-party-apis/${selectedApiForTest.id}/test`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Authorization': `Bearer ${token}`
        },
        body: JSON.stringify({ endpoint_path: "/models", method: "GET" })
      });
      const data = await res.json();
      testResult = data;
    } catch (err) {
      testResult = { error: err.message };
    } finally {
      loading = false;
    }
  }

  async function handleDelete(apiId) {
    if (!confirm("Remove this 3rd Party API key configuration?")) return;
    try {
      await fetch(`/api/v1/third-party-apis/${apiId}`, {
        method: 'DELETE',
        headers: { 'Authorization': `Bearer ${token}` }
      });
      await onRefresh();
    } catch (err) {
      alert("Error deleting API key");
    }
  }
</script>

<div class="space-y-6">
  <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
    <div>
      <h2 class="text-xl font-bold text-white flex items-center gap-2">
        <Network class="w-6 h-6 text-amber-400" />
        3rd Party APIs & Service Keys
      </h2>
      <p class="text-sm text-slate-400">Manage LLM Providers (OpenAI, Anthropic, Cohere) and external REST API credentials securely.</p>
    </div>
    <button 
      on:click={openCreateModal}
      class="inline-flex items-center gap-2 px-4 py-2.5 bg-amber-600 hover:bg-amber-500 text-white text-sm font-semibold rounded-xl shadow-lg transition-all"
    >
      <Plus class="w-4 h-4" />
      Register 3rd Party API
    </button>
  </div>

  <!-- API Cards Grid -->
  <div class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-5">
    {#each apis as a}
      <div class="bg-slate-900/70 border border-slate-800 hover:border-slate-700 rounded-2xl p-5 flex flex-col justify-between space-y-4 shadow-xl">
        <div>
          <div class="flex items-start justify-between gap-2">
            <div>
              <span class="px-2 py-0.5 text-[10px] font-semibold text-amber-400 bg-amber-500/10 border border-amber-500/20 rounded">
                {a.provider}
              </span>
              <h3 class="mt-2 text-base font-bold text-white">{a.service_name}</h3>
            </div>
            <span class="text-xs px-2 py-1 bg-slate-800 text-slate-300 rounded font-medium">
              {a.auth_type.toUpperCase()}
            </span>
          </div>

          <div class="mt-3 p-2 bg-slate-950 rounded-lg border border-slate-800 font-mono text-[11px] text-slate-400 truncate">
            {a.base_url}
          </div>

          <div class="mt-3 flex items-center gap-2 text-xs">
            <Key class="w-4 h-4 text-amber-400" />
            <span class="font-mono text-slate-300">{a.api_key_masked}</span>
          </div>

          <div class="mt-2 text-xs text-slate-400">
            Rate Limit: <span class="text-white font-medium">{a.rate_limit_rpm} RPM</span>
          </div>
        </div>

        <div class="flex items-center justify-between pt-3 border-t border-slate-800 text-xs">
          <button 
            on:click={() => openTestModal(a)}
            class="px-3 py-1.5 bg-amber-600/20 hover:bg-amber-600 text-amber-300 hover:text-white rounded-lg transition-colors flex items-center gap-1.5 font-semibold"
          >
            <Send class="w-3.5 h-3.5" /> Test API Key
          </button>

          <button 
            on:click={() => handleDelete(a.id)}
            class="p-1.5 text-slate-400 hover:text-rose-400 hover:bg-slate-800 rounded-lg transition-colors"
          >
            <Trash2 class="w-4 h-4" />
          </button>
        </div>
      </div>
    {/each}
  </div>
</div>

<!-- Add API Modal -->
<Modal isOpen={isModalOpen} title="Register 3rd Party API Service" onClose={() => isModalOpen = false}>
  {#if errorMsg}
    <div class="p-3 bg-rose-500/10 border border-rose-500/30 rounded-xl text-rose-400 text-sm">
      {errorMsg}
    </div>
  {/if}

  <div class="space-y-4">
    <div class="grid grid-cols-2 gap-4">
      <div>
        <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Service Name</label>
        <input 
          type="text" 
          bind:value={formName}
          placeholder="e.g. My Custom Service"
          class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-sm text-white focus:outline-none focus:border-amber-500"
        />
      </div>
      <div>
        <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Provider</label>
        <input 
          type="text" 
          bind:value={formProvider}
          placeholder="Custom, OpenAI, Anthropic"
          class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-sm text-white focus:outline-none focus:border-amber-500"
        />
      </div>
    </div>

    <div>
      <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Base Endpoint URL</label>
      <input 
        type="text" 
        bind:value={formBaseUrl}
        placeholder="https://api.openai.com/v1"
        class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-sm text-white focus:outline-none focus:border-amber-500 font-mono"
      />
    </div>

    <div>
      <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">API Key / Secret</label>
      <input 
        type="password" 
        bind:value={formApiKey}
        placeholder="sk-proj-..."
        class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-sm text-amber-300 focus:outline-none focus:border-amber-500 font-mono"
      />
    </div>

    <div class="grid grid-cols-2 gap-4">
      <div>
        <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Auth Type</label>
        <select 
          bind:value={formAuthType}
          class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-sm text-white focus:outline-none focus:border-amber-500"
        >
          <option value="bearer">Bearer Token (Authorization: Bearer key)</option>
          <option value="header_api_key">Header Key (x-api-key: key)</option>
          <option value="query_param">Query Parameter (?api_key=key)</option>
        </select>
      </div>

      <div>
        <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Rate Limit (RPM)</label>
        <input 
          type="number" 
          bind:value={formRpm}
          class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-sm text-white focus:outline-none focus:border-amber-500"
        />
      </div>
    </div>
  </div>

  <div class="flex justify-end gap-3 pt-4 border-t border-slate-800">
    <button 
      on:click={() => isModalOpen = false}
      class="px-4 py-2 bg-slate-800 text-slate-300 text-sm font-semibold rounded-xl"
    >
      Cancel
    </button>
    <button 
      on:click={handleSave}
      disabled={loading}
      class="px-5 py-2 bg-amber-600 hover:bg-amber-500 text-white text-sm font-semibold rounded-xl shadow-lg disabled:opacity-50"
    >
      {loading ? "Saving..." : "Save API Key"}
    </button>
  </div>
</Modal>

<!-- Test API Modal -->
<Modal isOpen={isTestModalOpen} title="Test Connection - {selectedApiForTest?.service_name || ''}" onClose={() => isTestModalOpen = false}>
  <div class="space-y-4">
    <p class="text-xs text-slate-300">
      Tests HTTP request routing to <span class="font-mono text-amber-300">{selectedApiForTest?.base_url}</span> using the configured credentials.
    </p>

    <button 
      on:click={handleTestAPI}
      disabled={loading}
      class="w-full py-2.5 bg-amber-600 hover:bg-amber-500 text-white font-semibold text-sm rounded-xl flex items-center justify-center gap-2"
    >
      <Send class="w-4 h-4" /> Send Test Handshake Request
    </button>

    {#if testResult}
      <div class="mt-4 p-4 bg-slate-950 rounded-xl border border-slate-800 font-mono text-xs text-slate-300 space-y-2">
        <div class="text-xs font-semibold text-emerald-400 uppercase">Test Request Response:</div>
        <pre class="overflow-x-auto">{JSON.stringify(testResult, null, 2)}</pre>
      </div>
    {/if}
  </div>
</Modal>
