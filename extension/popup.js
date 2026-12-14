const DEFAULT_BASE = "https://tendersense.gr";
const STORAGE = { key: "ts_api_key", base: "ts_api_base" };

const $ = (id) => document.getElementById(id);

async function getConfig() {
  const data = await chrome.storage.local.get([STORAGE.key, STORAGE.base]);
  return {
    apiKey: data[STORAGE.key] || "",
    base: (data[STORAGE.base] || DEFAULT_BASE).replace(/\/+$/, ""),
  };
}

function setStatus(text, isError) {
  const el = $("status");
  el.textContent = text || "";
  el.className = isError ? "error" : "hint";
}

async function api(path, cfg) {
  const res = await fetch(cfg.base + path, {
    headers: { "X-API-Key": cfg.apiKey, Accept: "application/json" },
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || "Σφάλμα " + res.status);
  }
  return data;
}

function money(v) {
  if (v === null || v === undefined) return "—";
  try {
    return new Intl.NumberFormat("el-GR", {
      style: "currency", currency: "EUR", maximumFractionDigits: 0,
    }).format(Number(v));
  } catch (e) { return String(v); }
}

function renderResults(data) {
  const box = $("results");
  const rows = data.results || data.items || data.companies || [];
  if (!rows.length) {
    box.innerHTML = '<div class="hint">Καμία εγγραφή.</div>';
    return;
  }
  box.innerHTML = rows.map(function (row) {
    const parts = [];
    if (row.vat) parts.push("ΑΦΜ " + row.vat);
    if (row.contracts !== undefined) parts.push(row.contracts + " συμβάσεις");
    if (row.total_value_eur !== undefined) parts.push(money(row.total_value_eur));
    if (row.risk_band) parts.push("κίνδυνος " + row.risk_band);
    return '<div class="result"><div class="name">' +
      (row.name || row.title || row.vat || "—") + "</div>" +
      '<div class="meta">' + parts.join(" · ") + "</div></div>";
  }).join("");
}

async function runSearch() {
  const q = $("query").value.trim();
  if (q.length < 2) return;
  const cfg = await getConfig();
  if (!cfg.apiKey) {
    setStatus("Βάλε πρώτα το API key σου.", true);
    return;
  }
  $("search").disabled = true;
  setStatus("Αναζήτηση…");
  try {
    const data = await api("/api/v1/search?q=" + encodeURIComponent(q), cfg);
    renderResults(data);
    setStatus("Ολοκληρώθηκε.");
  } catch (e) {
    setStatus(e.message || "Αποτυχία αναζήτησης.", true);
  } finally {
    $("search").disabled = false;
  }
}

async function detectFromTab() {
  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    const url = (tab && tab.url) || "";
    const afm = url.match(/(?:afm|vat)=(\d{9})/i) || url.match(/\b(\d{9})\b/);
    if (afm && afm[1]) {
      $("query").value = afm[1];
      setStatus("Εντοπίστηκε ΑΦΜ από τη σελίδα — πάτησε Αναζήτηση.");
    }
  } catch (e) { /* activeTab may be unavailable */ }
}

document.addEventListener("DOMContentLoaded", async function () {
  const cfg = await getConfig();
  if (cfg.apiKey) $("apiKey").value = cfg.apiKey;
  await detectFromTab();

  $("saveKey").addEventListener("click", async function () {
    const value = $("apiKey").value.trim();
    if (!value) return;
    await chrome.storage.local.set({ [STORAGE.key]: value });
    setStatus("Αποθηκεύτηκε.");
  });

  $("search").addEventListener("click", runSearch);
  $("query").addEventListener("keydown", function (e) {
    if (e.key === "Enter") runSearch();
  });
});
