export const OAUTH_BASE_FIELDS = [
  { name: "client_id", label: "Client ID", type: "text", secret: false },
  { name: "client_secret", label: "Client Secret", type: "password", secret: true },
];

export const PLACEHOLDER_RE = /^(your[_ -]|<.+>$|\.\.\.$|x{3,}$|change[_ -]?me|replace[_ -]?me|placeholder|enter[_ -]|insert[_ -]|todo)/i;
export const SECRET_KEY_RE = /(SECRET|TOKEN|PASSWORD|PASSWD|APIKEY|API_KEY|_KEY$|CREDENTIAL|PRIVATE)/i;
export const PER_CLIENT_KEY_RE = /(CLIENT_ID|ACCOUNT|REALM|TENANT|ORG_ID|WORKSPACE|USER_?ID|EMAIL)/i;

export const OAUTH_OUTPUT_RE = {
  refresh_token_env: /REFRESH_TOKEN/i,
  access_token_env: /ACCESS_TOKEN/i,
  realm_id_env: /(REALM|TENANT|COMPANY)_?ID/i,
};
export const TOKEN_STORE_RE = /TOKEN_STORE|TOKEN_PATH|CREDENTIALS_FILE/i;

export const KNOWN_OAUTH_DEFAULTS = [
  {
    prefix: "QUICKBOOKS_",
    label: "Intuit (QuickBooks Online)",
    authorize_url: "https://appcenter.intuit.com/app/connect/oauth2",
    token_url: "https://oauth.platform.intuit.com/oauth2/v1/tokens/bearer",
    scope: "com.intuit.quickbooks.accounting",
  },
];

export function slugify(s) {
  return (s || "").trim().toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/(^-|-$)/g, "") || "custom";
}

export function shellQuote(s) {
  const str = String(s);
  return /^[A-Za-z0-9_\/.:=@,+-]+$/.test(str) ? str : `'${str.replace(/'/g, `'\\''`)}'`;
}

export function looksLikePlaceholder(v) {
  if (typeof v !== "string") return false;
  const s = v.trim();
  return !s || PLACEHOLDER_RE.test(s);
}

export function humanizeEnvKey(key, prefix) {
  const bare = prefix && key.startsWith(prefix) ? key.slice(prefix.length) : key;
  return bare.split("_").filter(Boolean)
    .map(w => (w.length <= 2 ? w.toUpperCase() : w[0].toUpperCase() + w.slice(1).toLowerCase()))
    .join(" ");
}

export function commonEnvPrefix(keys) {
  if (keys.length < 2) return "";
  const first = keys[0].split("_");
  let n = 0;
  while (n < first.length - 1 && keys.every(k => k.split("_")[n] === first[n])) n++;
  return n ? first.slice(0, n).join("_") + "_" : "";
}

export function classifyOAuthEnv(key) {
  for (const [configKey, re] of Object.entries(OAUTH_OUTPUT_RE)) {
    if (re.test(key)) return configKey;
  }
  return null;
}

export function splitEnvIntoSharedAndCredentials(env, { oauth = false } = {}) {
  const keys = Object.keys(env || {});
  const prefix = commonEnvPrefix(keys);
  const shared = {};
  const creds = [];
  const oauthEnv = {};
  for (const key of keys) {
    const value = env[key];
    const isSecret = SECRET_KEY_RE.test(key);

    if (TOKEN_STORE_RE.test(key)) {
      oauthEnv.token_store_env = key;
      shared[key] = value;
      continue;
    }

    const oauthSlot = oauth ? classifyOAuthEnv(key) : null;
    if (oauthSlot) {
      oauthEnv[oauthSlot] = key;
      continue;
    }

    const isPathValue = typeof value === "string" &&
      (value.startsWith("/") || value.startsWith("./") || value.startsWith("~/"));
    const perClient = !isPathValue &&
      (looksLikePlaceholder(value) || isSecret || PER_CLIENT_KEY_RE.test(key));
    if (!perClient) {
      shared[key] = value;
      continue;
    }
    const bare = prefix && key.startsWith(prefix) ? key.slice(prefix.length) : key;
    creds.push({
      name: bare.toLowerCase(),
      label: humanizeEnvKey(key, prefix),
      type: isSecret ? "password" : "text",
      secret: isSecret,
      env: key,
    });
  }
  return { shared, creds, oauthEnv };
}

export function applyKnownOAuthDefaults(env, formAuthorizeUrl = "", formTokenUrl = "", formScope = "") {
  const keys = Object.keys(env || {});
  const match = KNOWN_OAUTH_DEFAULTS.find(d => keys.some(k => k.startsWith(d.prefix)));
  if (!match) return null;
  const authorize_url = !formAuthorizeUrl.trim() ? match.authorize_url : formAuthorizeUrl;
  const token_url = !formTokenUrl.trim() ? match.token_url : formTokenUrl;
  const scope = !formScope.trim() ? match.scope : formScope;
  return { match, authorize_url, token_url, scope };
}
