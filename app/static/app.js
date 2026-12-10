/* RégieMédia — interface web (JavaScript natif, aucune dépendance externe) */
"use strict";

// ====================================================================== État & utilitaires
const S = {
  token: localStorage.getItem("regie_token") || "",
  user: null,
  meta: null,
  ws: null,
  wsRetry: 0,
  pendingRefresh: false,
  route: "",
  planning: { view: "week", start: null, media: "", client: "" },
  filters: {},
};

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const ROLE_RANK = { lecture: 0, production: 1, commercial: 2, admin: 3 };
const can = {
  admin: () => S.user?.role === "admin",
  commercial: () => ["admin", "commercial"].includes(S.user?.role),
  production: () => ["admin", "commercial", "production"].includes(S.user?.role),
};
const STAGES = ["BRIEF", "TOURNAGE", "MONTAGE", "VALIDATION", "PRET"];
const STAGE_SHORT = { BRIEF: "Brief", TOURNAGE: "Tournage", MONTAGE: "Montage", VALIDATION: "Valid. client", PRET: "Prêt antenne" };
const STAGE_LABEL = { BRIEF: "Brief validé", TOURNAGE: "Tournage / Enregistrement", MONTAGE: "Montage / Mixage", VALIDATION: "Validation client", PRET: "Prêt antenne" };
const STATUS_LABEL = { EN_PRODUCTION: "En production", VALIDE: "Validé / Bon à diffuser", EN_COURS: "En cours", TERMINE: "Terminé" };
const CAT_LABEL = { AVANT_JT: "Avant les Journaux", APRES_JT: "Après les Journaux", PROGRAMME: "Dans les programmes", RADIO: "Écran radio" };
const DAYS = ["L", "M", "M", "J", "V", "S", "D"];
const LANGS = [["AF", "Afar"], ["FR", "Français"], ["AR", "Arabe"], ["SO", "Somali"], ["EN", "Anglais"]];
const RESULT_LABEL = { BON: "Bon résultat", PROMESSE: "Promesse sans engagement", MAUVAIS: "Mauvais résultat" };
const RESULT_SHORT = { BON: "Bon", PROMESSE: "Promesse", MAUVAIS: "Mauvais" };
const VISIT_STATUS = { PREVUE: "Prévue", REALISEE: "Réalisée", ANNULEE: "Annulée" };
const DAY_NAMES = ["lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim."];
const MONTHS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"];

function iso(d) { const z = new Date(d.getTime() - d.getTimezoneOffset() * 60000); return z.toISOString().slice(0, 10); }
function parseISO(s) { const [y, m, d] = s.split("-").map(Number); return new Date(y, m - 1, d); }
function addDays(d, n) { const x = new Date(d); x.setDate(x.getDate() + n); return x; }
function fmtDate(s) { if (!s) return "—"; const [y, m, d] = s.slice(0, 10).split("-"); return `${d}/${m}/${y}`; }
function fmtDateTime(s) { if (!s) return "—"; return `${fmtDate(s)} ${s.slice(11, 16)}`; }
function weekday(s) { return DAY_NAMES[(parseISO(s).getDay() + 6) % 7]; }
function fmtDur(sec) { return sec >= 60 ? `${Math.floor(sec / 60)} min ${sec % 60 ? (sec % 60) + " s" : ""}`.trim() : `${sec} s`; }
function mediaBadge(m) { return `<span class="badge ${m === "TV" ? "tv" : "radio"}">${m === "TV" ? "TV" : "Radio"}</span>`; }
function statusBadge(st) { return `<span class="badge ${st} ${st === "EN_COURS" ? "live" : ""}">${esc(STATUS_LABEL[st] || st)}</span>`; }
function expiryBadge(e) { return `<span class="badge ${e.level}">${esc(e.label)}</span>`; }
function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }
function daysMask(mask) { return (mask || "1111111").split("").map((c, i) => (c === "1" ? DAYS[i] : "·")).join(" "); }

function toast(msg, type = "") {
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = msg;
  $("#toasts").appendChild(el);
  setTimeout(() => el.remove(), type === "error" ? 6000 : 3500);
}

async function api(method, path, body) {
  const opt = { method, headers: { "Content-Type": "application/json" } };
  if (S.token) opt.headers.Authorization = `Bearer ${S.token}`;
  if (body !== undefined) opt.body = JSON.stringify(body);
  let res;
  try { res = await fetch(path, opt); } catch (e) { throw new Error("Serveur injoignable : vérifiez le réseau ou que le poste serveur est allumé."); }
  if (res.status === 401 && !path.startsWith("/api/auth/login")) { logout(true); throw new Error("Session expirée, reconnectez-vous."); }
  const data = res.headers.get("content-type")?.includes("json") ? await res.json() : null;
  if (!res.ok) {
    let msg = data?.detail ?? `Erreur ${res.status}`;
    if (Array.isArray(msg)) msg = msg.map((d) => (d.msg || "").replace(/^Value error, /, "")).join(" · ");
    throw new Error(msg);
  }
  return data;
}
const GET = (p) => api("GET", p);

// ====================================================================== Modales & formulaires
function modal({ title, body, wide = false, buttons = [], onMount }) {
  const root = $("#modal-root");
  const bg = document.createElement("div");
  bg.className = "modal-bg";
  bg.innerHTML = `<div class="modal ${wide ? "wide" : ""}" role="dialog">
    <div class="modal-head"><h2>${esc(title)}</h2><button class="btn ghost" data-close>✕</button></div>
    <div class="modal-body">${body}</div>
    ${buttons.length ? `<div class="modal-foot">${buttons.map((b, i) => `<button class="btn ${b.cls || ""}" data-b="${i}" ${b.left ? 'data-left' : ""}>${esc(b.label)}</button>`).join("")}</div>` : ""}
  </div>`;
  const foot = $(".modal-foot", bg);
  if (foot) { const left = document.createElement("div"); left.className = "left"; $$("[data-left]", foot).forEach((b) => left.appendChild(b)); foot.prepend(left); }
  const close = () => { bg.remove(); if (!$("#modal-root").children.length && S.pendingRefresh) { S.pendingRefresh = false; render(); } };
  bg.addEventListener("mousedown", (e) => { if (e.target === bg) close(); });
  $("[data-close]", bg).onclick = close;
  buttons.forEach((b, i) => {
    $(`[data-b="${i}"]`, bg).onclick = async (ev) => {
      if (!b.action) return close();
      const btn = ev.currentTarget; btn.disabled = true;
      try { const r = await b.action(bg, close); if (r !== false) close(); }
      catch (e) { const err = $(".form-error", bg); if (err) err.textContent = e.message; else toast(e.message, "error"); }
      finally { btn.disabled = false; }
    };
  });
  root.appendChild(bg);
  onMount && onMount(bg, close);
  const first = $("input:not([type=hidden]):not([type=checkbox]), select, textarea", bg);
  first && first.focus();
  return { el: bg, close };
}

function confirmBox(message, label = "Confirmer", cls = "danger") {
  return new Promise((resolve) => {
    let done = false;
    const m = modal({ title: "Confirmation", body: `<p>${esc(message)}</p>`, buttons: [
      { label: "Annuler", action: () => { done = true; resolve(false); } },
      { label, cls, action: () => { done = true; resolve(true); } },
    ] });
    new MutationObserver((_, obs) => { if (!document.body.contains(m.el)) { obs.disconnect(); if (!done) resolve(false); } })
      .observe($("#modal-root"), { childList: true });
  });
}

/** Champs : {name, label, type, options:[[v,l]], required, full, value, placeholder, min, max, step} */
function fieldsHTML(fields, values = {}) {
  return `<div class="form-grid">${fields.map((f) => {
    const v = values[f.name] ?? f.value ?? "";
    const req = f.required ? "required" : "";
    const cls = f.full ? "full" : "";
    if (f.type === "html") return `<div class="${cls}">${f.html}</div>`;
    if (f.type === "select") {
      return `<label class="${cls}">${esc(f.label)}<select name="${f.name}" ${req}>${f.options.map(([ov, ol]) =>
        `<option value="${esc(ov)}" ${String(ov) === String(v) ? "selected" : ""}>${esc(ol)}</option>`).join("")}</select></label>`;
    }
    if (f.type === "textarea") return `<label class="${cls}">${esc(f.label)}<textarea name="${f.name}" placeholder="${esc(f.placeholder || "")}">${esc(v)}</textarea></label>`;
    if (f.type === "checkbox") return `<label class="inline ${cls}"><input type="checkbox" name="${f.name}" ${v ? "checked" : ""}> ${esc(f.label)}</label>`;
    return `<label class="${cls}">${esc(f.label)}<input name="${f.name}" type="${f.type || "text"}" value="${esc(v)}" ${req}
      ${f.min !== undefined ? `min="${f.min}"` : ""} ${f.max !== undefined ? `max="${f.max}"` : ""} ${f.step ? `step="${f.step}"` : ""}
      placeholder="${esc(f.placeholder || "")}" ${f.list ? `list="${f.list}"` : ""}></label>`;
  }).join("")}</div><div class="form-error" style="margin-top:12px"></div>`;
}

function readForm(root, fields) {
  const out = {};
  for (const f of fields) {
    if (f.type === "html") continue;
    const el = $(`[name="${f.name}"]`, root);
    if (!el) continue;
    let v = f.type === "checkbox" ? el.checked : el.value.trim();
    if (f.required && v === "") throw new Error(`Le champ « ${f.label} » est obligatoire`);
    if (f.type === "number" || f.num) v = v === "" ? null : Number(v);
    else if ((f.type === "date" || f.nullable) && v === "") v = null;
    out[f.name] = v;
  }
  return out;
}

function formModal({ title, fields, values, onSubmit, wide, extraButtons = [], onMount }) {
  return modal({
    title, wide, body: fieldsHTML(fields, values), onMount,
    buttons: [...extraButtons, { label: "Annuler" }, { label: "Enregistrer", cls: "primary", action: async (el) => { await onSubmit(readForm(el, fields), el); toast("Enregistré", "ok"); } }],
  });
}

// ====================================================================== Données de référence
const cache = {};
async function ref(name, force = false) {
  if (!force && cache[name]) return cache[name];
  const paths = { clients: "/api/clients", campaigns: "/api/campaigns", slots: "/api/slots", productions: "/api/productions" };
  cache[name] = await GET(paths[name]);
  return cache[name];
}
function invalidate() { for (const k of Object.keys(cache)) delete cache[k]; }

// ====================================================================== Auth
async function boot() {
  $("#login-form").onsubmit = async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    $("#login-error").textContent = "";
    try {
      const r = await api("POST", "/api/auth/login", { username: fd.get("username"), password: fd.get("password") });
      S.token = r.token; localStorage.setItem("regie_token", r.token);
      e.target.reset();
      await start();
    } catch (err) { $("#login-error").textContent = err.message; }
  };
  if (S.token) {
    try { await start(); return; } catch { /* jeton invalide */ }
  }
  showLogin();
}

function showLogin() {
  $("#app").classList.add("hidden");
  $("#login-screen").classList.remove("hidden");
  setTimeout(() => $("#login-form [name=username]").focus(), 50);
}

async function start() {
  S.user = await GET("/api/auth/me");
  S.meta = await GET("/api/meta");
  $("#login-screen").classList.add("hidden");
  $("#app").classList.remove("hidden");
  $("#station-name").textContent = S.meta.station_name;
  document.title = `RégieMédia — ${S.meta.station_name}`;
  $("#user-btn").innerHTML = `${esc(S.user.full_name || S.user.username)} <span class="badge">${esc(S.meta.roles[S.user.role])}</span> ▾`;
  const now = new Date();
  $("#today").textContent = `${["Dimanche", "Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi"][now.getDay()]} ${now.getDate()} ${MONTHS[now.getMonth()]} ${now.getFullYear()}`;
  buildNav();
  refreshMailBadge();
  $("#fab-mail").classList.toggle("hidden", !can.production());
  connectWS();
  if (!location.hash) location.hash = "#/tableau-de-bord";
  render();
  if (S.user.must_change_password) passwordModal(true);
}

function logout(silent = false) {
  if (!silent && S.token) api("POST", "/api/auth/logout").catch(() => {});
  S.token = ""; S.user = null; localStorage.removeItem("regie_token");
  if (S.ws) { S.ws.onclose = null; S.ws.close(); S.ws = null; }
  $("#modal-root").innerHTML = "";
  showLogin();
}

function passwordModal(forced = false) {
  const fields = [
    { name: "current_password", label: "Mot de passe actuel", type: "password", required: true, full: true },
    { name: "new_password", label: "Nouveau mot de passe (6 caractères min.)", type: "password", required: true, full: true },
    { name: "confirm", label: "Confirmer le nouveau mot de passe", type: "password", required: true, full: true },
  ];
  modal({
    title: forced ? "Choisissez un nouveau mot de passe" : "Changer mon mot de passe",
    body: (forced ? `<p class="muted" style="margin-top:0">Pour des raisons de sécurité, remplacez le mot de passe initial.</p>` : "") + fieldsHTML(fields),
    buttons: [{ label: "Annuler" }, { label: "Valider", cls: "primary", action: async (el) => {
      const d = readForm(el, fields);
      if (d.new_password !== d.confirm) throw new Error("Les deux mots de passe ne correspondent pas");
      await api("POST", "/api/auth/password", { current_password: d.current_password, new_password: d.new_password });
      S.user.must_change_password = 0;
      toast("Mot de passe modifié", "ok");
    } }],
  });
}

// ====================================================================== Temps réel
function connectWS() {
  if (S.ws) return;
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${proto}://${location.host}/ws?token=${encodeURIComponent(S.token)}`);
  S.ws = ws;
  const state = $("#conn-state");
  ws.onopen = () => { S.wsRetry = 0; state.classList.add("live"); state.lastElementChild.textContent = "Temps réel actif"; };
  ws.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.type === "presence") {
      $("#online").innerHTML = `<b>${msg.online.length}</b> connecté(s) : ${msg.online.map(esc).join(", ")}`;
    } else if (msg.type === "change") {
      invalidate();
      const me = S.user?.full_name || S.user?.username;
      if (msg.assigned_to === S.user?.id && msg.by !== me) toast(`📬 Le courrier ${msg.reference} vous est confié : ${msg.subject}`, "ok");
      else if (msg.by && msg.by !== me) toast(`Mise à jour par ${msg.by}`);
      if (msg.entity === "mails") refreshMailBadge();
      liveRefresh();
    }
  };
  ws.onclose = (ev) => {
    S.ws = null;
    state.classList.remove("live"); state.lastElementChild.textContent = "Reconnexion…";
    if (ev.code === 4401) return logout(true);
    if (S.user) setTimeout(connectWS, Math.min(1000 * 2 ** S.wsRetry++, 15000));
  };
}
setInterval(() => { if (S.ws?.readyState === 1) S.ws.send("ping"); }, 25000);
const liveRefresh = debounce(() => { if ($("#modal-root").children.length) S.pendingRefresh = true; else render(true); }, 250);

// ====================================================================== Navigation
const ROUTES = [
  { path: "tableau-de-bord", label: "Tableau de bord", ico: "◉", view: viewDashboard },
  { path: "planning", label: "Planning de diffusion", ico: "▦", view: viewPlanning },
  { path: "spots", label: "Spots TV & Radio", ico: "▶", view: viewSpots },
  { path: "productions", label: "Productions", ico: "✎", view: viewProductions },
  { path: "courrier", label: "Courrier arrivé", ico: "✉", view: viewCourrier },
  { sep: "Commercial" },
  { path: "clients", label: "Clients", ico: "☰", view: viewClients },
  { path: "campagnes", label: "Campagnes", ico: "◆", view: viewCampaigns },
  { path: "prospection", label: "Planning de prospection", ico: "◎", view: viewProspection },
  { sep: "Administration", admin: true },
  { path: "utilisateurs", label: "Utilisateurs & droits", ico: "⚿", view: viewUsers, admin: true },
  { path: "creneaux", label: "Créneaux & écrans", ico: "◷", view: viewSlots, admin: true },
  { path: "parametres", label: "Paramètres & sauvegardes", ico: "⚙", view: viewSettings, admin: true },
  { path: "journal", label: "Journal d'activité", ico: "≡", view: viewAudit, admin: true },
];

function buildNav() {
  $("#nav").innerHTML = ROUTES.filter((r) => !r.admin || can.admin()).map((r) => r.sep
    ? `<div class="sep">${esc(r.sep)}</div>`
    : `<a href="#/${r.path}" data-path="${r.path}"><span class="ico">${r.ico}</span>${esc(r.label)}<span class="count hidden"></span></a>`).join("");
}

async function render(isLive = false) {
  if (!S.user) return;
  const [path, param] = location.hash.replace(/^#\//, "").split("/");
  const route = ROUTES.find((r) => r.path === path && (!r.admin || can.admin())) || ROUTES[0];
  $$("#nav a").forEach((a) => a.classList.toggle("active", a.dataset.path === route.path));
  const view = $("#view");
  const scroll = isLive ? [window.scrollY, $(".plan-wrap")?.scrollLeft] : null;
  try {
    await route.view(view, param);
    if (scroll) { window.scrollTo(0, scroll[0]); if ($(".plan-wrap") && scroll[1]) $(".plan-wrap").scrollLeft = scroll[1]; }
  } catch (e) {
    view.innerHTML = `<div class="panel"><div class="empty">${esc(e.message)}</div></div>`;
  }
}
window.addEventListener("hashchange", () => { document.body.classList.remove("menu-open"); window.scrollTo(0, 0); render(); });

function go(hash) { if (location.hash === hash) render(); else location.hash = hash; }

// ====================================================================== Recherche globale
function setupSearch() {
  const input = $("#global-search"), box = $("#search-results");
  let sel = -1;
  const run = debounce(async () => {
    const q = input.value.trim();
    if (q.length < 2) { box.classList.add("hidden"); return; }
    const res = await GET(`/api/search?q=${encodeURIComponent(q)}`).catch(() => []);
    sel = -1;
    box.innerHTML = res.length ? res.map((r, i) => `<a data-i="${i}" data-type="${r.type}" data-id="${r.id}"><span class="type">${esc(r.type)}</span><span><b>${esc(r.label)}</b> <span class="muted small">${esc(r.sub || "")}</span></span></a>`).join("")
      : `<div class="empty">Aucun résultat pour « ${esc(q)} »</div>`;
    box.classList.remove("hidden");
  }, 180);
  const open = (a) => {
    box.classList.add("hidden"); input.value = "";
    const id = Number(a.dataset.id);
    ({ client: () => go(`#/clients/${id}`), spot: () => openSpot(id), production: () => openProduction(id),
      campagne: () => go(`#/campagnes`), courrier: () => openMail(id) })[a.dataset.type]();
  };
  input.addEventListener("input", run);
  input.addEventListener("keydown", (e) => {
    const items = $$("a", box);
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault(); sel = (sel + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
      items.forEach((a, i) => a.classList.toggle("sel", i === sel));
    } else if (e.key === "Enter" && items.length) { open(items[Math.max(sel, 0)]); }
    else if (e.key === "Escape") { box.classList.add("hidden"); input.blur(); }
  });
  box.addEventListener("click", (e) => { const a = e.target.closest("a"); if (a) open(a); });
  document.addEventListener("click", (e) => { if (!e.target.closest(".search")) box.classList.add("hidden"); });
  document.addEventListener("keydown", (e) => {
    if (e.key === "/" && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName) && !$("#modal-root").children.length) { e.preventDefault(); input.focus(); }
  });
}

// ====================================================================== Tableau de bord
async function viewDashboard(view) {
  const [d, mails, msum] = await Promise.all([GET("/api/dashboard"), GET("/api/mails?limit=6"), GET("/api/mails/summary")]);
  const f = S.filters.dash || (S.filters.dash = { media: "", client: "", urgency: "" });
  const k = d.kpi;
  const clients = [...new Map(d.on_air.map((s) => [s.client_id, s.client_name])).entries()].sort((a, b) => a[1].localeCompare(b[1]));
  view.innerHTML = `
    <div class="page-head"><h1>Tableau de bord</h1><div class="spacer"></div>
      ${can.commercial() ? `<button class="btn" id="new-spot">+ Nouveau spot</button>` : ""}
      ${can.production() ? `<button class="btn primary" id="new-prod">+ Nouvelle production</button>` : ""}
    </div>
    <div class="kpis">
      <div class="kpi live" data-go="#/spots"><div class="label">Spots à l'antenne</div><div class="value">${k.on_air}</div><div class="hint">${k.on_air_tv} TV · ${k.on_air_radio} Radio</div></div>
      <div class="kpi ${k.expiring_7 ? "warn" : ""}" data-urg="soon"><div class="label">Sortent d'antenne ≤ 7 j</div><div class="value">${k.expiring_7}</div><div class="hint">à renouveler</div></div>
      <div class="kpi" data-go="#/productions"><div class="label">Productions en cours</div><div class="value">${k.productions_open}</div><div class="hint">${k.upcoming} spot(s) à venir</div></div>
      <div class="kpi ${k.productions_late ? "alert" : ""}" data-go="#/productions"><div class="label">Productions en retard</div><div class="value">${k.productions_late}</div><div class="hint">échéance dépassée</div></div>
      <div class="kpi ${k.issues ? "alert" : ""}" data-go="#/planning"><div class="label">Alertes de programmation</div><div class="value">${k.issues}</div><div class="hint">incohérences / écrans saturés</div></div>
      <div class="kpi ${msum.late ? "alert" : msum.open ? "warn" : ""}" data-go="#/courrier"><div class="label">Courrier à traiter</div><div class="value">${msum.open}</div><div class="hint">${msum.mine} pour moi · ${msum.late} en retard</div></div>
    </div>
    <div class="dash-grid">
      <div>
        <div class="panel">
          <div class="panel-head"><h2>Spots en cours de diffusion</h2><div class="spacer"></div>
            <div class="seg" id="f-media">${[["", "Tous"], ["TV", "TV"], ["RADIO", "Radio"]].map(([v, l]) => `<button data-v="${v}" class="${f.media === v ? "on" : ""}">${l}</button>`).join("")}</div>
            <select id="f-client"><option value="">Tous les clients</option>${clients.map(([id, n]) => `<option value="${id}" ${String(f.client) === String(id) ? "selected" : ""}>${esc(n)}</option>`).join("")}</select>
            <select id="f-urg">${[["", "Toutes échéances"], ["soon", "Expire ≤ 7 jours"], ["crit", "Expire ≤ 3 jours / aujourd'hui"]].map(([v, l]) => `<option value="${v}" ${f.urgency === v ? "selected" : ""}>${l}</option>`).join("")}</select>
          </div>
          <div class="table-wrap" id="onair"></div>
        </div>
        ${d.recently_ended.length ? `<div class="panel"><div class="panel-head"><h2>Sortis d'antenne (7 derniers jours)</h2><span class="muted small">à relancer commercialement</span></div>
          <div class="table-wrap"><table><tbody>${d.recently_ended.map((s) => `<tr class="click row-expired" data-spot="${s.id}">
            <td>${mediaBadge(s.media)}</td><td><div class="title">${esc(s.title)}</div><div class="sub">${esc(s.client_name)} · ${esc(s.campaign_name)}</div></td>
            <td class="end-date">${fmtDate(s.end_date)}</td><td>${expiryBadge(s.expiry)}</td></tr>`).join("")}</tbody></table></div></div>` : ""}
        ${d.upcoming.length ? `<div class="panel"><div class="panel-head"><h2>Prochaines entrées à l'antenne</h2></div>
          <div class="table-wrap"><table><tbody>${d.upcoming.map((s) => `<tr class="click" data-spot="${s.id}">
            <td>${mediaBadge(s.media)}</td><td><div class="title">${esc(s.title)}</div><div class="sub">${esc(s.client_name)}</div></td>
            <td>Début <b>${fmtDate(s.start_date)}</b></td><td>${statusBadge(s.effective_status)}</td></tr>`).join("")}</tbody></table></div></div>` : ""}
      </div>
      <div>
        <div class="panel">
          <div class="panel-head"><h2>Traitement des derniers courriers</h2><div class="spacer"></div>
            ${can.production() ? `<button class="btn small" id="dash-mail">＋ Courrier</button>` : ""}<a href="#/courrier" class="small">Tout voir →</a></div>
          <div class="mail-list compact">${mails.items.length ? mails.items.map(mailRow).join("") : `<div class="empty">Aucun courrier enregistré</div>`}</div>
        </div>
        <div class="panel">
          <div class="panel-head"><h2>Productions en cours</h2><div class="spacer"></div><a href="#/productions" class="small">Tout voir →</a></div>
          <div class="prod-list">${d.productions.length ? d.productions.map(prodItem).join("") : `<div class="empty">Aucune production en cours</div>`}</div>
        </div>
        <div class="panel">
          <div class="panel-head"><h2>Alertes de programmation</h2></div>
          ${d.issues.length || d.overloads.length ? [
            ...d.overloads.map((o) => `<div class="issue"><span class="badge error">Écran saturé</span><span>${esc(d.slots[o.slot_id] || "")} — ${weekday(o.date)} ${fmtDate(o.date)} : <b class="num">${o.used_sec}s</b> / ${o.capacity_sec}s</span></div>`),
            ...d.issues.map((i) => `<div class="issue click" data-spot="${i.spot_id}"><span class="badge ${i.level}">${i.level === "error" ? "Erreur" : "Attention"}</span><span><a>${esc(i.title)}</a> <span class="muted">(${esc(i.client_name)})</span><br><span class="small">${esc(i.msg)}</span></span></div>`),
          ].join("") : `<div class="empty">✓ Aucune incohérence détectée</div>`}
        </div>
      </div>
    </div>`;

  const drawOnAir = () => {
    let list = d.on_air.filter((s) => (!f.media || s.media === f.media) && (!f.client || String(s.client_id) === String(f.client)));
    if (f.urgency === "soon") list = list.filter((s) => ["today", "critical", "warning"].includes(s.expiry.level));
    if (f.urgency === "crit") list = list.filter((s) => ["today", "critical"].includes(s.expiry.level));
    $("#onair").innerHTML = list.length ? `<table><thead><tr><th>Support</th><th>Spot</th><th>Créneaux</th><th>Début</th><th>Sortie d'antenne</th><th>Échéance</th></tr></thead><tbody>
      ${list.map((s) => `<tr class="click" data-spot="${s.id}">
        <td>${mediaBadge(s.media)}</td>
        <td><div class="title">${esc(s.title)}</div><div class="sub">${esc(s.client_name)} · ${esc(s.reference || "")} · ${s.duration_sec}s</div></td>
        <td class="small">${s.placements.map((p) => esc(p.slot_name) + (p.passages_per_day > 1 ? ` ×${p.passages_per_day}` : "")).join("<br>") || "—"}</td>
        <td class="num">${fmtDate(s.start_date)}</td>
        <td class="end-date">${fmtDate(s.end_date)}</td>
        <td>${expiryBadge(s.expiry)}</td></tr>`).join("")}</tbody></table>` : `<div class="empty">Aucun spot ne correspond aux filtres</div>`;
    bindRows(view);
  };
  drawOnAir();
  $$("#f-media button").forEach((b) => b.onclick = () => { f.media = b.dataset.v; $$("#f-media button").forEach((x) => x.classList.toggle("on", x === b)); drawOnAir(); });
  $("#f-client").onchange = (e) => { f.client = e.target.value; drawOnAir(); };
  $("#f-urg").onchange = (e) => { f.urgency = e.target.value; drawOnAir(); };
  $$("[data-go]", view).forEach((el) => el.onclick = () => go(el.dataset.go));
  $$("[data-urg]", view).forEach((el) => el.onclick = () => { f.urgency = "soon"; $("#f-urg").value = "soon"; drawOnAir(); });
  $("#new-spot") && ($("#new-spot").onclick = () => spotForm());
  $("#new-prod") && ($("#new-prod").onclick = () => productionForm());
  $("#dash-mail") && ($("#dash-mail").onclick = () => mailForm());
  bindRows(view);
  bindMailRows(view);
}

function stepper(p) {
  const idx = STAGES.indexOf(p.stage);
  return `<div class="stepper ${p.alert.level}">${STAGES.map((s, i) => `<div class="step ${i < idx || p.stage === "PRET" ? "done" : i === idx ? "cur" : ""}"></div>`).join("")}</div>
    <div class="step-labels">${STAGES.map((s, i) => `<span class="${i === idx ? "cur" : ""}">${STAGE_SHORT[s]}</span>`).join("")}</div>`;
}

function prodItem(p) {
  return `<div class="prod-item" data-prod="${p.id}">
    <div class="row">${mediaBadge(p.media)}<span class="name">${esc(p.title)}</span><span class="spacer" style="flex:1"></span><span class="badge ${p.alert.level}">${esc(p.alert.label)}</span></div>
    <div class="meta">${esc(p.client_name)} · ${esc(p.format || "format ?")} · Resp. ${esc(p.responsible || "—")} · Échéance <b>${fmtDate(p.deadline)}</b></div>
    ${stepper(p)}${voChips(p)}</div>`;
}

/** Pastilles des voix off : grise = non prévue, orange = prévue non enregistrée, verte = enregistrée */
function voChips(p, force = false) {
  const vo = p.voiceovers || [];
  if (!force && !vo.some((v) => v.required)) return "";
  return `<div class="vo-chips" title="Voix off">${vo.map((v) => `<span class="vo ${v.recorded ? "rec" : v.required ? "req" : ""}" title="${esc(v.label)} : ${v.recorded ? "enregistrée" : v.required ? "à enregistrer" : "non prévue"}">${v.recorded ? "✓ " : ""}${v.lang}</span>`).join("")}</div>`;
}

function bindRows(root) {
  $$("[data-spot]", root).forEach((el) => el.onclick = (e) => { e.stopPropagation(); openSpot(Number(el.dataset.spot)).catch((err) => toast(el.dataset.hist ? "Ce spot a été supprimé depuis : il ne reste que son historique de diffusion." : err.message, "error")); });
  $$("[data-prod]", root).forEach((el) => el.onclick = (e) => { if (e.target.closest("[data-move]")) return; openProduction(Number(el.dataset.prod)); });
}

// ====================================================================== Planning
async function viewPlanning(view) {
  const P = S.planning;
  if (!P.start) P.start = iso(new Date());
  let start = parseISO(P.start), end;
  if (P.view === "day") end = start;
  else if (P.view === "week") { start = addDays(start, -((start.getDay() + 6) % 7)); end = addDays(start, 6); }
  else { start = new Date(start.getFullYear(), start.getMonth(), 1); end = new Date(start.getFullYear(), start.getMonth() + 1, 0); }
  const clients = await ref("clients");
  const q = new URLSearchParams({ start: iso(start), end: iso(end) });
  if (P.media) q.set("media", P.media);
  if (P.client) q.set("client_id", P.client);
  const data = await GET(`/api/planning?${q}`);
  const today = iso(new Date());
  const cells = new Map(data.entries.map((e) => [`${e.date}|${e.slot_id}`, e]));
  const hist = new Set(data.history_days || []);
  const hasPast = data.days.some((d) => d < today);
  const title = P.view === "month" ? `${MONTHS[start.getMonth()]} ${start.getFullYear()}`
    : P.view === "day" ? `${weekday(iso(start))} ${fmtDate(iso(start))}` : `Semaine du ${fmtDate(iso(start))} au ${fmtDate(iso(end))}`;
  const month = P.view === "month";

  const groups = [["TV", "Télévision"], ["RADIO", "Radio"]].map(([m, label]) => [label, data.slots.filter((s) => s.media === m)]).filter(([, l]) => l.length);
  const head = data.days.map((d) => {
    const dt = parseISO(d), we = dt.getDay() === 0 || dt.getDay() === 6;
    return `<th class="${we ? "weekend" : ""} ${d === today ? "is-today" : ""} ${hist.has(d) ? "past" : ""}" ${hist.has(d) ? 'title="Jour passé : historique figé de la programmation"' : ""}>${month ? `${dt.getDate()}<br><span class="small">${DAYS[(dt.getDay() + 6) % 7]}</span>` : `${weekday(d)}<br>${fmtDate(d).slice(0, 5)}`}</th>`;
  }).join("");
  const body = groups.map(([label, slots]) => `<tr class="group"><td colspan="${data.days.length + 1}">${label}</td></tr>` + slots.map((s) => `<tr>
    <td class="slot-col"><div class="slot-name">${esc(s.name)}${s.history_only ? ` <span class="badge none" title="Écran désactivé ou modifié depuis : affiché pour l'historique">historique</span>` : ""}</div><div class="slot-meta">${esc(CAT_LABEL[s.category])}${s.start_time ? ` · ${s.start_time}–${s.end_time}` : ""} · ${s.capacity_sec}s</div></td>
    ${data.days.map((d) => {
      const c = cells.get(`${d}|${s.id}`); const dt = parseISO(d); const we = dt.getDay() === 0 || dt.getDay() === 6;
      const cls = `cell ${c?.overload ? "overload" : ""} ${we ? "weekend" : ""} ${d === today ? "is-today" : ""} ${hist.has(d) ? "hist" : ""}`;
      if (!c) return `<td class="${cls}"></td>`;
      const tip = c.items.map((i) => `${i.title} (${i.client_name}) ×${i.passages}`).join("\n");
      if (month) {
        const err = c.items.some((i) => i.has_error);
        return `<td class="${cls}"><span class="mcount ${c.overload ? "over" : err ? "err" : ""}" title="${esc(tip)}\n${c.used_sec}s / ${c.capacity_sec}s" data-cell="${d}|${s.id}">${c.items.length}</span></td>`;
      }
      return `<td class="${cls}">${c.items.map((i) => `<span class="chip ${i.status} ${i.has_error ? "err" : ""} ${i.history ? "hist" : ""}" data-spot="${i.spot_id}" ${i.history ? 'data-hist="1"' : ""} title="${i.history ? "Historique — " : ""}${esc(i.title)} — ${esc(i.client_name)} — ${i.duration_sec}s × ${i.passages}">${esc(i.title)} <span class="x">×${i.passages}</span></span>`).join("")}
        <div class="fill ${c.overload ? "over" : ""}">${c.used_sec}/${c.capacity_sec}s</div></td>`;
    }).join("")}</tr>`).join("")).join("");

  view.innerHTML = `
    <div class="page-head"><h1>Planning prévisionnel de diffusion</h1><div class="spacer"></div>
      ${can.admin() && hasPast ? `<button class="btn no-print" id="p-rebuild" title="Recalcule les jours passés de la période à partir des spots actuels (correction d'une erreur de saisie)">↻ Recalculer l'historique</button>` : ""}
      <button class="btn no-print" id="p-print">🖨 Imprimer</button>
      ${can.commercial() ? `<button class="btn primary" id="new-spot">+ Programmer un spot</button>` : ""}</div>
    ${printHead("Planning prévisionnel de diffusion", `${title}${P.media ? " · " + (P.media === "TV" ? "Télévision" : "Radio") : ""}${P.client ? " · " + (clients.find((c) => String(c.id) === String(P.client))?.name || "") : ""}`)}
    <div class="toolbar">
      <div class="seg" id="p-view">${[["day", "Jour"], ["week", "Semaine"], ["month", "Mois"]].map(([v, l]) => `<button data-v="${v}" class="${P.view === v ? "on" : ""}">${l}</button>`).join("")}</div>
      <button class="btn" id="p-prev">◀</button><button class="btn" id="p-today">Aujourd'hui</button><button class="btn" id="p-next">▶</button>
      <input type="date" id="p-date" value="${iso(start)}">
      <b style="font-size:15px">${esc(title)}</b>
      <div class="spacer"></div>
      <div class="seg" id="p-media">${[["", "TV + Radio"], ["TV", "TV"], ["RADIO", "Radio"]].map(([v, l]) => `<button data-v="${v}" class="${P.media === v ? "on" : ""}">${l}</button>`).join("")}</div>
      <select id="p-client"><option value="">Tous les clients</option>${clients.map((c) => `<option value="${c.id}" ${String(P.client) === String(c.id) ? "selected" : ""}>${esc(c.name)}</option>`).join("")}</select>
    </div>
    <div class="panel">
      <div class="plan-wrap"><table class="plan ${month ? "month" : ""}"><thead><tr><th class="slot-col">Créneau / écran</th>${head}</tr></thead>
      <tbody>${body || `<tr><td colspan="${data.days.length + 1}" class="empty">Aucun créneau actif</td></tr>`}</tbody></table></div>
      <div class="panel-body legend">
        <span style="--c:var(--ok)">En cours / validé</span><span style="--c:var(--warn)">Validé, pas encore démarré</span>
        <span style="--c:var(--accent)">En production (non validé)</span><span style="--c:var(--bad)">Incohérence / écran saturé</span>
        <span style="--c:#94a3b8">Jour passé : historique figé</span>
        <span class="muted">Chiffres : secondes programmées / capacité de l'écran. Les jours passés restent tels qu'ils étaient programmés, même si un spot est ensuite modifié, archivé ou supprimé.</span>
      </div>
    </div>
    <div class="panel"><div class="panel-head"><h2>Contrôles sur la période</h2><span class="muted small">${data.overloads.length} écran(s) saturé(s) · ${data.issues.length} alerte(s) spot</span></div>
      ${data.overloads.length || data.issues.length ? [
        ...data.overloads.map((o) => `<div class="issue"><span class="badge error">Écran saturé</span><span>${esc(data.slots.find((s) => s.id === o.slot_id)?.name)} — ${weekday(o.date)} ${fmtDate(o.date)} : <b class="num">${o.used_sec}s</b> programmées pour ${o.capacity_sec}s disponibles</span></div>`),
        ...data.issues.map((i) => `<div class="issue" data-spot="${i.spot_id}" style="cursor:pointer"><span class="badge ${i.level}">${i.level === "error" ? "Erreur" : "Attention"}</span><span><a>${esc(i.title)}</a> <span class="muted">(${esc(i.client_name)})</span> — ${esc(i.msg)}</span></div>`),
      ].join("") : `<div class="empty">✓ Aucun chevauchement ni incohérence sur la période</div>`}
    </div>`;

  const shift = (dir) => {
    const s = parseISO(P.start);
    P.start = iso(P.view === "day" ? addDays(s, dir) : P.view === "week" ? addDays(s, 7 * dir) : new Date(s.getFullYear(), s.getMonth() + dir, 1));
    render();
  };
  $$("#p-view button").forEach((b) => b.onclick = () => { P.view = b.dataset.v; render(); });
  $$("#p-media button").forEach((b) => b.onclick = () => { P.media = b.dataset.v; render(); });
  $("#p-client").onchange = (e) => { P.client = e.target.value; render(); };
  $("#p-prev").onclick = () => shift(-1);
  $("#p-next").onclick = () => shift(1);
  $("#p-today").onclick = () => { P.start = iso(new Date()); render(); };
  $("#p-print").onclick = () => printPage(`Planning diffusion ${iso(start)}`);
  $("#p-rebuild") && ($("#p-rebuild").onclick = async () => {
    const yesterday = iso(addDays(new Date(), -1));
    const to = iso(end) < today ? iso(end) : yesterday;
    if (!(await confirmBox(`Recalculer l'historique du ${fmtDate(iso(start))} au ${fmtDate(to)} à partir des spots tels qu'ils sont aujourd'hui ? L'historique figé de ces jours sera remplacé (à n'utiliser que pour corriger une erreur de saisie).`, "Recalculer", "primary"))) return;
    try { const r = await api("POST", `/api/planning/history/rebuild?start=${iso(start)}&end=${to}`); toast(`Historique recalculé (${r.days} jour(s))`, "ok"); render(); } catch (e) { toast(e.message, "error"); }
  });
  $("#p-date").onchange = (e) => { if (e.target.value) { P.start = e.target.value; render(); } };
  $("#new-spot") && ($("#new-spot").onclick = () => spotForm());
  $$("[data-cell]", view).forEach((el) => el.onclick = () => { P.view = "day"; P.start = el.dataset.cell.split("|")[0]; render(); });
  bindRows(view);
}

// ====================================================================== Spots
async function viewSpots(view) {
  const f = S.filters.spots || (S.filters.spots = { q: "", media: "", status: "", archived: false });
  const spots = await GET(`/api/spots?archived=${f.archived}`);
  view.innerHTML = `
    <div class="page-head"><h1>Spots TV & Radio</h1><div class="spacer"></div>
      ${can.commercial() ? `<button class="btn primary" id="new-spot">+ Nouveau spot</button>` : ""}</div>
    <div class="toolbar">
      <input type="search" id="s-q" placeholder="Filtrer : titre, référence, client, campagne…" value="${esc(f.q)}" style="min-width:300px">
      <div class="seg" id="s-media">${[["", "Tous"], ["TV", "TV"], ["RADIO", "Radio"]].map(([v, l]) => `<button data-v="${v}" class="${f.media === v ? "on" : ""}">${l}</button>`).join("")}</div>
      <select id="s-status"><option value="">Tous les statuts</option>${Object.entries(STATUS_LABEL).map(([v, l]) => `<option value="${v}" ${f.status === v ? "selected" : ""}>${l}</option>`).join("")}<option value="ALERT" ${f.status === "ALERT" ? "selected" : ""}>⚠ Avec alerte</option></select>
      <label class="inline"><input type="checkbox" id="s-arch" ${f.archived ? "checked" : ""}> Archivés</label>
      <div class="spacer"></div><span class="muted small" id="s-count"></span>
    </div>
    <div class="panel table-wrap" id="s-table"></div>`;
  const draw = () => {
    const q = f.q.toLowerCase();
    const list = spots.filter((s) => (!f.media || s.media === f.media)
      && (!f.status || (f.status === "ALERT" ? s.issues.length > 0 : s.effective_status === f.status))
      && (!q || [s.title, s.reference, s.client_name, s.campaign_name].join(" ").toLowerCase().includes(q)));
    $("#s-count").textContent = `${list.length} spot(s)`;
    $("#s-table").innerHTML = list.length ? `<table><thead><tr><th>Support</th><th>Référence</th><th>Spot</th><th>Durée</th><th>Créneaux</th><th>Jours</th><th>Période</th><th>Statut</th><th>Échéance</th></tr></thead><tbody>
      ${list.map((s) => `<tr class="click ${s.expiry.level === "expired" ? "row-expired" : ""}" data-spot="${s.id}">
        <td>${mediaBadge(s.media)}</td><td class="num small">${esc(s.reference || "—")}</td>
        <td><div class="title">${esc(s.title)} ${s.issues.some((i) => i.level === "error") ? `<span class="badge error" title="${esc(s.issues.map((i) => i.msg).join("\n"))}">⚠</span>` : ""}</div><div class="sub">${esc(s.client_name)} · ${esc(s.campaign_name)}</div></td>
        <td class="num">${s.duration_sec}s</td>
        <td class="small">${s.placements.map((p) => esc(p.slot_name) + (p.passages_per_day > 1 ? ` ×${p.passages_per_day}` : "")).join("<br>") || "—"}</td>
        <td class="num small">${daysMask(s.active_days)}</td>
        <td class="num small">${fmtDate(s.start_date)} → <b>${fmtDate(s.end_date)}</b></td>
        <td>${statusBadge(s.effective_status)}</td><td>${expiryBadge(s.expiry)}</td></tr>`).join("")}</tbody></table>`
      : `<div class="empty">Aucun spot</div>`;
    bindRows(view);
  };
  draw();
  $("#s-q").oninput = debounce((e) => { f.q = e.target.value; draw(); }, 120);
  $$("#s-media button").forEach((b) => b.onclick = () => { f.media = b.dataset.v; $$("#s-media button").forEach((x) => x.classList.toggle("on", x === b)); draw(); });
  $("#s-status").onchange = (e) => { f.status = e.target.value; draw(); };
  $("#s-arch").onchange = (e) => { f.archived = e.target.checked; render(); };
  $("#new-spot") && ($("#new-spot").onclick = () => spotForm());
}

async function openSpot(id) {
  const s = await GET(`/api/spots/${id}`);
  const btns = [];
  if (can.admin()) {
    btns.push({ label: s.archived ? "Désarchiver" : "Archiver", left: true, action: async () => { await api("POST", `/api/spots/${id}/archive?archived=${!s.archived}`); toast("Fait", "ok"); } });
    btns.push({ label: "Supprimer", cls: "danger", left: true, action: async () => {
      if (!(await confirmBox(`Supprimer définitivement le spot « ${s.title} » ?`, "Supprimer"))) return false;
      await api("DELETE", `/api/spots/${id}`); toast("Spot supprimé", "ok"); } });
  }
  if (can.commercial()) {
    btns.push({ label: "Dupliquer", action: () => { spotForm({ ...s, id: null, title: s.title + " (copie)" }); } });
    btns.push({ label: "Modifier", cls: "primary", action: () => { spotForm(s); } });
  } else btns.push({ label: "Fermer" });
  modal({
    title: s.title, wide: true, buttons: btns,
    body: `<div class="detail-grid" style="grid-template-columns:1fr 1fr">
      <dl class="props">
        <dt>Client</dt><dd><a href="#/clients/${s.client_id}" data-close-link>${esc(s.client_name)}</a></dd>
        <dt>Campagne</dt><dd>${esc(s.campaign_name)}</dd>
        <dt>Support</dt><dd>${mediaBadge(s.media)}</dd>
        <dt>Référence</dt><dd class="num">${esc(s.reference || "—")}</dd>
        <dt>Durée</dt><dd>${s.duration_sec} s</dd>
        <dt>Statut</dt><dd>${statusBadge(s.effective_status)} ${s.effective_status !== s.status ? `<span class="muted small">(saisi : ${STATUS_LABEL[s.status]})</span>` : ""}</dd>
        <dt>Production</dt><dd>${s.production_id ? `<a data-open-prod="${s.production_id}">${esc(s.production_title)}</a> · ${esc(STAGE_LABEL[s.production_stage])}` : "—"}</dd>
      </dl>
      <dl class="props">
        <dt>Début</dt><dd class="num">${fmtDate(s.start_date)}</dd>
        <dt>Sortie d'antenne</dt><dd><span class="end-date">${fmtDate(s.end_date)}</span> ${expiryBadge(s.expiry)}</dd>
        <dt>Jours actifs</dt><dd class="num">${daysMask(s.active_days)}</dd>
        <dt>Créneaux</dt><dd>${s.placements.map((p) => `${esc(p.slot_name)} <span class="muted small">${esc(CAT_LABEL[p.slot_category])}${p.start_time ? " · " + p.start_time : ""}</span> — ${p.passages_per_day} passage(s)/jour`).join("<br>") || "—"}</dd>
        <dt>Notes</dt><dd>${esc(s.notes || "—")}</dd>
        <dt>Historique</dt><dd>${s.history?.days ? `${s.history.days} jour(s) de diffusion passés · ${s.history.passages} passage(s) <span class="muted small">(du ${fmtDate(s.history.first)} au ${fmtDate(s.history.last)})</span>` : `<span class="muted">Aucun jour passé</span>`}</dd>
      </dl></div>
      ${s.issues.length ? `<div class="issues-box">${s.issues.map((i) => `<div class="${i.level}">${i.level === "error" ? "⛔" : "⚠"} ${esc(i.msg)}</div>`).join("")}</div>` : ""}
      <h3 style="margin-top:14px">Courriers liés à ce spot</h3><div id="spot-mails" class="muted small">Chargement…</div>`,
    onMount: (el, close) => {
      linkedMails($("#spot-mails", el), { spot_id: s.id });
      $$("[data-close-link]", el).forEach((a) => a.addEventListener("click", close));
      $$("[data-open-prod]", el).forEach((a) => a.onclick = () => { close(); openProduction(Number(a.dataset.openProd)); });
    },
  });
}

async function spotForm(spot = null, preset = {}) {
  const [campaigns, slots, productions] = await Promise.all([ref("campaigns", true), ref("slots"), ref("productions", true)]);
  if (!campaigns.length) { toast("Créez d'abord un client et une campagne.", "error"); return; }
  const s = spot || { media: "TV", duration_sec: 30, status: "EN_PRODUCTION", active_days: "1111111", start_date: iso(new Date()), end_date: iso(addDays(new Date(), 13)), placements: [], ...preset };
  const isEdit = !!s.id;
  const campOpts = campaigns.map((c) => `<option value="${c.id}" data-client="${c.client_id}" ${c.id === s.campaign_id ? "selected" : ""}>${esc(c.client_name)} — ${esc(c.name)}</option>`).join("");
  const placed = new Map((s.placements || []).map((p) => [p.slot_id, p.passages_per_day]));
  const body = `<div class="form-grid">
    <label class="full">Client — Campagne *<select name="campaign_id">${campOpts}</select></label>
    <label>Titre du spot *<input name="title" value="${esc(s.title || "")}" required></label>
    <label>Référence<input name="reference" value="${esc(s.reference || "")}" placeholder="ex. BH-TV-01"></label>
    <label>Support *<div class="seg" id="sf-media"><button type="button" data-v="TV">Télévision</button><button type="button" data-v="RADIO">Radio</button></div></label>
    <label>Durée (secondes) *<input name="duration_sec" type="number" min="1" max="600" value="${s.duration_sec}" list="durations"><datalist id="durations"><option value="10"><option value="15"><option value="20"><option value="30"><option value="45"><option value="60"></datalist></label>
    <label>Début de diffusion *<input name="start_date" type="date" value="${s.start_date}"></label>
    <label>Fin de diffusion (sortie d'antenne) *<input name="end_date" type="date" value="${s.end_date}"></label>
    <label>Statut<select name="status">${Object.entries(STATUS_LABEL).map(([v, l]) => `<option value="${v}" ${s.status === v ? "selected" : ""}>${l}</option>`).join("")}</select></label>
    <label>Fiche de production liée<select name="production_id"></select></label>
    <label class="full">Jours de diffusion<div class="days">${DAYS.map((d, i) => `<label><input type="checkbox" data-day="${i}" ${s.active_days[i] === "1" ? "checked" : ""}><span>${d}</span></label>`).join("")}
      <button type="button" class="btn small ghost" data-days="1111111">Tous</button><button type="button" class="btn small ghost" data-days="1111100">Semaine</button><button type="button" class="btn small ghost" data-days="0000011">Week-end</button></div></label>
    <div class="full"><label style="margin-bottom:4px">Créneaux / positions et rotation (passages par jour)</label><div class="slot-pick" id="sf-slots"></div></div>
    <label class="full">Notes<textarea name="notes">${esc(s.notes || "")}</textarea></label>
  </div><div class="form-error" style="margin-top:12px"></div>`;

  let media = s.media;
  const m = modal({
    title: isEdit ? `Modifier le spot « ${s.title} »` : "Nouveau spot", wide: true, body,
    buttons: [{ label: "Annuler" }, { label: "Enregistrer", cls: "primary", action: async (el) => {
      const val = (n) => $(`[name=${n}]`, el).value.trim();
      if (!val("title")) throw new Error("Le titre du spot est obligatoire");
      const data = {
        campaign_id: Number(val("campaign_id")), production_id: val("production_id") ? Number(val("production_id")) : null,
        media, title: val("title"), reference: val("reference"), duration_sec: Number(val("duration_sec")),
        status: val("status"), start_date: val("start_date"), end_date: val("end_date"), notes: val("notes"),
        active_days: $$("[data-day]", el).map((c) => (c.checked ? "1" : "0")).join(""),
        placements: $$("[data-slot]", el).filter((c) => c.checked).map((c) => ({ slot_id: Number(c.dataset.slot), passages_per_day: Number($(`[data-pass="${c.dataset.slot}"]`, el).value) || 1 })),
      };
      if (!data.start_date || !data.end_date) throw new Error("Les dates de diffusion sont obligatoires");
      if (data.end_date < data.start_date) throw new Error("Période invalide : la date de fin précède la date de début");
      if (!data.active_days.includes("1")) throw new Error("Sélectionnez au moins un jour de diffusion");
      if (data.status !== "EN_PRODUCTION" && !data.placements.length && !(await confirmBox("Aucun créneau n'est sélectionné : le spot n'apparaîtra pas dans le planning. Continuer ?", "Continuer", "primary"))) return false;
      const saved = await api(isEdit ? "PUT" : "POST", isEdit ? `/api/spots/${s.id}` : "/api/spots", data);
      const errs = saved.issues.filter((i) => i.level === "error");
      toast(errs.length ? `Enregistré avec alerte : ${errs[0].msg}` : "Spot enregistré", errs.length ? "error" : "ok");
    } }],
  });
  const el = m.el;
  const drawSlots = () => {
    $$("#sf-media button", el).forEach((b) => b.classList.toggle("on", b.dataset.v === media));
    const list = slots.filter((x) => x.media === media && (x.active || placed.has(x.id)));
    const cats = media === "TV" ? ["AVANT_JT", "APRES_JT", "PROGRAMME"] : ["RADIO"];
    $("#sf-slots", el).innerHTML = cats.map((c) => {
      const l = list.filter((x) => x.category === c);
      return l.length ? `<div class="gh">${CAT_LABEL[c]}</div>` + l.map((x) => `<label class="srow"><input type="checkbox" data-slot="${x.id}" ${placed.has(x.id) ? "checked" : ""}>
        <span class="grow">${esc(x.name)} <span class="muted small">${x.start_time ? `${x.start_time}–${x.end_time}` : ""} · capacité ${x.capacity_sec}s</span></span>
        <input type="number" min="1" max="50" data-pass="${x.id}" value="${placed.get(x.id) || 1}" title="Passages par jour"> /jour</label>`).join("") : "";
    }).join("") || `<div class="empty">Aucun créneau ${media} actif — configurez-les dans « Créneaux & écrans ».</div>`;
    $$("[data-slot]", el).forEach((c) => c.onchange = () => { if (c.checked) placed.set(Number(c.dataset.slot), 1); else placed.delete(Number(c.dataset.slot)); });
  };
  const drawProds = () => {
    const opt = $("[name=campaign_id]", el).selectedOptions[0];
    const clientId = Number(opt?.dataset.client);
    const list = productions.filter((p) => p.client_id === clientId);
    $("[name=production_id]", el).innerHTML = `<option value="">— Aucune —</option>` + list.map((p) => `<option value="${p.id}" ${p.id === s.production_id ? "selected" : ""}>${esc(p.title)} (${esc(STAGE_SHORT[p.stage])})</option>`).join("");
  };
  $$("#sf-media button", el).forEach((b) => b.onclick = () => { media = b.dataset.v; drawSlots(); });
  $$("[data-days]", el).forEach((b) => b.onclick = () => $$("[data-day]", el).forEach((c, i) => c.checked = b.dataset.days[i] === "1"));
  $("[name=campaign_id]", el).onchange = drawProds;
  $("[name=production_id]", el).addEventListener("change", (e) => {
    const p = productions.find((x) => x.id === Number(e.target.value));
    if (p && p.media !== media) { media = p.media; drawSlots(); }
  });
  drawSlots(); drawProds();
}

// ====================================================================== Productions
async function viewProductions(view) {
  const f = S.filters.prod || (S.filters.prod = { q: "", media: "", archived: false });
  const list = await GET(`/api/productions?archived=${f.archived}`);
  view.innerHTML = `
    <div class="page-head"><h1>Productions</h1><span class="muted">Réalisation · Montage · Studio</span><div class="spacer"></div>
      ${can.production() ? `<button class="btn primary" id="new-prod">+ Nouvelle production</button>` : ""}</div>
    <div class="toolbar">
      <input type="search" id="p-q" placeholder="Filtrer : titre, client, responsable…" value="${esc(f.q)}" style="min-width:280px">
      <div class="seg" id="p-media">${[["", "Tous"], ["TV", "TV"], ["RADIO", "Radio"]].map(([v, l]) => `<button data-v="${v}" class="${f.media === v ? "on" : ""}">${l}</button>`).join("")}</div>
      <label class="inline"><input type="checkbox" id="p-arch" ${f.archived ? "checked" : ""}> Archivées</label>
    </div>
    <div class="kanban" id="kanban"></div>`;
  const draw = () => {
    const q = f.q.toLowerCase();
    const items = list.filter((p) => (!f.media || p.media === f.media) && (!q || [p.title, p.client_name, p.responsible].join(" ").toLowerCase().includes(q)));
    $("#kanban").innerHTML = STAGES.map((st, idx) => {
      const col = items.filter((p) => p.stage === st);
      return `<div class="kcol"><h3><span>${STAGE_LABEL[st]}</span><span>${col.length}</span></h3>
        ${col.map((p) => `<div class="kcard" data-prod="${p.id}">
          <div class="name">${esc(p.title)}</div>
          <div class="meta">${esc(p.client_name)}<br>${esc(p.format || "")} · ${esc(p.responsible || "—")}</div>
          ${voChips(p)}
          <div class="foot">${mediaBadge(p.media)}<span class="badge ${p.alert.level}">${esc(p.alert.label)}</span>
            ${can.production() && !f.archived ? `<span class="move">${idx > 0 ? `<button class="btn small" data-move="${p.id}" data-to="${STAGES[idx - 1]}" title="Étape précédente">◀</button>` : ""}${idx < 4 ? `<button class="btn small" data-move="${p.id}" data-to="${STAGES[idx + 1]}" title="Étape suivante : ${STAGE_LABEL[STAGES[idx + 1]]}">▶</button>` : ""}</span>` : ""}
          </div></div>`).join("") || `<div class="muted small" style="padding:8px">—</div>`}</div>`;
    }).join("");
    bindRows(view);
    $$("[data-move]", view).forEach((b) => b.onclick = async (e) => {
      e.stopPropagation();
      const prod = list.find((x) => x.id === Number(b.dataset.move));
      if (!(await confirmVoices(prod, b.dataset.to))) return;
      try { await api("POST", `/api/productions/${b.dataset.move}/stage`, { stage: b.dataset.to }); toast(`Étape : ${STAGE_LABEL[b.dataset.to]}`, "ok"); }
      catch (err) { toast(err.message, "error"); }
    });
  };
  draw();
  $("#p-q").oninput = debounce((e) => { f.q = e.target.value; draw(); }, 120);
  $$("#p-media button").forEach((b) => b.onclick = () => { f.media = b.dataset.v; $$("#p-media button").forEach((x) => x.classList.toggle("on", x === b)); draw(); });
  $("#p-arch").onchange = (e) => { f.archived = e.target.checked; render(); };
  $("#new-prod") && ($("#new-prod").onclick = () => productionForm());
}

async function openProduction(id) {
  const p = await GET(`/api/productions/${id}`);
  const btns = [];
  if (can.admin()) {
    btns.push({ label: p.archived ? "Désarchiver" : "Archiver", left: true, action: async () => { await api("POST", `/api/productions/${id}/archive?archived=${!p.archived}`); toast("Fait", "ok"); } });
    btns.push({ label: "Supprimer", cls: "danger", left: true, action: async () => {
      if (!(await confirmBox(`Supprimer définitivement la production « ${p.title} » ?`, "Supprimer"))) return false;
      await api("DELETE", `/api/productions/${id}`); toast("Production supprimée", "ok"); } });
  }
  if (can.commercial() && p.stage === "PRET") btns.push({ label: "Créer le spot", action: () => spotForm(null, { media: p.media, production_id: p.id, campaign_id: p.campaign_id, title: p.title, status: "VALIDE" }) });
  if (can.production()) btns.push({ label: "Modifier", cls: "primary", action: () => productionForm(p) });
  else btns.push({ label: "Fermer" });
  const idx = STAGES.indexOf(p.stage);
  modal({
    title: p.title, wide: true, buttons: btns,
    body: `${stepper(p)}
      ${can.production() ? `<div style="display:flex;gap:8px;margin:14px 0;flex-wrap:wrap;align-items:center">
        <span class="small muted">Passer à l'étape :</span>${STAGES.map((st, i) => `<button class="btn small ${i === idx ? "primary" : ""}" data-stage="${st}" ${i === idx ? "disabled" : ""}>${STAGE_SHORT[st]}</button>`).join("")}
        <input id="stage-comment" placeholder="Commentaire (facultatif)" style="flex:1;min-width:160px"></div>` : `<div style="height:14px"></div>`}
      <div class="detail-grid" style="grid-template-columns:1fr 1fr">
        <dl class="props">
          <dt>Client</dt><dd>${esc(p.client_name)}</dd><dt>Campagne</dt><dd>${esc(p.campaign_name || "—")}</dd>
          <dt>Support</dt><dd>${mediaBadge(p.media)} ${esc(p.format)}</dd><dt>Responsable</dt><dd>${esc(p.responsible || "—")}</dd>
          <dt>Échéance</dt><dd>${fmtDate(p.deadline)} <span class="badge ${p.alert.level}">${esc(p.alert.label)}</span></dd>
          <dt>Spots liés</dt><dd>${p.spots.map((s) => `<a data-open-spot="${s.id}">${esc(s.title)}</a>`).join("<br>") || "—"}</dd>
        </dl>
        <div><h3>Brief</h3><p style="white-space:pre-wrap;margin-top:0">${esc(p.brief || "—")}</p>
          <h3>Livrables</h3><p style="white-space:pre-wrap;margin-top:0">${esc(p.deliverables || "—")}</p>
          ${p.notes ? `<h3>Notes</h3><p style="white-space:pre-wrap;margin-top:0">${esc(p.notes)}</p>` : ""}</div>
      </div>
      <h3 style="margin-top:14px">Voix off</h3>
      <div id="vo-box"></div>
      <h3 style="margin-top:14px">Historique</h3>
      <ul class="timeline">${p.history.map((h) => `<li><b>${h.from_stage === h.to_stage ? "Voix off" : esc(STAGE_LABEL[h.to_stage])}</b> ${h.from_stage && h.from_stage !== h.to_stage ? `<span class="muted">(depuis ${esc(STAGE_SHORT[h.from_stage])})</span>` : ""} — ${esc(h.full_name || h.username || "")} · <span class="muted">${fmtDateTime(h.created_at)}</span>${h.comment ? `<br><span class="small">${esc(h.comment)}</span>` : ""}</li>`).join("")}</ul>`,
    onMount: (el, close) => {
      drawVoices($("#vo-box", el), p);
      $$("[data-stage]", el).forEach((b) => b.onclick = async () => {
        if (!(await confirmVoices(p, b.dataset.stage))) return;
        try { await api("POST", `/api/productions/${id}/stage`, { stage: b.dataset.stage, comment: $("#stage-comment", el).value }); close(); toast(`Étape : ${STAGE_LABEL[b.dataset.stage]}`, "ok"); openProduction(id); }
        catch (e) { toast(e.message, "error"); }
      });
      $$("[data-open-spot]", el).forEach((a) => a.onclick = () => { close(); openSpot(Number(a.dataset.openSpot)); });
    },
  });
}

async function confirmVoices(p, toStage) {
  if (toStage !== "PRET" || !p?.vo_missing?.length) return true;
  return confirmBox(`Voix off pas encore enregistrées : ${p.vo_missing.join(", ")}. Passer quand même en « Prêt antenne » ?`, "Passer en Prêt antenne", "primary");
}

/** Tableau des voix off avec cases à cocher, enregistrées immédiatement. */
function drawVoices(box, p) {
  const editable = can.production() && !p.archived;
  const vo = p.voiceovers;
  const done = vo.filter((v) => v.recorded).length, req = vo.filter((v) => v.required).length;
  box.innerHTML = `<table class="vo-table"><thead><tr><th>Langue</th><th>Prévue</th><th>Enregistrée</th><th>Détail</th></tr></thead><tbody>
    ${vo.map((v) => `<tr class="${v.recorded ? "vo-ok" : v.required ? "vo-wait" : ""}"><td><b>${esc(v.label)}</b> <span class="muted small">${v.lang}</span></td>
      <td><input type="checkbox" class="big" data-vo-req="${v.lang}" ${v.required ? "checked" : ""} ${editable ? "" : "disabled"}></td>
      <td><input type="checkbox" class="big" data-vo-rec="${v.lang}" ${v.recorded ? "checked" : ""} ${editable ? "" : "disabled"}></td>
      <td class="small muted">${v.recorded ? `le ${fmtDateTime(v.recorded_at)}${v.recorded_by ? " par " + esc(v.recorded_by) : ""}` : v.required ? "à enregistrer" : "—"}</td></tr>`).join("")}
    </tbody></table>
    <div class="small muted" style="margin-top:6px">${req ? `${done}/${req} voix off enregistrée(s)` : "Aucune voix off prévue"}${editable ? " · les cases sont enregistrées immédiatement" : ""}</div>`;
  if (!editable) return;
  $$("input[type=checkbox]", box).forEach((cb) => cb.onchange = async () => {
    const lang = cb.dataset.voReq || cb.dataset.voRec;
    const cur = vo.find((v) => v.lang === lang);
    const item = cb.dataset.voReq ? { lang, required: cb.checked, recorded: cb.checked ? cur.recorded : false }
      : { lang, required: cb.checked || cur.required, recorded: cb.checked };
    try {
      const np = await api("PUT", `/api/productions/${p.id}/voiceovers`, { items: [item] });
      Object.assign(p, { voiceovers: np.voiceovers, vo_missing: np.vo_missing });
      drawVoices(box, p);
      toast(item.recorded && !cur.recorded ? `Voix off ${cur.label} enregistrée ✓` : "Voix off mise à jour", "ok");
    } catch (e) { toast(e.message, "error"); cb.checked = !cb.checked; }
  });
}

async function productionForm(p = null) {
  const [clients, campaigns] = await Promise.all([ref("clients", true), ref("campaigns", true)]);
  if (!clients.length) { toast("Créez d'abord un client.", "error"); return; }
  const v = p || { media: "TV", stage: "BRIEF", client_id: clients[0].id };
  const fields = [
    { name: "client_id", label: "Client *", type: "select", options: clients.map((c) => [c.id, c.name]), required: true, num: true },
    { name: "campaign_id", label: "Campagne", type: "select", options: [["", "— Aucune —"]], num: true },
    { name: "title", label: "Titre de la production *", required: true, full: true },
    { name: "media", label: "Support *", type: "select", options: [["TV", "Télévision"], ["RADIO", "Radio"]] },
    { name: "format", label: "Format", placeholder: "ex. 30s, 45s, jingle…", list: "formats" },
    { name: "responsible", label: "Responsable (réalisateur, monteur, studio)" },
    { name: "deadline", label: "Date limite", type: "date" },
    { name: "stage", label: "Étape", type: "select", options: STAGES.map((s) => [s, STAGE_LABEL[s]]) },
    { name: "brief", label: "Brief", type: "textarea", full: true },
    { name: "deliverables", label: "Livrables attendus", type: "textarea", full: true },
    { name: "notes", label: "Notes", type: "textarea", full: true },
    { type: "html", full: true, html: `<label>Voix off (cochez les langues prévues, puis celles déjà enregistrées)</label>
      <div class="vo-grid">${LANGS.map(([code, label]) => {
        const cur = (v.voiceovers || []).find((x) => x.lang === code) || {};
        return `<div class="vo-cell"><b>${label}</b>
          <label class="inline"><input type="checkbox" data-f-req="${code}" ${cur.required ? "checked" : ""}> Prévue</label>
          <label class="inline"><input type="checkbox" data-f-rec="${code}" ${cur.recorded ? "checked" : ""}> Enregistrée</label></div>`;
      }).join("")}</div>` },
  ];
  formModal({
    title: p ? `Modifier « ${p.title} »` : "Nouvelle production", wide: true, fields, values: v,
    onMount: (el) => {
      el.querySelector(".form-grid").insertAdjacentHTML("beforeend", `<datalist id="formats"><option value="15s"><option value="20s"><option value="30s"><option value="45s"><option value="60s"><option value="Jingle"><option value="Billboard"></datalist>`);
      const sync = () => {
        const cid = Number($("[name=client_id]", el).value);
        $("[name=campaign_id]", el).innerHTML = `<option value="">— Aucune —</option>` + campaigns.filter((c) => c.client_id === cid).map((c) => `<option value="${c.id}" ${c.id === v.campaign_id ? "selected" : ""}>${esc(c.name)}</option>`).join("");
      };
      $("[name=client_id]", el).onchange = sync; sync();
      $$("[data-f-rec]", el).forEach((c) => c.addEventListener("change", () => { if (c.checked) $(`[data-f-req="${c.dataset.fRec}"]`, el).checked = true; }));
      $$("[data-f-req]", el).forEach((c) => c.addEventListener("change", () => { if (!c.checked) $(`[data-f-rec="${c.dataset.fReq}"]`, el).checked = false; }));
    },
    onSubmit: async (d, el) => {
      d.voiceovers = LANGS.map(([lang]) => ({ lang, required: $(`[data-f-req="${lang}"]`, el).checked, recorded: $(`[data-f-rec="${lang}"]`, el).checked }));
      await api(p ? "PUT" : "POST", p ? `/api/productions/${p.id}` : "/api/productions", d);
    },
  });
}

// ====================================================================== Clients
async function viewClients(view, param) {
  if (param) return viewClientDetail(view, Number(param));
  const f = S.filters.clients || (S.filters.clients = { q: "", archived: false });
  const list = await GET(`/api/clients?archived=${f.archived}`);
  view.innerHTML = `
    <div class="page-head"><h1>Clients</h1><div class="spacer"></div>
      ${can.commercial() ? `<button class="btn primary" id="new-client">+ Nouveau client</button>` : ""}</div>
    <div class="toolbar"><input type="search" id="c-q" placeholder="Filtrer : nom, contact, secteur…" value="${esc(f.q)}" style="min-width:300px">
      <label class="inline"><input type="checkbox" id="c-arch" ${f.archived ? "checked" : ""}> Archivés</label></div>
    <div class="panel table-wrap" id="c-table"></div>`;
  const draw = () => {
    const q = f.q.toLowerCase();
    const items = list.filter((c) => !q || [c.name, c.contact_name, c.sector, c.email, c.phone].join(" ").toLowerCase().includes(q));
    $("#c-table").innerHTML = items.length ? `<table><thead><tr><th>Client</th><th>Contact</th><th>Secteur</th><th>Campagnes</th><th>Spots à l'antenne</th><th>Productions ouvertes</th></tr></thead><tbody>
      ${items.map((c) => `<tr class="click" data-client="${c.id}"><td><div class="title">${esc(c.name)}</div></td>
        <td><div>${esc(c.contact_name || "—")}</div><div class="sub">${esc([c.phone, c.email].filter(Boolean).join(" · "))}</div></td>
        <td>${esc(c.sector || "—")}</td><td class="num">${c.campaigns_count}</td>
        <td>${c.active_spots ? `<span class="badge EN_COURS live">${c.active_spots}</span>` : `<span class="muted">0</span>`}</td>
        <td class="num">${c.open_productions}</td></tr>`).join("")}</tbody></table>` : `<div class="empty">Aucun client</div>`;
    $$("[data-client]", view).forEach((r) => r.onclick = () => go(`#/clients/${r.dataset.client}`));
  };
  draw();
  $("#c-q").oninput = debounce((e) => { f.q = e.target.value; draw(); }, 120);
  $("#c-arch").onchange = (e) => { f.archived = e.target.checked; render(); };
  $("#new-client") && ($("#new-client").onclick = () => clientForm());
}

const CLIENT_FIELDS = [
  { name: "name", label: "Nom / raison sociale *", required: true, full: true },
  { name: "contact_name", label: "Contact" }, { name: "sector", label: "Secteur d'activité" },
  { name: "phone", label: "Téléphone" }, { name: "email", label: "E-mail", type: "email" },
  { name: "address", label: "Adresse", full: true }, { name: "notes", label: "Notes", type: "textarea", full: true },
];
function clientForm(c = null) {
  formModal({ title: c ? `Modifier « ${c.name} »` : "Nouveau client", fields: CLIENT_FIELDS, values: c || {},
    onSubmit: async (d) => { const r = await api(c ? "PUT" : "POST", c ? `/api/clients/${c.id}` : "/api/clients", d); if (!c) go(`#/clients/${r.id}`); } });
}

async function viewClientDetail(view, id) {
  const [c, cm] = await Promise.all([GET(`/api/clients/${id}`), GET(`/api/mails?client_id=${id}&archived=all`)]);
  const tab = S.filters.clientTab || "spots";
  view.innerHTML = `
    <div class="page-head"><a href="#/clients">← Clients</a><h1>${esc(c.name)}</h1>${c.archived ? `<span class="badge">Archivé</span>` : ""}<div class="spacer"></div>
      ${can.admin() ? `<button class="btn" id="c-archive">${c.archived ? "Désarchiver" : "Archiver"}</button><button class="btn danger" id="c-del">Supprimer</button>` : ""}
      ${can.commercial() ? `<button class="btn" id="c-edit">Modifier</button><button class="btn" id="c-camp">+ Campagne</button><button class="btn primary" id="c-spot">+ Spot</button>` : ""}</div>
    <div class="detail-grid">
      <div class="panel"><div class="panel-body"><dl class="props">
        <dt>Contact</dt><dd>${esc(c.contact_name || "—")}</dd><dt>Téléphone</dt><dd>${esc(c.phone || "—")}</dd>
        <dt>E-mail</dt><dd>${c.email ? `<a href="mailto:${esc(c.email)}">${esc(c.email)}</a>` : "—"}</dd>
        <dt>Secteur</dt><dd>${esc(c.sector || "—")}</dd><dt>Adresse</dt><dd>${esc(c.address || "—")}</dd>
        <dt>Notes</dt><dd style="white-space:pre-wrap">${esc(c.notes || "—")}</dd><dt>Client depuis</dt><dd>${fmtDate(c.created_at)}</dd>
      </dl></div></div>
      <div class="panel">
        <div class="tabs">${[["spots", `Spots (${c.spots.length})`], ["campaigns", `Campagnes (${c.campaigns.length})`], ["productions", `Productions (${c.productions.length})`], ["visits", `Prospection (${c.visits.length})`], ["mails", `Courrier (${cm.total})`]].map(([k, l]) => `<button data-tab="${k}" class="${tab === k ? "on" : ""}">${l}</button>`).join("")}</div>
        <div class="table-wrap">${{
          spots: c.spots.length ? `<table><thead><tr><th>Support</th><th>Spot</th><th>Période</th><th>Statut</th><th>Échéance</th></tr></thead><tbody>${c.spots.map((s) => `<tr class="click" data-spot="${s.id}"><td>${mediaBadge(s.media)}</td><td><div class="title">${esc(s.title)}</div><div class="sub">${esc(s.campaign_name)} · ${s.duration_sec}s</div></td><td class="num small">${fmtDate(s.start_date)} → <b>${fmtDate(s.end_date)}</b></td><td>${statusBadge(s.effective_status)}</td><td>${expiryBadge(s.expiry)}</td></tr>`).join("")}</tbody></table>` : `<div class="empty">Aucun spot</div>`,
          campaigns: c.campaigns.length ? `<table><thead><tr><th>Campagne</th><th>Période</th><th>Budget</th><th></th></tr></thead><tbody>${c.campaigns.map((k) => `<tr><td><div class="title">${esc(k.name)}</div><div class="sub">${esc(k.description)}</div></td><td class="num small">${fmtDate(k.start_date)} → ${fmtDate(k.end_date)}</td><td class="num">${k.budget != null ? Number(k.budget).toLocaleString("fr-FR") : "—"}</td><td class="actions">${can.commercial() ? `<button class="btn small" data-edit-camp="${k.id}">Modifier</button>` : ""}</td></tr>`).join("")}</tbody></table>` : `<div class="empty">Aucune campagne</div>`,
          mails: cm.items.length ? `<div class="mail-list compact">${cm.items.map(mailRow).join("")}</div>` : `<div class="empty">Aucun courrier pour ce client</div>`,
          visits: c.visits.length ? `<table><thead><tr><th>Date</th><th>Commercial</th><th>Objet</th><th>Résultat</th></tr></thead><tbody>${c.visits.map((v) => `<tr class="click" data-visit="${v.id}"><td class="num">${fmtDate(v.visit_date)} ${esc(v.visit_time)}</td><td>${salesPill(v.commercial, v.commercial_color)}</td><td><div>${esc(v.objective || "—")}</div>${v.summary ? `<div class="sub">${esc(v.summary)}</div>` : ""}</td><td>${resultBadge(v)}</td></tr>`).join("")}</tbody></table>` : `<div class="empty">Aucun rendez-vous de prospection</div>`,
          productions: c.productions.length ? `<table><thead><tr><th>Support</th><th>Production</th><th>Étape</th><th>Échéance</th></tr></thead><tbody>${c.productions.map((p) => `<tr class="click" data-prod="${p.id}"><td>${mediaBadge(p.media)}</td><td class="title">${esc(p.title)}</td><td>${esc(STAGE_LABEL[p.stage])}</td><td class="num">${fmtDate(p.deadline)}</td></tr>`).join("")}</tbody></table>` : `<div class="empty">Aucune production</div>`,
        }[tab]}</div>
      </div>
    </div>`;
  $$("[data-tab]", view).forEach((b) => b.onclick = () => { S.filters.clientTab = b.dataset.tab; render(); });
  $$("[data-visit]", view).forEach((r) => r.onclick = () => openVisit(Number(r.dataset.visit)));
  bindRows(view);
  bindMailRows(view);
  $("#c-edit") && ($("#c-edit").onclick = () => clientForm(c));
  $("#c-camp") && ($("#c-camp").onclick = () => campaignForm(null, c.id));
  $("#c-spot") && ($("#c-spot").onclick = () => {
    const camp = c.campaigns.find((k) => !k.archived);
    if (!camp) return toast("Créez d'abord une campagne pour ce client.", "error");
    spotForm(null, { campaign_id: camp.id });
  });
  $$("[data-edit-camp]", view).forEach((b) => b.onclick = () => campaignForm(c.campaigns.find((k) => k.id === Number(b.dataset.editCamp))));
  $("#c-archive") && ($("#c-archive").onclick = async () => { await api("POST", `/api/clients/${id}/archive?archived=${!c.archived}`); toast("Fait", "ok"); });
  $("#c-del") && ($("#c-del").onclick = async () => {
    if (!(await confirmBox(`Supprimer définitivement le client « ${c.name} » ?`, "Supprimer"))) return;
    try { await api("DELETE", `/api/clients/${id}`); toast("Client supprimé", "ok"); go("#/clients"); } catch (e) { toast(e.message, "error"); }
  });
}

// ====================================================================== Campagnes
async function viewCampaigns(view) {
  const f = S.filters.camps || (S.filters.camps = { q: "", archived: false });
  const list = await GET(`/api/campaigns?archived=${f.archived}`);
  view.innerHTML = `
    <div class="page-head"><h1>Campagnes</h1><div class="spacer"></div>
      ${can.commercial() ? `<button class="btn primary" id="new-camp">+ Nouvelle campagne</button>` : ""}</div>
    <div class="toolbar"><input type="search" id="k-q" placeholder="Filtrer : campagne, client…" value="${esc(f.q)}" style="min-width:300px">
      <label class="inline"><input type="checkbox" id="k-arch" ${f.archived ? "checked" : ""}> Archivées</label></div>
    <div class="panel table-wrap" id="k-table"></div>`;
  const draw = () => {
    const q = f.q.toLowerCase();
    const items = list.filter((k) => !q || [k.name, k.client_name, k.description].join(" ").toLowerCase().includes(q));
    $("#k-table").innerHTML = items.length ? `<table><thead><tr><th>Campagne</th><th>Client</th><th>Période</th><th>Spots</th><th>Budget</th><th></th></tr></thead><tbody>
      ${items.map((k) => `<tr><td><div class="title">${esc(k.name)}</div><div class="sub">${esc(k.description)}</div></td>
        <td><a href="#/clients/${k.client_id}">${esc(k.client_name)}</a></td>
        <td class="num small">${fmtDate(k.start_date)} → ${fmtDate(k.end_date)}</td><td class="num">${k.spots_count}</td>
        <td class="num">${k.budget != null ? Number(k.budget).toLocaleString("fr-FR") : "—"}</td>
        <td class="actions">${can.commercial() ? `<button class="btn small" data-spot-for="${k.id}">+ Spot</button><button class="btn small" data-edit="${k.id}">Modifier</button>` : ""}
          ${can.admin() ? `<button class="btn small" data-arch="${k.id}">${k.archived ? "Désarchiver" : "Archiver"}</button><button class="btn small danger" data-del="${k.id}">✕</button>` : ""}</td></tr>`).join("")}</tbody></table>`
      : `<div class="empty">Aucune campagne</div>`;
    $$("[data-edit]", view).forEach((b) => b.onclick = () => campaignForm(list.find((k) => k.id === Number(b.dataset.edit))));
    $$("[data-spot-for]", view).forEach((b) => b.onclick = () => spotForm(null, { campaign_id: Number(b.dataset.spotFor) }));
    $$("[data-arch]", view).forEach((b) => b.onclick = async () => { await api("POST", `/api/campaigns/${b.dataset.arch}/archive?archived=${!f.archived}`).catch((e) => toast(e.message, "error")); });
    $$("[data-del]", view).forEach((b) => b.onclick = async () => {
      if (!(await confirmBox("Supprimer définitivement cette campagne ?", "Supprimer"))) return;
      try { await api("DELETE", `/api/campaigns/${b.dataset.del}`); toast("Campagne supprimée", "ok"); } catch (e) { toast(e.message, "error"); }
    });
  };
  draw();
  $("#k-q").oninput = debounce((e) => { f.q = e.target.value; draw(); }, 120);
  $("#k-arch").onchange = (e) => { f.archived = e.target.checked; render(); };
  $("#new-camp") && ($("#new-camp").onclick = () => campaignForm());
}

async function campaignForm(k = null, clientId = null) {
  const clients = await ref("clients", true);
  if (!clients.length) { toast("Créez d'abord un client.", "error"); return; }
  const fields = [
    { name: "client_id", label: "Client *", type: "select", options: clients.map((c) => [c.id, c.name]), required: true, num: true, full: true },
    { name: "name", label: "Nom de la campagne *", required: true, full: true },
    { name: "start_date", label: "Début", type: "date" }, { name: "end_date", label: "Fin", type: "date" },
    { name: "budget", label: "Budget", type: "number", min: 0, step: "any" },
    { name: "description", label: "Description", type: "textarea", full: true },
  ];
  formModal({ title: k ? `Modifier « ${k.name} »` : "Nouvelle campagne", fields, values: k || { client_id: clientId || clients[0].id },
    onSubmit: async (d) => { await api(k ? "PUT" : "POST", k ? `/api/campaigns/${k.id}` : "/api/campaigns", d); } });
}

// ====================================================================== Impression
function printHead(title, subtitle = "") {
  const now = new Date();
  return `<div class="print-head"><div><div class="ph-station">${esc(S.meta?.station_name || "")}</div><h1>${esc(title)}</h1>${subtitle ? `<div class="ph-sub">${esc(subtitle)}</div>` : ""}</div>
    <div class="ph-meta">Imprimé le ${fmtDate(iso(now))} à ${String(now.getHours()).padStart(2, "0")}:${String(now.getMinutes()).padStart(2, "0")}<br>par ${esc(S.user?.full_name || S.user?.username || "")}</div></div>`;
}
function printPage(name) {
  const t = document.title;
  document.title = name.replace(/[^\p{L}\p{N} ._-]/gu, "-"); // nom proposé pour l'export PDF
  window.print();
  setTimeout(() => { document.title = t; }, 500);
}

// ====================================================================== Prospection
function salesPill(name, color) {
  return `<span class="sales" style="--c:${esc(color || "#64748b")}"><i></i>${esc(name || "—")}</span>`;
}
function resultBadge(v) {
  if (v.status === "ANNULEE") return `<span class="badge none">Annulé</span>`;
  if (v.result) return `<span class="res res-${v.result}">${esc(RESULT_LABEL[v.result])}</span>`;
  const past = v.visit_date < iso(new Date());
  return past ? `<span class="badge due">Compte rendu à saisir</span>` : `<span class="badge">Prévu</span>`;
}
function canEditVisit(v) { return can.admin() || (can.commercial() && v.user_id === S.user.id); }
function visitCard(v, compact = false) {
  const st = v.status === "ANNULEE" ? "cancel" : v.result ? `r-${v.result}` : v.report_due ? "due" : "planned";
  return `<div class="visit ${st}" style="--c:${esc(v.commercial_color)}" data-visit="${v.id}" title="${esc(v.commercial)} — ${esc(v.target)}${v.result ? " — " + RESULT_LABEL[v.result] : ""}">
    <div class="v-top"><span class="v-time">${esc(v.visit_time || "")}</span>${compact ? "" : `<span class="v-who">${esc(v.commercial)}</span>`}</div>
    <div class="v-target">${v.is_prospect ? "◇ " : ""}${esc(v.target)}</div>
    ${!compact && v.summary ? `<div class="v-sum">${esc(v.summary)}</div>` : ""}
  </div>`;
}

async function viewProspection(view) {
  const P = S.prospection = Object.assign({ view: "week", start: iso(new Date()), user: "", result: "", q: "", lstart: "", lend: "" }, S.prospection || {});
  let start = parseISO(P.start), end;
  if (P.view === "month") {
    const first = new Date(start.getFullYear(), start.getMonth(), 1);
    start = addDays(first, -((first.getDay() + 6) % 7));
    const last = new Date(first.getFullYear(), first.getMonth() + 1, 0);
    end = addDays(last, 6 - ((last.getDay() + 6) % 7));
  } else { start = addDays(start, -((start.getDay() + 6) % 7)); end = addDays(start, 6); }
  if (P.view === "list") {
    const f = parseISO(P.start);
    if (!P.lstart || !P.lend) { P.lstart = iso(new Date(f.getFullYear(), f.getMonth(), 1)); P.lend = iso(new Date(f.getFullYear(), f.getMonth() + 1, 0)); }
    start = parseISO(P.lstart); end = parseISO(P.lend);
  }
  const q = new URLSearchParams({ start: iso(start), end: iso(end) });
  if (P.view === "list" && P.q) q.set("q", P.q);
  if (P.user) q.set("user_id", P.user);
  if (P.result) q.set("result", P.result);
  const [data, sales] = await Promise.all([GET(`/api/prospection/visits?${q}`), GET("/api/prospection/commercials")]);
  const today = iso(new Date());
  const ref0 = parseISO(P.start);
  const title = P.view === "week" ? `Semaine du ${fmtDate(iso(start))} au ${fmtDate(iso(end))}`
    : P.view === "list" ? (P.lstart === "2000-01-01" ? "Tout l'historique" : `Du ${fmtDate(iso(start))} au ${fmtDate(iso(end))}`) : `${MONTHS[ref0.getMonth()]} ${ref0.getFullYear()}`;
  const uname = (u) => `${u.full_name || u.username}${u.active === 0 ? " (inactif)" : ""}`;
  const days = []; for (let d = new Date(start); d <= end; d = addDays(d, 1)) days.push(iso(d));
  const byDay = (d, list = data.visits) => list.filter((v) => v.visit_date === d);
  const shown = P.user ? sales.filter((u) => String(u.id) === String(P.user)) : sales.filter((u) => (u.role === "commercial" && u.active !== 0) || data.visits.some((v) => v.user_id === u.id));
  const filterLabel = [P.user ? sales.find((u) => String(u.id) === String(P.user))?.full_name : "", P.result ? (RESULT_LABEL[P.result] || "Sans compte rendu") : ""].filter(Boolean).join(" · ");

  let grid = "";
  if (P.view === "week") {
    grid = `<div class="plan-wrap"><table class="plan prosp"><thead><tr><th class="slot-col">Commercial</th>${days.map((d) => {
      const dt = parseISO(d), we = dt.getDay() === 0 || dt.getDay() === 6;
      return `<th class="${we ? "weekend" : ""} ${d === today ? "is-today" : ""}">${weekday(d)}<br>${fmtDate(d).slice(0, 5)}</th>`; }).join("")}</tr></thead>
      <tbody>${shown.map((u) => `<tr><td class="slot-col sales-row" style="--c:${esc(u.color)}"><div class="slot-name">${esc(uname(u))}</div>
        <div class="slot-meta">${data.visits.filter((v) => v.user_id === u.id).length} rendez-vous</div></td>
        ${days.map((d) => `<td class="cell ${d === today ? "is-today" : ""}" ${can.commercial() && (can.admin() || u.id === S.user.id) ? `data-add="${d}" data-uid="${u.id}"` : ""}>${byDay(d).filter((v) => v.user_id === u.id).map((v) => visitCard(v, true)).join("")}</td>`).join("")}</tr>`).join("")
        || `<tr><td colspan="8" class="empty">Aucun commercial actif — créez des comptes « Commercial / Régie » dans Utilisateurs & droits.</td></tr>`}</tbody></table></div>`;
  } else if (P.view === "month") {
    const weeks = []; for (let i = 0; i < days.length; i += 7) weeks.push(days.slice(i, i + 7));
    grid = `<table class="month-cal"><thead><tr>${["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"].map((d) => `<th>${d}</th>`).join("")}</tr></thead>
      <tbody>${weeks.map((w) => `<tr>${w.map((d) => `<td class="${parseISO(d).getMonth() !== ref0.getMonth() ? "other" : ""} ${d === today ? "is-today" : ""}" ${can.commercial() ? `data-add="${d}"` : ""}>
        <div class="dnum">${parseISO(d).getDate()}</div>${byDay(d).map((v) => visitCard(v, false)).join("")}</td>`).join("")}</tr>`).join("")}</tbody></table>`;
  } else {
    grid = data.visits.length ? `<table class="prosp-list"><thead><tr><th>Date</th><th>Commercial</th><th>Client / prospect</th><th>Objet</th><th>Résultat</th><th>Compte rendu</th></tr></thead><tbody>
      ${data.visits.map((v) => `<tr class="click lr-${v.status === "ANNULEE" ? "cancel" : v.result || (v.report_due ? "due" : "")}" data-visit="${v.id}">
        <td class="num">${weekday(v.visit_date)} ${fmtDate(v.visit_date)}<br>${esc(v.visit_time)}</td>
        <td>${salesPill(v.commercial, v.commercial_color)}</td>
        <td><div class="title">${esc(v.target)}</div><div class="sub">${v.is_prospect ? "Prospect" : "Client"}${v.contact_name ? " · " + esc(v.contact_name) : ""}${v.location ? " · " + esc(v.location) : ""}</div></td>
        <td class="small">${esc(v.objective || "—")}</td><td>${resultBadge(v)}</td>
        <td class="small">${esc(v.summary || "")}${v.next_step ? `<div class="sub">→ ${esc(v.next_step)}${v.follow_up_date ? " (" + fmtDate(v.follow_up_date) + ")" : ""}</div>` : ""}</td></tr>`).join("")}</tbody></table>`
      : `<div class="empty">Aucun rendez-vous ${P.q ? `contenant « ${esc(P.q)} » ` : ""}sur la période</div>`;
  }
  const y0 = new Date().getFullYear();
  const presets = [["mois", "Ce mois", () => { const n = new Date(); return [iso(new Date(n.getFullYear(), n.getMonth(), 1)), iso(new Date(n.getFullYear(), n.getMonth() + 1, 0))]; }],
    ["3m", "3 derniers mois", () => [iso(addDays(new Date(), -92)), iso(new Date())]],
    ["an", `Année ${y0}`, () => [`${y0}-01-01`, `${y0}-12-31`]],
    ["an1", `Année ${y0 - 1}`, () => [`${y0 - 1}-01-01`, `${y0 - 1}-12-31`]],
    ["tout", "Tout l'historique", () => ["2000-01-01", `${y0 + 2}-12-31`]]];

  view.innerHTML = `
    <div class="page-head"><h1>Planning de prospection</h1><div class="spacer"></div>
      <button class="btn no-print" id="v-print">🖨 Imprimer</button>
      ${can.commercial() ? `<button class="btn primary" id="new-visit">+ Nouveau rendez-vous</button>` : ""}</div>
    ${printHead("Planning de prospection commerciale", title + (filterLabel ? " · " + filterLabel : ""))}
    <div class="toolbar">
      <div class="seg" id="v-view">${[["week", "Semaine"], ["month", "Mois"], ["list", "Liste détaillée"]].map(([v, l]) => `<button data-v="${v}" class="${P.view === v ? "on" : ""}">${l}</button>`).join("")}</div>
      ${P.view === "list" ? "" : `<button class="btn" id="v-prev">◀</button><button class="btn" id="v-today">Aujourd'hui</button><button class="btn" id="v-next">▶</button>`}
      <b style="font-size:15px">${esc(title)}</b><div class="spacer"></div>
      <select id="v-user"><option value="">Tous les commerciaux</option>${sales.map((u) => `<option value="${u.id}" ${String(P.user) === String(u.id) ? "selected" : ""}>${esc(uname(u))}</option>`).join("")}</select>
      <select id="v-result"><option value="">Tous les résultats</option>${Object.entries(RESULT_LABEL).map(([k, l]) => `<option value="${k}" ${P.result === k ? "selected" : ""}>${l}</option>`).join("")}<option value="AUCUN" ${P.result === "AUCUN" ? "selected" : ""}>Sans compte rendu</option></select>
    </div>
    ${P.view === "list" ? `<div class="toolbar no-print hist-bar">
      <div class="seg wrap" id="v-preset">${presets.map(([k, l]) => `<button data-k="${k}">${l}</button>`).join("")}</div>
      <label class="inline">Du <input type="date" id="v-ls" value="${esc(P.lstart)}"></label><label class="inline">au <input type="date" id="v-le" value="${esc(P.lend)}"></label>
      <input type="search" id="v-q" class="grow-input" placeholder="Rechercher dans l'historique : client, prospect, contact, compte rendu…" value="${esc(P.q)}">
    </div>` : ""}
    <div class="legend-bar">
      <div class="lg-group"><span class="lg-title">Commerciaux</span>${shown.map((u) => salesPill(uname(u), u.color)).join("")}</div>
      <div class="lg-group"><span class="lg-title">Résultats</span><span class="res res-BON">Bon résultat</span><span class="res res-PROMESSE">Promesse sans engagement</span><span class="res res-MAUVAIS">Mauvais résultat</span><span class="badge due">Compte rendu à saisir</span><span class="badge">Prévu</span></div>
      ${can.commercial() ? `<div class="lg-hint no-print">Astuce : double-cliquez sur une case du planning pour y ajouter un rendez-vous.</div>` : ""}
    </div>
    <div class="panel">${grid}</div>
    <div class="panel stats-panel"><div class="panel-head"><h2>Bilan de la période par commercial</h2></div>
      ${data.stats.length ? `<table><thead><tr><th>Commercial</th><th>Rendez-vous</th><th>Réalisés</th><th class="c-BON">Bons</th><th class="c-PROMESSE">Promesses</th><th class="c-MAUVAIS">Mauvais</th><th>Taux de succès</th><th>Comptes rendus à saisir</th></tr></thead><tbody>
        ${data.stats.map((st) => `<tr><td>${salesPill(st.commercial, st.color)}</td><td class="num">${st.total}</td><td class="num">${st.realisees}</td>
          <td class="num c-BON">${st.BON}</td><td class="num c-PROMESSE">${st.PROMESSE}</td><td class="num c-MAUVAIS">${st.MAUVAIS}</td>
          <td class="num">${st.realisees ? Math.round(st.BON / st.realisees * 100) + " %" : "—"}</td>
          <td>${st.a_completer ? `<span class="badge due">${st.a_completer}</span>` : "0"}</td></tr>`).join("")}</tbody></table>` : `<div class="empty">Aucun rendez-vous sur la période</div>`}
    </div>`;

  const shift = (dir) => { const s = parseISO(P.start); P.start = iso(P.view === "week" ? addDays(s, 7 * dir) : new Date(s.getFullYear(), s.getMonth() + dir, 1)); render(); };
  $$("#v-view button").forEach((b) => b.onclick = () => { P.view = b.dataset.v; render(); });
  $("#v-prev") && ($("#v-prev").onclick = () => shift(-1));
  $("#v-next") && ($("#v-next").onclick = () => shift(1));
  $("#v-today") && ($("#v-today").onclick = () => { P.start = iso(new Date()); render(); });
  $$("#v-preset button").forEach((b) => b.onclick = () => { [P.lstart, P.lend] = presets.find(([k]) => k === b.dataset.k)[2](); render(); });
  $("#v-ls") && ($("#v-ls").onchange = (e) => { if (e.target.value) { P.lstart = e.target.value; render(); } });
  $("#v-le") && ($("#v-le").onchange = (e) => { if (e.target.value) { P.lend = e.target.value; render(); } });
  $("#v-q") && ($("#v-q").oninput = debounce((e) => { P.q = e.target.value.trim(); render().then(() => { const i = $("#v-q"); if (i) { i.focus(); i.setSelectionRange(i.value.length, i.value.length); } }); }, 350));
  $("#v-user").onchange = (e) => { P.user = e.target.value; render(); };
  $("#v-result").onchange = (e) => { P.result = e.target.value; render(); };
  $("#v-print").onclick = () => printPage(`Prospection ${iso(start)}`);
  $("#new-visit") && ($("#new-visit").onclick = () => visitForm());
  $$("[data-visit]", view).forEach((el) => el.onclick = (e) => { e.stopPropagation(); openVisit(Number(el.dataset.visit)); });
  $$("[data-add]", view).forEach((el) => el.ondblclick = () => visitForm(null, { visit_date: el.dataset.add, user_id: el.dataset.uid ? Number(el.dataset.uid) : undefined }));
}

async function openVisit(id) {
  const v = await GET(`/api/prospection/visits/${id}`);
  const edit = canEditVisit(v);
  const btns = [];
  const inHistory = !!v.result || v.status !== "PREVUE" || v.visit_date < iso(new Date());
  if (edit) {
    if (can.admin() || !inHistory) btns.push({ label: "Supprimer", cls: "danger", left: true, action: async () => {
      if (!(await confirmBox(inHistory ? `Ce rendez-vous fait partie de l'historique de prospection. Le supprimer définitivement quand même ?` : `Supprimer le rendez-vous avec « ${v.target} » ?`, "Supprimer"))) return false;
      await api("DELETE", `/api/prospection/visits/${id}`); toast("Rendez-vous supprimé", "ok"); } });
    if (v.is_prospect) btns.push({ label: "Créer la fiche client", left: true, action: async () => {
      await api("POST", `/api/prospection/visits/${id}/create-client`); toast(`Client « ${v.prospect_name} » créé`, "ok"); } });
    btns.push({ label: "Modifier", action: () => { visitForm(v); } });
    btns.push({ label: v.result ? "Modifier le compte rendu" : "Saisir le compte rendu", cls: "primary", action: () => { reportForm(v); } });
  } else btns.push({ label: "Fermer" });
  modal({
    title: `${v.target} — ${weekday(v.visit_date)} ${fmtDate(v.visit_date)} ${v.visit_time}`, wide: true, buttons: btns,
    body: `<div class="visit-banner ${v.result ? "r-" + v.result : v.status === "ANNULEE" ? "cancel" : v.report_due ? "due" : "planned"}">${resultBadge(v)} ${salesPill(v.commercial, v.commercial_color)}</div>
      <div class="detail-grid" style="grid-template-columns:1fr 1fr">
        <dl class="props">
          <dt>${v.is_prospect ? "Prospect" : "Client"}</dt><dd>${v.is_prospect ? esc(v.target) : `<a href="#/clients/${v.client_id}" data-close-link>${esc(v.target)}</a>`}</dd>
          <dt>Contact</dt><dd>${esc(v.contact_name || "—")}${v.phone ? ` · ${esc(v.phone)}` : ""}</dd>
          <dt>Lieu</dt><dd>${esc(v.location || "—")}</dd>
          <dt>Statut</dt><dd>${esc(VISIT_STATUS[v.status])}</dd>
          <dt>Objet</dt><dd style="white-space:pre-wrap">${esc(v.objective || "—")}</dd>
        </dl>
        <div><h3>Compte rendu</h3><p style="white-space:pre-wrap;margin-top:0">${esc(v.summary || (v.report_due ? "À saisir par le commercial." : "Pas encore de compte rendu."))}</p>
          ${v.next_step ? `<h3>Suite à donner</h3><p style="margin-top:0">${esc(v.next_step)}${v.follow_up_date ? ` — relance le <b>${fmtDate(v.follow_up_date)}</b>` : ""}</p>` : ""}</div>
      </div>
      <h3 style="margin-top:14px">Historique du rendez-vous</h3>
      ${(v.history || []).length ? `<ul class="timeline">${v.history.map((h) => `<li><b>${esc(h.action)}</b> — ${esc(h.full_name || h.username || "")} · <span class="muted">${fmtDateTime(h.created_at)}</span>${h.details ? `<br><span class="small">${esc(h.details)}</span>` : ""}</li>`).join("")}</ul>`
        : `<div class="muted small">Créé le ${fmtDateTime(v.created_at)} — aucune modification enregistrée depuis.</div>`}`,
    onMount: (el, close) => $$("[data-close-link]", el).forEach((a) => a.addEventListener("click", close)),
  });
}

async function visitForm(v = null, preset = {}) {
  const [clients, sales] = await Promise.all([ref("clients", true), GET("/api/prospection/commercials")]);
  const d = v || { visit_date: iso(new Date()), status: "PREVUE", ...preset };
  if (!d.user_id) d.user_id = S.user.id;
  const fields = [
    ...(can.admin() ? [{ name: "user_id", label: "Commercial *", type: "select", num: true, full: true, options: sales.map((u) => [u.id, u.full_name || u.username]) }] : []),
    { name: "client_id", label: "Client existant", type: "select", num: true, full: true, options: [["", "— Nouveau prospect (saisir le nom ci-dessous) —"], ...clients.map((c) => [c.id, c.name])] },
    { name: "prospect_name", label: "Nom du prospect (entreprise)", full: true, placeholder: "ex. Hôtel, banque, commerce…" },
    { name: "contact_name", label: "Personne rencontrée" }, { name: "phone", label: "Téléphone" },
    { name: "visit_date", label: "Date du rendez-vous *", type: "date", required: true }, { name: "visit_time", label: "Heure", type: "time" },
    { name: "location", label: "Lieu", full: true },
    { name: "objective", label: "Objet de la visite", type: "textarea", full: true },
    ...(v ? [{ name: "status", label: "Statut", type: "select", options: [["PREVUE", "Prévue"], ["ANNULEE", "Annulée"], ...(v.result ? [["REALISEE", "Réalisée"]] : [])] }] : []),
  ];
  formModal({
    title: v ? `Modifier le rendez-vous « ${v.target} »` : "Nouveau rendez-vous de prospection", wide: true, fields, values: d,
    onMount: (el) => {
      const sync = () => { $("[name=prospect_name]", el).closest("label").style.display = $("[name=client_id]", el).value ? "none" : ""; };
      $("[name=client_id]", el).onchange = sync; sync();
    },
    onSubmit: async (data) => {
      if (!data.client_id && !data.prospect_name) throw new Error("Choisissez un client ou saisissez le nom du prospect");
      if (v && !data.status) data.status = v.status;
      await api(v ? "PUT" : "POST", v ? `/api/prospection/visits/${v.id}` : "/api/prospection/visits", data);
    },
  });
}

function reportForm(v) {
  let result = v.result || "";
  const m = modal({
    title: `Compte rendu — ${v.target}`, wide: true,
    body: `<label>Résultat de la réunion *</label>
      <div class="result-pick">${Object.entries(RESULT_LABEL).map(([k, l]) => `<button type="button" class="rp rp-${k} ${result === k ? "on" : ""}" data-r="${k}"><span class="dot"></span>${l}</button>`).join("")}</div>
      <div class="form-grid" style="margin-top:14px">
        <label class="full">Résumé de la réunion *<textarea name="summary" style="min-height:120px" placeholder="Ce qui a été dit, besoins du client, budget, objections…">${esc(v.summary || "")}</textarea></label>
        <label class="full">Suite à donner<input name="next_step" value="${esc(v.next_step || "")}" placeholder="ex. envoyer un devis, rappeler après validation du budget…"></label>
        <label>Date de relance<input name="follow_up_date" type="date" value="${esc(v.follow_up_date || "")}"></label>
        <label class="inline" style="align-self:end"><input type="checkbox" name="plan_next" checked> Ajouter la relance au planning</label>
      </div><div class="form-error" style="margin-top:12px"></div>`,
    buttons: [{ label: "Annuler" }, { label: "Enregistrer le compte rendu", cls: "primary", action: async (el) => {
      if (!result) throw new Error("Choisissez le résultat : bon, promesse sans engagement ou mauvais");
      const summary = $("[name=summary]", el).value.trim();
      if (summary.length < 3) throw new Error("Le résumé de la réunion est obligatoire");
      const follow = $("[name=follow_up_date]", el).value || null;
      await api("POST", `/api/prospection/visits/${v.id}/report`, { result, summary, next_step: $("[name=next_step]", el).value.trim(), follow_up_date: follow });
      if (follow && $("[name=plan_next]", el).checked && follow !== v.follow_up_date) {
        await api("POST", "/api/prospection/visits", { user_id: v.user_id, client_id: v.client_id, prospect_name: v.prospect_name, contact_name: v.contact_name, phone: v.phone,
          visit_date: follow, location: v.location, objective: `Relance : ${$("[name=next_step]", el).value.trim() || v.objective || ""}`.trim() });
      }
      toast(`Compte rendu enregistré : ${RESULT_LABEL[result]}`, "ok");
    } }],
  });
  $$("[data-r]", m.el).forEach((b) => b.onclick = () => { result = b.dataset.r; $$("[data-r]", m.el).forEach((x) => x.classList.toggle("on", x === b)); });
}

// ====================================================================== Administration
async function viewUsers(view) {
  const users = await GET("/api/users");
  view.innerHTML = `<div class="page-head"><h1>Utilisateurs & droits</h1><div class="spacer"></div><button class="btn primary" id="new-user">+ Nouvel utilisateur</button></div>
    <div class="panel table-wrap"><table><thead><tr><th>Identifiant</th><th>Nom</th><th>Rôle</th><th>État</th><th>Dernière connexion</th><th></th></tr></thead><tbody>
    ${users.map((u) => `<tr><td class="num">${esc(u.username)}</td><td>${salesPill(u.full_name || u.username, u.color)}</td><td><span class="badge">${esc(S.meta.roles[u.role])}</span></td>
      <td>${u.active ? `<span class="badge ok">Actif</span>` : `<span class="badge none">Désactivé</span>`} ${u.must_change_password ? `<span class="badge warning">Mot de passe à changer</span>` : ""}</td>
      <td class="small">${fmtDateTime(u.last_login)}</td><td class="actions"><button class="btn small" data-edit="${u.id}">Modifier</button></td></tr>`).join("")}</tbody></table></div>
    <div class="panel"><div class="panel-body small muted">
      <b>Administrateur</b> : accès total. <b>Commercial / Régie</b> : clients, campagnes, spots, planning. <b>Production</b> : fiches de production et avancement.
      <b>Lecture seule / Direction</b> : consultation. Les droits sont contrôlés par le serveur à chaque action.</div></div>`;
  const form = (u = null) => {
    const fields = [
      { name: "username", label: "Identifiant *", required: true }, { name: "full_name", label: "Nom complet" },
      { name: "role", label: "Rôle *", type: "select", options: Object.entries(S.meta.roles) },
      { name: "password", label: u ? "Nouveau mot de passe (laisser vide pour ne pas changer)" : "Mot de passe initial * (6 car. min.)", type: "password", nullable: true },
      { name: "color", label: "Couleur (planning de prospection)", type: "color" },
      { name: "active", label: "Compte actif", type: "checkbox", full: true },
    ];
    formModal({ title: u ? `Modifier ${u.username}` : "Nouvel utilisateur", fields, values: u ? { ...u, active: !!u.active } : { role: "commercial", active: true },
      onSubmit: async (d) => { if (!d.password) d.password = null; if (!u && d.color === "#000000") d.color = null; await api(u ? "PUT" : "POST", u ? `/api/users/${u.id}` : "/api/users", d); } });
  };
  $("#new-user").onclick = () => form();
  $$("[data-edit]", view).forEach((b) => b.onclick = () => form(users.find((u) => u.id === Number(b.dataset.edit))));
}

async function viewSlots(view) {
  const slots = await ref("slots", true);
  view.innerHTML = `<div class="page-head"><h1>Créneaux & écrans publicitaires</h1><div class="spacer"></div><button class="btn primary" id="new-slot">+ Nouveau créneau</button></div>
    <div class="panel table-wrap"><table><thead><tr><th>Support</th><th>Position</th><th>Nom</th><th>Horaire</th><th>Capacité</th><th>Ordre</th><th>État</th><th></th></tr></thead><tbody>
    ${slots.map((s) => `<tr><td>${mediaBadge(s.media)}</td><td>${esc(CAT_LABEL[s.category])}</td><td class="title">${esc(s.name)}</td>
      <td class="num">${s.start_time ? `${s.start_time} – ${s.end_time}` : "—"}</td><td class="num">${s.capacity_sec} s</td><td class="num">${s.sort_order}</td>
      <td>${s.active ? `<span class="badge ok">Actif</span>` : `<span class="badge none">Inactif</span>`}</td>
      <td class="actions"><button class="btn small" data-edit="${s.id}">Modifier</button><button class="btn small danger" data-del="${s.id}">✕</button></td></tr>`).join("")}</tbody></table></div>
    <div class="panel"><div class="panel-body small muted">La <b>capacité</b> est la durée publicitaire maximale de l'écran par jour (en secondes). Le planning signale tout dépassement.</div></div>`;
  const form = (s = null) => {
    const fields = [
      { name: "media", label: "Support *", type: "select", options: [["TV", "Télévision"], ["RADIO", "Radio"]] },
      { name: "category", label: "Position *", type: "select", options: Object.entries(CAT_LABEL) },
      { name: "name", label: "Nom *", required: true, full: true },
      { name: "start_time", label: "Heure de début", type: "time" }, { name: "end_time", label: "Heure de fin", type: "time" },
      { name: "capacity_sec", label: "Capacité (secondes / jour)", type: "number", min: 0 }, { name: "sort_order", label: "Ordre d'affichage", type: "number" },
      { name: "active", label: "Créneau actif", type: "checkbox", full: true },
    ];
    formModal({ title: s ? `Modifier ${s.name}` : "Nouveau créneau", fields, values: s ? { ...s, active: !!s.active } : { media: "TV", category: "AVANT_JT", capacity_sec: 180, sort_order: 100, active: true },
      onMount: (el) => { const m = $("[name=media]", el), c = $("[name=category]", el); m.onchange = () => { c.value = m.value === "RADIO" ? "RADIO" : "AVANT_JT"; }; },
      onSubmit: async (d) => { await api(s ? "PUT" : "POST", s ? `/api/slots/${s.id}` : "/api/slots", d); } });
  };
  $("#new-slot").onclick = () => form();
  $$("[data-edit]", view).forEach((b) => b.onclick = () => form(slots.find((s) => s.id === Number(b.dataset.edit))));
  $$("[data-del]", view).forEach((b) => b.onclick = async () => {
    if (!(await confirmBox("Supprimer ce créneau ?", "Supprimer"))) return;
    try { await api("DELETE", `/api/slots/${b.dataset.del}`); toast("Créneau supprimé", "ok"); } catch (e) { toast(e.message, "error"); }
  });
}

async function viewSettings(view) {
  const [st, backups] = await Promise.all([GET("/api/settings"), GET("/api/backups")]);
  const fields = [
    { name: "station_name", label: "Nom de la station / du média", required: true, full: true },
    { name: "alert_days_warning", label: "Alerte de fin de diffusion (jours)", type: "number", min: 1 },
    { name: "alert_days_critical", label: "Alerte critique (jours)", type: "number", min: 0 },
    { name: "production_alert_days", label: "Alerte échéance de production (jours)", type: "number", min: 0 },
  ];
  view.innerHTML = `<div class="page-head"><h1>Paramètres & sauvegardes</h1></div>
    <div class="dash-grid">
      <div class="panel"><div class="panel-head"><h2>Paramètres généraux</h2></div><div class="panel-body" id="set-form">${fieldsHTML(fields, st)}
        <div style="margin-top:12px"><button class="btn primary" id="save-set">Enregistrer</button></div></div></div>
      <div class="panel"><div class="panel-head"><h2>Sauvegardes de la base</h2><div class="spacer"></div><button class="btn" id="do-backup">Sauvegarder maintenant</button></div>
        <div class="panel-body small muted">Une sauvegarde automatique est faite chaque jour au démarrage du serveur (14 conservées), dans le dossier <span class="num">data/backups</span>.</div>
        <div class="table-wrap"><table><tbody>${backups.map((b) => `<tr><td class="num small">${esc(b.name)}</td><td class="num small">${(b.size / 1024).toFixed(0)} Ko</td>
          <td class="actions"><a class="btn small" href="/api/backups/${encodeURIComponent(b.name)}?token=${encodeURIComponent(S.token)}" download>Télécharger</a></td></tr>`).join("") || `<tr><td class="empty">Aucune sauvegarde</td></tr>`}</tbody></table></div></div>
    </div>`;
  $("#save-set").onclick = async () => {
    try { await api("PUT", "/api/settings", readForm($("#set-form"), fields)); toast("Paramètres enregistrés", "ok"); S.meta = await GET("/api/meta"); $("#station-name").textContent = S.meta.station_name; }
    catch (e) { $("#set-form .form-error").textContent = e.message; }
  };
  $("#do-backup").onclick = async () => { try { const b = await api("POST", "/api/backups"); toast(`Sauvegarde créée : ${b.name}`, "ok"); render(); } catch (e) { toast(e.message, "error"); } };
}

async function viewAudit(view) {
  const log = await GET("/api/audit?limit=500");
  view.innerHTML = `<div class="page-head"><h1>Journal d'activité</h1><div class="spacer"></div><input type="search" id="a-q" placeholder="Filtrer…"></div>
    <div class="panel table-wrap" id="a-table"></div>`;
  const draw = (q = "") => {
    const items = log.filter((a) => !q || [a.username, a.action, a.entity, a.details].join(" ").toLowerCase().includes(q.toLowerCase()));
    $("#a-table").innerHTML = `<table><thead><tr><th>Date</th><th>Utilisateur</th><th>Action</th><th>Élément</th><th>Détail</th></tr></thead><tbody>
      ${items.map((a) => `<tr><td class="num small">${fmtDateTime(a.created_at)}</td><td>${esc(a.username)}</td><td><span class="badge">${esc(a.action)}</span></td>
        <td>${esc(a.entity)}${a.entity_id ? ` #${a.entity_id}` : ""}</td><td class="small">${esc(a.details)}</td></tr>`).join("")}</tbody></table>`;
  };
  draw();
  $("#a-q").oninput = debounce((e) => draw(e.target.value), 120);
}

// ====================================================================== Démarrage
document.addEventListener("DOMContentLoaded", () => {
  setupSearch();
  // Échap ferme la fenêtre ouverte au premier plan, où que soit le curseur
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    document.body.classList.remove("menu-open");
    const top = $("#modal-root").lastElementChild;
    if (top) { e.preventDefault(); $("[data-close]", top).click(); }
  });
  // Menu latéral sur téléphone / tablette
  $("#menu-btn").onclick = (e) => { e.stopPropagation(); document.body.classList.toggle("menu-open"); };
  $("#menu-overlay").onclick = () => document.body.classList.remove("menu-open");
  $("#fab-mail").onclick = () => mailForm();
  $("#user-btn").onclick = (e) => { e.stopPropagation(); $("#user-dropdown").classList.toggle("hidden"); };
  document.addEventListener("click", () => $("#user-dropdown").classList.add("hidden"));
  $("#user-dropdown").onclick = (e) => {
    const a = e.target.closest("button")?.dataset.action;
    if (a === "logout") logout(); else if (a === "password") passwordModal();
  };
  boot();
});
