<script>
  import { onMount } from 'svelte';
  import { 
    LayoutDashboard, 
    Wrench, 
    Cpu, 
    Network, 
    Users, 
    Key,
    LogOut, 
    ShieldCheck, 
    Zap,
    Menu,
    X,
    Lock
  } from '@lucide/svelte';

  import Dashboard from './lib/components/Dashboard.svelte';
  import ToolRegistry from './lib/components/ToolRegistry.svelte';
  import MCPServers from './lib/components/MCPServers.svelte';
  import ThirdPartyAPIs from './lib/components/ThirdPartyAPIs.svelte';
  import UserManagement from './lib/components/UserManagement.svelte';
  import ClientCredentials from './lib/components/ClientCredentials.svelte';

  let activeTab = 'dashboard';
  let isMobileMenuOpen = false;

  // Auth State
  let token = localStorage.getItem('token') || '';
  let currentUser = JSON.parse(localStorage.getItem('currentUser') || 'null');
  
  let loginEmail = 'admin@mrktplc.com';
  let loginPassword = 'Admin@123456';
  let loginError = '';
  let loginLoading = false;

  // Data Store State
  let stats = {
    users: { total: 0 },
    tools: { total: 0 },
    mcp_servers: { total: 0 },
    third_party_apis: { total: 0 },
    client_credentials: { total: 0 },
    system_status: "operational"
  };

  let toolsList = [];
  let mcpsList = [];
  let apisList = [];
  let usersList = [];
  let credentialsList = [];

  onMount(async () => {
    if (token) {
      await fetchAllData();
    } else {
      await handleLogin();
    }
  });

  async function handleLogin() {
    loginLoading = true;
    loginError = '';
    try {
      const res = await fetch('/api/v1/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email: loginEmail, password: loginPassword })
      });

      if (!res.ok) {
        const errData = await res.json();
        throw new Error(errData.detail || "Authentication failed");
      }

      const data = await res.json();
      token = data.access_token;
      currentUser = data.user;
      localStorage.setItem('token', token);
      localStorage.setItem('currentUser', JSON.stringify(currentUser));

      await fetchAllData();
    } catch (err) {
      loginError = err.message;
    } finally {
      loginLoading = false;
    }
  }

  function handleLogout() {
    token = '';
    currentUser = null;
    stats = { users: { total: 0 }, tools: { total: 0 }, mcp_servers: { total: 0 }, third_party_apis: { total: 0 }, client_credentials: { total: 0 }, system_status: "operational" };
    toolsList = [];
    mcpsList = [];
    apisList = [];
    usersList = [];
    credentialsList = [];
    localStorage.removeItem('token');
    localStorage.removeItem('currentUser');
  }

  async function fetchAllData() {
    if (!token) return;
    try {
      const headers = { 'Authorization': `Bearer ${token}` };

      // If the token is invalid/expired, drop it and show the login screen.
      const authCheck = async (res) => {
        if (res.status === 401) {
          await handleLogout();
          throw new Error('Session expired');
        }
        return res;
      };

      // Fetch stats
      const statsRes = await authCheck(await fetch('/api/v1/dashboard/stats', { headers }));
      if (statsRes.ok) stats = await statsRes.json();

      // Fetch tools
      const toolsRes = await authCheck(await fetch('/api/v1/tools', { headers }));
      if (toolsRes.ok) toolsList = await toolsRes.json();

      // Fetch MCPs
      const mcpsRes = await authCheck(await fetch('/api/v1/mcps', { headers }));
      if (mcpsRes.ok) mcpsList = await mcpsRes.json();

      // Fetch 3rd party APIs
      const apisRes = await authCheck(await fetch('/api/v1/third-party-apis', { headers }));
      if (apisRes.ok) apisList = await apisRes.json();

      // Fetch Client Credentials
      const credsRes = await authCheck(await fetch('/api/v1/credentials', { headers }));
      if (credsRes.ok) credentialsList = await credsRes.json();

      // Fetch Users if admin
      if (currentUser?.role === 'admin') {
        const usersRes = await authCheck(await fetch('/api/v1/users', { headers }));
        if (usersRes.ok) usersList = await usersRes.json();
      }
    } catch (err) {
      console.error("Error loading dashboard data:", err);
    }
  }
</script>

{#if !token}
  <!-- Login Screen -->
  <div class="min-h-screen flex items-center justify-center p-4 bg-[radial-gradient(ellipse_at_top,_var(--tw-gradient-stops))] from-slate-900 via-slate-950 to-black">
    <div class="w-full max-w-md bg-slate-900/80 border border-slate-800 rounded-3xl p-8 shadow-2xl backdrop-blur-xl">
      <div class="text-center mb-8">
        <div class="inline-flex p-3 rounded-2xl bg-indigo-500/10 text-indigo-400 border border-indigo-500/20 mb-3">
          <Zap class="w-8 h-8" />
        </div>
        <h1 class="text-2xl font-bold text-white tracking-tight">Agent Admin Control</h1>
        <p class="text-xs text-slate-400 mt-1">Sign in to manage Open Source Tools, MCPs & User Access</p>
      </div>

      {#if loginError}
        <div class="mb-4 p-3 bg-rose-500/10 border border-rose-500/30 rounded-xl text-rose-400 text-xs text-center">
          {loginError}
        </div>
      {/if}

      <form on:submit|preventDefault={handleLogin} class="space-y-4">
        <div>
          <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Email</label>
          <input 
            type="email" 
            bind:value={loginEmail}
            required
            class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-3 text-sm text-white focus:outline-none focus:border-indigo-500"
          />
        </div>

        <div>
          <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Password</label>
          <input 
            type="password" 
            bind:value={loginPassword}
            required
            class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-3 text-sm text-white focus:outline-none focus:border-indigo-500"
          />
        </div>

        <button 
          type="submit"
          disabled={loginLoading}
          class="w-full py-3 bg-indigo-600 hover:bg-indigo-500 text-white font-semibold text-sm rounded-xl shadow-lg shadow-indigo-600/20 transition-all disabled:opacity-50 flex items-center justify-center gap-2"
        >
          <Lock class="w-4 h-4" />
          {loginLoading ? 'Signing in...' : 'Sign In to Dashboard'}
        </button>
      </form>

      <div class="mt-6 pt-4 border-t border-slate-800 text-center text-xs text-slate-500">
        Default Seed Account: <span class="text-indigo-300 font-mono">admin@mrktplc.com</span> / <span class="text-indigo-300 font-mono">Admin@123456</span>
      </div>
    </div>
  </div>
{:else}
  <!-- Main Admin Layout -->
  <div class="min-h-screen flex bg-[#0B0F17] text-slate-100">
    <!-- Sidebar Desktop -->
    <aside class="hidden lg:flex flex-col w-64 border-r border-slate-800/80 bg-slate-950/60 backdrop-blur-xl p-5 justify-between shrink-0">
      <div class="space-y-8">
        <!-- Logo -->
        <div class="flex items-center gap-3 px-2">
          <div class="p-2 rounded-xl bg-gradient-to-tr from-indigo-600 to-purple-600 text-white shadow-lg shadow-indigo-500/20">
            <Zap class="w-5 h-5" />
          </div>
          <div>
            <div class="font-bold text-base text-white tracking-wide">MRKTPLC</div>
            <div class="text-[10px] font-semibold uppercase tracking-wider text-indigo-400">Agent Orchestration</div>
          </div>
        </div>

        <!-- Navigation Menu -->
        <nav class="space-y-1.5">
          <button 
            on:click={() => activeTab = 'dashboard'}
            class="w-full flex items-center gap-3 px-3.5 py-2.5 rounded-xl text-sm font-medium transition-all
              {activeTab === 'dashboard' ? 'bg-indigo-600 text-white shadow-lg shadow-indigo-600/20' : 'text-slate-400 hover:text-white hover:bg-slate-900'}"
          >
            <LayoutDashboard class="w-4 h-4" /> Dashboard
          </button>

          <button 
            on:click={() => activeTab = 'tools'}
            class="w-full flex items-center gap-3 px-3.5 py-2.5 rounded-xl text-sm font-medium transition-all
              {activeTab === 'tools' ? 'bg-emerald-600 text-white shadow-lg shadow-emerald-600/20' : 'text-slate-400 hover:text-white hover:bg-slate-900'}"
          >
            <Wrench class="w-4 h-4" /> Open Source Tools
          </button>

          <button 
            on:click={() => activeTab = 'mcps'}
            class="w-full flex items-center gap-3 px-3.5 py-2.5 rounded-xl text-sm font-medium transition-all
              {activeTab === 'mcps' ? 'bg-purple-600 text-white shadow-lg shadow-purple-600/20' : 'text-slate-400 hover:text-white hover:bg-slate-900'}"
          >
            <Cpu class="w-4 h-4" /> MCP Integrations
          </button>

          <button 
            on:click={() => activeTab = 'third_party'}
            class="w-full flex items-center gap-3 px-3.5 py-2.5 rounded-xl text-sm font-medium transition-all
              {activeTab === 'third_party' ? 'bg-amber-600 text-white shadow-lg shadow-amber-600/20' : 'text-slate-400 hover:text-white hover:bg-slate-900'}"
          >
            <Network class="w-4 h-4" /> 3rd Party APIs
          </button>

          <button 
            on:click={() => activeTab = 'credentials'}
            class="w-full flex items-center gap-3 px-3.5 py-2.5 rounded-xl text-sm font-medium transition-all
              {activeTab === 'credentials' ? 'bg-blue-600 text-white shadow-lg shadow-blue-600/20' : 'text-slate-400 hover:text-white hover:bg-slate-900'}"
          >
            <Key class="w-4 h-4" /> Client Credentials
          </button>

          {#if currentUser?.role === 'admin'}
            <button 
              on:click={() => activeTab = 'users'}
              class="w-full flex items-center gap-3 px-3.5 py-2.5 rounded-xl text-sm font-medium transition-all
                {activeTab === 'users' ? 'bg-indigo-600 text-white shadow-lg shadow-indigo-600/20' : 'text-slate-400 hover:text-white hover:bg-slate-900'}"
            >
              <Users class="w-4 h-4" /> User Management
            </button>
          {/if}
        </nav>
      </div>

      <!-- User Profile / Logout -->
      <div class="pt-4 border-t border-slate-800/80">
        <div class="flex items-center justify-between p-2">
          <div class="flex items-center gap-2.5">
            <div class="w-8 h-8 rounded-full bg-indigo-500/20 border border-indigo-500/40 text-indigo-300 flex items-center justify-center font-bold text-xs">
              {currentUser?.full_name ? currentUser.full_name[0] : 'A'}
            </div>
            <div>
              <div class="text-xs font-bold text-white">{currentUser?.full_name}</div>
              <div class="text-[10px] text-slate-400 uppercase tracking-wider">{currentUser?.role}</div>
            </div>
          </div>

          <button 
            on:click={handleLogout}
            class="p-2 text-slate-400 hover:text-rose-400 hover:bg-slate-900 rounded-lg transition-colors"
            title="Sign out"
          >
            <LogOut class="w-4 h-4" />
          </button>
        </div>
      </div>
    </aside>

    <!-- Main Content Area -->
    <div class="flex-1 flex flex-col min-w-0">
      <!-- Top Bar -->
      <header class="h-16 border-b border-slate-800/80 bg-slate-950/40 backdrop-blur-md px-6 flex items-center justify-between sticky top-0 z-30">
        <div class="flex items-center gap-3">
          <button 
            on:click={() => isMobileMenuOpen = !isMobileMenuOpen}
            class="lg:hidden p-2 text-slate-400 hover:text-white rounded-lg"
          >
            {#if isMobileMenuOpen}<X class="w-5 h-5" />{:else}<Menu class="w-5 h-5" />{/if}
          </button>
          <span class="text-sm font-semibold text-slate-300 capitalize">
            {activeTab.replace('_', ' ')}
          </span>
        </div>

        <div class="flex items-center gap-4">
          <div class="flex items-center gap-2 px-3 py-1 bg-emerald-500/10 border border-emerald-500/20 rounded-full text-xs font-semibold text-emerald-400">
            <span class="w-2 h-2 rounded-full bg-emerald-400 animate-pulse"></span>
            FastAPI + SQLite Active
          </div>
        </div>
      </header>

      <!-- Page Content -->
      <main class="flex-1 p-6 md:p-8 max-w-7xl w-full mx-auto overflow-y-auto">
        {#if activeTab === 'dashboard'}
          <Dashboard {stats} onRefresh={fetchAllData} onNavigate={(tab) => activeTab = tab} />
        {:else if activeTab === 'tools'}
          <ToolRegistry tools={toolsList} {token} onRefresh={fetchAllData} />
        {:else if activeTab === 'mcps'}
          <MCPServers mcps={mcpsList} {token} onRefresh={fetchAllData} />
        {:else if activeTab === 'third_party'}
          <ThirdPartyAPIs apis={apisList} {token} onRefresh={fetchAllData} />
        {:else if activeTab === 'credentials'}
          <ClientCredentials credentials={credentialsList} {token} onRefresh={fetchAllData} />
        {:else if activeTab === 'users'}
          <UserManagement users={usersList} {token} onRefresh={fetchAllData} />
        {/if}
      </main>
    </div>
  </div>
{/if}
