<script>
  import { Plus, UserCheck, UserX, Shield, Trash2, Edit3 } from '@lucide/svelte';
  import Modal from './Modal.svelte';

  export let users = [];
  export let token = "";
  export let onRefresh = () => {};

  let isModalOpen = false;
  let editingUser = null;
  let formEmail = "";
  let formName = "";
  let formPassword = "";
  let formRole = "user";
  let formActive = true;
  let errorMsg = "";
  let loading = false;

  function openCreateModal() {
    editingUser = null;
    formEmail = "";
    formName = "";
    formPassword = "";
    formRole = "user";
    formActive = true;
    errorMsg = "";
    isModalOpen = true;
  }

  function openEditModal(user) {
    editingUser = user;
    formEmail = user.email;
    formName = user.full_name;
    formPassword = "";
    formRole = user.role;
    formActive = user.is_active;
    errorMsg = "";
    isModalOpen = true;
  }

  async function handleSave() {
    loading = true;
    errorMsg = "";
    try {
      const url = editingUser ? `/api/v1/users/${editingUser.id}` : '/api/v1/users';
      const method = editingUser ? 'PUT' : 'POST';
      const body = {
        email: formEmail,
        full_name: formName,
        role: formRole,
        is_active: formActive,
        ...(formPassword ? { password: formPassword } : {})
      };

      const res = await fetch(url, {
        method,
        headers: {
          'Content-Type': 'application/json',
          'Authorization': `Bearer ${token}`
        },
        body: JSON.stringify(body)
      });

      if (!res.ok) {
        const data = await res.json();
        throw new Error(data.detail || "Failed to save user");
      }

      isModalOpen = false;
      await onRefresh();
    } catch (err) {
      errorMsg = err.message;
    } finally {
      loading = false;
    }
  }

  async function handleDelete(user) {
    if (!confirm(`Are you sure you want to delete user ${user.email}?`)) return;
    try {
      const res = await fetch(`/api/v1/users/${user.id}`, {
        method: 'DELETE',
        headers: { 'Authorization': `Bearer ${token}` }
      });
      if (!res.ok) {
        const data = await res.json();
        alert(data.detail || "Error deleting user");
        return;
      }
      await onRefresh();
    } catch (err) {
      alert("Network error deleting user");
    }
  }
</script>

<div class="space-y-6">
  <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
    <div>
      <h2 class="text-xl font-bold text-white flex items-center gap-2">
        <Shield class="w-6 h-6 text-indigo-400" />
        User Management
      </h2>
      <p class="text-sm text-slate-400">Control system access, assign roles, and manage user status.</p>
    </div>
    <button 
      on:click={openCreateModal}
      class="inline-flex items-center gap-2 px-4 py-2.5 bg-indigo-600 hover:bg-indigo-500 text-white text-sm font-semibold rounded-xl shadow-lg transition-all"
    >
      <Plus class="w-4 h-4" />
      Create User
    </button>
  </div>

  <!-- Users Table -->
  <div class="bg-slate-900/70 border border-slate-800 rounded-2xl overflow-hidden shadow-xl">
    <div class="overflow-x-auto">
      <table class="w-full text-left text-sm text-slate-300">
        <thead class="bg-slate-950/80 text-xs font-semibold uppercase tracking-wider text-slate-400 border-b border-slate-800">
          <tr>
            <th class="px-6 py-4">User</th>
            <th class="px-6 py-4">Role</th>
            <th class="px-6 py-4">Status</th>
            <th class="px-6 py-4">Created</th>
            <th class="px-6 py-4 text-right">Actions</th>
          </tr>
        </thead>
        <tbody class="divide-y divide-slate-800/60">
          {#if users.length === 0}
            <tr>
              <td colspan="5" class="px-6 py-8 text-center text-slate-500">No users found. Click "Create User" to add one.</td>
            </tr>
          {/if}
          {#each users as u}
            <tr class="hover:bg-slate-800/40 transition-colors">
              <td class="px-6 py-4 font-medium text-white">
                <div class="font-semibold text-white">{u.full_name}</div>
                <div class="text-xs text-slate-400">{u.email}</div>
              </td>
              <td class="px-6 py-4">
                <span class="px-2.5 py-1 text-xs font-semibold rounded-md border
                  {u.role === 'admin' ? 'bg-purple-500/10 text-purple-400 border-purple-500/20' : 
                   u.role === 'developer' ? 'bg-blue-500/10 text-blue-400 border-blue-500/20' : 
                   'bg-slate-800 text-slate-300 border-slate-700'}"
                >
                  {u.role.toUpperCase()}
                </span>
              </td>
              <td class="px-6 py-4">
                {#if u.is_active}
                  <span class="inline-flex items-center gap-1.5 px-2.5 py-1 text-xs font-medium text-emerald-400 bg-emerald-500/10 border border-emerald-500/20 rounded-md">
                    <UserCheck class="w-3.5 h-3.5" /> Active
                  </span>
                {:else}
                  <span class="inline-flex items-center gap-1.5 px-2.5 py-1 text-xs font-medium text-rose-400 bg-rose-500/10 border border-rose-500/20 rounded-md">
                    <UserX class="w-3.5 h-3.5" /> Inactive
                  </span>
                {/if}
              </td>
              <td class="px-6 py-4 text-xs text-slate-400">
                {new Date(u.created_at).toLocaleDateString()}
              </td>
              <td class="px-6 py-4 text-right space-x-2">
                <button 
                  on:click={() => openEditModal(u)}
                  class="p-1.5 text-slate-400 hover:text-indigo-400 hover:bg-slate-800 rounded-lg transition-colors"
                  title="Edit user"
                >
                  <Edit3 class="w-4 h-4" />
                </button>
                <button 
                  on:click={() => handleDelete(u)}
                  class="p-1.5 text-slate-400 hover:text-rose-400 hover:bg-slate-800 rounded-lg transition-colors"
                  title="Delete user"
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

<!-- Add/Edit User Modal -->
<Modal isOpen={isModalOpen} title={editingUser ? "Edit User" : "Create New User"} onClose={() => isModalOpen = false}>
  {#if errorMsg}
    <div class="p-3 bg-rose-500/10 border border-rose-500/30 rounded-xl text-rose-400 text-sm">
      {errorMsg}
    </div>
  {/if}

  <div class="space-y-4">
    <div>
      <label for="user-fullname" class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Full Name</label>
      <input id="user-fullname"
        type="text" 
        bind:value={formName}
        placeholder="e.g. Sarah Connor"
        class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-sm text-white focus:outline-none focus:border-indigo-500"
      />
    </div>

    <div>
      <label for="user-email" class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Email Address</label>
      <input id="user-email"
        type="email" 
        bind:value={formEmail}
        placeholder="user@mrktplc.com"
        class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-sm text-white focus:outline-none focus:border-indigo-500"
      />
    </div>

    <div>
      <label for="user-password" class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">
        {editingUser ? "New Password (leave blank to keep existing)" : "Password"}
      </label>
      <input id="user-password"
        type="password" 
        bind:value={formPassword}
        placeholder="••••••••"
        class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-sm text-white focus:outline-none focus:border-indigo-500"
      />
    </div>

    <div class="grid grid-cols-2 gap-4">
      <div>
        <label for="user-role" class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Role</label>
        <select id="user-role"
          bind:value={formRole}
          class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-sm text-white focus:outline-none focus:border-indigo-500"
        >
          <option value="user">User</option>
          <option value="developer">Developer</option>
          <option value="admin">Admin</option>
        </select>
      </div>

      <div>
        <label for="user-status" class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1">Status</label>
        <select id="user-status"
          bind:value={formActive}
          class="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-sm text-white focus:outline-none focus:border-indigo-500"
        >
          <option value={true}>Active</option>
          <option value={false}>Inactive</option>
        </select>
      </div>
    </div>
  </div>

  <div class="flex justify-end gap-3 pt-4 border-t border-slate-800">
    <button 
      on:click={() => isModalOpen = false}
      class="px-4 py-2 bg-slate-800 hover:bg-slate-700 text-slate-300 text-sm font-semibold rounded-xl"
    >
      Cancel
    </button>
    <button 
      on:click={handleSave}
      disabled={loading}
      class="px-5 py-2 bg-indigo-600 hover:bg-indigo-500 text-white text-sm font-semibold rounded-xl shadow-lg disabled:opacity-50"
    >
      {loading ? "Saving..." : "Save User"}
    </button>
  </div>
</Modal>
