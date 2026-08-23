<script>
  import { onMount, onDestroy } from 'svelte';
  import { Layers, Bot, Cpu, Key, LogOut, ShieldCheck } from '@lucide/svelte';

  // Constants & Utilities
  import { TOOL_EXAMPLES, TOOL_NOTES, WA_HINTS, WA_TOOL_NOTES } from './lib/constants/toolExamples.js';

  // Components
  import AuthModal from './lib/components/AuthModal.svelte';
  import Header from './lib/components/Header.svelte';
  import ThreadSidebar from './lib/components/ThreadSidebar.svelte';
  import ChatWindow from './lib/components/ChatWindow.svelte';
  import IntegrationGrid from './lib/components/IntegrationGrid.svelte';
  import PlaygroundModal from './lib/components/PlaygroundModal.svelte';

  let clientKey = localStorage.getItem('clientKey') || '';
  let activeTab = 'chat'; // 'apis', 'mcps', 'tools', 'chat', 'key_info'

  let loginKeyInput = '';
  let loginError = '';
  let loginLoading = false;
  let clientInfo = null;

  // Data Stores for Client
  let mcpsList = [];

  // Playground Execution State
  let selectedItem = null;
  let playgroundType = ''; // 'service', 'mcp', 'tool'
  let payloadInput = '{}';
  let executionResult = null;
  let executing = false;

  // NLP Chat State
  let chatMessages = [];
  let chatInput = '';
  let chatSending = false;
  let chatError = '';
  let chatScrollEl = null;

  // Durable chat history
  let chatThreads = [];
  let currentThreadId = null;
  let chatLoadingThreads = false;
  let chatLoadingHistory = false;

  // Generic provider connection state
  let provConfig = null;
  let provCredentials = {};
  let provStatus = null;
  let provConnecting = false;
  let provMsg = '';
  let provEnvironment = '';

  // WhatsApp QR linking state
  let waQrUrl = '';
  let waQrSrc = '';
  let waLinking = false;
  let waLinked = false;
  let waMsg = '';
  let waPoll = null;

  $: isWhatsapp = !!(selectedItem && ((selectedItem.provider || '') + ' ' + (selectedItem.name || '')).toLowerCase().includes('whatsapp'));
  let provDiscoveredTools = [];
  let selectedProvTool = '';

  let mcpDiscoveredTools = [];
  let selectedMcpTool = '';

  $: needsProviderConnect = playgroundType === 'mcp' && selectedItem
    && (selectedItem.transport_type === 'platform_internal' || selectedItem.requires_credentials === true);
  $: requiresRedirect = provConfig?.requires_redirect === true;

  onMount(async () => {
    if (clientKey) {
      await verifyAndFetchAll();
    }
    window.addEventListener('message', handleProvPopupMessage);
  });

  function handleProvPopupMessage(e) {
    if (e.data && e.data.status === 'connected' && needsProviderConnect) {
      provMsg = 'Connected';
      provFetchStatus();
      fetchAllClientData();
    }
  }

  async function handleClientLogin() {
    if (!loginKeyInput) {
      loginError = "Please enter your Client API Key (mrktplc_ck_...)";
      return;
    }
    loginLoading = true;
    loginError = '';
    try {
      const res = await fetch('/api/v1/client/auth/verify', {
        method: 'POST',
        headers: { 'X-Client-Key': loginKeyInput }
      });

      if (!res.ok) {
        const errData = await res.json();
        throw new Error(errData.detail || "Invalid Client API Key");
      }

      const data = await res.json();
      clientInfo = data;
      clientKey = loginKeyInput;
      localStorage.setItem('clientKey', clientKey);
      await fetchAllClientData();
    } catch (err) {
      loginError = err.message;
    } finally {
      loginLoading = false;
    }
  }

  function handleLogout() {
    clientKey = '';
    clientInfo = null;
    localStorage.removeItem('clientKey');
    chatMessages = [];
    chatThreads = [];
    currentThreadId = null;
    chatError = '';
  }

  async function verifyAndFetchAll() {
    try {
      const res = await fetch('/api/v1/client/auth/verify', {
        method: 'POST',
        headers: { 'X-Client-Key': clientKey }
      });
      if (res.ok) {
        clientInfo = await res.json();
        await fetchAllClientData();
      } else {
        handleLogout();
      }
    } catch (err) {
      console.error(err);
    }
  }

  async function fetchAllClientData() {
    if (!clientKey) return;
    const headers = { 'X-Client-Key': clientKey };
    try {
      const mcpsRes = await fetch('/api/v1/client/mcps', { headers });
      if (mcpsRes.ok) mcpsList = await mcpsRes.json();
    } catch (err) {
      console.error("Error fetching client services:", err);
    }
    await loadChatThreads();
  }

  async function loadChatThreads() {
    if (!clientKey) return;
    try {
      chatLoadingThreads = true;
      const res = await fetch('/api/v1/client/chat/threads', {
        headers: { 'X-Client-Key': clientKey }
      });
      if (res.ok) chatThreads = await res.json();
    } catch (err) {
      console.error("Error loading chat threads:", err);
    } finally {
      chatLoadingThreads = false;
    }
  }

  function openChat() {
    activeTab = 'chat';
    selectedItem = null;
  }

  function newChat() {
    currentThreadId = null;
    chatMessages = [];
    chatError = '';
  }

  async function openThread(threadId) {
    if (chatLoadingHistory) return;
    try {
      chatLoadingHistory = true;
      currentThreadId = threadId;
      const res = await fetch(`/api/v1/client/chat/history?thread_id=${encodeURIComponent(threadId)}`, {
        headers: { 'X-Client-Key': clientKey }
      });
      if (!res.ok) {
        const errData = await res.json().catch(() => null);
        throw new Error(errData?.detail || `Failed to load history (${res.status})`);
      }
      const messages = await res.json();
      chatMessages = messages.map(m => ({
        role: m.role,
        text: m.content,
        tool_calls: m.tool_calls || [],
        tool_call: (m.tool_calls && m.tool_calls[0]) || null,
        tool_results: m.tool_results || [],
        tool_result: (m.tool_results && m.tool_results.length) ? JSON.stringify(m.tool_results) : null,
        suggested_connection: m.suggested_connection || null
      }));
      scrollChat();
    } catch (err) {
      chatError = err.message;
    } finally {
      chatLoadingHistory = false;
    }
  }

  async function deleteThread(threadId) {
    if (!threadId || !clientKey) return;
    try {
      const res = await fetch(`/api/v1/client/chat/history?thread_id=${encodeURIComponent(threadId)}`, {
        method: 'DELETE',
        headers: { 'X-Client-Key': clientKey }
      });
      if (!res.ok) {
        const errData = await res.json().catch(() => null);
        throw new Error(errData?.detail || `Failed to delete thread (${res.status})`);
      }
      chatThreads = chatThreads.filter(t => t.thread_id !== threadId);
      if (currentThreadId === threadId) {
        newChat();
      }
    } catch (err) {
      chatError = err.message;
    }
  }

  function handleConnectSuggestion(providerId) {
    if (!providerId) return;
    const mcp = mcpsList.find(m => m.provider === providerId || (m.name || '').toLowerCase() === providerId.toLowerCase());
    if (mcp) {
      openPlayground(mcp, 'mcp');
    }
  }

  async function toggleMcp(mcp, action) {
    try {
      const res = await fetch(`/api/v1/client/mcps/${mcp.id}/${action}`, {
        method: 'POST',
        headers: { 'X-Client-Key': clientKey }
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `${action} failed`);
      mcpsList = mcpsList.map(m => m.id === mcp.id ? { ...m, enabled: action === 'connect' } : m);
    } catch (err) {
      console.error("Toggle MCP failed:", err);
    }
  }

  function openPlayground(item, type) {
    selectedItem = item;
    playgroundType = type;
    executionResult = null;
    provConfig = null;
    provCredentials = {};
    provStatus = null;
    provDiscoveredTools = [];
    selectedProvTool = '';
    provMsg = '';
    provEnvironment = '';
    mcpDiscoveredTools = [];
    selectedMcpTool = '';
    stopWaPoll();
    clearWaQr();
    waQrUrl = '';
    waLinking = false;
    waLinked = false;
    waMsg = '';

    if (type === 'service') {
      payloadInput = JSON.stringify({ action: "query", params: { limit: 10 } }, null, 2);
    } else if (type === 'mcp') {
      const needsConn = item.transport_type === 'platform_internal' || item.requires_credentials === true;
      if (needsConn) {
        provFetchConfig(item.id);
      } else {
        payloadInput = JSON.stringify({ tool_name: 'default_tool', params: {} }, null, 2);
        mcpDiscover(item.id);
      }
    } else if (type === 'tool') {
      payloadInput = JSON.stringify({ query: "sample_input" }, null, 2);
    }
  }

  async function executePlayground() {
    executing = true;
    executionResult = null;
    try {
      let parsedPayload = {};
      try {
        parsedPayload = JSON.parse(payloadInput);
      } catch (e) {
        throw new Error("Invalid JSON payload format");
      }

      let endpoint = '';
      if (playgroundType === 'service') {
        endpoint = `/api/v1/client/services/${selectedItem.slug}/call`;
      } else if (playgroundType === 'mcp') {
        endpoint = `/api/v1/client/mcps/${selectedItem.id}/call`;
      } else if (playgroundType === 'tool') {
        endpoint = `/api/v1/client/tools/${selectedItem.slug}/execute`;
      }

      const res = await fetch(endpoint, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-Client-Key': clientKey
        },
        body: JSON.stringify(parsedPayload)
      });

      const data = await res.json();
      executionResult = data;
    } catch (err) {
      executionResult = { error: err.message };
    } finally {
      executing = false;
    }
  }

  async function sendChatMessage() {
    const text = chatInput.trim();
    if (!text || chatSending) return;
    chatInput = '';
    chatError = '';
    chatMessages = [...chatMessages, { role: 'user', text }];
    chatSending = true;
    scrollChat();
    try {
      const res = await fetch('/api/v1/client/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Client-Key': clientKey },
        body: JSON.stringify({ message: text, thread_id: currentThreadId })
      });
      let data = null;
      try { data = await res.json(); } catch (e) { data = null; }
      if (!res.ok) {
        throw new Error(data?.detail || `Chat request failed (${res.status} ${res.statusText})`);
      }
      const taskId = data.task_id;
      if (!taskId) throw new Error('No task_id returned');
      if (data.thread_id) currentThreadId = data.thread_id;

      let result = null;
      const maxWait = 120_000;
      const start = Date.now();
      while (Date.now() - start < maxWait) {
        await new Promise(r => setTimeout(r, 500));
        const poll = await fetch(`/api/v1/client/chat/${taskId}`, {
          headers: { 'X-Client-Key': clientKey }
        });
        if (!poll.ok) throw new Error(`Poll failed (${poll.status})`);
        result = await poll.json();
        if (result.status === 'done' || result.status === 'error') break;
      }
      if (!result || (result.status !== 'done' && result.status !== 'error')) {
        throw new Error('Chat timed out – the backend is still processing.');
      }
      if (result.status === 'error') {
        throw new Error(result.error || 'Chat task failed');
      }
      chatMessages = [...chatMessages, {
        role: 'assistant',
        text: result.reply || 'No response.',
        tool_calls: result.tool_calls || (result.tool_call ? [result.tool_call] : []),
        tool_call: result.tool_call || null,
        tool_results: result.tool_results || [],
        tool_result: result.tool_result || null,
        suggested_connection: result.suggested_connection || null
      }];
    } catch (err) {
      chatError = err.message;
      chatMessages = [...chatMessages, { role: 'assistant', text: `⚠️ ${err.message}` }];
    } finally {
      chatSending = false;
      scrollChat();
      loadChatThreads();
    }
  }

  function scrollChat() {
    setTimeout(() => {
      if (chatScrollEl) chatScrollEl.scrollTop = chatScrollEl.scrollHeight;
    }, 50);
  }

  async function mcpDiscover(mcpId) {
    if (!mcpId) return;
    try {
      const res = await fetch(`/api/v1/client/mcps/${mcpId}/discover`, {
        method: 'POST',
        headers: { 'X-Client-Key': clientKey }
      });
      if (!res.ok) return;
      const data = await res.json();
      mcpDiscoveredTools = data.capabilities?.tools || [];
      if (mcpDiscoveredTools.length) {
        selectedMcpTool = mcpDiscoveredTools[0].name;
        syncMcpPayload();
      }
    } catch (err) { /* ignore */ }
  }

  function syncMcpPayload() {
    const tool = mcpDiscoveredTools.find(t => t.name === selectedMcpTool);
    if (TOOL_EXAMPLES[selectedMcpTool] !== undefined) {
      payloadInput = JSON.stringify({ tool_name: selectedMcpTool, params: TOOL_EXAMPLES[selectedMcpTool] }, null, 2);
      return;
    }
    const params = buildSchemaDefaults(tool?.input_schema);
    payloadInput = JSON.stringify({ tool_name: selectedMcpTool, params }, null, 2);
  }

  function examplePayloadForTool(name) {
    if (isWhatsapp) {
      const tool = provDiscoveredTools.find(t => t.name === name)
        || provConfig?.tools?.find(t => t.name === name);
      if (!tool) return null;
      return { tool_name: name, params: waExampleForTool(tool) };
    }
    if (TOOL_EXAMPLES[name] === undefined) return null;
    return { tool_name: name, params: TOOL_EXAMPLES[name] };
  }

  function buildSchemaDefaults(schema) {
    const out = {};
    const props = schema?.properties || {};
    for (const [k, v] of Object.entries(props)) {
      if (v && v.default !== undefined) {
        out[k] = v.default;
      } else if (v && v.type === 'object' && v.properties) {
        const nested = {};
        for (const [nk, nv] of Object.entries(v.properties)) {
          if (nv && nv.default !== undefined) nested[nk] = nv.default;
        }
        out[k] = nested;
      }
    }
    return out;
  }

  function mcpToolFields(name) {
    const tool = mcpDiscoveredTools.find(t => t.name === name);
    const sch = tool?.input_schema;
    if (!sch) return [];
    const topEntries = Object.entries(sch.properties || {});
    const wrapper = topEntries.length === 1 && topEntries[0][1]?.type === 'object' && topEntries[0][1]?.properties
      ? topEntries[0][1] : null;
    const props = wrapper?.properties || sch.properties || {};
    const required = new Set(wrapper?.required || sch.required || []);
    const out = [];
    for (const [k, v] of Object.entries(props)) {
      const t = v?.type;
      out.push({
        name: k,
        type: Array.isArray(t) ? t.join('|') : (t || 'any'),
        required: required.has(k),
        description: v?.description || '',
        enum: Array.isArray(v?.enum) ? v.enum : null,
      });
    }
    return out;
  }

  function mcpExample(name) {
    if (TOOL_EXAMPLES[name] !== undefined) {
      return { tool_name: name, params: TOOL_EXAMPLES[name] };
    }
    const tool = mcpDiscoveredTools.find(t => t.name === name);
    return { tool_name: name, params: buildSchemaDefaults(tool?.input_schema) };
  }

  async function provFetchConfig(mcpId) {
    try {
      const res = await fetch(`/api/v1/client/providers/${mcpId}/config`, {
        headers: { 'X-Client-Key': clientKey }
      });
      if (!res.ok) {
        provConfig = null;
        return;
      }
      provConfig = await res.json();
      provCredentials = {};
      provEnvironment = provConfig.default_environment || (provConfig.environments?.[0]?.name) || '';
      const firstTool = provConfig.tools?.[0];
      if (firstTool) {
        selectedProvTool = firstTool.name;
        syncProvPayload();
      } else {
        payloadInput = JSON.stringify({ tool_name: 'default_tool', params: {} }, null, 2);
      }
      await provFetchStatus();
    } catch (err) { /* ignore */ }
  }

  async function provConnect() {
    if (!selectedItem) return;
    const missing = (provConfig?.credentials_fields || []).find(f => !provCredentials[f.name]);
    if (missing) {
      provMsg = `Enter a value for ${missing.label || missing.name}`;
      return;
    }
    provConnecting = true;
    provMsg = '';
    try {
      const res = await fetch(`/api/v1/client/providers/${selectedItem.id}/connect`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Client-Key': clientKey },
        body: JSON.stringify({ credentials: provCredentials, environment: provEnvironment || undefined })
      });
      if (!res.ok) {
        const d = await res.json();
        throw new Error(d.detail || "Connect failed");
      }
      const data = await res.json();
      if (data.authorization_url) {
        window.open(data.authorization_url, 'provider_auth', 'width=600,height=700');
        provMsg = 'Complete authorization in the popup window…';
      } else if (data.connected) {
        provMsg = 'Connected';
        await provFetchStatus();
        await fetchAllClientData();
      }
    } catch (err) {
      provMsg = err.message;
    } finally {
      provConnecting = false;
    }
  }

  async function provFetchStatus() {
    if (!selectedItem) return;
    try {
      const res = await fetch(`/api/v1/client/providers/${selectedItem.id}/status`, {
        headers: { 'X-Client-Key': clientKey }
      });
      if (res.ok) {
        provStatus = await res.json();
        if (provStatus?.connected) {
          await provDiscover();
        }
      }
    } catch (err) { /* ignore */ }
  }

  async function provDisconnect() {
    if (!selectedItem) return;
    try {
      await fetch(`/api/v1/client/providers/${selectedItem.id}/disconnect`, {
        method: 'POST',
        headers: { 'X-Client-Key': clientKey }
      });
      provStatus = null;
      provDiscoveredTools = [];
      provMsg = 'Disconnected';
      await fetchAllClientData();
    } catch (err) { provMsg = err.message; }
  }

  async function provRefresh() {
    if (!selectedItem) return;
    try {
      const res = await fetch(`/api/v1/client/providers/${selectedItem.id}/refresh`, {
        method: 'POST',
        headers: { 'X-Client-Key': clientKey }
      });
      const d = await res.json();
      if (!res.ok) throw new Error(d.detail || "Refresh failed");
      await provFetchStatus();
      provMsg = 'Token refreshed';
    } catch (err) { provMsg = err.message; }
  }

  async function provDiscover() {
    if (!selectedItem) return;
    try {
      const res = await fetch(`/api/v1/client/mcps/${selectedItem.id}/discover`, {
        method: 'POST',
        headers: { 'X-Client-Key': clientKey }
      });
      if (!res.ok) return;
      const data = await res.json();
      provDiscoveredTools = data.capabilities?.tools || [];
      if (provDiscoveredTools.length && !selectedProvTool) {
        selectedProvTool = provDiscoveredTools[0].name;
        syncProvPayload();
      }
    } catch (err) { /* ignore */ }
  }

  function waExampleForTool(tool) {
    const out = {};
    const props = tool?.input_schema?.properties || {};
    const required = tool?.input_schema?.required || [];
    for (const k of required) {
      out[k] = WA_HINTS[k] !== undefined ? WA_HINTS[k] : '';
    }
    for (const [k, v] of Object.entries(props)) {
      if (out[k] === undefined && v && v.default !== undefined) out[k] = v.default;
    }
    return out;
  }

  function syncProvPayload() {
    const tool = provDiscoveredTools.find(t => t.name === selectedProvTool)
      || provConfig?.tools?.find(t => t.name === selectedProvTool);
    if (isWhatsapp && tool) {
      payloadInput = JSON.stringify({ tool_name: selectedProvTool, params: waExampleForTool(tool) }, null, 2);
      return;
    }
    if (TOOL_EXAMPLES[selectedProvTool] !== undefined) {
      payloadInput = JSON.stringify({ tool_name: selectedProvTool, params: TOOL_EXAMPLES[selectedProvTool] }, null, 2);
      return;
    }
    const defaults = {};
    const props = tool?.input_schema?.properties || {};
    for (const [k, v] of Object.entries(props)) {
      if (v.default !== undefined) defaults[k] = v.default;
    }
    payloadInput = JSON.stringify({ tool_name: selectedProvTool, params: defaults }, null, 2);
  }

  function stopWaPoll() {
    if (waPoll) { clearInterval(waPoll); waPoll = null; }
  }

  function clearWaQr() {
    if (waQrSrc) { URL.revokeObjectURL(waQrSrc); waQrSrc = ''; }
  }

  async function refreshWaQr() {
    if (!selectedItem) return;
    try {
      const res = await fetch(`/api/v1/client/mcps/${selectedItem.id}/whatsapp/qr`, {
        headers: { 'X-Client-Key': clientKey }
      });
      if (!res.ok) return;
      const blob = await res.blob();
      if (waQrSrc) URL.revokeObjectURL(waQrSrc);
      waQrSrc = URL.createObjectURL(blob);
    } catch (_) { /* keep previous QR */ }
  }

  async function waLink() {
    if (!selectedItem) return;
    stopWaPoll();
    waLinking = true;
    waQrUrl = '';
    clearWaQr();
    waLinked = false;
    waMsg = '';
    try {
      const res = await fetch(`/api/v1/client/mcps/${selectedItem.id}/whatsapp/link`, {
        method: 'POST',
        headers: { 'X-Client-Key': clientKey }
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Link failed');
      if (data.linked) {
        waLinked = true;
        waMsg = 'Linked ✓ — WhatsApp connected.';
        provFetchStatus();
        fetchAllClientData();
        return;
      }
      if (data.qr_ready) {
        waQrUrl = `/api/v1/client/mcps/${selectedItem.id}/whatsapp/qr?t=${Date.now()}`;
        await refreshWaQr();
      }
      let ticks = 0;
      const MAX_TICKS = 60;
      waPoll = setInterval(async () => {
        ticks += 1;
        try {
          const st = await fetch(`/api/v1/client/mcps/${selectedItem.id}/whatsapp/status`, {
            headers: { 'X-Client-Key': clientKey }
          });
          const sj = await st.json();
          if (sj.linked) {
            stopWaPoll();
            waLinked = true;
            clearWaQr();
            waMsg = 'Linked ✓ — WhatsApp connected.';
            provFetchStatus();
            fetchAllClientData();
            return;
          }
        } catch (_) { /* keep polling */ }
        if (ticks >= MAX_TICKS) { stopWaPoll(); return; }
        if (waQrUrl) {
          waQrUrl = `/api/v1/client/mcps/${selectedItem.id}/whatsapp/qr?t=${Date.now()}`;
          await refreshWaQr();
        }
      }, 3000);
    } catch (err) {
      waMsg = err.message;
    } finally {
      waLinking = false;
    }
  }

  async function waUnlink() {
    if (!selectedItem) return;
    stopWaPoll();
    clearWaQr();
    try {
      const res = await fetch(`/api/v1/client/mcps/${selectedItem.id}/whatsapp/unlink`, {
        method: 'POST',
        headers: { 'X-Client-Key': clientKey }
      });
      if (!res.ok) {
        const d = await res.json().catch(() => ({}));
        throw new Error(d.detail || 'Unlink failed');
      }
      waLinked = false;
      waQrUrl = '';
      waMsg = 'WhatsApp unlinked.';
      provStatus = null;
      provDiscoveredTools = [];
      provFetchStatus();
      fetchAllClientData();
    } catch (err) {
      waMsg = err.message;
    }
  }

  onDestroy(() => { stopWaPoll(); clearWaQr(); });
</script>

{#if !clientKey}
  <AuthModal
    bind:loginKeyInput
    {loginError}
    {loginLoading}
    {handleClientLogin}
  />
{:else}
  <div class="h-screen overflow-hidden flex bg-[#070A0F] text-slate-100">
    <!-- Sidebar Navigation -->
    <aside class="w-64 border-r border-slate-800/80 bg-slate-950/70 backdrop-blur-xl p-5 flex flex-col justify-between shrink-0 h-full">
      <div class="space-y-8">
        <!-- Logo -->
        <div class="flex items-center gap-3 px-2">
          <div class="p-2 rounded-xl bg-gradient-to-tr from-blue-600 to-indigo-600 text-white shadow-lg shadow-blue-500/20">
            <Layers class="w-5 h-5" />
          </div>
          <div>
            <div class="font-bold text-base text-white tracking-wide">MRKTPLC</div>
            <div class="text-[10px] font-semibold uppercase tracking-wider text-blue-400">Client Service Gateway</div>
          </div>
        </div>

        <!-- Separate Category Tabs -->
        <nav class="space-y-1.5">
          <button 
            on:click={openChat}
            class="w-full flex items-center justify-between px-3.5 py-2.5 rounded-xl text-sm font-medium transition-all cursor-pointer
              {activeTab === 'chat' ? 'bg-gradient-to-r from-blue-600 to-indigo-600 text-white shadow-lg shadow-blue-600/30' : 'text-slate-300 hover:text-white hover:bg-slate-900 border border-slate-800'}"
          >
            <span class="flex items-center gap-3"><Bot class="w-4 h-4" /> Ask AI</span>
            <span class="text-[10px] px-2 py-0.5 rounded-full bg-blue-500/20 text-blue-300 font-bold">AI</span>
          </button>

          <button
            on:click={() => { activeTab = 'mcps'; selectedItem = null; }}
            class="w-full flex items-center justify-between px-3.5 py-2.5 rounded-xl text-sm font-medium transition-all cursor-pointer
              {activeTab === 'mcps' ? 'bg-purple-600 text-white shadow-lg shadow-purple-600/20' : 'text-slate-400 hover:text-white hover:bg-slate-900'}"
          >
            <span class="flex items-center gap-3"><Cpu class="w-4 h-4" /> MCP Integrations</span>
            <span class="text-xs px-2 py-0.5 rounded-full bg-slate-800 text-purple-300 font-bold">{mcpsList.length}</span>
          </button>

          <button
            on:click={() => { activeTab = 'key_info'; selectedItem = null; }}
            class="w-full flex items-center gap-3 px-3.5 py-2.5 rounded-xl text-sm font-medium transition-all cursor-pointer
              {activeTab === 'key_info' ? 'bg-blue-600 text-white shadow-lg shadow-blue-600/20' : 'text-slate-400 hover:text-white hover:bg-slate-900'}"
          >
            <Key class="w-4 h-4" /> My Credentials
          </button>
        </nav>
      </div>

      <!-- Client Info Footer -->
      <div class="pt-4 border-t border-slate-800">
        <div class="flex items-center justify-between p-2">
          <div>
            <div class="text-xs font-bold text-white">{clientInfo?.client_name || 'Client Key User'}</div>
            <div class="text-[10px] text-blue-400 font-mono">{clientInfo?.masked_key}</div>
          </div>
          <button 
            on:click={handleLogout}
            class="p-2 text-slate-400 hover:text-rose-400 hover:bg-slate-900 rounded-lg transition-colors cursor-pointer"
            title="Sign out"
          >
            <LogOut class="w-4 h-4" />
          </button>
        </div>
      </div>
    </aside>

    <!-- Main Content Area -->
    <div class="flex-1 flex flex-col min-w-0 h-full overflow-hidden relative">
      <!-- Top Bar Header -->
      <Header
        {activeTab}
        {mcpsList}
        {openChat}
        selectTab={(tab) => { activeTab = tab; selectedItem = null; }}
      />

      <!-- View Content -->
      <main class="flex-1 w-full min-h-0 {activeTab === 'chat' ? 'flex flex-col overflow-hidden p-4 md:p-6' : 'p-8 max-w-7xl mx-auto overflow-y-auto space-y-6'}">
        {#if activeTab === 'chat'}
          <div class="flex-1 flex min-h-0 gap-4 w-full h-full">
            <ThreadSidebar
              {chatThreads}
              {currentThreadId}
              {chatLoadingThreads}
              {newChat}
              {openThread}
              {deleteThread}
            />

            <ChatWindow
              {chatMessages}
              bind:chatInput
              {chatSending}
              {chatError}
              bind:chatScrollEl
              {sendChatMessage}
              {handleConnectSuggestion}
            />
          </div>
        {:else if activeTab === 'mcps'}
          <IntegrationGrid
            {mcpsList}
            {toggleMcp}
            {openPlayground}
          />
        {:else if activeTab === 'key_info'}
          <div class="max-w-2xl bg-slate-900/70 border border-slate-800 p-8 rounded-2xl space-y-6">
            <h2 class="text-xl font-bold text-white flex items-center gap-2">
              <ShieldCheck class="w-6 h-6 text-blue-400" />
              Client Credentials & Access Scopes
            </h2>

            <div class="space-y-4">
              <div>
                <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Client Name</label>
                <div class="text-sm font-semibold text-white bg-slate-950 p-3 rounded-xl border border-slate-800">{clientInfo?.client_name}</div>
              </div>

              <div>
                <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Active Masked Key</label>
                <div class="text-xs font-mono text-blue-300 bg-slate-950 p-3 rounded-xl border border-slate-800">{clientInfo?.masked_key}</div>
              </div>

              <div>
                <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">HTTP Header Format</label>
                <div class="text-xs font-mono text-emerald-400 bg-slate-950 p-3 rounded-xl border border-slate-800">
                  X-Client-Key: {clientKey}
                </div>
              </div>
            </div>
          </div>
        {/if}

        <PlaygroundModal
          {selectedItem}
          {playgroundType}
          {needsProviderConnect}
          {isWhatsapp}
          {provConfig}
          bind:provCredentials
          bind:provEnvironment
          {provStatus}
          {provConnecting}
          {provMsg}
          {requiresRedirect}
          {waQrUrl}
          {waQrSrc}
          {waLinking}
          {waLinked}
          {waMsg}
          {provDiscoveredTools}
          bind:selectedProvTool
          {mcpDiscoveredTools}
          bind:selectedMcpTool
          bind:payloadInput
          {executing}
          {executionResult}
          closePlayground={() => selectedItem = null}
          {executePlayground}
          {provConnect}
          {provRefresh}
          {provDisconnect}
          {waLink}
          {waUnlink}
          {syncProvPayload}
          {syncMcpPayload}
          {examplePayloadForTool}
          {mcpToolFields}
          {mcpExample}
        />
      </main>
    </div>
  </div>
{/if}
