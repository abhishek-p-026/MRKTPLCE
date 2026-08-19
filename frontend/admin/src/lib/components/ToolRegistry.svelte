<script>
  import { Plus, Wrench, Play, Trash2, Code2 } from '@lucide/svelte';
  import Modal from './Modal.svelte';

  export let tools = [];
  export let token = "";
  export let onRefresh = () => {};

  let isModalOpen = false;
  let isTestModalOpen = false;
  let selectedToolForTest = null;
  let testParamsJson = '{"query": "Agent orchestration open source"}';
  let testResult = null;

  let formName = "";
  let formSlug = "";
  let formDesc = "";
  let formCategory = "Web Search";
  let formExecType = "python_script";
  let formCode = "";
  let formParamsSchema = '{"type": "object", "properties": {"query": {"type": "string"}}}';
  let errorMsg = "";
  let loading = false;

  function openCreateModal() {
    formName = "";
    formSlug = "";
    formDesc = "";
    formCategory = "General";
    formExecType = "python_script";
    formCode = "";
    formParamsSchema = '{"type": "object"}';
    errorMsg = "";
    isModalOpen = true;
  }

  async function handleSave() {
    loading = true;
    errorMsg = "";
    try {
      let parsedSchema = {};
      try {
        parsedSchema = JSON.parse(formParamsSchema);
      } catch (e) {
        throw new Error("Invalid parameters JSON schema");
      }

      const body = {
        name: formName,
        slug: formSlug || formName.toLowerCase().replace(/\s+/g, '-'),
        description: formDesc,
        category: formCategory,
        execution_type: formExecType,
        code_snippet: formCode,
        parameters_schema: parsedSchema,
        status: "active",
        is_official: true
      };

      const res = await fetch('/api/v1/tools', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Authorization': `Bearer ${token}`
        },
        body: JSON.stringify(body)
      });

      if (!res.ok) {
        const data = await res.json();
        throw new Error(data.detail || "Failed to create tool");
      }

      isModalOpen = false;
      await onRefresh();
    } catch (err) {
      errorMsg = err.message;
    } finally {
      loading = false;
    }
  }

  async function openTestModal(tool) {
    selectedToolForTest = tool;
    testParamsJson = JSON.stringify({ query: "Agent marketplace testing" }, null, 2);
    testResult = null;
    isTestModalOpen = true;
  }

  async function handleRunTest() {
    if (!selectedToolForTest) return;
    loading = true;
    try {
      let parsed = {};
      try { parsed = JSON.parse(testParamsJson); } catch (e) {}
      const res = await fetch(`/api/v1/tools/${selectedToolForTest.id}/test`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Authorization': `Bearer ${token}`
        },
        body: JSON.stringify({ params: parsed })
      });
      const data = await res.json();
      testResult = data;
    } catch (err) {
      testResult = { error: err.message };
    } finally {
      loading = false;
    }
  }

  async function handleDelete(tool) {
    if (!confirm(`Delete tool ${tool.name}?`)) return;
    try {
      await fetch(`/api/v1/tools/${tool.id}`, {
        method: 'DELETE',
        headers: { 'Authorization': `Bearer ${token}` }
      });
      await onRefresh();
    } catch (err) {
      alert("Error deleting tool");
    }
  }
</script>

<div class="space-y-6">
  <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
    <div>
      <h2 class="text-xl font-bold text-white flex items-center gap-2">
        <Wrench class="w-6 h-6 text-emerald-400" />
        Open Source Tools Registry
      </h2>
      <p class="text-sm text-slate-400">Register Python scripts, Docker tools, and custom function definitions for agent execution.</p>
    </div>
    <button 
      on:click={openCreateModal}
      class="inline-flex items-center gap-2 px-4 py-2.5 bg-emerald-600 hover:bg-emerald-500 text-white text-sm font-semibold rounded-xl shadow-lg transition-all"
    >
      <Plus class="w-4 h-4" />
      Register New Tool
    </button>
  </div>

  <!-- Tools Grid -->
  <div class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-5">
    {#each tools as t}
      <div class="bg-slate-900/70 border border-slate-800 hover:border-slate-700 rounded-2xl p-5 flex flex-col justify-between space-y-4 shadow-xl">
        <div>
          <div class="flex items-start justify-between gap-2">
            <div>
              <span class="px-2 py-0.5 text-[10px] font-semibold text-emerald-400 bg-emerald-500/10 border border-emerald-500/20 rounded">
                {t.category}
              </span>
              <h3 class="mt-2 text-base font-bold text-white">{t.name}</h3>
              <p class="text-xs text-slate-500 font-mono">slug: {t.slug}</p>
            </div>
            <span class="text-xs px-2 py-1 bg-slate-800 text-slate-300 rounded font-medium">
              {t.execution_type}
            </span>
          </div>

          <p class="mt-3 text-xs text-slate-300 line-clamp-3">
            {t.description}
          </p>

          {#if t.code_snippet}
            <div class="mt-3 p-2 bg-slate-950 rounded-lg border border-slate-800 font-mono text-[11px] text-slate-400 overflow-x-auto max-h-24">
              <pre>{t.code_snippet}</pre>
            </div>
          {/if}
        </div>

        <div class="flex items-center justify-between pt-3 border-t border-slate-800 text-xs">
          <span class="text-slate-400 font-medium">Status: <span class="text-emerald-400">{t.status}</span></span>
          <div class="flex items-center gap-2">
            <button 
              on:click={() => openTestModal(t)}
              class="px-2.5 py-1.5 bg-indigo-600/20 hover:bg-indigo-600 text-indigo-300 hover:text-white rounded-lg transition-colors flex items-center gap-1 font-semibold"
            >
              <Play class="w-3.5 h-3.5" /> Test Tool
            </button>
            <button 
              on:click={() => handleDelete(t)}
              class="p-1.5 text-slate-400 hover:text-rose-400 hover:bg-slate-800 rounded-lg transition-colors"
            >
              <Trash2 class="w-4 h-4" />
            </button>
          </div>
        </div>
      </div>
    {/each}
  </div>
</div>

<!-- Add Tool Modal -->
<Modal isOpen={isModalOpen} title="Register Open Source Tool" onClose={() => isModalOpen = false}>
  {#if errorMsg}
    <div class="p-3 bg-rose-500/10 border border-rose-500/30 rounded-xl text-rose-400 text-sm">
      {errorMsg}
    </div>
  {/if}

  <div class="space-y-4">
    <div class="grid grid-cols-2 gap-4">
      <div>
        <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Tool Name</label>
        <input 
          type="text" 
          bind:value={formName}
          placeholder="e.g. Tavily Web Search"
          class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-sm text-white focus:outline-none focus:border-emerald-500"
        />
      </div>
      <div>
        <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Category</label>
        <input 
          type="text" 
          bind:value={formCategory}
          placeholder="e.g. Search, Code, Finance"
          class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-sm text-white focus:outline-none focus:border-emerald-500"
        />
      </div>
    </div>

    <div>
      <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Description</label>
      <textarea 
        bind:value={formDesc}
        rows="2"
        placeholder="Explain tool behavior and inputs..."
        class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-sm text-white focus:outline-none focus:border-emerald-500"
      ></textarea>
    </div>

    <div>
      <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Execution Mode</label>
      <select 
        bind:value={formExecType}
        class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-sm text-white focus:outline-none focus:border-emerald-500"
      >
        <option value="python_script">Python Script</option>
        <option value="builtin_function">Builtin Function</option>
        <option value="docker_container">Docker Container</option>
      </select>
    </div>

    <div>
      <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Code Snippet / Command</label>
      <textarea 
        bind:value={formCode}
        rows="3"
        placeholder="Python code or shell command..."
        class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-xs font-mono text-emerald-400 focus:outline-none focus:border-emerald-500"
      ></textarea>
    </div>

    <div>
      <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Parameters JSON Schema</label>
      <textarea 
        bind:value={formParamsSchema}
        rows="3"
        class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-xs font-mono text-indigo-300 focus:outline-none focus:border-emerald-500"
      ></textarea>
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
      class="px-5 py-2 bg-emerald-600 hover:bg-emerald-500 text-white text-sm font-semibold rounded-xl shadow-lg disabled:opacity-50"
    >
      {loading ? "Registering..." : "Save Tool"}
    </button>
  </div>
</Modal>

<!-- Test Tool Modal -->
<Modal isOpen={isTestModalOpen} title="Test Tool Execution - {selectedToolForTest?.name || ''}" onClose={() => isTestModalOpen = false}>
  <div class="space-y-4">
    <div>
      <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Input Parameters (JSON)</label>
      <textarea 
        bind:value={testParamsJson}
        rows="3"
        class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-xs font-mono text-amber-300 focus:outline-none focus:border-indigo-500"
      ></textarea>
    </div>

    <button 
      on:click={handleRunTest}
      disabled={loading}
      class="w-full py-2.5 bg-indigo-600 hover:bg-indigo-500 text-white font-semibold text-sm rounded-xl flex items-center justify-center gap-2"
    >
      <Play class="w-4 h-4" /> Run Test Execution
    </button>

    {#if testResult}
      <div class="mt-4 p-4 bg-slate-950 rounded-xl border border-slate-800 font-mono text-xs text-slate-300 space-y-2">
        <div class="text-xs font-semibold text-emerald-400 uppercase">Test Execution Result:</div>
        <pre class="overflow-x-auto">{JSON.stringify(testResult, null, 2)}</pre>
      </div>
    {/if}
  </div>
</Modal>
