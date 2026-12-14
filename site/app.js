const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const money = (v, cur = "USD") => (v == null ? "–" : (cur === "EUR" ? "€" : "$") + (v < 1 ? v.toFixed(3) : v.toFixed(2)));
const PAGE = 100;

let OFFERS = [], PROVIDERS = [], META = {};
let sortKey = "price_gpu_hr_usd", sortAsc = true, page = 0, filtered = [];

async function load() {
  const [o, p, m] = await Promise.all(["offers", "providers", "meta"].map((f) => fetch(`data/${f}.json`).then((r) => r.json())));
  OFFERS = o.rows.map((r) => Object.fromEntries(o.columns.map((c, i) => [c, r[i]])));
  PROVIDERS = p; META = m;
  stats(); initOffers(); renderCheapest(); initProviders(); renderSources();
  const t = location.hash.slice(1);
  if (t) showTab(t.split("&")[0]);
  const g = new URLSearchParams(location.hash.split("&").slice(1).join("&")).get("gpu");
  if (g) { $("#f-gpu").value = g; applyFilters(); }
}

function stats() {
  const gpus = new Set(OFFERS.map((o) => o.gpu)), provs = new Set(OFFERS.map((o) => o.provider));
  const avail = OFFERS.filter((o) => o.available === true).length;
  const when = new Date(META.generated_at);
  $("#stats").innerHTML = [
    [OFFERS.length.toLocaleString(), "GPU offers"], [gpus.size, "GPU models"], [provs.size, "providers with live prices"],
    [avail.toLocaleString(), "offers available now"], [PROVIDERS.length, "providers surveyed"],
    [when.toLocaleDateString(undefined, { month: "short", day: "numeric" }) + " " + when.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" }), "last updated"],
  ].map(([b, s]) => `<div class="stat"><b>${b}</b><span>${s}</span></div>`).join("");
  $("#foot").textContent = `Data collected ${when.toUTCString()} from public APIs. Prices can change at any time; check the provider before renting. EUR→USD rate ${META.eur_usd}.`;
}

function fillSelect(sel, values, counts) {
  sel.insertAdjacentHTML("beforeend", values.map((v) => `<option value="${esc(v)}">${esc(v)}${counts ? ` (${counts[v]})` : ""}</option>`).join(""));
}

function countBy(arr, k) { return arr.reduce((m, o) => ((m[o[k]] = (m[o[k]] || 0) + 1), m), {}); }

function initOffers() {
  const gc = countBy(OFFERS, "gpu"), pc = countBy(OFFERS, "provider"), rc = countBy(OFFERS, "pricing");
  fillSelect($("#f-gpu"), Object.keys(gc).sort((a, b) => gc[b] - gc[a]), gc);
  fillSelect($("#f-prov"), Object.keys(pc).sort(), pc);
  fillSelect($("#f-pricing"), Object.keys(rc).sort(), rc);
  ["#f-gpu", "#f-prov", "#f-pricing", "#f-gpus", "#f-avail"].forEach((s) => $(s).addEventListener("change", applyFilters));
  ["#f-max", "#f-q"].forEach((s) => $(s).addEventListener("input", applyFilters));
  document.querySelectorAll("#offers th").forEach((th) => th.addEventListener("click", () => {
    const k = th.dataset.k;
    sortAsc = sortKey === k ? !sortAsc : !["gpus", "vram_gb", "reliability", "available"].includes(k);
    sortKey = k; applyFilters();
  }));
  $("#prev").onclick = () => { page--; renderOffers(); };
  $("#next").onclick = () => { page++; renderOffers(); };
  $("#dl").onclick = downloadCsv;
  applyFilters();
}

function applyFilters() {
  const g = $("#f-gpu").value, p = $("#f-prov").value, pr = $("#f-pricing").value, n = +$("#f-gpus").value || 0;
  const max = parseFloat($("#f-max").value), q = $("#f-q").value.trim().toLowerCase(), av = $("#f-avail").checked;
  filtered = OFFERS.filter((o) => (!g || o.gpu === g) && (!p || o.provider === p) && (!pr || o.pricing === pr) && o.gpus >= n
    && (isNaN(max) || o.price_gpu_hr_usd <= max) && (!av || o.available === true)
    && (!q || `${o.gpu} ${o.gpu_raw} ${o.provider} ${o.region} ${o.country} ${o.avail_note} ${o.variant}`.toLowerCase().includes(q)));
  const k = sortKey, dir = sortAsc ? 1 : -1;
  filtered.sort((a, b) => {
    const x = a[k], y = b[k];
    if (x == null && y == null) return 0; if (x == null) return 1; if (y == null) return -1;
    return (typeof x === "number" ? x - y : String(x).localeCompare(String(y))) * dir || a.price_gpu_hr_usd - b.price_gpu_hr_usd;
  });
  document.querySelectorAll("#offers th").forEach((th) => { th.classList.toggle("sorted", th.dataset.k === k); th.classList.toggle("asc", th.dataset.k === k && sortAsc); });
  page = 0; renderOffers();
}

function availCell(o) {
  const cls = o.available === true ? "yes" : o.available === false ? "no" : "unk";
  const label = o.available === true ? "Available" : o.available === false ? "Not available" : "Unknown";
  return `<span class="${cls}">${label}</span>${o.avail_note ? `<span class="sub2">${esc(o.avail_note.length > 70 ? o.avail_note.slice(0, 70) + "…" : o.avail_note)}</span>` : ""}`;
}

function renderOffers() {
  const pages = Math.max(1, Math.ceil(filtered.length / PAGE));
  page = Math.min(Math.max(page, 0), pages - 1);
  const rows = filtered.slice(page * PAGE, page * PAGE + PAGE);
  $("#offers tbody").innerHTML = rows.map((o) => `<tr>
    <td><b>${esc(o.gpu)}</b>${o.variant ? ` <span class="pill">${esc(o.variant)}</span>` : ""}<span class="sub2">${esc(o.gpu_raw)}</span></td>
    <td><a href="${esc(o.url)}" target="_blank" rel="noopener">${esc(o.provider)}</a><span class="sub2">via ${esc(o.source)}</span></td>
    <td class="num">${o.gpus}</td><td class="num">${o.vram_gb ?? "–"}</td>
    <td class="num price">${money(o.price_gpu_hr_usd)}${o.currency !== "USD" ? `<span class="sub2">${money(o.price_gpu_hr, o.currency)}</span>` : ""}</td>
    <td class="num">${money(o.price_hr, o.currency)}</td><td><span class="pill">${esc(o.pricing)}</span></td>
    <td>${esc(o.region || o.country || "–")}</td><td>${availCell(o)}</td>
    <td class="num">${o.reliability != null ? (o.reliability * 100).toFixed(1) + "%" : "–"}</td></tr>`).join("")
    || `<tr><td colspan="10" class="unk">No offers match these filters.</td></tr>`;
  $("#count").textContent = `${filtered.length.toLocaleString()} offers match` + (filtered.length ? ` · cheapest ${money(Math.min(...filtered.map((o) => o.price_gpu_hr_usd)))} per GPU-hour` : "");
  $("#page").textContent = `Page ${page + 1} of ${pages}`;
  $("#prev").disabled = page === 0; $("#next").disabled = page >= pages - 1;
}

function downloadCsv() {
  const cols = Object.keys(OFFERS[0]);
  const q = (v) => (v == null ? "" : /[",\n]/.test(String(v)) ? `"${String(v).replace(/"/g, '""')}"` : String(v));
  const csv = [cols.join(","), ...filtered.map((o) => cols.map((c) => q(o[c])).join(","))].join("\n");
  const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(new Blob([csv], { type: "text/csv" })), download: "gpu-offers.csv" });
  a.click(); URL.revokeObjectURL(a.href);
}

function renderCheapest() {
  const onlyAvail = $("#c-avail").checked;
  const by = {};
  for (const o of OFFERS) {
    if (o.pricing !== "on-demand" || o.gpu === "Mixed" || (onlyAvail && o.available !== true)) continue;
    (by[o.gpu] ||= []).push(o);
  }
  const rows = Object.entries(by).map(([g, list]) => {
    list.sort((a, b) => a.price_gpu_hr_usd - b.price_gpu_hr_usd);
    return { g, best: list[0], med: list[Math.floor(list.length / 2)].price_gpu_hr_usd, n: list.length, provs: new Set(list.map((o) => o.provider)).size };
  }).sort((a, b) => b.n - a.n);
  $("#cheapest tbody").innerHTML = rows.map((r) => `<tr data-gpu="${esc(r.g)}"><td><b>${esc(r.g)}</b></td>
    <td class="num price">${money(r.best.price_gpu_hr_usd)}</td><td>${esc(r.best.provider)}<span class="sub2">${esc(r.best.region || r.best.country || "")}</span></td>
    <td class="num">${money(r.med)}</td><td class="num">${r.n}</td><td class="num">${r.provs}</td></tr>`).join("");
  document.querySelectorAll("#cheapest tbody tr").forEach((tr) => tr.onclick = () => {
    $("#f-gpu").value = tr.dataset.gpu; $("#f-pricing").value = ""; sortKey = "price_gpu_hr_usd"; sortAsc = true; applyFilters(); showTab("offers");
  });
}
$("#c-avail").addEventListener("change", renderCheapest);

const METHOD_CLASS = (m) => /^Public API|^Via Shadeform/.test(m) ? "m-api" : /key/.test(m) ? "m-key" : /Scrape|browser/.test(m) ? "m-scrape" : /shut/.test(m) ? "m-gone" : "m-none";

function initProviders() {
  const mc = countBy(PROVIDERS, "method"), gc = countBy(PROVIDERS, "group");
  fillSelect($("#p-method"), Object.keys(mc).sort((a, b) => mc[b] - mc[a]), mc);
  fillSelect($("#p-group"), Object.keys(gc).sort(), gc);
  ["#p-method", "#p-group"].forEach((s) => $(s).addEventListener("change", renderProviders));
  $("#p-q").addEventListener("input", renderProviders);
  renderProviders();
}

function renderProviders() {
  const m = $("#p-method").value, g = $("#p-group").value, q = $("#p-q").value.trim().toLowerCase();
  const live = new Set(OFFERS.map((o) => o.provider));
  const rows = PROVIDERS.filter((p) => (!m || p.method === m) && (!g || p.group === g) && (!q || JSON.stringify(p).toLowerCase().includes(q)));
  $("#providers tbody").innerHTML = rows.map((p) => {
    const links = [p.pricing_url && `<a href="${esc(p.pricing_url)}" target="_blank" rel="noopener">pricing</a>`,
      p.status_page_json && `<a href="${esc(p.status_page_json.replace(/api\/v2\/summary\.json$/, ""))}" target="_blank" rel="noopener">status</a>`].filter(Boolean).join(" · ");
    const api = p.api_endpoint ? `<span class="sub2"><code>${esc(p.api_endpoint)}</code></span>` : "";
    return `<tr><td><b>${esc(p.provider)}</b>${live.has(p.provider) ? ` <span class="pill yes">live prices</span>` : ""}</td><td>${esc(p.group)}</td>
      <td class="${METHOD_CLASS(p.method || "")}">${esc(p.method)}${api}</td><td>${esc(p.data_available)}</td>
      <td>${esc(p.gpus_seen)}</td><td>${esc(p.price_sample)}</td><td>${links || "–"}</td><td>${esc(p.status_now || "–")}</td></tr>`;
  }).join("");
  $("#p-count").textContent = `${rows.length} of ${PROVIDERS.length} providers`;
}

const SOURCE_INFO = {
  vast: "Vast.ai marketplace: price, GPU count, VRAM, location, host reliability; all listed offers are rentable",
  runpod: "RunPod GraphQL: secure and community cloud prices, spot prices, stock level per GPU type",
  akash: "Akash Network: median bid price and free/total GPUs per model",
  clore: "Clore.ai marketplace: every server with price, GPUs, country, rented or free, reliability",
  shadeform: "Shadeform: price and per-region availability for Lambda, Crusoe, Hyperstack, Massed Compute, Paperspace, Verda, Vultr, DigitalOcean and more",
  verda: "Verda (DataCrunch): on-demand and spot price per instance type and location",
  vultr: "Vultr: cloud GPU and bare-metal GPU plans with hourly price",
  linode: "Akamai / Linode: GPU instance types with hourly price",
  ovh: "OVHcloud: public catalogue of GPU instance flavours (EUR)",
  scaleway: "Scaleway: product catalogue of GPU instances per zone (EUR)",
  azure: "Azure Retail Prices: GPU VM prices per region, on-demand and spot",
  oracle: "Oracle Cloud price list: list price per GPU-hour",
};

function renderSources() {
  $("#sources tbody").innerHTML = Object.entries(META.sources || {}).map(([k, s]) => `<tr><td><b>${esc(k)}</b></td>
    <td class="${s.ok ? "yes" : "no"}">${s.ok ? "OK" : "Failed: " + esc(s.error) + (s.data_from ? `<span class="sub2">showing data from ${esc(s.data_from)}</span>` : "")}</td><td class="num">${s.offers ?? "–"}</td><td>${esc(SOURCE_INFO[k] || "")}</td></tr>`).join("");
}

function showTab(name) {
  if (!document.getElementById("tab-" + name)) return;
  document.querySelectorAll(".tab").forEach((s) => (s.hidden = s.id !== "tab-" + name));
  document.querySelectorAll(".tabs button").forEach((b) => b.setAttribute("aria-selected", b.dataset.tab === name));
  history.replaceState(null, "", "#" + name);
}
document.querySelectorAll(".tabs button").forEach((b) => (b.onclick = () => showTab(b.dataset.tab)));

load().catch((e) => { $("main").insertAdjacentHTML("afterbegin", `<p class="no">Could not load data: ${esc(e.message)}</p>`); });
