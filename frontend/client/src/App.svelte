<script>
  import { onMount, onDestroy } from 'svelte';
  import {
    Key,
    Cpu,
    Play,
    ShieldCheck,
    LogOut,
    Terminal,
    CheckCircle2,
    Layers,
    Zap,
    Bot,
    Send,
    Loader2
  } from '@lucide/svelte';

  function linkify(text) {
    const escaped = String(text)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
    return escaped.replace(/https?:\/\/[^\s"'<>)\\]+/g, (url) => {
      const clean = url.replace(/[.,;:!?]+$/, '');
      return `<a href="${clean}" target="_blank" rel="noopener noreferrer" class="text-blue-400 underline break-all">${clean}</a>`;
    });
  }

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
  let chatMessages = []; // [{role: 'user'|'assistant', text, tool_call?, tool_result?}]
  let chatInput = '';
  let chatSending = false;
  let chatError = '';
  let chatScrollEl = null;
  // Durable chat history (per client, stored on the data plane)
  let chatThreads = []; // [{thread_id, title, message_count, last_message, updated_at}]
  let currentThreadId = null;
  let chatLoadingThreads = false;
  let chatLoadingHistory = false;

  // --- NLP Chat ---
  function openChat() {
    activeTab = 'chat';
    selectedItem = null;
  }

  // Generic provider connection state (per selected platform_internal MCP)
  let provConfig = null; // { provider, name, auth_scheme, requires_redirect, credentials_fields, environments, default_environment, tools }
  let provCredentials = {}; // {field_name: value}
  let provStatus = null; // { connected, environment, realm_id, token_expires_at, ... }
  let provConnecting = false;
  let provMsg = '';
  // WhatsApp QR linking state (per-client bridge sessions).
  let waQrUrl = '';
  let waQrSrc = '';
  let waLinking = false;
  let waLinked = false;
  let waMsg = '';
  let waPoll = null;
  $: isWhatsapp = !!(selectedItem && ((selectedItem.provider || '') + ' ' + (selectedItem.name || '')).toLowerCase().includes('whatsapp'));
  let provDiscoveredTools = []; // [{name, description, input_schema}]
  let selectedProvTool = '';
  let provEnvironment = '';

  // Generic MCP (stdio/sse) tool picker state — populated by discover so the
  // dropdown lists every tool the server exposes (e.g. 142 from the QuickBooks
  // MCP server), not just a hand-typed tool_name.
  let mcpDiscoveredTools = []; // [{name, description, input_schema}]
  let selectedMcpTool = '';

  // Curated example arguments for each known tool. Seeded into the playground
  // payload whenever a tool is selected so the user gets a callable example
  // instead of an empty {} (the schema rarely ships useful defaults).
  // Keyed by MCP tool name → the MCP `arguments` dict (i.e. what the gateway
  // `params` field must equal). For the QuickBooks stdio server every tool's
  // handler reads `args.params`, so arguments are wrapped: {params: {…}}.
  const TOOL_EXAMPLES = {
    // ---- QuickBooks Online (stdio, 142 tools) ----
    create_account: { params: { name: "Marketing", type: "Expense", sub_type: "AdvertisingAndPromotion", description: "Ads budget" } },
    create_attachable: { params: { file_name: "receipt.pdf", file_path: "/tmp/receipt.pdf", note: "Vendor receipt", attachable_ref: { value: "142", type: "Invoice" } } },
    create_bill_payment: { params: { billPayment: { VendorRef: { value: "30" }, TotalAmt: 500, PayType: "Check", CheckPayment: { CheckNum: "1001" } } } },
    "create-bill": { params: { bill: { VendorRef: { value: "30" }, Line: [{ Amount: 100, DetailType: "AccountBasedExpenseLineDetail", AccountBasedExpenseLineDetail: { AccountRef: { value: "35" } } }], TxnDate: "2026-08-01" } } },
    create_class: { params: { name: "Retail" } },
    create_credit_memo: { params: { customer_ref: "1", line_items: [{ item_ref: "1", qty: 2, unit_price: 50 }], txn_date: "2026-08-01" } },
    create_customer: { params: { customer: { DisplayName: "Acme Corp", CompanyName: "Acme Corp", PrimaryEmailAddr: { Address: "billing@acme.com" }, PrimaryPhone: { FreeFormNumber: "650-555-1111" } } } },
    create_department: { params: { name: "Marketing" } },
    create_deposit: { params: { deposit_to_account_ref: "35", line_items: [{ amount: 100, account_ref: "35" }], txn_date: "2026-08-01" } },
    create_employee: { params: { employee: { DisplayName: "John Doe", GivenName: "John", FamilyName: "Doe" } } },
    create_estimate: { params: { estimate: { CustomerRef: { value: "1" }, Line: [{ Amount: 200, DetailType: "SalesItemLineDetail", SalesItemLineDetail: { ItemRef: { value: "1" }, Qty: 2, UnitPrice: 100 } }] } } },
    create_invoice: { params: { customer_ref: "1", line_items: [{ item_ref: "1", qty: 2, unit_price: 100, tax_code_ref: "NON" }], txn_date: "2026-08-01", bill_email: "billing@acme.com" } },
    create_item: { params: { name: "Consulting", type: "Service", income_account_ref: "35", expense_account_ref: "37", unit_price: 150 } },
    create_journal_entry: { params: { journalEntry: { TxnDate: "2026-08-01", Line: [{ Amount: 100, DetailType: "JournalEntryLineDetail", Description: "Rent", JournalEntryLineDetail: { PostingType: "Debit", AccountRef: { value: "35" } } }, { Amount: 100, DetailType: "JournalEntryLineDetail", Description: "Rent", JournalEntryLineDetail: { PostingType: "Credit", AccountRef: { value: "40" } } }] } } },
    create_payment: { params: { customer_ref: "1", total_amt: 150, payment_method_ref: "2", deposit_to_account_ref: "35", txn_date: "2026-08-01" } },
    create_payment_method: { params: { name: "Wire Transfer", type: "CREDIT_CARD" } },
    create_purchase: { params: { purchase: { AccountRef: { value: "35" }, TotalAmt: 50, TxnDate: "2026-08-01" } } },
    create_purchase_order: { params: { vendor_ref: "30", line_items: [{ item_ref: "1", qty: 5, unit_price: 20 }], txn_date: "2026-08-01" } },
    create_refund_receipt: { params: { customer_ref: "1", line_items: [{ item_ref: "1", qty: 1, unit_price: 25 }], txn_date: "2026-08-01" } },
    create_sales_receipt: { params: { customer_ref: "1", line_items: [{ item_ref: "1", qty: 1, unit_price: 50 }], payment_method_ref: "2", txn_date: "2026-08-01" } },
    create_term: { params: { name: "Net 45", due_days: 45, type: "NET_DAYS" } },
    create_time_activity: { params: { name_of: "Employee", employee_ref: "35", customer_ref: "1", item_ref: "1", hours: 4, txn_date: "2026-08-01", billable_status: "Billable" } },
    create_transfer: { params: { from_account_ref: "35", to_account_ref: "36", amount: 500, txn_date: "2026-08-01" } },
    "create-vendor": { params: { vendor: { DisplayName: "Tech Supplies Co", CompanyName: "Tech Supplies Co", PrimaryEmailAddr: { Address: "sales@tech.com" } } } },
    create_vendor_credit: { params: { vendor_ref: "30", line_items: [{ item_ref: "1", qty: 1, unit_price: 25 }], txn_date: "2026-08-01" } },
    delete_attachable: { params: { id: "7", sync_token: "1" } },
    "delete-bill": { params: { bill: { Id: "3", SyncToken: "0" } } },
    delete_bill_payment: { params: { idOrEntity: { Id: "5", SyncToken: "0" } } },
    delete_credit_memo: { params: { idOrEntity: { Id: "15", SyncToken: "0" } } },
    delete_customer: { params: { idOrEntity: { Id: "59", SyncToken: "0" } } },
    delete_deposit: { params: { idOrEntity: { Id: "9", SyncToken: "0" } } },
    delete_employee: { params: { idOrEntity: { Id: "35", SyncToken: "0" } } },
    delete_estimate: { params: { idOrEntity: { Id: "10", SyncToken: "0" } } },
    delete_invoice: { params: { idOrEntity: { Id: "142", SyncToken: "1" } } },
    delete_item: { params: { idOrEntity: { Id: "1", SyncToken: "0" } } },
    delete_journal_entry: { params: { idOrEntity: { Id: "12", SyncToken: "0" } } },
    delete_payment: { params: { idOrEntity: { Id: "21", SyncToken: "0" } } },
    delete_purchase: { params: { idOrEntity: { Id: "7", SyncToken: "0" } } },
    delete_purchase_order: { params: { idOrEntity: { Id: "11", SyncToken: "0" } } },
    delete_refund_receipt: { params: { idOrEntity: { Id: "3", SyncToken: "0" } } },
    delete_sales_receipt: { params: { idOrEntity: { Id: "5", SyncToken: "0" } } },
    delete_time_activity: { params: { idOrEntity: { Id: "8", SyncToken: "0" } } },
    delete_transfer: { params: { idOrEntity: { Id: "4", SyncToken: "0" } } },
    "delete-vendor": { params: { vendor: { Id: "30", SyncToken: "0" } } },
    delete_vendor_credit: { params: { idOrEntity: { Id: "6", SyncToken: "0" } } },
    get_account: { params: { id: "35" } },
    get_aged_payables: { params: { report_date: "2026-07-31", days_per_aging_period: 30, num_periods: 4 } },
    get_aged_receivables: { params: { report_date: "2026-07-31", customer: "1", num_periods: 4 } },
    get_attachable: { params: { id: "7" } },
    get_balance_sheet: { params: { start_date: "2026-01-01", end_date: "2026-07-31", accounting_method: "Accrual" } },
    "get-bill": { params: { id: "3" } },
    get_bill_payment: { params: { id: "5" } },
    get_cash_flow: { params: { start_date: "2026-01-01", end_date: "2026-07-31", summarize_column_by: "Month" } },
    get_class: { params: { id: "5" } },
    get_company_info: { params: {} },
    get_credit_memo: { params: { id: "15" } },
    get_customer: { params: { id: "59" } },
    get_customer_balance: { params: { report_date: "2026-07-31", customer: "1" } },
    get_customer_sales: { params: { start_date: "2026-01-01", end_date: "2026-07-31", customer: "1" } },
    get_department: { params: { id: "4" } },
    get_deposit: { params: { id: "9" } },
    get_employee: { params: { id: "35" } },
    get_estimate: { params: { id: "10" } },
    get_general_ledger: { params: { start_date: "2026-01-01", end_date: "2026-07-31", account: "35", sort_by: "Date" } },
    get_invoice_pdf: { params: { invoice_id: "142" } },
    get_journal_entry: { params: { id: "12" } },
    get_payment: { params: { id: "21" } },
    get_payment_method: { params: { id: "2" } },
    get_preferences: { params: {} },
    get_profit_and_loss: { params: { start_date: "2026-01-01", end_date: "2026-07-31", accounting_method: "Accrual", summarize_column_by: "Month" } },
    get_purchase: { params: { id: "7" } },
    get_purchase_order: { params: { id: "11" } },
    get_refund_receipt: { params: { id: "3" } },
    get_sales_receipt: { params: { id: "5" } },
    get_tax_agency: { params: { id: "1" } },
    get_tax_code: { params: { id: "2" } },
    get_tax_rate: { params: { id: "2" } },
    get_term: { params: { id: "2" } },
    get_time_activity: { params: { id: "8" } },
    get_transfer: { params: { id: "4" } },
    get_trial_balance: { params: { start_date: "2026-01-01", end_date: "2026-07-31" } },
    "get-vendor": { params: { id: "30" } },
    get_vendor_balance: { params: { report_date: "2026-07-31", vendor: "30" } },
    get_vendor_credit: { params: { id: "6" } },
    get_vendor_expenses: { params: { start_date: "2026-01-01", end_date: "2026-07-31", vendor: "30" } },
    read_invoice: { params: { invoice_id: "142" } },
    read_item: { params: { item_id: "1" } },
    search_accounts: { params: { criteria: { Name: { LIKE: "%Bank%" } }, limit: 10 } },
    search_attachables: { params: { file_name: "receipt.pdf", content_type: "application/pdf", limit: 10 } },
    search_bill_payments: { params: { criteria: [{ field: "TotalAmt", value: 100, operator: ">=" }], limit: 10 } },
    search_bills: { params: { criteria: [{ field: "VendorRef", value: "30" }], limit: 10 } },
    search_budgets: { params: { name: "2026 Budget", active: true, limit: 10 } },
    search_classes: { params: { name: "Retail", active: true, limit: 10 } },
    search_credit_memos: { params: { customer_ref: "59", txn_date_from: "2026-01-01", txn_date_to: "2026-12-31", limit: 10 } },
    search_customers: { params: { criteria: [{ field: "DisplayName", value: "Alpha", operator: "LIKE" }], limit: 10 } },
    search_departments: { params: { name: "Sales", active: true, limit: 10 } },
    search_deposits: { params: { txn_date_from: "2026-07-01", txn_date_to: "2026-07-31", limit: 10 } },
    search_employees: { params: { criteria: [{ field: "Active", value: true }], limit: 10 } },
    search_estimates: { params: { criteria: [{ field: "CustomerRef", value: "59" }], limit: 5 } },
    search_invoices: { params: { criteria: [{ field: "Balance", value: 0, operator: ">" }, { field: "TxnDate", value: "2026-07-01", operator: ">=" }] } },
    search_items: { params: { criteria: { Name: { LIKE: "%Consult%" } } } },
    search_journal_entries: { params: { criteria: [{ field: "TxnDate", value: "2026-06-01", operator: ">=" }], limit: 10 } },
    search_payment_methods: { params: { name: "Check", active: true, limit: 10 } },
    search_payments: { params: { customer_ref: "1", txn_date_from: "2026-07-01", limit: 10 } },
    search_purchase_orders: { params: { vendor_ref: "30", txn_date_from: "2026-01-01", limit: 10 } },
    search_purchases: { params: { criteria: [{ field: "TxnDate", value: "2026-07-01", operator: ">=" }], limit: 10 } },
    search_refund_receipts: { params: { customer_ref: "1", limit: 10 } },
    search_sales_receipts: { params: { customer_ref: "1", txn_date_from: "2026-07-01", limit: 10 } },
    search_tax_agencies: { params: { name: "State", limit: 10 } },
    search_tax_codes: { params: { active: true, taxable: true, limit: 10 } },
    search_tax_rates: { params: { name: "CA Sales", active: true, limit: 10 } },
    search_terms: { params: { name: "Net 30", active: true, limit: 10 } },
    search_time_activities: { params: { employee_ref: "35", txn_date_from: "2026-07-01", limit: 10 } },
    search_transfers: { params: { txn_date_from: "2026-07-01", limit: 10 } },
    search_vendor_credits: { params: { vendor_ref: "30", limit: 10 } },
    search_vendors: { params: { criteria: [{ field: "DisplayName", value: "Tech", operator: "LIKE" }], limit: 10 } },
    update_account: { params: { account_id: "38", patch: { Description: "Updated" } } },
    update_attachable: { params: { id: "7", sync_token: "1", note: "Final receipt" } },
    "update-bill": { params: { bill: { Id: "3", PrivateNote: "updated" } } },
    update_bill_payment: { params: { billPayment: { Id: "5", SyncToken: "0", TotalAmt: 400 } } },
    update_class: { params: { id: "5", sync_token: "0", name: "Retail", active: true } },
    update_company_info: { params: { id: "123", sync_token: "0", company_name: "Acme Corp" } },
    update_credit_memo: { params: { id: "15", sync_token: "0", private_note: "updated" } },
    update_customer: { params: { customer: { Id: "59", SyncToken: "0", DisplayName: "Alpha Enterprises", sparse: true } } },
    update_department: { params: { id: "4", sync_token: "0", name: "Marketing" } },
    update_deposit: { params: { id: "9", sync_token: "0", private_note: "Bank deposit" } },
    update_employee: { params: { employee: { Id: "35", SyncToken: "0", DisplayName: "John Doe" } } },
    update_estimate: { params: { estimate: { Id: "10", SyncToken: "0", CustomerRef: { value: "1" } } } },
    update_invoice: { params: { invoice_id: "142", patch: { CustomerMemo: { value: "Thanks" } } } },
    update_item: { params: { item_id: "1", patch: { UnitPrice: 160 } } },
    update_journal_entry: { params: { journalEntry: { Id: "12", SyncToken: "0", PrivateNote: "revised" } } },
    update_payment: { params: { id: "21", sync_token: "0", total_amt: 200 } },
    update_payment_method: { params: { id: "2", sync_token: "0", name: "ACH" } },
    update_purchase: { params: { purchase: { Id: "7", SyncToken: "0", PrivateNote: "updated" } } },
    update_purchase_order: { params: { id: "11", sync_token: "0", private_note: "Revised" } },
    update_refund_receipt: { params: { id: "3", sync_token: "0", private_note: "updated" } },
    update_sales_receipt: { params: { id: "5", sync_token: "0", private_note: "updated" } },
    update_term: { params: { id: "2", sync_token: "0", due_days: 60 } },
    update_time_activity: { params: { id: "8", sync_token: "0", hours: 5 } },
    update_transfer: { params: { id: "4", sync_token: "0", amount: 750 } },
    "update-vendor": { params: { vendor: { Id: "30", SyncToken: "0", DisplayName: "Tech Supplies Co" } } },
    update_vendor_credit: { params: { id: "6", sync_token: "0", private_note: "adjusted" } },
    // ---- Platform-internal providers (arguments are flat, no params wrapper) ----
    get_resource: { resource_id: "1" },
    list_messages: { maxResults: 10 },
    search_messages: { q: "from:john@example.com is:unread", maxResults: 10 },
    get_message: { message_id: "1945abc" },
    get_message_content: { message_id: "1945abc" },
    send_message: { body: { raw: "RnJvbTogdXNlckBnbWFpbC5jb20..." } },
    list_labels: {},
    get_label: { label_id: "STARRED" },
    create_draft: { body: { message: { raw: "RnJvbTogdXNlckBnbWFpbC5jb20..." } } },
    list_drafts: { maxResults: 10 },
    get_draft: { draft_id: "draft123" },
    search: { body: { query: "Sales 2026", page_size: 10 } },
    query_database: { database_id: "9a1b2c", page_size: 20 },
    get_page: { page_id: "c2e3f4" },
    create_page: { parent: { type: "page_id", page_id: "c2e3f4" }, properties: { title: { title: [ { text: { content: "My new page" } } ] } } },
    update_page: { page_id: "c2e3f4", properties: { title: { title: [ { text: { content: "Updated title" } } ] } } },
    delete_page: { page_id: "c2e3f4" },
    get_page_content: { block_id: "c2e3f4", page_size: 100 },
    append_blocks: { block_id: "c2e3f4", children: [ { object: "block", type: "paragraph", paragraph: { rich_text: [ { text: { content: "Hello from MRKTPLC" } } ] } } ] },
    get_block: { block_id: "b1a2c3" },
    update_block: { block_id: "b1a2c3", body: { paragraph: { rich_text: [ { text: { content: "New text" } } ] } } },
    delete_block: { block_id: "b1a2c3" },
    get_database: { database_id: "9a1b2c" },
    create_database: { parent: { type: "page_id", page_id: "c2e3f4" }, title: [ { text: { content: "CRM" } } ], properties: { Name: { title: {} } } },
    update_database: { database_id: "9a1b2c", title: [ { text: { content: "CRM 2026" } } ] },
    get_user: { user_id: "u123" },
    list_users: { page_size: 100 },
    send_text: { to: "919876543210", body: "Hello from MRKTPLC" },
    list_templates: {},
  };

  // Plain-language "how to use" hints for the most common tools. Shown above
  // the auto-generated field list so the user knows the typical values (e.g.
  // all customers vs a specific one). Inner-field phrasing — the Example Payload
  // panel shows the full wrapped {tool_name, params:{params:{…}}} request.
  const TOOL_NOTES = {
    search_customers: "All customers → fetchAll: true. Specific by name → criteria: [{field:'DisplayName', value:'Alpha', operator:'LIKE'}]. Single customer by Id → use get_customer with id.",
    get_customer: "Fetch ONE customer by Id, e.g. id: '59'. To find/list many customers use search_customers.",
    search_vendors: "All vendors → fetchAll: true. Specific → criteria: [{field:'DisplayName', value:'Tech', operator:'LIKE'}].",
    search_invoices: "All unpaid → criteria: [{field:'Balance', value: 0, operator: '>'}]. By customer → criteria: [{field:'CustomerRef', value: '1'}].",
    read_invoice: "Read ONE invoice by Id: invoice_id: '142'.",
    search_items: "All items → fetchAll: true. By name → criteria: {Name: {LIKE: '%Consult%'}}.",
    search_payments: "By customer → customer_ref: '1'. Add txn_date_from / txn_date_to for a date range.",
    get_balance_sheet: "Date-range report → start_date, end_date, accounting_method. Empty params {} uses server defaults.",
    get_profit_and_loss: "Date-range report → start_date, end_date, accounting_method, summarize_column_by.",
    get_message_content: "message_id kis se milta hai: pehle list_messages ya search_messages chalao, response ke messages[].id ko copy karke yahan daalo. Example: message_id: '18f4c2b3a1d5e9f0'.",
    send_message: "Email bhejne ke liye body ko base64url me encode karo, example: body: {raw: 'RnJvbTogdXNlckBnbWFpbC5jb20...'}. Draft se bhejna ho to draft id ko message id ki tarah treat karo.",
    list_drafts: "Draft list se draft id milegi → get_draft me use karo. Draft ko send karna ho to send_message me uski message id daalo.",
  };

  // True whenever the selected MCP needs a client-supplied credential before
  // it can be used — platform_internal providers always do; any other
  // transport (sse/streamable-http/stdio) does too if the admin declared a
  // credential schema for it (server.requires_credentials, from the list API).
  $: needsProviderConnect = playgroundType === 'mcp' && selectedItem
    && (selectedItem.transport_type === 'platform_internal' || selectedItem.requires_credentials === true);
  $: requiresRedirect = provConfig?.requires_redirect === true;

  onMount(async () => {
    if (clientKey) {
      await verifyAndFetchAll();
    }
    // Listen for the provider OAuth popup callback closing.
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
        tool_result: (m.tool_results && m.tool_results.length) ? JSON.stringify(m.tool_results) : null
      }));
      scrollChat();
    } catch (err) {
      chatError = err.message;
    } finally {
      chatLoadingHistory = false;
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
        // Fetch the provider's credential schema + connection status so the
        // "enter your token → Connect" form can render (platform_internal, or
        // any transport the admin declared credentials_fields for). Once
        // connected, provFetchStatus()/provDiscover() populate the live tool list.
        provFetchConfig(item.id);
      } else {
        // Public/no-auth MCP server: discover its live tool list directly
        // (e.g. all 142 QuickBooks tools) so the dropdown can list every
        // offered tool — no client credential needed.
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
      // 1. Submit the chat task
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

      // 2. Poll for the result
      let result = null;
      const maxWait = 120_000; // 2 min timeout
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
        tool_result: result.tool_result || null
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
  // --- Generic MCP (stdio/sse) discover + tool picker ---
  // Lists every tool the server exposes (e.g. all 142 from the QuickBooks MCP
  // server) so the user picks from a dropdown instead of typing a tool_name.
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
    // Prefer the curated example (callable params) when we have one.
    if (TOOL_EXAMPLES[selectedMcpTool] !== undefined) {
      payloadInput = JSON.stringify({ tool_name: selectedMcpTool, params: TOOL_EXAMPLES[selectedMcpTool] }, null, 2);
      return;
    }
    const params = buildSchemaDefaults(tool?.input_schema);
    payloadInput = JSON.stringify({ tool_name: selectedMcpTool, params }, null, 2);
  }

  // Return the full example request payload ({tool_name, params}) for a tool
  // name, or null when no curated example exists. Used to show the user exactly
  // what to send in the playground.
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

  // Build a params object matching the tool's input_schema structure (one level
  // of nesting). Some MCP servers wrap their args in a `params` object (e.g. the
  // QuickBooks MCP server's tools require {params: {id: ...}}); seeding that
  // wrapper avoids "Required at params" validation errors.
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

  // Flatten a tool's input_schema into a readable field list. For MCP servers
  // that wrap their args in a `params` object (the QuickBooks MCP server does),
  // drill one level in so the user sees the real fields (id, criteria, limit…),
  // not a lone `params` wrapper. Covers every discovered tool — no curation needed.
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

  // Always-present example payload: curated when we have one, otherwise derived
  // from the schema so every tool shows a callable starting point.
  function mcpExample(name) {
    if (TOOL_EXAMPLES[name] !== undefined) {
      return { tool_name: name, params: TOOL_EXAMPLES[name] };
    }
    const tool = mcpDiscoveredTools.find(t => t.name === name);
    return { tool_name: name, params: buildSchemaDefaults(tool?.input_schema) };
  }

  // --- Generic provider connect/discover helpers ---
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
      // Seed the playground from the provider's tool catalog.
      const firstTool = provConfig.tools?.[0];
      if (firstTool) {
        selectedProvTool = firstTool.name;
        syncProvPayload();
      } else {
        payloadInput = JSON.stringify({ tool_name: 'default_tool', params: {} }, null, 2);
      }
      // Check existing connection status (only meaningful once we know it may be connected).
      await provFetchStatus();
    } catch (err) { /* ignore */ }
  }

  async function provConnect() {
    if (!selectedItem) return;
    // Basic required-field check.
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

  // --- WhatsApp tool payload/notes helpers (names overlap gmail's, so these
  // are schema-driven rather than name-keyed) ---
  const WA_HINTS = {
    recipient: '919876543210',
    message: 'Hello from MRKTPLC',
    query: 'ravi',
    chat_jid: '91XXXXXXXXXX@s.whatsapp.net',
    jid: '91XXXXXXXXXX@s.whatsapp.net',
    message_id: '3EB0FILLFROMlist_messages',
    media_path: '/tmp/file.pdf',
    sender_phone_number: '',
    limit: 20,
    page: 0,
    after: '',
    before: '',
  };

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

  const WA_TOOL_NOTES = {
    send_message: "recipient = full international digits (e.g. 919876543210, no + or spaces). WhatsApp number must exist.",
    send_file: "media_path is a path inside the bridge container (mounted from mcp-servers/...). Use a file the server can read, e.g. /tmp/sample.pdf.",
    send_audio_message: "media_path must point to an Ogg Opus (.ogg) file. Audio is sent as a voice note.",
    download_media: "message_id + chat_jid aane ke liye pehle list_messages chalao, response se ID/JID copy karke yahan daalo.",
    list_messages: "limit: kitne messages chahiye. Optional query/chat_jid filter se narrow karo.",
    get_message_context: "message_id + chat_jid chahiye — pehle list_messages se lo.",
    search_contacts: "query: contact ka naam ya phone number.",
    get_chat: "chat_jid = '91XXXXXXXXXX@s.whatsapp.net' ya group id.",
    get_direct_chat_by_contact: "sender_phone_number full digits me do.",
    get_contact_chats: "jid + limit.",
    get_last_interaction: "jid ke liye last activity timestamp.",
    list_chats: "All chats with last message times — no required params.",
  };

  function syncProvPayload() {
    const tool = provDiscoveredTools.find(t => t.name === selectedProvTool)
      || provConfig?.tools?.find(t => t.name === selectedProvTool);
    // WhatsApp tools share names with gmail (send_message, list_messages) but
    // have different schemas — build their payload from the tool schema.
    if (isWhatsapp && tool) {
      payloadInput = JSON.stringify({ tool_name: selectedProvTool, params: waExampleForTool(tool) }, null, 2);
      return;
    }
    // Prefer the curated example when we have one.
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

  // --- WhatsApp bridge QR linking (per-client) ---
  function stopWaPoll() {
    if (waPoll) { clearInterval(waPoll); waPoll = null; }
  }

  function clearWaQr() {
    if (waQrSrc) { URL.revokeObjectURL(waQrSrc); waQrSrc = ''; }
  }

  // The /qr endpoint is client-key protected, so a plain <img> can't load it —
  // fetch it with the header and display the blob via an object URL.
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
    } catch (_) { /* keep the previous QR if one refresh fails */ }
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
        provFetchStatus(selectedItem.id);
        fetchAllClientData();
        return;
      }
      if (data.qr_ready) {
        waQrUrl = `/api/v1/client/mcps/${selectedItem.id}/whatsapp/qr?t=${Date.now()}`;
        await refreshWaQr();
      }
      // Poll: refresh the QR image (whatsmeow rotates the code) and watch for a
      // successful scan. Cap at ~3 min so a forgotten tab doesn't poll forever.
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
            provFetchStatus(selectedItem.id);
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
      provFetchStatus(selectedItem.id);
      fetchAllClientData();
    } catch (err) {
      waMsg = err.message;
    }
  }

  onDestroy(() => { stopWaPoll(); clearWaQr(); });
</script>

{#if !clientKey}
  <!-- Client Key Login Screen -->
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
{:else}
  <!-- Main Client Portal Layout -->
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
            class="w-full flex items-center justify-between px-3.5 py-2.5 rounded-xl text-sm font-medium transition-all
              {activeTab === 'chat' ? 'bg-gradient-to-r from-blue-600 to-indigo-600 text-white shadow-lg shadow-blue-600/30' : 'text-slate-300 hover:text-white hover:bg-slate-900 border border-slate-800'}"
          >
            <span class="flex items-center gap-3"><Bot class="w-4 h-4" /> Ask AI</span>
            <span class="text-[10px] px-2 py-0.5 rounded-full bg-blue-500/20 text-blue-300 font-bold">AI</span>
          </button>

          <button
            on:click={() => { activeTab = 'mcps'; selectedItem = null; }}
            class="w-full flex items-center justify-between px-3.5 py-2.5 rounded-xl text-sm font-medium transition-all
              {activeTab === 'mcps' ? 'bg-purple-600 text-white shadow-lg shadow-purple-600/20' : 'text-slate-400 hover:text-white hover:bg-slate-900'}"
          >
            <span class="flex items-center gap-3"><Cpu class="w-4 h-4" /> MCP Integrations</span>
            <span class="text-xs px-2 py-0.5 rounded-full bg-slate-800 text-purple-300 font-bold">{mcpsList.length}</span>
          </button>

          <button
            on:click={() => { activeTab = 'key_info'; selectedItem = null; }}
            class="w-full flex items-center gap-3 px-3.5 py-2.5 rounded-xl text-sm font-medium transition-all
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
            class="p-2 text-slate-400 hover:text-rose-400 hover:bg-slate-900 rounded-lg transition-colors"
            title="Sign out"
          >
            <LogOut class="w-4 h-4" />
          </button>
        </div>
      </div>
    </aside>

    <!-- Main Content Area -->
    <div class="flex-1 flex flex-col min-w-0 h-full overflow-hidden">
      <!-- Top Bar -->
      <header class="h-16 border-b border-slate-800/80 bg-slate-950/40 backdrop-blur-md px-8 flex items-center justify-end shrink-0 z-30">
        <!-- Gateway Connected pill with hover dropdown -->
        <div class="relative group">
          <button class="flex items-center gap-2 px-3.5 py-1.5 bg-emerald-500/10 border border-emerald-500/30 rounded-full text-xs font-semibold text-emerald-400 hover:bg-emerald-500/20 transition-all cursor-pointer">
            <span class="w-2 h-2 rounded-full bg-emerald-400 animate-pulse"></span>
            Gateway Connected
            <span class="text-[10px] text-slate-400 ml-1">▼</span>
          </button>

          <!-- Hover Dropdown Menu for Navigation & Endpoint Info -->
          <div class="absolute right-0 top-full mt-2 w-72 bg-slate-900 border border-slate-800 rounded-2xl shadow-2xl p-3 hidden group-hover:block transition-all z-50">
            <!-- Gateway Endpoint Info Inside Dropdown -->
            <div class="p-2.5 mb-2 bg-slate-950 rounded-xl border border-slate-800 space-y-1">
              <div class="text-[10px] font-bold uppercase tracking-wider text-emerald-400 flex items-center gap-1.5">
                <span class="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse"></span>
                Gateway Connected
              </div>
              <div class="text-[10px] text-slate-400">Access Endpoint:</div>
              <div class="text-[10px] font-mono text-blue-400 bg-blue-500/10 p-1.5 rounded-lg border border-blue-500/20 break-all select-all">
                {window.location.protocol}//{window.location.hostname}:8001/api/v1/client/
              </div>
            </div>

            <div class="text-[10px] font-bold uppercase tracking-wider text-slate-500 px-2 py-1">Navigation Tabs</div>
            <button 
              on:click={openChat}
              class="w-full flex items-center justify-between px-3 py-2 rounded-xl text-xs font-medium transition-all {activeTab === 'chat' ? 'bg-blue-600 text-white' : 'text-slate-300 hover:bg-slate-800'}"
            >
              <span class="flex items-center gap-2.5"><Bot class="w-4 h-4" /> Ask AI</span>
              <span class="text-[9px] px-1.5 py-0.5 rounded-full bg-blue-500/20 text-blue-300 font-bold">AI</span>
            </button>
            <button
              on:click={() => { activeTab = 'mcps'; selectedItem = null; }}
              class="w-full flex items-center justify-between px-3 py-2 rounded-xl text-xs font-medium transition-all {activeTab === 'mcps' ? 'bg-purple-600 text-white' : 'text-slate-300 hover:bg-slate-800'}"
            >
              <span class="flex items-center gap-2.5"><Cpu class="w-4 h-4" /> MCP Integrations</span>
              <span class="text-[10px] font-bold text-purple-400">{mcpsList.length}</span>
            </button>
            <button
              on:click={() => { activeTab = 'key_info'; selectedItem = null; }}
              class="w-full flex items-center gap-2.5 px-3 py-2 rounded-xl text-xs font-medium transition-all {activeTab === 'key_info' ? 'bg-blue-600 text-white' : 'text-slate-300 hover:bg-slate-800'}"
            >
              <Key class="w-4 h-4" /> My Credentials
            </button>
          </div>
        </div>
      </header>

      <!-- View Content -->
      <main class="flex-1 w-full min-h-0 {activeTab === 'chat' ? 'flex flex-col overflow-hidden p-4 md:p-6' : 'p-8 max-w-7xl mx-auto overflow-y-auto space-y-6'}">

        <!-- Tab: Ask AI -->
        {#if activeTab === 'chat'}
          <div class="flex-1 flex min-h-0 gap-4 w-full h-full">
            <!-- Chat history sidebar -->
            <aside class="w-64 shrink-0 hidden md:flex flex-col min-h-0 rounded-2xl bg-slate-900/60 border border-slate-800/60 overflow-hidden">
              <div class="p-3 border-b border-slate-800 flex items-center justify-between">
                <span class="text-xs font-semibold text-slate-300 uppercase tracking-wider">History</span>
                <button on:click={newChat} class="text-[10px] px-2 py-1 rounded-lg bg-blue-600 hover:bg-blue-500 text-white font-medium transition-all cursor-pointer">New chat</button>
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

            <!-- Chat column -->
            <div class="flex-1 flex flex-col min-h-0 w-full h-full">
              <!-- Mobile-only: new chat shortcut -->
              <div class="flex md:hidden items-center justify-between pb-2">
                <button on:click={newChat} class="text-[10px] px-2 py-1 rounded-lg bg-blue-600 hover:bg-blue-500 text-white font-medium transition-all cursor-pointer">New chat</button>
                <span class="text-[10px] text-slate-500">{chatThreads.length} saved {chatThreads.length === 1 ? 'chat' : 'chats'}</span>
              </div>
              {#if chatMessages.length === 0}
            <!-- Initial Centered Query View -->
            <div class="flex-1 flex flex-col items-center justify-center max-w-3xl mx-auto text-center px-4 w-full my-auto">
              <div class="w-12 h-12 rounded-2xl bg-gradient-to-tr from-blue-600 to-indigo-600 flex items-center justify-center text-white shadow-xl shadow-blue-500/20 mb-4">
                <Bot class="w-6 h-6" />
              </div>
              <h1 class="text-2xl font-bold text-white tracking-tight mb-2">What would you like to ask?</h1>
              <p class="text-sm text-slate-400 mb-8">Ask anything in plain English — assistant executes connected tools & replies instantly.</p>

              <!-- Centered Query Input Box -->
              <div class="w-full bg-slate-900/90 rounded-2xl p-3 shadow-2xl backdrop-blur-xl border border-slate-700/50 focus-within:border-blue-500/80 transition-all">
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
                    <div class="max-w-[82%] rounded-2xl px-4 py-3 text-sm shadow-md {msg.role === 'user' ? 'bg-blue-600 text-white rounded-br-xs' : 'bg-slate-900/90 text-slate-200 rounded-bl-xs'}">
                      <div class="whitespace-pre-wrap break-words leading-relaxed">{@html linkify(msg.text)}</div>
                      {#if msg.tool_calls && msg.tool_calls.length}
                        <div class="mt-2.5 pt-2 border-t border-slate-800 space-y-1">
                          {#each msg.tool_calls as tc, i}
                            <div class="text-[10px] font-mono text-slate-400 flex items-center gap-1.5">
                              <span class="text-slate-500">#{i + 1}</span> ⚙️ {tc.mcp_name} → <span class="text-blue-400">{tc.tool_name}</span>
                            </div>
                          {/each}
                        </div>
                      {:else if msg.tool_call}
                        <div class="mt-2.5 pt-2 border-t border-slate-800 text-[10px] font-mono text-slate-400 flex items-center gap-1.5">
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
                    <div class="bg-slate-900/90 rounded-2xl rounded-bl-xs px-4 py-3 text-sm text-slate-400 flex items-center gap-2.5 shadow-md">
                      <Loader2 class="w-4 h-4 animate-spin text-blue-400" /> Thinking…
                    </div>
                  </div>
                {/if}
              </div>

              <!-- Input at Bottom -->
              <div class="pt-3 pb-2 px-1">
                <div class="bg-slate-900/90 rounded-2xl p-2.5 shadow-2xl backdrop-blur-xl border border-slate-700/50 focus-within:border-blue-500/80 transition-all flex items-center gap-2">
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
          </div>

        <!-- Tab 2: MCP Integrations -->
        {:else if activeTab === 'mcps'}
          <div>
            <div class="mb-6">
              <h2 class="text-xl font-bold text-white flex items-center gap-2">
                <Cpu class="w-6 h-6 text-purple-400" />
                Available MCP Protocol Integrations
              </h2>
              <p class="text-sm text-slate-400">Model Context Protocol (STDIO & SSE) tools registered by Admin.</p>
            </div>

            <div class="grid grid-cols-1 md:grid-cols-2 gap-5">
              {#if mcpsList.length === 0}
                <div class="col-span-2 p-8 text-center bg-slate-900/60 border border-slate-800 rounded-2xl text-slate-500">
                  No MCP protocol servers connected by Admin yet.
                </div>
              {/if}
              {#each mcpsList as mcp}
                <div class="bg-slate-900/70 border border-slate-800 hover:border-purple-500/40 p-6 rounded-2xl space-y-4 transition-all">
                  <div class="flex items-center justify-between">
                    <div>
                      <h3 class="text-lg font-bold text-white">{mcp.name}</h3>
                      <span class="text-xs text-purple-400 font-semibold uppercase">{mcp.transport_type === 'websocket' ? 'streamable http' : mcp.transport_type} Protocol</span>
                      {#if mcp.requires_credentials}
                        <span class="ml-2 text-[10px] px-1.5 py-0.5 bg-blue-500/10 text-blue-400 border border-blue-500/20 rounded uppercase font-semibold">Requires your credential</span>
                      {/if}
                    </div>
                    {#if mcp.enabled === false}
                      <span class="px-2.5 py-1 text-xs font-medium text-rose-400 bg-rose-500/10 border border-rose-500/30 rounded-md">
                        disconnected
                      </span>
                    {:else if mcp.requires_credentials && mcp.provider_connected === false}
                      <span class="px-2.5 py-1 text-xs font-medium text-amber-400 bg-amber-500/10 border border-amber-500/30 rounded-md">
                        needs auth
                      </span>
                    {:else}
                      <span class="px-2.5 py-1 text-xs font-medium text-emerald-400 bg-emerald-500/10 border border-emerald-500/20 rounded-md">
                        connected
                      </span>
                    {/if}
                  </div>

                  <p class="text-xs text-slate-300">{mcp.description || 'No description'}</p>

                  <div class="flex items-center justify-between pt-2">
                    <span class="text-xs text-slate-500">Tools: {mcp.capabilities?.tools?.length || 0} offered</span>
                    <div class="flex items-center gap-2">
                      {#if mcp.enabled === false}
                        <button 
                          on:click={() => toggleMcp(mcp, 'connect')}
                          class="inline-flex items-center gap-1.5 px-3 py-2 bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-semibold rounded-xl transition-all cursor-pointer"
                        >
                          <Zap class="w-3.5 h-3.5" /> Connect
                        </button>
                        <button 
                          on:click={() => openPlayground(mcp, 'mcp')}
                          class="inline-flex items-center gap-1.5 px-3.5 py-2 bg-purple-600 hover:bg-purple-500 text-white text-xs font-semibold rounded-xl transition-all cursor-pointer"
                        >
                          <Play class="w-3.5 h-3.5" /> Call MCP Tool
                        </button>
                      {:else if mcp.requires_credentials && mcp.provider_connected === false}
                        <button 
                          on:click={() => openPlayground(mcp, 'mcp')}
                          class="inline-flex items-center gap-1.5 px-3 py-2 bg-amber-600 hover:bg-amber-500 text-white text-xs font-semibold rounded-xl transition-all cursor-pointer"
                        >
                          <Zap class="w-3.5 h-3.5" /> Connect Account
                        </button>
                        <button 
                          on:click={() => toggleMcp(mcp, 'disconnect')}
                          class="inline-flex items-center gap-1.5 px-3.5 py-2 bg-rose-600/80 hover:bg-rose-600 text-white text-xs font-semibold rounded-xl transition-all cursor-pointer"
                        >
                          Disconnect
                        </button>
                      {:else}
                        <button 
                          on:click={() => toggleMcp(mcp, 'disconnect')}
                          class="inline-flex items-center gap-1.5 px-3.5 py-2 bg-rose-600/80 hover:bg-rose-600 text-white text-xs font-semibold rounded-xl transition-all cursor-pointer"
                        >
                          <Zap class="w-3.5 h-3.5" /> Disconnect
                        </button>
                        <button 
                          on:click={() => openPlayground(mcp, 'mcp')}
                          class="inline-flex items-center gap-1.5 px-3.5 py-2 bg-purple-600 hover:bg-purple-500 text-white text-xs font-semibold rounded-xl transition-all cursor-pointer"
                        >
                          <Play class="w-3.5 h-3.5" /> Call MCP Tool
                        </button>
                      {/if}
                    </div>
                  </div>
                </div>
              {/each}
            </div>
          </div>

        <!-- Tab 3: Open Source Tools -->
        <!-- Tab 4: My Credentials -->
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

        <!-- Interactive Playground Execution Overlay / Box -->
        {#if selectedItem}
          <div class="bg-slate-900 border border-blue-500/30 rounded-2xl p-6 shadow-2xl space-y-4">
            <div class="flex items-center justify-between border-b border-slate-800 pb-4">
              <div>
                <h3 class="text-lg font-bold text-white flex items-center gap-2">
                  <Terminal class="w-5 h-5 text-blue-400" />
                  Test Execution Playground: {selectedItem.service_name || selectedItem.name}
                </h3>
                <span class="text-xs text-slate-400 capitalize">Type: {playgroundType}</span>
              </div>
              <button 
                on:click={() => selectedItem = null}
                class="px-3 py-1 bg-slate-800 hover:bg-slate-700 text-slate-300 text-xs font-semibold rounded-lg"
              >
                Close Playground
              </button>
            </div>

            <div class="grid grid-cols-1 md:grid-cols-2 gap-6">
              <div>
                {#if needsProviderConnect}
                  <!-- Generic Provider Connect Panel -->
                  <div class="mb-4 p-4 bg-slate-950/80 border border-slate-800 rounded-xl space-y-3">
                    <div class="flex items-center justify-between">
                      <span class="text-xs font-semibold text-emerald-400 uppercase tracking-wider">
                        {provConfig?.name || provConfig?.provider || 'Provider'} Connection
                      </span>
                      {#if provStatus?.connected}
                        <span class="text-[10px] px-2 py-0.5 bg-emerald-500/10 text-emerald-400 border border-emerald-500/20 rounded">
                          Connected{#if provStatus.environment} · {provStatus.environment}{/if}{#if provStatus.realm_id} · realm {provStatus.realm_id}{/if}
                        </span>
                      {:else}
                        <span class="text-[10px] px-2 py-0.5 bg-slate-800 text-slate-400 border border-slate-700 rounded">Not connected</span>
                      {/if}
                    </div>

                    {#if !provStatus?.connected}
                      {#if isWhatsapp}
                        <div class="space-y-3">
                          <p class="text-[11px] text-slate-400 leading-relaxed">
                            Link your own WhatsApp number: scan the QR with your phone
                            (WhatsApp → Settings → Linked devices → Link a device).
                          </p>
                          {#if !waQrUrl && !waLinked}
                            <button on:click={waLink} disabled={waLinking}
                              class="w-full py-2 bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-semibold rounded-lg disabled:opacity-50">
                              {waLinking ? 'Starting...' : 'Start Linking WhatsApp'}
                            </button>
                          {:else if waQrSrc}
                            <div class="flex flex-col items-center gap-2">
                              <img src={waQrSrc} alt="WhatsApp QR" class="w-44 h-44 bg-white rounded-lg p-2" />
                              <p class="text-[10px] text-slate-500">QR refreshes every ~30s. Waiting for scan…</p>
                            </div>
                          {/if}
                          {#if waMsg}<div class="text-[11px] text-slate-400">{waMsg}</div>{/if}
                        </div>
                      {:else}
                        {#if provConfig}
                          {#each provConfig.credentials_fields as cf}
                            {#if cf.type === 'textarea'}
                              <textarea
                                bind:value={provCredentials[cf.name]}
                                placeholder={cf.label || cf.name}
                                rows="5"
                                class="w-full bg-slate-900 border border-slate-800 rounded-lg px-3 py-2 text-[11px] text-white font-mono focus:outline-none focus:border-emerald-500"></textarea>
                            {:else}
                              <input
                                type={cf.type === 'password' ? 'password' : 'text'}
                                bind:value={provCredentials[cf.name]}
                                placeholder={cf.label || cf.name}
                                class="w-full bg-slate-900 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white font-mono focus:outline-none focus:border-emerald-500" />
                            {/if}
                          {/each}
                          {#if provConfig.environments && provConfig.environments.length > 1}
                            <label class="block text-[10px] font-semibold text-slate-400 uppercase tracking-wider mb-1">Environment</label>
                            <select bind:value={provEnvironment}
                              class="w-full bg-slate-900 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white focus:outline-none focus:border-emerald-500">
                              {#each provConfig.environments as env}
                                <option value={env.name}>{env.name}</option>
                              {/each}
                            </select>
                          {/if}
                        {/if}
                        <button on:click={provConnect} disabled={provConnecting || !provConfig}
                          class="w-full py-2 bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-semibold rounded-lg disabled:opacity-50">
                          {provConnecting ? 'Starting...' : `Connect${provConfig?.name ? ' to ' + provConfig.name : ''}`}
                        </button>
                      {/if}
                    {:else}
                      <div class="flex gap-2">
                        {#if requiresRedirect}
                          <button on:click={provRefresh} class="flex-1 py-1.5 bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-semibold rounded-lg">Refresh Token</button>
                        {/if}
                        {#if isWhatsapp}
                          <button on:click={waUnlink} class="flex-1 py-1.5 bg-rose-600/20 hover:bg-rose-600 text-rose-300 hover:text-white text-xs font-semibold rounded-lg">Unlink WhatsApp</button>
                        {:else}
                          <button on:click={provDisconnect} class="flex-1 py-1.5 bg-rose-600/20 hover:bg-rose-600 text-rose-300 hover:text-white text-xs font-semibold rounded-lg">Disconnect</button>
                        {/if}
                      </div>
                    {/if}

                    {#if provMsg}<div class="text-[11px] text-slate-400">{provMsg}</div>{/if}

                    {#if provStatus?.connected && provDiscoveredTools.length}
                      <div>
                        <label class="block text-[10px] font-semibold text-slate-400 uppercase tracking-wider mb-1">Tool</label>
                        <select bind:value={selectedProvTool} on:change={syncProvPayload}
                          class="w-full bg-slate-900 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white focus:outline-none focus:border-emerald-500">
                          {#each provDiscoveredTools as t}
                            <option value={t.name}>{t.name}</option>
                          {/each}
                        </select>
                        <p class="mt-1 text-[10px] text-slate-500">{provDiscoveredTools.find(t => t.name === selectedProvTool)?.description}</p>
                        {#if (isWhatsapp ? WA_TOOL_NOTES[selectedProvTool] : TOOL_NOTES[selectedProvTool])}
                          <div class="mt-2 text-[10px] text-amber-300 bg-amber-500/5 border border-amber-500/20 rounded-lg p-2 leading-relaxed">
                            <span class="font-semibold text-amber-400">How to use: </span>{isWhatsapp ? WA_TOOL_NOTES[selectedProvTool] : TOOL_NOTES[selectedProvTool]}
                          </div>
                        {/if}
                        {#if examplePayloadForTool(selectedProvTool)}
                          <div class="mt-2 bg-slate-950 border border-emerald-500/20 rounded-lg p-2">
                            <div class="text-[9px] font-semibold text-emerald-400 uppercase tracking-wider mb-1">Example Payload</div>
                            <pre class="text-[10px] text-emerald-300 font-mono whitespace-pre-wrap break-all">{JSON.stringify(examplePayloadForTool(selectedProvTool), null, 2)}</pre>
                          </div>
                        {/if}
                      </div>
                    {/if}
                  </div>
                {/if}

                {#if !needsProviderConnect && playgroundType === 'mcp' && mcpDiscoveredTools.length}
                  <div class="mb-4">
                    <label class="block text-[10px] font-semibold text-slate-400 uppercase tracking-wider mb-1">
                      Tool ({mcpDiscoveredTools.length} offered)
                    </label>
                    <select bind:value={selectedMcpTool} on:change={syncMcpPayload}
                      class="w-full bg-slate-900 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white focus:outline-none focus:border-blue-500">
                      {#each mcpDiscoveredTools as t}
                        <option value={t.name}>{t.name}</option>
                      {/each}
                    </select>
                    <p class="mt-1 text-[10px] text-slate-500">{mcpDiscoveredTools.find(t => t.name === selectedMcpTool)?.description}</p>

                    {#if TOOL_NOTES[selectedMcpTool]}
                      <div class="mt-2 text-[10px] text-amber-300 bg-amber-500/5 border border-amber-500/20 rounded-lg p-2 leading-relaxed">
                        <span class="font-semibold text-amber-400">How to use: </span>{TOOL_NOTES[selectedMcpTool]}
                      </div>
                    {/if}

                    {#if mcpToolFields(selectedMcpTool).length}
                      <div class="mt-2 bg-slate-950 border border-slate-800 rounded-lg p-2">
                        <div class="flex items-center justify-between mb-1">
                          <span class="text-[9px] font-semibold text-slate-400 uppercase tracking-wider">Fields</span>
                          <span class="text-[9px] text-slate-600">{mcpToolFields(selectedMcpTool).length} · <span class="text-rose-400">*</span>required</span>
                        </div>
                        <div class="space-y-1 max-h-44 overflow-y-auto pr-1">
                          {#each mcpToolFields(selectedMcpTool) as f}
                            <div class="text-[10px]">
                              <span class="font-mono text-indigo-300">{f.name}</span>{#if f.required}<span class="text-rose-400">*</span>{/if}
                              <span class="font-mono text-slate-500">: {f.type}</span>
                              {#if f.enum}<span class="font-mono text-slate-600"> ({f.enum.join(' | ')})</span>{/if}
                              {#if f.description}<div class="text-slate-500 pl-2 leading-snug">{f.description}</div>{/if}
                            </div>
                          {/each}
                        </div>
                      </div>
                    {/if}

                    <div class="mt-2 bg-slate-950 border border-blue-500/20 rounded-lg p-2">
                      <div class="text-[9px] font-semibold text-blue-400 uppercase tracking-wider mb-1">Example Payload</div>
                      <pre class="text-[10px] text-indigo-300 font-mono whitespace-pre-wrap break-all">{JSON.stringify(mcpExample(selectedMcpTool), null, 2)}</pre>
                    </div>
                  </div>
                {/if}

                <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-2">Request Payload (JSON)</label>
                <textarea
                  bind:value={payloadInput}
                  rows="8"
                  class="w-full bg-slate-950 border border-slate-800 rounded-xl p-3 font-mono text-xs text-indigo-300 focus:outline-none focus:border-blue-500"
                ></textarea>
                <button 
                  on:click={executePlayground}
                  disabled={executing}
                  class="mt-3 w-full py-2.5 bg-blue-600 hover:bg-blue-500 text-white font-semibold text-xs rounded-xl shadow-lg transition-all flex items-center justify-center gap-2 disabled:opacity-50"
                >
                  <Play class="w-4 h-4" />
                  {executing ? 'Executing Request...' : 'Send Gateway Request'}
                </button>
              </div>

              <div>
                <label class="block text-xs font-semibold text-slate-400 uppercase tracking-wider mb-2">Gateway Response</label>
                <div class="w-full h-48 bg-slate-950 border border-slate-800 rounded-xl p-3 font-mono text-xs text-emerald-400 overflow-y-auto">
                  {#if executionResult}
                    <pre>{JSON.stringify(executionResult, null, 2)}</pre>
                  {:else}
                    <span class="text-slate-600">Click "Send Gateway Request" to view JSON response...</span>
                  {/if}
                </div>
              </div>
            </div>
          </div>
        {/if}
      </main>
    </div>
  </div>
{/if}
