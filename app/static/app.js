/* STC 3.0 — interface web (JavaScript natif, aucune dépendance externe) */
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
/** Droits : l'administrateur coche pour chaque personne ce qu'elle peut faire (contrôlé aussi par le serveur). */
const can = {
  admin: () => S.user?.role === "admin",
  perm: (p) => !!S.user?.perms?.includes(p),
  clients: () => can.perm("clients"),
  productions: () => can.perm("productions"),
  diffusion: () => can.perm("diffusion"),
  prospection: () => can.perm("prospection"),
  courrier: () => can.perm("courrier"),
  events: () => can.perm("evenements"),
};
const STAGES = ["BRIEF", "TOURNAGE", "MONTAGE", "VALIDATION", "PRET"];
const STAGE_SHORT = { BRIEF: "Brief", TOURNAGE: "Tournage", MONTAGE: "Montage", VALIDATION: "Valid. client", PRET: "Prêt antenne" };
const STAGE_LABEL = { BRIEF: "Brief validé", TOURNAGE: "Tournage / Enregistrement", MONTAGE: "Montage / Mixage", VALIDATION: "Validation client", PRET: "Prêt antenne" };
const DIFF_LABEL = { NON_PROGRAMMEE: "Non programmée", EN_PRODUCTION: "Programmée, pas prête", PROGRAMMEE: "Programmée", A_L_ANTENNE: "À l'antenne", TERMINEE: "Diffusion terminée" };
const DIFF_CLS = { NON_PROGRAMMEE: "none", EN_PRODUCTION: "EN_PRODUCTION", PROGRAMMEE: "VALIDE", A_L_ANTENNE: "EN_COURS live", TERMINEE: "TERMINE" };
const DAYS = ["L", "M", "M", "J", "V", "S", "D"];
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
/** Écran de téléphone : les vues adaptent leur contenu (pas de barre de défilement horizontale). */
const MOBILE_MQ = matchMedia("(max-width: 860px)");
const isMobile = () => MOBILE_MQ.matches;
function fmtTotal(sec) {
  sec = Math.round(sec || 0);
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s2 = sec % 60;
  return [h ? `${h} h` : "", m ? `${m} min` : "", s2 || (!h && !m) ? `${s2} s` : ""].filter(Boolean).join(" ");
}
function fmtDateShort(s) { return s ? fmtDate(s).replace(/\/(\d{2})(\d{2})$/, "/$2") : "—"; }
function fmtDur(sec) { return sec >= 60 ? `${Math.floor(sec / 60)} min ${sec % 60 ? (sec % 60) + " s" : ""}`.trim() : `${sec} s`; }
// Listes de référence modifiables par l'administrateur (supports, catégories d'écran, formats, langues, postes)
function R(kind) { return S.meta?.ref?.[kind] || []; }
function refItem(kind, code) { return R(kind).find((x) => x.code === code); }
function supName(code) { return refItem("supports", code)?.name || code || "—"; }
function catName(code) { return refItem("slot_categories", code)?.name || code; }
function activeSupports() { return R("supports").filter((x) => x.active); }
function langs() { return R("voice_langs").filter((x) => x.active).map((x) => [x.code, x.name]); }
function mediaBadge(m) {
  const sp = refItem("supports", m);
  const label = sp ? (sp.name.length <= 7 ? sp.name : sp.code) : (m || "?");
  return `<span class="badge sup" style="--sc:${esc(sp?.color || "#64748b")}" title="${esc(sp?.name || m)}">${esc(label)}</span>`;
}
/** Répétition de la diffusion : « Chaque mois, du 15 au 20 », « Pendant « Ramadan » » (+ prochain passage). */
function recurInfo(p, withNext = true) {
  const r = p.recur;
  if (!r) return "";
  const pause = withNext && p.diffusion_status === "A_L_ANTENNE" && !r.today;
  return `<span class="recur" title="Diffusion répétée">↻ ${esc(r.label)}</span>${pause ? `<span class="badge none">${r.next ? `prochain passage le ${fmtDate(r.next)}` : "plus de passage prévu"}</span>` : ""}`;
}
function diffBadge(st) { return `<span class="badge ${DIFF_CLS[st] || ""}">${esc(DIFF_LABEL[st] || st)}</span>`; }
function supportSeg(id, cur, all = "Tous") {
  return `<div class="seg" id="${id}">${[["", all], ...activeSupports().map((x) => [x.code, x.name])].map(([v, l]) => `<button data-v="${esc(v)}" class="${cur === v ? "on" : ""}">${esc(l)}</button>`).join("")}</div>`;
}
function expiryBadge(e) {
  if (e.cycle) {  // vidéo qui revient : jours restants dans la fenêtre du mois en cours
    const tip = `${e.cycle_total ? `${e.cycle_done}/${e.cycle_total} jour(s) déjà passés ce mois. ` : ""}Fin de la diffusion : ${e.real?.label || ""}`;
    return `<span class="badge ${e.level} cycle" title="${esc(tip)}">↻ ${esc(e.label)}</span>`;
  }
  return `<span class="badge ${e.level}">${esc(e.label)}</span>`;
}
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
  document.title = `STC 3.0 — ${S.meta.station_name}`;
  $("#user-btn").innerHTML = `${esc(S.user.full_name || S.user.username)} <span class="badge">${esc(S.user.job_title || S.meta.roles[S.user.role] || S.user.role)}</span> ▾`;
  const now = new Date();
  $("#today").textContent = `${["Dimanche", "Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi"][now.getDay()]} ${now.getDate()} ${MONTHS[now.getMonth()]} ${now.getFullYear()}`;
  buildNav();
  refreshMailBadge();
  $("#fab-mail").classList.toggle("hidden", !can.courrier());
  connectWS();
  if (!location.hash) location.hash = "#/tableau-de-bord";
  render();
  if (S.user.must_change_password) passwordModal(true);
  eventsReminder();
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
    if (msg.type === "chat") { if (typeof onChatEvent === "function") onChatEvent(msg); return; }
    if (msg.type === "presence") {
      $("#online").innerHTML = `<b>${msg.online.length}</b> connecté(s) : ${msg.online.map(esc).join(", ")}`;
    } else if (msg.type === "change") {
      invalidate();
      const me = S.user?.full_name || S.user?.username;
      if (msg.assigned_to === S.user?.id && msg.by !== me) toast(`📬 Le courrier ${msg.reference} vous est confié : ${msg.subject}`, "ok");
      else if (msg.by && msg.by !== me) toast(`Mise à jour par ${msg.by}`);
      if (msg.entity === "mails") refreshMailBadge();
      if (msg.entity === "reference" || msg.entity === "settings" || msg.entity === "users") { reloadMeta().then(liveRefresh); return; }
      if (msg.entity === "events") refreshEventsBadge();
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
async function reloadMeta() { S.meta = await GET("/api/meta"); }
const liveRefresh = debounce(() => { if ($("#modal-root").children.length) S.pendingRefresh = true; else render(true); }, 250);

// ====================================================================== Navigation
const ROUTES = [
  { path: "tableau-de-bord", label: "Tableau de bord", ico: "◉", view: viewDashboard },
  { path: "planning", label: "Planning de diffusion", ico: "▦", view: viewPlanning },
  { path: "productions", label: "Productions & diffusion", ico: "▶", view: viewProductions },
  { path: "evenements", label: "Événements annuels", ico: "★", view: viewEvents },
  { path: "courrier", label: "Courrier arrivé", ico: "✉", view: viewCourrier },
  { sep: "Commercial" },
  { path: "clients", label: "Clients", ico: "☰", view: viewClients },
  { path: "campagnes", label: "Campagnes", ico: "◆", view: viewCampaigns },
  { path: "prospection", label: "Planning de prospection", ico: "◎", view: viewProspection },
  { sep: "Administration", admin: true },
  { path: "utilisateurs", label: "Utilisateurs & droits", ico: "⚿", view: viewUsers, admin: true },
  { path: "listes", label: "Listes de référence", ico: "☷", view: viewReference, admin: true },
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
MOBILE_MQ.addEventListener("change", () => { if (S.user) render(true); });

/** Téléphone : chaque ligne de tableau devient une fiche (libellé de colonne au-dessus de chaque valeur),
 * pour ne jamais avoir de barre de défilement horizontale. Les grilles de planning ont leur propre affichage. */
function cardTables(root = document) {
  $$("table:not([data-rt]):not(.plan):not(.month-cal):not(.no-cards)", root).forEach((t) => {
    t.dataset.rt = "1";
    const hr = t.tHead?.rows[t.tHead.rows.length - 1];
    if (!hr) { t.classList.add("rt", "nohead"); return; }
    const labels = [], hide = [];
    for (const th of hr.cells) for (let k = 0; k < (th.colSpan || 1); k++) { labels.push(th.textContent.trim()); hide.push(th.classList.contains("m-hide")); }
    t.classList.add("rt");
    for (const body of t.tBodies) for (const tr of body.rows) {
      let i = 0;
      for (const td of tr.cells) {
        if (td.colSpan === 1 && labels[i] && !td.dataset.label) td.dataset.label = labels[i];
        if (td.colSpan === 1 && hide[i]) td.classList.add("m-hide"); // colonne secondaire masquée sur téléphone
        i += td.colSpan || 1;
      }
    }
  });
}
{
  let pending = false;
  new MutationObserver(() => { if (pending) return; pending = true; requestAnimationFrame(() => { pending = false; cardTables(); }); })
    .observe(document.body, { childList: true, subtree: true });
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
    ({ client: () => go(`#/clients/${id}`), production: () => openProduction(id),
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
  const bySup = k.on_air_by_support.map((x) => `${x.count} ${esc(x.name)}`).join(" · ") || "aucune";
  view.innerHTML = `
    <div class="page-head"><h1>Tableau de bord</h1><div class="spacer"></div>
      ${can.productions() ? `<button class="btn primary" id="new-prod">+ Nouvelle production</button>` : ""}
    </div>
    <div class="kpis">
      <div class="kpi live" data-go="#/productions"><div class="label">Productions à l'antenne</div><div class="value">${k.on_air}</div><div class="hint">${bySup}</div></div>
      <div class="kpi ${k.expiring_7 ? "warn" : ""}" data-urg="soon"><div class="label">Sortent d'antenne ≤ 7 j</div><div class="value">${k.expiring_7}</div><div class="hint">à renouveler</div></div>
      <div class="kpi" data-go="#/productions"><div class="label">Productions en cours</div><div class="value">${k.productions_open}</div><div class="hint">${k.upcoming} diffusion(s) à venir</div></div>
      <div class="kpi ${k.productions_late ? "alert" : ""}" data-go="#/productions"><div class="label">Productions en retard</div><div class="value">${k.productions_late}</div><div class="hint">échéance dépassée</div></div>
      <div class="kpi ${k.issues ? "alert" : ""}" data-go="#/planning"><div class="label">Alertes de programmation</div><div class="value">${k.issues}</div><div class="hint">incohérences / écrans saturés</div></div>
      <div class="kpi ${msum.late ? "alert" : msum.open ? "warn" : ""}" data-go="#/courrier"><div class="label">Courrier à traiter</div><div class="value">${msum.open}</div><div class="hint">${msum.mine} pour moi · ${msum.late} en retard</div></div>
    </div>
    <div class="dash-grid">
      <div>
        <div class="panel">
          <div class="panel-head"><h2>À l'antenne en ce moment</h2><div class="spacer"></div>
            ${supportSeg("f-media", f.media)}
            <select id="f-client"><option value="">Tous les clients</option>${clients.map(([id, n]) => `<option value="${id}" ${String(f.client) === String(id) ? "selected" : ""}>${esc(n)}</option>`).join("")}</select>
            <select id="f-urg">${[["", "Toutes échéances"], ["soon", "Sortie ≤ 7 jours"], ["crit", "Sortie ≤ 3 jours / aujourd'hui"]].map(([v, l]) => `<option value="${v}" ${f.urgency === v ? "selected" : ""}>${l}</option>`).join("")}</select>
          </div>
          <div class="table-wrap" id="onair"></div>
        </div>
        ${d.recently_ended.length ? `<div class="panel"><div class="panel-head"><h2>Sorties d'antenne (7 derniers jours)</h2><span class="muted small">à relancer commercialement</span></div>
          <div class="table-wrap"><table><tbody>${d.recently_ended.map((s) => `<tr class="click row-expired" data-prod="${s.id}">
            <td>${mediaBadge(s.media)}</td><td><div class="title">${esc(s.title)}</div><div class="sub">${esc(s.client_name)}${s.campaign_name ? " · " + esc(s.campaign_name) : ""}</div></td>
            <td class="end-date">${fmtDate(s.end_date)}</td><td>${expiryBadge(s.expiry)}</td></tr>`).join("")}</tbody></table></div></div>` : ""}
        ${d.upcoming.length ? `<div class="panel"><div class="panel-head"><h2>Prochaines entrées à l'antenne</h2></div>
          <div class="table-wrap"><table><tbody>${d.upcoming.map((s) => `<tr class="click" data-prod="${s.id}">
            <td>${mediaBadge(s.media)}</td><td><div class="title">${esc(s.title)}</div><div class="sub">${esc(s.client_name)}</div></td>
            <td>${s.recur?.next && s.start_date <= d.today ? `Prochain passage <b>${fmtDate(s.recur.next)}</b><div class="sub">${recurInfo(s, false)}</div>` : `Début <b>${fmtDate(s.start_date)}</b>${s.recur ? `<div class="sub">${recurInfo(s, false)}</div>` : ""}`}</td>
            <td>${s.recur?.next && s.start_date <= d.today ? `<span class="badge none">En pause</span>` : diffBadge(s.diffusion_status)}</td></tr>`).join("")}</tbody></table></div></div>` : ""}
      </div>
      <div>
        <div class="panel">
          <div class="panel-head"><h2>Traitement des derniers courriers</h2><div class="spacer"></div>
            ${can.courrier() ? `<button class="btn small" id="dash-mail">＋ Courrier</button>` : ""}<a href="#/courrier" class="small">Tout voir →</a></div>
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
            ...d.issues.map((i) => `<div class="issue click" data-prod="${i.production_id}"><span class="badge ${i.level}">${i.level === "error" ? "Erreur" : "Attention"}</span><span><a>${esc(i.title)}</a> <span class="muted">(${esc(i.client_name)})</span><br><span class="small">${esc(i.msg)}</span></span></div>`),
          ].join("") : `<div class="empty">✓ Aucune incohérence détectée</div>`}
        </div>
      </div>
    </div>
    ${eventsPanel(d.events)}`;

  const drawOnAir = () => {
    let list = d.on_air.filter((s) => (!f.media || s.media === f.media) && (!f.client || String(s.client_id) === String(f.client)));
    if (f.urgency === "soon") list = list.filter((s) => !s.expiry.cycle && ["today", "critical", "warning"].includes(s.expiry.level));
    if (f.urgency === "crit") list = list.filter((s) => !s.expiry.cycle && ["today", "critical"].includes(s.expiry.level));
    $("#onair").innerHTML = list.length ? `<table><thead><tr><th>Support</th><th>Production</th><th>Écrans</th><th>Début</th><th>Sortie d'antenne</th><th>Échéance</th></tr></thead><tbody>
      ${list.map((s) => `<tr class="click" data-prod="${s.id}">
        <td>${mediaBadge(s.media)}</td>
        <td><div class="title">${esc(s.title)}</div><div class="sub">${esc(s.client_name)}${s.reference ? " · " + esc(s.reference) : ""} · ${s.duration_sec}s</div>${s.recur ? `<div class="sub">${recurInfo(s)}</div>` : ""}</td>
        <td class="small">${s.placements.map((p) => esc(p.slot_name) + (p.passages_per_day > 1 ? ` ×${p.passages_per_day}` : "")).join("<br>") || "—"}</td>
        <td class="num">${fmtDate(s.start_date)}</td>
        <td class="end-date">${fmtDate(s.end_date)}</td>
        <td>${expiryBadge(s.expiry)}</td></tr>`).join("")}</tbody></table>` : `<div class="empty">Aucune production à l'antenne ne correspond aux filtres</div>`;
    bindRows(view);
  };
  drawOnAir();
  $$("#f-media button").forEach((b) => b.onclick = () => { f.media = b.dataset.v; $$("#f-media button").forEach((x) => x.classList.toggle("on", x === b)); drawOnAir(); });
  $("#f-client").onchange = (e) => { f.client = e.target.value; drawOnAir(); };
  $("#f-urg").onchange = (e) => { f.urgency = e.target.value; drawOnAir(); };
  $$("[data-go]", view).forEach((el) => el.onclick = () => go(el.dataset.go));
  $$("[data-go-ev]", view).forEach((el) => el.onclick = () => go("#/evenements"));
  $$("[data-urg]", view).forEach((el) => el.onclick = () => { f.urgency = "soon"; $("#f-urg").value = "soon"; drawOnAir(); });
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
    <div class="meta">${esc(p.client_name)} · ${esc(p.format || "format ?")} · Resp. ${esc(p.responsible || "—")} · Échéance <b>${fmtDate(p.deadline)}</b>
      ${p.start_date ? ` · ${diffBadge(p.diffusion_status)} dès le ${fmtDate(p.start_date)}` : ""}</div>
    ${stepper(p)}${voChips(p)}</div>`;
}

/** Pastilles des voix off : grise = non prévue, orange = prévue non enregistrée, verte = enregistrée */
function voChips(p, force = false) {
  const vo = p.voiceovers || [];
  if (!force && !vo.some((v) => v.required)) return "";
  return `<div class="vo-chips" title="Voix off">${vo.map((v) => `<span class="vo ${v.recorded ? "rec" : v.required ? "req" : ""}" title="${esc(v.label)} : ${v.recorded ? "enregistrée" : v.required ? "à enregistrer" : "non prévue"}">${v.recorded ? "✓ " : ""}${v.lang}</span>`).join("")}</div>`;
}

function bindRows(root) {
  $$("[data-prod]", root).forEach((el) => el.onclick = (e) => {
    if (e.target.closest("[data-move]")) return;
    e.stopPropagation();
    if (el.dataset.prod === "0") return toast("Cette diffusion est antérieure à la v1.4 et sa fiche n'existe plus : il ne reste que l'historique.", "error");
    openProduction(Number(el.dataset.prod)).catch((err) => toast(el.dataset.hist ? "Cette production a été supprimée depuis : il ne reste que son historique de diffusion." : err.message, "error"));
  });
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

  const mob = isMobile();
  const compact = month || (mob && P.view === "week"); // sur téléphone, la semaine affiche des compteurs
  const supCodes = [...R("supports").map((x) => x.code), ...data.slots.map((x) => x.media)].filter((c, i, a) => a.indexOf(c) === i);
  const groups = supCodes.map((m) => [supName(m), data.slots.filter((s) => s.media === m)]).filter(([, l]) => l.length);
  const evs = data.events || {};
  const head = data.days.map((d) => {
    const dt = parseISO(d), we = dt.getDay() === 0 || dt.getDay() === 6;
    const ev = evs[d] || [];
    const tip = [hist.has(d) ? "Jour passé : historique figé de la programmation" : "", data.hijri?.[d] ? `Calendrier hégirien : ${data.hijri[d]}` : "",
      ...ev.map((e) => `★ ${e.name}${e.days > 1 ? ` (jour ${e.day}/${e.days})` : ""}`)].filter(Boolean).join("\n");
    const marks = ev.length ? (month ? `<div class="ev-dots">${ev.map((e) => `<i style="--ec:${esc(e.color)}"></i>`).join("")}</div>`
      : ev.map((e) => `<div class="ev-mark" style="--ec:${esc(e.color)}">${e.first || data.days[0] === d ? esc(e.name) : "…"}${e.days > 1 ? ` <span>${e.day}/${e.days}</span>` : ""}</div>`).join("")) : "";
    return `<th class="${we ? "weekend" : ""} ${d === today ? "is-today" : ""} ${hist.has(d) ? "past" : ""} ${ev.length ? "has-ev" : ""}" title="${esc(tip)}">${compact ? `${dt.getDate()}<br><span class="small">${DAYS[(dt.getDay() + 6) % 7]}</span>` : `${weekday(d)}<br>${fmtDate(d).slice(0, 5)}`}${compact && !month && ev.length ? `<div class="ev-dots">${ev.map((e) => `<i style="--ec:${esc(e.color)}"></i>`).join("")}</div>` : marks}</th>`;
  }).join("");
  const body = groups.map(([label, slots]) => `<tr class="group"><td colspan="${data.days.length + 1}">${label}</td></tr>` + slots.map((s) => `<tr>
    <td class="slot-col"><div class="slot-name">${esc(s.name)}${s.history_only ? ` <span class="badge none" title="Écran désactivé ou modifié depuis : affiché pour l'historique">historique</span>` : ""}</div><div class="slot-meta">${esc(catName(s.category))}${s.start_time ? ` · ${s.start_time}–${s.end_time}` : ""} · ${s.capacity_sec}s</div></td>
    ${data.days.map((d) => {
      const c = cells.get(`${d}|${s.id}`); const dt = parseISO(d); const we = dt.getDay() === 0 || dt.getDay() === 6;
      const cls = `cell ${c?.overload ? "overload" : ""} ${we ? "weekend" : ""} ${d === today ? "is-today" : ""} ${hist.has(d) ? "hist" : ""}`;
      if (!c) return `<td class="${cls}"></td>`;
      const tip = c.items.map((i) => `${i.title} (${i.client_name}) ×${i.passages}`).join("\n");
      if (compact) {
        const err = c.items.some((i) => i.has_error);
        return `<td class="${cls}"><span class="mcount ${c.overload ? "over" : err ? "err" : ""}" title="${esc(tip)}\n${c.used_sec}s / ${c.capacity_sec}s" data-cell="${d}|${s.id}">${c.items.length}</span></td>`;
      }
      return `<td class="${cls}">${c.items.map((i) => `<span class="chip ${DIFF_CLS[i.status] || ""} ${i.has_error ? "err" : ""} ${i.history ? "hist" : ""}" data-prod="${i.production_id}" ${i.history ? 'data-hist="1"' : ""} title="${i.history ? "Historique — " : ""}${esc(i.title)} — ${esc(i.client_name)} — ${i.duration_sec}s × ${i.passages}${i.history ? "" : " — " + esc(DIFF_LABEL[i.status] || "")}">${i.recur ? `<span class="x" title="Diffusion répétée">↻</span> ` : ""}${esc(i.title)} <span class="x">×${i.passages}</span></span>`).join("")}
        <div class="fill ${c.overload ? "over" : ""}">${c.used_sec}/${c.capacity_sec}s</div></td>`;
    }).join("")}</tr>`).join("")).join("");

  view.innerHTML = `
    <div class="page-head"><h1>Planning prévisionnel de diffusion</h1><div class="spacer"></div>
      ${can.admin() && hasPast ? `<button class="btn no-print" id="p-rebuild" title="Recalcule les jours passés de la période à partir des productions actuelles (correction d'une erreur de saisie)">↻ Recalculer l'historique</button>` : ""}
      ${can.events() ? `<button class="btn no-print" id="p-events">★ Événements</button>` : ""}
      <button class="btn no-print" id="p-print">🖨 Imprimer</button>
      ${can.diffusion() ? `<button class="btn primary" id="new-diff">+ Programmer une production</button>` : ""}</div>
    ${printHead("Planning prévisionnel de diffusion", `${title}${P.media ? " · " + supName(P.media) : ""}${P.client ? " · " + (clients.find((c) => String(c.id) === String(P.client))?.name || "") : ""}`)}
    <div class="toolbar">
      <div class="seg" id="p-view">${[["day", "Jour"], ["week", "Semaine"], ["month", "Mois"]].map(([v, l]) => `<button data-v="${v}" class="${P.view === v ? "on" : ""}">${l}</button>`).join("")}</div>
      <button class="btn" id="p-prev">◀</button><button class="btn" id="p-today">Aujourd'hui</button><button class="btn" id="p-next">▶</button>
      <input type="date" id="p-date" value="${iso(start)}">
      <b style="font-size:15px">${esc(title)}</b>
      <div class="spacer"></div>
      ${supportSeg("p-media", P.media, "Tous supports")}
      <select id="p-client"><option value="">Tous les clients</option>${clients.map((c) => `<option value="${c.id}" ${String(P.client) === String(c.id) ? "selected" : ""}>${esc(c.name)}</option>`).join("")}</select>
    </div>
    <div class="panel plan-panel ${P.view === "day" ? "print-hide" : ""}">
      ${mob && month ? planMonthCalendar(data, start, today) : `<div class="plan-wrap"><table class="plan ${compact ? "month" : ""} ${mob ? "mob" : ""}"><thead><tr><th class="slot-col">${mob ? "Écran" : "Créneau / écran"}</th>${head}</tr></thead>
      <tbody>${body || `<tr><td colspan="${data.days.length + 1}" class="empty">Aucun créneau actif</td></tr>`}</tbody></table></div>`}
      <div class="panel-body legend">
        <span style="--c:var(--ok)">À l'antenne (prête)</span><span style="--c:var(--warn)">Prête, pas encore démarrée</span>
        <span style="--c:var(--accent)">Programmée mais pas encore prête</span><span style="--c:var(--bad)">Incohérence / écran saturé</span>
        <span style="--c:#94a3b8">Jour passé : historique figé</span><span style="--c:#0d9488">★ Événement annuel</span>
        <span class="muted">${compact ? "Chiffres : nombre de vidéos programmées sur l'écran ce jour-là (touchez pour voir le jour)." : "Chiffres : secondes programmées / capacité de l'écran."} Les jours passés restent tels qu'ils étaient programmés, même si une production est ensuite modifiée, archivée ou supprimée.</span>
      </div>
    </div>
    ${P.view === "day" ? dayRecap(data, iso(start)) : ""}
    ${planEventsBanner(data)}
    <div class="panel ${P.view === "day" ? "print-hide" : ""}"><div class="panel-head"><h2>Contrôles sur la période</h2><span class="muted small">${data.overloads.length} écran(s) saturé(s) · ${data.issues.length} alerte(s) de programmation</span></div>
      ${data.overloads.length || data.issues.length ? [
        ...data.overloads.map((o) => `<div class="issue"><span class="badge error">Écran saturé</span><span>${esc(data.slots.find((s) => s.id === o.slot_id)?.name)} — ${weekday(o.date)} ${fmtDate(o.date)} : <b class="num">${o.used_sec}s</b> programmées pour ${o.capacity_sec}s disponibles</span></div>`),
        ...data.issues.map((i) => `<div class="issue" data-prod="${i.production_id}" style="cursor:pointer"><span class="badge ${i.level}">${i.level === "error" ? "Erreur" : "Attention"}</span><span><a>${esc(i.title)}</a> <span class="muted">(${esc(i.client_name)})</span> — ${esc(i.msg)}</span></div>`),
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
    if (!(await confirmBox(`Recalculer l'historique du ${fmtDate(iso(start))} au ${fmtDate(to)} à partir des productions telles qu'elles sont aujourd'hui ? L'historique figé de ces jours sera remplacé (à n'utiliser que pour corriger une erreur de saisie).`, "Recalculer", "primary"))) return;
    try { const r = await api("POST", `/api/planning/history/rebuild?start=${iso(start)}&end=${to}`); toast(`Historique recalculé (${r.days} jour(s))`, "ok"); render(); } catch (e) { toast(e.message, "error"); }
  });
  $("#p-date").onchange = (e) => { if (e.target.value) { P.start = e.target.value; render(); } };
  $("#new-diff") && ($("#new-diff").onclick = () => pickForDiffusion());
  $("#p-events") && ($("#p-events").onclick = () => go("#/evenements"));
  $$("[data-cell]", view).forEach((el) => el.onclick = () => { P.view = "day"; P.start = el.dataset.cell.split("|")[0]; render(); });
  bindRows(view);
}

/** Mois sur téléphone : calendrier 7 colonnes, nombre de vidéos et temps d'antenne par jour. */
function planMonthCalendar(data, start, today) {
  const byDay = {};
  for (const e of data.entries) {
    const b = byDay[e.date] || (byDay[e.date] = { prods: new Set(), sec: 0, over: false, err: false });
    e.items.forEach((i) => { b.prods.add(i.production_id); if (i.has_error) b.err = true; });
    b.sec += e.used_sec; if (e.overload) b.over = true;
  }
  const first = addDays(start, -((start.getDay() + 6) % 7));
  const days = []; for (let d = first; d <= parseISO(data.end) || days.length % 7; d = addDays(d, 1)) days.push(iso(d));
  const weeks = []; for (let i = 0; i < days.length; i += 7) weeks.push(days.slice(i, i + 7));
  const evs = data.events || {};
  return `<table class="month-cal pcal"><thead><tr>${DAYS.map((d) => `<th>${d}</th>`).join("")}</tr></thead><tbody>
    ${weeks.map((w) => `<tr>${w.map((d) => {
      const b = byDay[d], inMonth = parseISO(d).getMonth() === start.getMonth();
      return `<td class="${inMonth ? "" : "other"} ${d === today ? "is-today" : ""}" ${inMonth ? `data-cell="${d}|0"` : ""}>
        <div class="dnum">${parseISO(d).getDate()}${(evs[d] || []).length ? `<i class="ev-dot" style="--ec:${esc(evs[d][0].color)}"></i>` : ""}</div>
        ${inMonth && b ? `<span class="mcount ${b.over ? "over" : b.err ? "err" : ""}">${b.prods.size}</span><div class="pc-sec">${fmtDur(b.sec)}</div>` : ""}</td>`;
    }).join("")}</tr>`).join("")}</tbody></table>`;
}

/** Récapitulatif du jour (imprimé à la place de la grille) : vidéos par catégorie d'écran, avec totaux. */
function dayRecap(data, d) {
  const slots = new Map(data.slots.map((s) => [s.id, s]));
  const groups = new Map();
  for (const e of data.entries.filter((x) => x.date === d)) {
    const sl = slots.get(e.slot_id); if (!sl) continue;
    const key = `${sl.media}|${sl.category}`;
    if (!groups.has(key)) groups.set(key, { media: sl.media, category: sl.category, prods: new Map() });
    const g = groups.get(key);
    for (const i of e.items) {
      const r = g.prods.get(i.production_id) || { ...i, passages: 0, screens: [] };
      r.passages += i.passages;
      r.screens.push(`${sl.name}${sl.start_time ? " " + sl.start_time : ""}${i.passages > 1 ? ` ×${i.passages}` : ""}`);
      g.prods.set(i.production_id, r);
    }
  }
  // toutes les catégories d'écran du jour, même vides (durée 0 dans le total par catégorie)
  for (const sl of data.slots) {
    const key = `${sl.media}|${sl.category}`;
    if (!groups.has(key) && !sl.history_only) groups.set(key, { media: sl.media, category: sl.category, prods: new Map() });
  }
  const catOrder = (g) => { const i = R("slot_categories").findIndex((c) => c.code === g.category); return i < 0 ? 999 : i; };
  const supOrder = (g) => { const i = R("supports").findIndex((c) => c.code === g.media); return i < 0 ? 999 : i; };
  const all0 = [...groups.values()].sort((a, b) => supOrder(a) - supOrder(b) || catOrder(a) - catOrder(b));
  const list = all0.filter((g) => g.prods.size);
  if (!list.length) return `<div class="panel recap"><div class="panel-head"><h2>Récapitulatif du jour</h2></div><div class="empty">Aucune vidéo programmée ce jour-là</div></div>`;
  const label = (g) => `${catName(g.category)}${activeSupports().length > 1 || g.media !== list[0].media ? ` · ${supName(g.media)}` : ""}`;
  const tot = (g) => [...g.prods.values()].reduce((a, r) => ({ n: a.n + 1, p: a.p + r.passages, sec: a.sec + r.duration_sec * r.passages }), { n: 0, p: 0, sec: 0 });
  const all = list.map(tot).reduce((a, t) => ({ n: a.n, p: a.p + t.p, sec: a.sec + t.sec }),
    { n: new Set(list.flatMap((g) => [...g.prods.keys()])).size, p: 0, sec: 0 });
  const dateCell = (v) => `<span class="d-long">${fmtDate(v)}</span><span class="d-short">${fmtDateShort(v)}</span>`;
  return `<div class="panel recap"><div class="panel-head"><h2>Récapitulatif du jour</h2>
      <span class="muted small">${all.n} vidéo(s) · ${all.p} passage(s) à l'antenne · durée totale ${fmtTotal(all.sec)}</span></div>
    ${list.map((g) => { const t = tot(g); return `<div class="recap-cat"><h3>${esc(label(g))}</h3>
      <table class="recap-table no-cards"><colgroup><col class="c-cli m-hide"><col class="c-vid"><col class="c-scr m-hide"><col class="c-d"><col class="c-d"><col class="c-n m-hide"><col class="c-n m-hide"><col class="c-tot"></colgroup><thead><tr><th class="m-hide">Client</th><th>Vidéo</th><th class="m-hide">Écran(s)</th><th>Début</th><th>Sortie<span class="m-hide"> d'antenne</span></th>
        <th class="num m-hide">Durée</th><th class="num m-hide">Passages</th><th class="num"><span class="m-hide">Durée </span>Total<span class="m-hide">e</span></th></tr></thead><tbody>
      ${[...g.prods.values()].sort((a, b) => (a.client_name || "").localeCompare(b.client_name || "") || a.title.localeCompare(b.title)).map((r) => `<tr class="click" data-prod="${r.production_id}" ${r.history ? 'data-hist="1"' : ""}>
        <td class="m-hide">${esc(r.client_name || "")}</td>
        <td><div class="title">${esc(r.title)}</div><div class="sub">${r.reference ? esc(r.reference) : ""}<span class="m-only">${r.reference ? " · " : ""}${esc(r.client_name || "")} · ${fmtDur(r.duration_sec)} × ${r.passages}</span></div></td>
        <td class="small m-hide">${esc(r.screens.join(", "))}</td>
        <td class="num">${dateCell(r.start_date)}</td><td class="num">${dateCell(r.end_date)}</td>
        <td class="num m-hide">${fmtDur(r.duration_sec)}</td><td class="num m-hide">${r.passages}</td><td class="num"><b>${fmtTotal(r.duration_sec * r.passages)}</b></td></tr>`).join("")}</tbody>
      <tfoot><tr><td class="m-hide" colspan="1">Total ${esc(catName(g.category))}</td><td><span class="m-only">Total : </span>${t.n} vidéo(s)</td><td class="m-hide"></td><td></td><td></td>
        <td class="m-hide"></td><td class="num m-hide">${t.p}</td><td class="num"><b>${fmtTotal(t.sec)}</b></td></tr></tfoot></table></div>`; }).join("")}
    <div class="recap-cat"><h3>Durée totale par catégorie</h3>
      <table class="recap-sum no-cards"><thead><tr><th>Catégorie</th><th class="num">Vidéos</th><th class="num">Passages</th><th class="num"><span class="m-hide">Durée </span>Total<span class="m-hide">e</span></th></tr></thead><tbody>
      ${all0.map((g) => { const t = tot(g); return `<tr class="${t.n ? "" : "muted"}"><td>${esc(label(g))}</td><td class="num">${t.n}</td><td class="num">${t.p}</td><td class="num"><b>${fmtTotal(t.sec)}</b></td></tr>`; }).join("")}</tbody>
      <tfoot><tr><td>Total de la journée</td><td class="num" title="Vidéos différentes (une vidéo peut passer dans plusieurs catégories)">${all.n} <span class="m-hide">différente(s)</span></td><td class="num">${all.p}</td><td class="num"><b>${fmtTotal(all.sec)}</b></td></tr></tfoot></table></div>
  </div>`;
}

// ====================================================================== Productions & diffusion
// Une production = la fiche de réalisation (étapes, voix off, format, support…) ET sa programmation
// à l'antenne (période, jours, écrans). Plus de « spot » séparé : c'était la même chose.
async function viewProductions(view) {
  const f = S.filters.prod || (S.filters.prod = { q: "", media: "", archived: false, mode: "diffusion", diff: "" });
  const list = await GET(`/api/productions?archived=${f.archived}`);
  view.innerHTML = `
    <div class="page-head"><h1>Productions & diffusion</h1><span class="muted">Réalisation · Studio · Programmation à l'antenne</span><div class="spacer"></div>
      ${can.productions() ? `<button class="btn primary" id="new-prod">+ Nouvelle production</button>` : ""}</div>
    <div class="toolbar">
      <div class="seg" id="p-mode">${[["diffusion", "▦ Liste & diffusion"], ["etapes", "✎ Étapes de production"]].map(([v, l]) => `<button data-v="${v}" class="${f.mode === v ? "on" : ""}">${l}</button>`).join("")}</div>
      <input type="search" id="p-q" placeholder="Filtrer : titre, référence, client, campagne, responsable…" value="${esc(f.q)}" style="min-width:280px">
      ${supportSeg("p-media", f.media)}
      ${f.mode === "diffusion" ? `<select id="p-diff"><option value="">Toutes les diffusions</option>${Object.entries(DIFF_LABEL).map(([v, l]) => `<option value="${v}" ${f.diff === v ? "selected" : ""}>${l}</option>`).join("")}<option value="ALERT" ${f.diff === "ALERT" ? "selected" : ""}>⚠ Avec alerte</option></select>` : ""}
      <label class="inline"><input type="checkbox" id="p-arch" ${f.archived ? "checked" : ""}> Archivées</label>
      <div class="spacer"></div><span class="muted small" id="p-count"></span>
    </div>
    <div id="p-body"></div>`;
  const draw = () => {
    const q = f.q.toLowerCase();
    let items = list.filter((p) => (!f.media || p.media === f.media) && (!q || [p.title, p.reference, p.client_name, p.campaign_name, p.responsible, p.format].join(" ").toLowerCase().includes(q)));
    if (f.mode === "diffusion") {
      if (f.diff === "ALERT") items = items.filter((p) => p.issues.length);
      else if (f.diff) items = items.filter((p) => p.diffusion_status === f.diff);
      items = [...items].sort((a, b) => (a.end_date || "9999").localeCompare(b.end_date || "9999") || a.title.localeCompare(b.title));
      $("#p-count").textContent = `${items.length} production(s)`;
      $("#p-body").innerHTML = `<div class="panel table-wrap">${items.length ? `<table><thead><tr><th>Support</th><th>Réf.</th><th>Production</th><th>Étape</th><th class="m-hide">Durée</th><th>Écrans</th><th class="m-hide">Jours</th><th>Période de diffusion</th><th>Diffusion</th><th>Échéance</th></tr></thead><tbody>
        ${items.map((p) => `<tr class="click ${p.expiry.level === "expired" ? "row-expired" : ""}" data-prod="${p.id}">
          <td>${mediaBadge(p.media)}</td><td class="num small">${esc(p.reference || "—")}</td>
          <td><div class="title">${esc(p.title)} ${p.issues.some((i) => i.level === "error") ? `<span class="badge error" title="${esc(p.issues.map((i) => i.msg).join("\n"))}">⚠</span>` : ""}</div><div class="sub">${esc(p.client_name)}${p.campaign_name ? " · " + esc(p.campaign_name) : ""}${p.format ? " · " + esc(p.format) : ""}</div></td>
          <td><span class="badge ${p.stage === "PRET" ? "ok" : "none"}">${esc(STAGE_SHORT[p.stage])}</span></td>
          <td class="num">${p.duration_sec}s</td>
          <td class="small">${p.placements.map((x) => esc(x.slot_name) + (x.passages_per_day > 1 ? ` ×${x.passages_per_day}` : "")).join("<br>") || "—"}</td>
          <td class="num small">${p.start_date ? daysMask(p.active_days) : "—"}${p.recur ? `<div class="recur-cell">${recurInfo(p)}</div>` : ""}</td>
          <td class="num small">${p.start_date ? `${fmtDate(p.start_date)} → <b>${fmtDate(p.end_date)}</b>` : "—"}</td>
          <td>${diffBadge(p.diffusion_status)}</td><td>${p.start_date ? expiryBadge(p.expiry) : ""}</td></tr>`).join("")}</tbody></table>` : `<div class="empty">Aucune production</div>`}</div>`;
    } else {
      $("#p-count").textContent = `${items.length} production(s)`;
      $("#p-body").innerHTML = `<div class="kanban">${STAGES.map((st, idx) => {
        const col = items.filter((p) => p.stage === st);
        return `<div class="kcol"><h3><span>${STAGE_LABEL[st]}</span><span>${col.length}</span></h3>
          ${col.map((p) => `<div class="kcard" data-prod="${p.id}">
            <div class="name">${esc(p.title)}</div>
            <div class="meta">${esc(p.client_name)}<br>${esc(p.format || "")} · ${esc(p.responsible || "—")}</div>
            ${voChips(p)}
            <div class="foot">${mediaBadge(p.media)}<span class="badge ${p.alert.level}">${esc(p.alert.label)}</span>
              ${p.start_date ? diffBadge(p.diffusion_status) : ""}
              ${can.productions() && !f.archived ? `<span class="move">${idx > 0 ? `<button class="btn small" data-move="${p.id}" data-to="${STAGES[idx - 1]}" title="Étape précédente">◀</button>` : ""}${idx < 4 ? `<button class="btn small" data-move="${p.id}" data-to="${STAGES[idx + 1]}" title="Étape suivante : ${STAGE_LABEL[STAGES[idx + 1]]}">▶</button>` : ""}</span>` : ""}
            </div></div>`).join("") || `<div class="muted small" style="padding:8px">—</div>`}</div>`;
      }).join("")}</div>`;
      $$("[data-move]", view).forEach((b) => b.onclick = async (e) => {
        e.stopPropagation();
        const prod = list.find((x) => x.id === Number(b.dataset.move));
        if (!(await confirmVoices(prod, b.dataset.to))) return;
        try { await api("POST", `/api/productions/${b.dataset.move}/stage`, { stage: b.dataset.to }); toast(`Étape : ${STAGE_LABEL[b.dataset.to]}`, "ok"); }
        catch (err) { toast(err.message, "error"); }
      });
    }
    bindRows(view);
  };
  draw();
  $("#p-q").oninput = debounce((e) => { f.q = e.target.value; draw(); }, 120);
  $$("#p-media button").forEach((b) => b.onclick = () => { f.media = b.dataset.v; $$("#p-media button").forEach((x) => x.classList.toggle("on", x === b)); draw(); });
  $$("#p-mode button").forEach((b) => b.onclick = () => { f.mode = b.dataset.v; render(); });
  $("#p-diff") && ($("#p-diff").onchange = (e) => { f.diff = e.target.value; draw(); });
  $("#p-arch").onchange = (e) => { f.archived = e.target.checked; render(); };
  $("#new-prod") && ($("#new-prod").onclick = () => productionForm());
}

async function openProduction(id) {
  const p = await GET(`/api/productions/${id}`);
  const btns = [];
  if (can.admin()) {
    btns.push({ label: p.archived ? "Désarchiver" : "Archiver", left: true, action: async () => { await api("POST", `/api/productions/${id}/archive?archived=${!p.archived}`); toast("Fait", "ok"); } });
    btns.push({ label: "Supprimer", cls: "danger", left: true, action: async () => {
      if (!(await confirmBox(`Supprimer définitivement la production « ${p.title} » ? Ses jours de diffusion passés restent dans l'historique du planning.`, "Supprimer"))) return false;
      await api("DELETE", `/api/productions/${id}`); toast("Production supprimée", "ok"); } });
  }
  if (can.productions()) btns.push({ label: "Dupliquer", action: () => { productionForm(null, { ...p, title: p.title + " (copie)", stage: "BRIEF" }); } });
  if (can.diffusion() && !p.archived) {
    if (p.start_date && ["A_L_ANTENNE", "PROGRAMMEE", "EN_PRODUCTION"].includes(p.diffusion_status)) btns.push({ label: "Arrêter la diffusion", action: async () => {
      if (!(await confirmBox(`Arrêter la diffusion de « ${p.title} » ? ${p.start_date <= iso(new Date()) ? "Le dernier jour de diffusion sera hier ; l'historique est conservé." : "La programmation à venir sera retirée."}`, "Arrêter", "danger"))) return false;
      await api("POST", `/api/productions/${id}/stop`); toast("Diffusion arrêtée", "ok"); } });
    btns.push({ label: p.start_date ? "Modifier la diffusion" : "Programmer la diffusion", action: () => { diffusionForm(p); } });
  }
  if (can.productions()) btns.push({ label: "Modifier", cls: "primary", action: () => productionForm(p) });
  else btns.push({ label: "Fermer" });
  const idx = STAGES.indexOf(p.stage);
  const bh = p.broadcast_history;
  modal({
    title: p.title, wide: true, buttons: btns,
    body: `${stepper(p)}
      ${can.productions() ? `<div style="display:flex;gap:8px;margin:14px 0;flex-wrap:wrap;align-items:center">
        <span class="small muted">Passer à l'étape :</span>${STAGES.map((st, i) => `<button class="btn small ${i === idx ? "primary" : ""}" data-stage="${st}" ${i === idx ? "disabled" : ""}>${STAGE_SHORT[st]}</button>`).join("")}
        <input id="stage-comment" placeholder="Commentaire (facultatif)" style="flex:1;min-width:160px"></div>` : `<div style="height:14px"></div>`}
      <div class="detail-grid" style="grid-template-columns:1fr 1fr">
        <dl class="props">
          <dt>Client</dt><dd><a href="#/clients/${p.client_id}" data-close-link>${esc(p.client_name)}</a></dd><dt>Campagne</dt><dd>${esc(p.campaign_name || "—")}</dd>
          <dt>Support</dt><dd>${mediaBadge(p.media)}</dd><dt>Format</dt><dd>${esc(p.format || "—")} · ${p.duration_sec} s</dd>
          <dt>Référence</dt><dd class="num">${esc(p.reference || "—")}</dd>
          <dt>Responsable</dt><dd>${esc(p.responsible || "—")}</dd>
          <dt>Échéance</dt><dd>${fmtDate(p.deadline)} <span class="badge ${p.alert.level}">${esc(p.alert.label)}</span></dd>
        </dl>
        <div class="diff-box"><h3 style="margin-top:0">Diffusion à l'antenne ${diffBadge(p.diffusion_status)}</h3>
          ${p.start_date ? `<dl class="props">
            <dt>Période</dt><dd class="num">${fmtDate(p.start_date)} → <span class="end-date">${fmtDate(p.end_date)}</span> ${expiryBadge(p.expiry)}</dd>
            <dt>Jours</dt><dd class="num">${daysMask(p.active_days)}</dd>
            ${p.recur ? `<dt>Répétition</dt><dd>${recurInfo(p, false)}<div class="small muted">${p.recur.days} jour(s) de diffusion sur la période${p.recur.next ? ` · prochain passage le <b>${fmtDate(p.recur.next)}</b>` : ""}</div></dd>` : ""}
            <dt>Écrans</dt><dd>${p.placements.map((x) => `${esc(x.slot_name)} <span class="muted small">${esc(catName(x.slot_category))}${x.start_time ? " · " + x.start_time : ""}</span> — ${x.passages_per_day} passage(s)/jour`).join("<br>") || "—"}</dd>
            ${p.diffusion_notes ? `<dt>Notes</dt><dd>${esc(p.diffusion_notes)}</dd>` : ""}</dl>`
            : `<p class="muted">Pas encore programmée.${can.diffusion() ? " Utilisez « Programmer la diffusion »." : ""}${p.stage !== "PRET" ? " Elle sera bonne à diffuser à l'étape « Prêt antenne »." : ""}</p>`}
          <div class="small muted">Historique : ${bh?.days ? `${bh.days} jour(s) diffusé(s) · ${bh.passages} passage(s) (du ${fmtDate(bh.first)} au ${fmtDate(bh.last)})` : "aucun jour passé"}</div>
        </div>
      </div>
      ${p.issues.length ? `<div class="issues-box">${p.issues.map((i) => `<div class="${i.level}">${i.level === "error" ? "⛔" : "⚠"} ${esc(i.msg)}</div>`).join("")}</div>` : ""}
      <div class="detail-grid" style="grid-template-columns:1fr 1fr;margin-top:10px">
        <div><h3>Brief</h3><p style="white-space:pre-wrap;margin-top:0">${esc(p.brief || "—")}</p></div>
        <div><h3>Livrables</h3><p style="white-space:pre-wrap;margin-top:0">${esc(p.deliverables || "—")}</p>
          ${p.notes ? `<h3>Notes</h3><p style="white-space:pre-wrap;margin-top:0">${esc(p.notes)}</p>` : ""}</div>
      </div>
      <h3 style="margin-top:14px">Voix off</h3>
      <div id="vo-box"></div>
      <h3 style="margin-top:14px">Courriers liés</h3><div id="prod-mails" class="muted small">Chargement…</div>
      <h3 style="margin-top:14px">Historique</h3>
      <ul class="timeline">${p.history.map((h) => `<li><b>${h.from_stage === h.to_stage ? (h.comment.startsWith("Voix off") ? "Voix off" : "Diffusion") : esc(STAGE_LABEL[h.to_stage])}</b> ${h.from_stage && h.from_stage !== h.to_stage ? `<span class="muted">(depuis ${esc(STAGE_SHORT[h.from_stage])})</span>` : ""} — ${esc(h.full_name || h.username || "système")} · <span class="muted">${fmtDateTime(h.created_at)}</span>${h.comment ? `<br><span class="small">${esc(h.comment)}</span>` : ""}</li>`).join("")}</ul>`,
    onMount: (el, close) => {
      drawVoices($("#vo-box", el), p);
      linkedMails($("#prod-mails", el), { production_id: p.id });
      $$("[data-close-link]", el).forEach((a) => a.addEventListener("click", close));
      $$("[data-stage]", el).forEach((b) => b.onclick = async () => {
        if (!(await confirmVoices(p, b.dataset.stage))) return;
        try { await api("POST", `/api/productions/${id}/stage`, { stage: b.dataset.stage, comment: $("#stage-comment", el).value }); close(); toast(`Étape : ${STAGE_LABEL[b.dataset.stage]}`, "ok"); openProduction(id); }
        catch (e) { toast(e.message, "error"); }
      });
    },
  });
}

async function confirmVoices(p, toStage) {
  if (toStage !== "PRET" || !p?.vo_missing?.length) return true;
  return confirmBox(`Voix off pas encore enregistrées : ${p.vo_missing.join(", ")}. Passer quand même en « Prêt antenne » ?`, "Passer en Prêt antenne", "primary");
}

/** Tableau des voix off avec cases à cocher, enregistrées immédiatement. */
function drawVoices(box, p) {
  const editable = can.productions() && !p.archived;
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

/** Bloc « programmation à l'antenne » : période, jours, écrans du support (avec passages par jour). */
function diffusionBlock(box, p, slots, getMedia, evs = []) {
  const placed = new Map((p.placements || []).map((x) => [x.slot_id, x.passages_per_day]));
  const days = p.active_days || "1111111";
  const rk = p.recur_kind || "";
  const dayOpts = (v) => Array.from({ length: 31 }, (_, i) => `<option value="${i + 1}" ${Number(v) === i + 1 ? "selected" : ""}>${i + 1}</option>`).join("");
  const evOpts = evs.filter((e) => e.active || e.id === p.recur_event_id).map((e) => `<option value="${e.id}" ${e.id === p.recur_event_id ? "selected" : ""}>${esc(e.name)}${e.next ? ` — prochaine fois le ${fmtDate(e.next.start)}` : ""}</option>`).join("");
  box.innerHTML = `<div class="form-grid">
    <label>Début de diffusion<input name="d_start" type="date" value="${p.start_date || ""}"></label>
    <label>Fin de diffusion (sortie d'antenne)<input name="d_end" type="date" value="${p.end_date || ""}"></label>
    <div class="full recur-box"><label style="margin-bottom:6px">Répétition</label>
      <div class="seg wrap" data-recur>${[["", "Tous les jours de la période"], ["MENSUEL", "↻ Chaque mois, certains jours"], ["EVENEMENT", "★ Pendant un événement annuel"]].map(([v, l]) => `<button type="button" data-rk="${v}" class="${rk === v ? "on" : ""}">${l}</button>`).join("")}</div>
      <div class="recur-opt" data-for="MENSUEL">Chaque mois du <select name="r_from">${dayOpts(p.recur_from || 15)}</select> au <select name="r_to">${dayOpts(p.recur_to || 20)}</select>
        <span class="small muted">— ex. du 15 au 20 ; du 25 au 5 = à cheval sur deux mois ; 31 = dernier jour du mois</span></div>
      <div class="recur-opt" data-for="EVENEMENT">${evOpts ? `Passer seulement pendant <select name="r_event">${evOpts}</select>
        <span class="small muted">— chaque année, aux dates de l'événement (dates corrigées comprises), dans la période ci-dessus</span>` : `<span class="muted">Aucun événement annuel : créez-en un dans « Événements annuels ».</span>`}</div>
    </div>
    <label class="full">Jours de diffusion<div class="days">${DAYS.map((d, i) => `<label><input type="checkbox" data-day="${i}" ${days[i] === "1" ? "checked" : ""}><span>${d}</span></label>`).join("")}
      <button type="button" class="btn small ghost" data-days="1111111">Tous</button><button type="button" class="btn small ghost" data-days="1111100">Semaine</button><button type="button" class="btn small ghost" data-days="0000011">Week-end</button></div></label>
    <div class="full"><label style="margin-bottom:4px">Écrans / positions et rotation (passages par jour)</label><div class="slot-pick" data-slots></div></div>
    <label class="full">Notes de diffusion<input name="d_notes" value="${esc(p.diffusion_notes || "")}" placeholder="ex. éviter les écrans du Ramadan…"></label>
  </div>`;
  const drawSlots = () => {
    const media = getMedia();
    const list = slots.filter((x) => x.media === media && (x.active || placed.has(x.id)));
    const cats = [...new Set(list.map((x) => x.category))];
    $("[data-slots]", box).innerHTML = cats.map((c) => `<div class="gh">${esc(catName(c))}</div>` + list.filter((x) => x.category === c).map((x) => `<label class="srow"><input type="checkbox" data-slot="${x.id}" ${placed.has(x.id) ? "checked" : ""}>
        <span class="grow">${esc(x.name)} <span class="muted small">${x.start_time ? `${x.start_time}–${x.end_time}` : ""} · capacité ${x.capacity_sec}s</span></span>
        <input type="number" min="1" max="50" data-pass="${x.id}" value="${placed.get(x.id) || 1}" title="Passages par jour"> /jour</label>`).join("")).join("")
      || `<div class="empty">Aucun écran « ${esc(supName(media))} » actif — l'administrateur les configure dans « Créneaux & écrans ».</div>`;
    $$("[data-slot]", box).forEach((c) => c.onchange = () => { if (c.checked) placed.set(Number(c.dataset.slot), 1); else placed.delete(Number(c.dataset.slot)); });
  };
  $$("[data-days]", box).forEach((b) => b.onclick = () => $$("[data-day]", box).forEach((c, i) => c.checked = b.dataset.days[i] === "1"));
  let kind = rk;
  const syncRecur = () => {
    $$("[data-rk]", box).forEach((b) => b.classList.toggle("on", b.dataset.rk === kind));
    $$(".recur-opt", box).forEach((o) => o.classList.toggle("hidden", o.dataset.for !== kind));
  };
  $$("[data-rk]", box).forEach((b) => b.onclick = () => { kind = b.dataset.rk; syncRecur(); });
  syncRecur();
  drawSlots();
  return {
    redraw: drawSlots,
    read: () => {
      const d = {
        start_date: $("[name=d_start]", box).value || null, end_date: $("[name=d_end]", box).value || null,
        active_days: $$("[data-day]", box).map((c) => (c.checked ? "1" : "0")).join(""), diffusion_notes: $("[name=d_notes]", box).value.trim(),
        placements: $$("[data-slot]", box).filter((c) => c.checked).map((c) => ({ slot_id: Number(c.dataset.slot), passages_per_day: Number($(`[data-pass="${c.dataset.slot}"]`, box).value) || 1 })),
        recur_kind: kind,
        recur_from: kind === "MENSUEL" ? Number($("[name=r_from]", box).value) : null,
        recur_to: kind === "MENSUEL" ? Number($("[name=r_to]", box).value) : null,
        recur_event_id: kind === "EVENEMENT" && $("[name=r_event]", box) ? Number($("[name=r_event]", box).value) : null,
      };
      if (kind === "EVENEMENT" && !d.recur_event_id) throw new Error("Choisissez l'événement annuel pendant lequel la production doit passer");
      if (!!d.start_date !== !!d.end_date) throw new Error("Indiquez la date de début ET la date de fin de diffusion (ou laissez les deux vides)");
      if (d.start_date && d.end_date < d.start_date) throw new Error("Période invalide : la date de fin précède la date de début");
      if (d.start_date && !d.active_days.includes("1")) throw new Error("Sélectionnez au moins un jour de diffusion");
      if (!d.start_date) d.placements = [];
      return d;
    },
    changed: (d) => JSON.stringify([d.start_date, d.end_date, d.active_days, d.diffusion_notes || "", d.placements.map((x) => [x.slot_id, x.passages_per_day]).sort(), d.recur_kind, d.recur_from, d.recur_to, d.recur_event_id])
      !== JSON.stringify([p.start_date || null, p.end_date || null, p.active_days || "1111111", p.diffusion_notes || "", (p.placements || []).map((x) => [x.slot_id, x.passages_per_day]).sort(), p.recur_kind || "", p.recur_from ?? null, p.recur_to ?? null, p.recur_event_id ?? null]),
  };
}

async function saveDiffusion(prodId, d) {
  const saved = await api("PUT", `/api/productions/${prodId}/diffusion`, d);
  const errs = saved.issues.filter((i) => i.level === "error");
  if (errs.length) toast(`Enregistré avec alerte : ${errs[0].msg}`, "error");
  return saved;
}

async function diffusionForm(p, preset = null) {
  const [slots, evs] = await Promise.all([ref("slots", true), GET("/api/events")]);
  if (preset) p = { ...p, ...preset };
  let block;
  modal({
    title: `Diffusion — ${p.title}`, wide: true,
    body: `<p class="muted small" style="margin-top:0">${mediaBadge(p.media)} ${esc(p.client_name)} · ${p.duration_sec}s · étape : <b>${esc(STAGE_LABEL[p.stage])}</b>${p.stage !== "PRET" ? " — la production devra être « Prêt antenne » avant le premier jour de diffusion" : ""}</p>
      <div id="diff-box"></div><div class="form-error" style="margin-top:12px"></div>`,
    onMount: (el) => { block = diffusionBlock($("#diff-box", el), p, slots, () => p.media, evs); },
    buttons: [{ label: "Annuler" }, { label: "Enregistrer", cls: "primary", action: async () => {
      const d = block.read();
      if (d.start_date && !d.placements.length && !(await confirmBox("Aucun écran n'est sélectionné : la production n'apparaîtra pas dans le planning. Continuer ?", "Continuer", "primary"))) return false;
      await saveDiffusion(p.id, d);
      toast("Diffusion enregistrée", "ok");
    } }],
  });
}

/** Planning : choisir la production à programmer (ou en créer une). */
async function pickForDiffusion(preset = null, title = "Programmer une production") {
  const all = await GET("/api/productions");
  // pour une répétition (mensuelle / événement), on peut aussi choisir une production déjà programmée
  const list = preset ? all : all.filter((p) => ["NON_PROGRAMMEE", "TERMINEE"].includes(p.diffusion_status));
  const m = modal({
    title, wide: true,
    body: `<input type="search" id="pk-q" placeholder="Filtrer…" style="width:100%;margin-bottom:10px">
      <div class="table-wrap" id="pk-list"></div>`,
    buttons: [...(can.productions() ? [{ label: "+ Nouvelle production", left: true, action: () => { productionForm(); } }] : []), { label: "Fermer" }],
    onMount: (el, close) => {
      const draw = (q = "") => {
        const items = list.filter((p) => !q || [p.title, p.client_name, p.reference].join(" ").toLowerCase().includes(q.toLowerCase()));
        $("#pk-list", el).innerHTML = items.length ? `<table><tbody>${items.map((p) => `<tr class="click" data-pick="${p.id}"><td>${mediaBadge(p.media)}</td>
          <td><div class="title">${esc(p.title)}</div><div class="sub">${esc(p.client_name)} · ${p.duration_sec}s</div></td>
          <td><span class="badge ${p.stage === "PRET" ? "ok" : "none"}">${esc(STAGE_SHORT[p.stage])}</span></td><td>${diffBadge(p.diffusion_status)}${p.recur ? `<div class="small">${recurInfo(p, false)}</div>` : ""}</td></tr>`).join("")}</tbody></table>`
          : `<div class="empty">Aucune production à programmer${q ? " pour ce filtre" : ""}.</div>`;
        $$("[data-pick]", el).forEach((r) => r.onclick = async () => {
          close();
          const p = list.find((x) => x.id === Number(r.dataset.pick));
          if (preset?.recur_kind === "MENSUEL" && p.recur_kind === "MENSUEL") preset = null;  // garder ses jours actuels
          const pre = preset && !p.start_date ? { ...preset, start_date: iso(new Date()), end_date: iso(new Date(new Date().getFullYear() + 1, 11, 31)) } : preset;
          diffusionForm(p.start_date ? await GET(`/api/productions/${p.id}`) : p, pre);
        });
      };
      draw();
      $("#pk-q", el).oninput = (e) => draw(e.target.value);
    },
  });
  return m;
}

async function productionForm(p = null, preset = null) {
  const [clients, campaigns, slots, evs] = await Promise.all([ref("clients", true), ref("campaigns", true), ref("slots", true), can.diffusion() ? GET("/api/events") : []]);
  if (!clients.length) { toast("Créez d'abord un client.", "error"); return; }
  const editing = !!p;
  const v = p || { media: activeSupports()[0]?.code || "TV", stage: "BRIEF", duration_sec: 30, client_id: clients[0].id, ...(preset || {}) };
  const dup = !!preset?.id;
  if (preset) {
    delete v.id; v.start_date = null; v.end_date = null; v.placements = preset.placements || [];
    v.voiceovers = (preset.voiceovers || []).map((x) => ({ ...x, recorded: false }));
  }
  const sups = R("supports").filter((x) => x.active || x.code === v.media);
  const fmts = R("formats").filter((x) => x.active || x.name === v.format);
  if (v.format && !fmts.some((x) => x.name === v.format)) fmts.push({ name: v.format, duration_sec: null });
  const withDiff = can.diffusion();
  const fields = [
    { name: "client_id", label: "Client *", type: "select", options: clients.map((c) => [c.id, c.name]), required: true, num: true },
    { name: "campaign_id", label: "Campagne", type: "select", options: [["", "— Aucune —"]], num: true },
    { name: "title", label: "Titre de la production *", required: true, full: true },
    { name: "media", label: "Support *", type: "select", options: sups.map((x) => [x.code, x.name]) },
    { name: "format", label: "Format", type: "select", options: [["", "—"], ...fmts.map((x) => [x.name, x.name])] },
    { name: "duration_sec", label: "Durée (secondes) *", type: "number", min: 1, max: 3600, required: true },
    { name: "reference", label: "Référence antenne", placeholder: "ex. BH-TV-01" },
    { name: "responsible", label: "Responsable (réalisateur, monteur, studio)" },
    { name: "deadline", label: "Date limite de production", type: "date" },
    { name: "stage", label: "Étape", type: "select", options: STAGES.map((s) => [s, STAGE_LABEL[s]]) },
    { name: "brief", label: "Brief", type: "textarea", full: true },
    { name: "deliverables", label: "Livrables attendus", type: "textarea", full: true },
    { name: "notes", label: "Notes", type: "textarea", full: true },
    { type: "html", full: true, html: `<label>Voix off (cochez les langues prévues, puis celles déjà enregistrées)</label>
      <div class="vo-grid">${langs().map(([code, label]) => {
        const cur = (v.voiceovers || []).find((x) => x.lang === code) || {};
        return `<div class="vo-cell"><b>${esc(label)}</b>
          <label class="inline"><input type="checkbox" data-f-req="${code}" ${cur.required ? "checked" : ""}> Prévue</label>
          <label class="inline"><input type="checkbox" data-f-rec="${code}" ${cur.recorded ? "checked" : ""}> Enregistrée</label></div>`;
      }).join("")}</div>` },
    ...(withDiff ? [{ type: "html", full: true, html: `<details class="diff-section" ${v.start_date || !editing ? "open" : ""}><summary>Programmation à l'antenne <span class="muted small">(facultatif — période, jours et écrans)</span></summary><div id="pf-diff"></div></details>` }] : []),
  ];
  let block;
  formModal({
    title: editing ? `Modifier « ${p.title} »` : dup ? "Dupliquer la production" : "Nouvelle production", wide: true, fields, values: v,
    onMount: (el) => {
      const sync = () => {
        const cid = Number($("[name=client_id]", el).value);
        $("[name=campaign_id]", el).innerHTML = `<option value="">— Aucune —</option>` + campaigns.filter((c) => c.client_id === cid).map((c) => `<option value="${c.id}" ${c.id === v.campaign_id ? "selected" : ""}>${esc(c.name)}</option>`).join("");
      };
      $("[name=client_id]", el).onchange = sync; sync();
      $("[name=format]", el).onchange = (e) => { const f = fmts.find((x) => x.name === e.target.value); if (f?.duration_sec) $("[name=duration_sec]", el).value = f.duration_sec; };
      $$("[data-f-rec]", el).forEach((c) => c.addEventListener("change", () => { if (c.checked) $(`[data-f-req="${c.dataset.fRec}"]`, el).checked = true; }));
      $$("[data-f-req]", el).forEach((c) => c.addEventListener("change", () => { if (!c.checked) $(`[data-f-rec="${c.dataset.fReq}"]`, el).checked = false; }));
      if (withDiff) {
        block = diffusionBlock($("#pf-diff", el), v, slots, () => $("[name=media]", el).value, evs);
        $("[name=media]", el).addEventListener("change", () => block.redraw());
      }
    },
    onSubmit: async (d, el) => {
      d.voiceovers = langs().map(([lang]) => ({ lang, required: $(`[data-f-req="${lang}"]`, el).checked, recorded: $(`[data-f-rec="${lang}"]`, el).checked }));
      const diff = block ? block.read() : null;
      const saved = await api(editing ? "PUT" : "POST", editing ? `/api/productions/${p.id}` : "/api/productions", d);
      if (diff && block.changed(diff)) await saveDiffusion(saved.id, diff);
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
      ${can.clients() ? `<button class="btn primary" id="new-client">+ Nouveau client</button>` : ""}</div>
    <div class="toolbar"><input type="search" id="c-q" placeholder="Filtrer : nom, contact, secteur…" value="${esc(f.q)}" style="min-width:300px">
      <label class="inline"><input type="checkbox" id="c-arch" ${f.archived ? "checked" : ""}> Archivés</label></div>
    <div class="panel table-wrap" id="c-table"></div>`;
  const draw = () => {
    const q = f.q.toLowerCase();
    const items = list.filter((c) => !q || [c.name, c.contact_name, c.sector, c.email, c.phone].join(" ").toLowerCase().includes(q));
    $("#c-table").innerHTML = items.length ? `<table><thead><tr><th>Client</th><th>Contact</th><th>Secteur</th><th>Campagnes</th><th>À l'antenne</th><th>Productions ouvertes</th></tr></thead><tbody>
      ${items.map((c) => `<tr class="click" data-client="${c.id}"><td><div class="title">${esc(c.name)}</div></td>
        <td><div>${esc(c.contact_name || "—")}</div><div class="sub">${esc([c.phone, c.email].filter(Boolean).join(" · "))}</div></td>
        <td>${esc(c.sector || "—")}</td><td class="num">${c.campaigns_count}</td>
        <td>${c.on_air ? `<span class="badge EN_COURS live">${c.on_air}</span>` : `<span class="muted">0</span>`}</td>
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
  const tab = ["campaigns", "productions", "visits", "mails"].includes(S.filters.clientTab) ? S.filters.clientTab : "productions";
  view.innerHTML = `
    <div class="page-head"><a href="#/clients">← Clients</a><h1>${esc(c.name)}</h1>${c.archived ? `<span class="badge">Archivé</span>` : ""}<div class="spacer"></div>
      ${can.admin() ? `<button class="btn" id="c-archive">${c.archived ? "Désarchiver" : "Archiver"}</button><button class="btn danger" id="c-del">Supprimer</button>` : ""}
      ${can.clients() ? `<button class="btn" id="c-edit">Modifier</button><button class="btn" id="c-camp">+ Campagne</button>` : ""}
      ${can.productions() ? `<button class="btn primary" id="c-prod">+ Production</button>` : ""}</div>
    <div class="detail-grid">
      <div class="panel"><div class="panel-body"><dl class="props">
        <dt>Contact</dt><dd>${esc(c.contact_name || "—")}</dd><dt>Téléphone</dt><dd>${esc(c.phone || "—")}</dd>
        <dt>E-mail</dt><dd>${c.email ? `<a href="mailto:${esc(c.email)}">${esc(c.email)}</a>` : "—"}</dd>
        <dt>Secteur</dt><dd>${esc(c.sector || "—")}</dd><dt>Adresse</dt><dd>${esc(c.address || "—")}</dd>
        <dt>Notes</dt><dd style="white-space:pre-wrap">${esc(c.notes || "—")}</dd><dt>Client depuis</dt><dd>${fmtDate(c.created_at)}</dd>
      </dl></div></div>
      <div class="panel">
        <div class="tabs">${[["productions", `Productions & diffusion (${c.productions.length})`], ["campaigns", `Campagnes (${c.campaigns.length})`], ["visits", `Prospection (${c.visits.length})`], ["mails", `Courrier (${cm.total})`]].map(([k, l]) => `<button data-tab="${k}" class="${tab === k ? "on" : ""}">${l}</button>`).join("")}</div>
        <div class="table-wrap">${{
          campaigns: c.campaigns.length ? `<table><thead><tr><th>Campagne</th><th>Période</th><th>Budget</th><th></th></tr></thead><tbody>${c.campaigns.map((k) => `<tr><td><div class="title">${esc(k.name)}</div><div class="sub">${esc(k.description)}</div></td><td class="num small">${fmtDate(k.start_date)} → ${fmtDate(k.end_date)}</td><td class="num">${k.budget != null ? Number(k.budget).toLocaleString("fr-FR") : "—"}</td><td class="actions">${can.clients() ? `<button class="btn small" data-edit-camp="${k.id}">Modifier</button>` : ""}</td></tr>`).join("")}</tbody></table>` : `<div class="empty">Aucune campagne</div>`,
          mails: cm.items.length ? `<div class="mail-list compact">${cm.items.map(mailRow).join("")}</div>` : `<div class="empty">Aucun courrier pour ce client</div>`,
          visits: c.visits.length ? `<table><thead><tr><th>Date</th><th>Commercial</th><th>Objet</th><th>Résultat</th></tr></thead><tbody>${c.visits.map((v) => `<tr class="click" data-visit="${v.id}"><td class="num">${fmtDate(v.visit_date)} ${esc(v.visit_time)}</td><td>${salesPill(v.commercial, v.commercial_color)}</td><td><div>${esc(v.objective || "—")}</div>${v.summary ? `<div class="sub">${esc(v.summary)}</div>` : ""}</td><td>${resultBadge(v)}</td></tr>`).join("")}</tbody></table>` : `<div class="empty">Aucun rendez-vous de prospection</div>`,
          productions: c.productions.length ? `<table><thead><tr><th>Support</th><th>Production</th><th>Étape</th><th>Période de diffusion</th><th>Diffusion</th></tr></thead><tbody>${c.productions.map((p) => `<tr class="click ${p.archived ? "row-expired" : ""}" data-prod="${p.id}"><td>${mediaBadge(p.media)}</td><td><div class="title">${esc(p.title)}</div><div class="sub">${esc(p.campaign_name || "")}${p.reference ? " · " + esc(p.reference) : ""} · ${p.duration_sec}s</div></td><td>${esc(STAGE_LABEL[p.stage])}</td><td class="num small">${p.start_date ? `${fmtDate(p.start_date)} → <b>${fmtDate(p.end_date)}</b>` : "—"}</td><td>${diffBadge(p.diffusion_status)}</td></tr>`).join("")}</tbody></table>` : `<div class="empty">Aucune production</div>`,
        }[tab]}</div>
      </div>
    </div>`;
  $$("[data-tab]", view).forEach((b) => b.onclick = () => { S.filters.clientTab = b.dataset.tab; render(); });
  $$("[data-visit]", view).forEach((r) => r.onclick = () => openVisit(Number(r.dataset.visit)));
  bindRows(view);
  bindMailRows(view);
  $("#c-edit") && ($("#c-edit").onclick = () => clientForm(c));
  $("#c-camp") && ($("#c-camp").onclick = () => campaignForm(null, c.id));
  $("#c-prod") && ($("#c-prod").onclick = () => {
    const camp = c.campaigns.find((k) => !k.archived);
    productionForm(null, { client_id: c.id, campaign_id: camp?.id || null, title: "" });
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
      ${can.clients() ? `<button class="btn primary" id="new-camp">+ Nouvelle campagne</button>` : ""}</div>
    <div class="toolbar"><input type="search" id="k-q" placeholder="Filtrer : campagne, client…" value="${esc(f.q)}" style="min-width:300px">
      <label class="inline"><input type="checkbox" id="k-arch" ${f.archived ? "checked" : ""}> Archivées</label></div>
    <div class="panel table-wrap" id="k-table"></div>`;
  const draw = () => {
    const q = f.q.toLowerCase();
    const items = list.filter((k) => !q || [k.name, k.client_name, k.description].join(" ").toLowerCase().includes(q));
    $("#k-table").innerHTML = items.length ? `<table><thead><tr><th>Campagne</th><th>Client</th><th>Période</th><th>Productions</th><th>Budget</th><th></th></tr></thead><tbody>
      ${items.map((k) => `<tr><td><div class="title">${esc(k.name)}</div><div class="sub">${esc(k.description)}</div></td>
        <td><a href="#/clients/${k.client_id}">${esc(k.client_name)}</a></td>
        <td class="num small">${fmtDate(k.start_date)} → ${fmtDate(k.end_date)}</td><td class="num">${k.productions_count}</td>
        <td class="num">${k.budget != null ? Number(k.budget).toLocaleString("fr-FR") : "—"}</td>
        <td class="actions">${can.productions() ? `<button class="btn small" data-prod-for="${k.id}" data-client="${k.client_id}">+ Production</button>` : ""}${can.clients() ? `<button class="btn small" data-edit="${k.id}">Modifier</button>` : ""}
          ${can.admin() ? `<button class="btn small" data-arch="${k.id}">${k.archived ? "Désarchiver" : "Archiver"}</button><button class="btn small danger" data-del="${k.id}">✕</button>` : ""}</td></tr>`).join("")}</tbody></table>`
      : `<div class="empty">Aucune campagne</div>`;
    $$("[data-edit]", view).forEach((b) => b.onclick = () => campaignForm(list.find((k) => k.id === Number(b.dataset.edit))));
    $$("[data-prod-for]", view).forEach((b) => b.onclick = () => productionForm(null, { client_id: Number(b.dataset.client), campaign_id: Number(b.dataset.prodFor), title: "" }));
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
  return `<div class="print-head"><img src="/static/logo.svg" alt="STC" class="ph-logo"><div style="flex:1"><div class="ph-station">${esc(S.meta?.station_name || "")} · STC 3.0</div><h1>${esc(title)}</h1>${subtitle ? `<div class="ph-sub">${esc(subtitle)}</div>` : ""}</div>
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
function canEditVisit(v) { return can.admin() || (can.prospection() && v.user_id === S.user.id); }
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
  const shown = P.user ? sales.filter((u) => String(u.id) === String(P.user)) : sales.filter((u) => (u.role !== "admin" && u.active !== 0) || data.visits.some((v) => v.user_id === u.id));
  const filterLabel = [P.user ? sales.find((u) => String(u.id) === String(P.user))?.full_name : "", P.result ? (RESULT_LABEL[P.result] || "Sans compte rendu") : ""].filter(Boolean).join(" · ");

  let grid = "";
  const mob = isMobile();
  const shownIds = new Set(shown.map((u) => u.id));
  if (P.view === "week" && mob) {
    // téléphone : agenda jour par jour au lieu de la grille commerciaux × jours
    grid = `<div class="agenda">${days.map((d) => {
      const list = byDay(d).filter((v) => shownIds.has(v.user_id));
      return `<div class="ag-day ${d === today ? "is-today" : ""}"><div class="ag-head"><b>${esc(weekday(d))} ${fmtDate(d).slice(0, 5)}</b>
        <span class="muted small">${list.length ? `${list.length} rendez-vous` : "—"}</span><div class="spacer"></div>
        ${can.prospection() ? `<button class="btn small ghost" data-add-btn="${d}">+ Rendez-vous</button>` : ""}</div>
        ${list.map((v) => visitCard(v, false)).join("")}</div>`; }).join("")}</div>`;
  } else if (P.view === "month" && mob) {
    const weeks = []; for (let i = 0; i < days.length; i += 7) weeks.push(days.slice(i, i + 7));
    grid = `<table class="month-cal pcal"><thead><tr>${DAYS.map((d) => `<th>${d}</th>`).join("")}</tr></thead>
      <tbody>${weeks.map((w) => `<tr>${w.map((d) => { const list = byDay(d);
        return `<td class="${parseISO(d).getMonth() !== ref0.getMonth() ? "other" : ""} ${d === today ? "is-today" : ""}" data-week="${d}">
        <div class="dnum">${parseISO(d).getDate()}</div>${list.length ? `<div class="vdots">${list.slice(0, 6).map((v) => `<i class="vd ${v.status === "ANNULEE" ? "cancel" : v.result ? "r-" + v.result : ""}" style="--c:${esc(v.commercial_color)}"></i>`).join("")}</div>` : ""}</td>`; }).join("")}</tr>`).join("")}</tbody></table>
      <div class="panel-body small muted">Chaque point est un rendez-vous (couleur du commercial). Touchez un jour pour voir sa semaine.</div>`;
  } else if (P.view === "week") {
    grid = `<div class="plan-wrap"><table class="plan prosp"><thead><tr><th class="slot-col">Commercial</th>${days.map((d) => {
      const dt = parseISO(d), we = dt.getDay() === 0 || dt.getDay() === 6;
      return `<th class="${we ? "weekend" : ""} ${d === today ? "is-today" : ""}">${weekday(d)}<br>${fmtDate(d).slice(0, 5)}</th>`; }).join("")}</tr></thead>
      <tbody>${shown.map((u) => `<tr><td class="slot-col sales-row" style="--c:${esc(u.color)}"><div class="slot-name">${esc(uname(u))}</div>
        <div class="slot-meta">${data.visits.filter((v) => v.user_id === u.id).length} rendez-vous</div></td>
        ${days.map((d) => `<td class="cell ${d === today ? "is-today" : ""}" ${can.prospection() && (can.admin() || u.id === S.user.id) ? `data-add="${d}" data-uid="${u.id}"` : ""}>${byDay(d).filter((v) => v.user_id === u.id).map((v) => visitCard(v, true)).join("")}</td>`).join("")}</tr>`).join("")
        || `<tr><td colspan="8" class="empty">Aucun commercial — cochez le droit « Planning de prospection » dans Utilisateurs & droits.</td></tr>`}</tbody></table></div>`;
  } else if (P.view === "month") {
    const weeks = []; for (let i = 0; i < days.length; i += 7) weeks.push(days.slice(i, i + 7));
    grid = `<table class="month-cal"><thead><tr>${["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"].map((d) => `<th>${d}</th>`).join("")}</tr></thead>
      <tbody>${weeks.map((w) => `<tr>${w.map((d) => `<td class="${parseISO(d).getMonth() !== ref0.getMonth() ? "other" : ""} ${d === today ? "is-today" : ""}" ${can.prospection() ? `data-add="${d}"` : ""}>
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
      ${can.prospection() ? `<button class="btn primary" id="new-visit">+ Nouveau rendez-vous</button>` : ""}</div>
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
      ${can.prospection() ? `<div class="lg-hint no-print">Astuce : double-cliquez sur une case du planning pour y ajouter un rendez-vous.</div>` : ""}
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
  $$("[data-add-btn]", view).forEach((el) => el.onclick = () => visitForm(null, { visit_date: el.dataset.addBtn }));
  $$("[data-week]", view).forEach((el) => el.onclick = () => { P.view = "week"; P.start = el.dataset.week; render(); });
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
  const [users, profiles] = await Promise.all([GET("/api/users"), GET("/api/profiles"), reloadMeta()]);
  const P = S.meta.permissions;
  const short = { clients: "Clients", productions: "Productions", diffusion: "Diffusion", prospection: "Prospection", courrier: "Courrier", evenements: "Événements", reunions: "Réunions" };
  const permBadges = (code, perms) => code === "admin" ? `<span class="badge ok">Tous les droits</span>` : perms.length
    ? perms.map((p) => `<span class="badge perm" title="${esc(P[p])}">${esc(short[p] || p)}</span>`).join(" ") : `<span class="muted small">Consultation seule</span>`;
  view.innerHTML = `<div class="page-head"><h1>Utilisateurs & droits</h1><div class="spacer"></div>
      <a class="btn" href="#/listes">Intitulés de poste…</a><button class="btn" id="new-profile">+ Nouveau profil</button><button class="btn primary" id="new-user">+ Nouvel utilisateur</button></div>
    <div class="panel table-wrap"><table><thead><tr><th>Identifiant</th><th>Nom</th><th>Fonction</th><th>Profil</th><th>Droits dans l'application</th><th>État</th><th>Dernière connexion</th><th></th></tr></thead><tbody>
    ${users.map((u) => `<tr><td class="num">${esc(u.username)}</td><td>${salesPill(u.full_name || u.username, u.color)}</td>
      <td>${esc(u.job_title || "—")}</td><td><span class="badge">${esc(S.meta.roles[u.role] || u.role)}</span></td>
      <td>${permBadges(u.role, u.perms)}</td>
      <td>${u.active ? `<span class="badge ok">Actif</span>` : `<span class="badge none">Désactivé</span>`} ${u.must_change_password ? `<span class="badge warning">Mot de passe à changer</span>` : ""}</td>
      <td class="small">${fmtDateTime(u.last_login)}</td><td class="actions"><button class="btn small" data-edit="${u.id}">Modifier</button></td></tr>`).join("")}</tbody></table></div>
    <div class="panel"><div class="panel-body small muted">
      La <b>fonction</b> (intitulé de poste) est choisie dans une liste que vous gérez dans « Listes de référence ».
      Le <b>profil</b> propose des droits par défaut ; vous cochez ensuite précisément ce que chaque personne peut faire.
      <b>Administrateur</b> : tous les droits + administration. <b>Lecture seule / Direction</b> : consultation uniquement.
      Les droits sont contrôlés par le serveur à chaque action.</div></div>
    <div class="panel"><div class="panel-head"><h2>Profils</h2><span class="muted small">Créez vos propres profils (ex. « Assistante », « Chef de chaîne ») avec leurs droits par défaut</span></div>
      <div class="table-wrap"><table><thead><tr><th>Profil</th><th>Droits par défaut</th><th>Utilisateurs</th><th></th></tr></thead><tbody>
      ${profiles.map((p) => `<tr><td><b>${esc(p.name)}</b>${p.builtin ? ` <span class="badge none">d'origine</span>` : ""}</td><td>${permBadges(p.code, p.permissions)}</td>
        <td class="num">${p.users}</td><td class="actions"><button class="btn small" data-pedit="${esc(p.code)}">Modifier</button>
        ${p.code === "admin" ? "" : `<button class="btn small danger" data-pdel="${esc(p.code)}">Supprimer</button>`}</td></tr>`).join("")}</tbody></table></div></div>`;
  const permGrid = () => `<div class="perm-grid">${Object.entries(P).map(([k, l]) =>
    `<label class="inline perm-row"><input type="checkbox" data-perm="${k}"> <span><b>${esc(l.split(":")[0])}</b><span class="muted small">${esc(l.includes(":") ? " — " + l.split(":").slice(1).join(":").trim() : "")}</span></span></label>`).join("")}</div>`;
  const profileForm = (pf = null) => {
    const locked = pf && (pf.code === "admin" || pf.code === "lecture");
    const fields = [
      { name: "name", label: "Nom du profil *", required: true, full: true, placeholder: "ex. Assistante commerciale" },
      { type: "html", full: true, html: `<label>Droits proposés par défaut aux utilisateurs de ce profil</label>${permGrid()}
        <div class="small muted">${pf?.code === "admin" ? "Un administrateur a toujours tous les droits." : pf?.code === "lecture" ? "Un profil en lecture seule ne peut rien modifier." : "Pour chaque utilisateur, vous pourrez ensuite cocher ou décocher ses droits un par un."}</div>` },
      ...(pf && pf.users && !locked ? [{ name: "apply_to_users", label: `Appliquer ces droits aux ${pf.users} utilisateur(s) qui ont ce profil`, type: "checkbox", full: true }] : []),
    ];
    formModal({ title: pf ? `Modifier le profil « ${pf.name} »` : "Nouveau profil", wide: true, fields, values: pf || {},
      onMount: (el) => $$("[data-perm]", el).forEach((c) => { c.checked = pf ? pf.permissions.includes(c.dataset.perm) : false; c.disabled = locked; }),
      onSubmit: async (d, el) => {
        d.permissions = $$("[data-perm]", el).filter((c) => c.checked).map((c) => c.dataset.perm);
        d.apply_to_users = !!d.apply_to_users;
        await api(pf ? "PUT" : "POST", pf ? `/api/profiles/${encodeURIComponent(pf.code)}` : "/api/profiles", d);
      } });
  };
  const deleteProfile = async (pf) => {
    if (!pf.users) {
      if (!(await confirmBox(`Supprimer le profil « ${pf.name} » ?`, "Supprimer"))) return;
      try { await api("DELETE", `/api/profiles/${encodeURIComponent(pf.code)}`); toast("Profil supprimé", "ok"); } catch (e) { toast(e.message, "error"); }
      return;
    }
    const others = profiles.filter((x) => x.code !== pf.code);
    const fields = [{ name: "replace_with", label: `Nouveau profil pour ses ${pf.users} utilisateur(s) *`, type: "select", required: true,
      options: others.map((x) => [x.code, x.name]), full: true }];
    modal({ title: `Supprimer le profil « ${pf.name} »`,
      body: `<p style="margin-top:0">${pf.users} utilisateur(s) ont ce profil. Choisissez le profil qu'ils recevront ; leurs droits cochés sont conservés.</p>${fieldsHTML(fields, { replace_with: others.find((x) => x.code !== "admin")?.code })}`,
      buttons: [{ label: "Annuler" }, { label: "Supprimer le profil", cls: "danger", action: async (el) => {
        const d = readForm(el, fields);
        await api("DELETE", `/api/profiles/${encodeURIComponent(pf.code)}?replace_with=${encodeURIComponent(d.replace_with)}`);
        toast("Profil supprimé", "ok");
      } }] });
  };
  $("#new-profile").onclick = () => profileForm();
  $$("[data-pedit]", view).forEach((b) => b.onclick = () => profileForm(profiles.find((p) => p.code === b.dataset.pedit)));
  $$("[data-pdel]", view).forEach((b) => b.onclick = () => deleteProfile(profiles.find((p) => p.code === b.dataset.pdel)));
  const form = (u = null) => {
    const jobs = R("job_titles").filter((j) => j.active || j.id === u?.job_title_id);
    const fields = [
      { name: "username", label: "Identifiant *", required: true }, { name: "full_name", label: "Nom complet" },
      { name: "job_title_id", label: "Fonction (intitulé de poste)", type: "select", options: [["", "—"], ...jobs.map((j) => [j.id, j.name])], num: true },
      { name: "role", label: "Profil *", type: "select", options: Object.entries(S.meta.roles) },
      { type: "html", full: true, html: `<label>Droits dans l'application</label>${permGrid()}
        <div class="small muted" id="perm-hint"></div>` },
      { name: "password", label: u ? "Nouveau mot de passe (laisser vide pour ne pas changer)" : "Mot de passe initial * (6 car. min.)", type: "password", nullable: true },
      { name: "color", label: "Couleur (planning de prospection)", type: "color" },
      { name: "active", label: "Compte actif", type: "checkbox", full: true },
    ];
    formModal({ title: u ? `Modifier ${u.username}` : "Nouvel utilisateur", wide: true, fields,
      values: u ? { ...u, active: !!u.active } : { role: S.meta.roles.commercial ? "commercial" : Object.keys(S.meta.roles).find((k) => k !== "admin"), active: true },
      onMount: (el) => {
        const role = $("[name=role]", el);
        const apply = (reset) => {
          const r = role.value, locked = r === "admin" || r === "lecture";
          $$("[data-perm]", el).forEach((c) => {
            if (reset || locked) c.checked = r === "admin" || (r !== "lecture" && (S.meta.role_permissions[r] || []).includes(c.dataset.perm));
            c.disabled = locked;
          });
          $("#perm-hint", el).textContent = r === "admin" ? "Un administrateur a toujours tous les droits." : r === "lecture" ? "Un compte en lecture seule ne peut rien modifier." : "Cochez / décochez librement : ces droits remplacent ceux du profil.";
        };
        if (u) $$("[data-perm]", el).forEach((c) => { c.checked = u.perms.includes(c.dataset.perm); });
        apply(!u);
        role.onchange = () => apply(true);
      },
      onSubmit: async (d, el) => {
        if (!d.password) d.password = null;
        if (!u && d.color === "#000000") d.color = null;
        d.permissions = $$("[data-perm]", el).filter((c) => c.checked).map((c) => c.dataset.perm);
        if (d.role === "lecture") d.permissions = [];
        await api(u ? "PUT" : "POST", u ? `/api/users/${u.id}` : "/api/users", d);
        if (u && u.id === S.user.id) S.user = await GET("/api/auth/me");
      } });
  };
  $("#new-user").onclick = () => form();
  $$("[data-edit]", view).forEach((b) => b.onclick = () => form(users.find((u) => u.id === Number(b.dataset.edit))));
}

async function viewSlots(view) {
  const slots = await ref("slots", true);
  view.innerHTML = `<div class="page-head"><h1>Créneaux & écrans publicitaires</h1><div class="spacer"></div>
      <a class="btn" href="#/listes">Supports & catégories…</a><button class="btn primary" id="new-slot">+ Nouveau créneau</button></div>
    <div class="panel table-wrap"><table><thead><tr><th>Support</th><th>Position</th><th>Nom</th><th>Horaire</th><th>Capacité</th><th>Ordre</th><th>État</th><th></th></tr></thead><tbody>
    ${slots.map((s) => `<tr><td>${mediaBadge(s.media)}</td><td>${esc(catName(s.category))}</td><td class="title">${esc(s.name)}</td>
      <td class="num">${s.start_time ? `${s.start_time} – ${s.end_time}` : "—"}</td><td class="num">${s.capacity_sec} s</td><td class="num">${s.sort_order}</td>
      <td>${s.active ? `<span class="badge ok">Actif</span>` : `<span class="badge none">Inactif</span>`}</td>
      <td class="actions"><button class="btn small" data-edit="${s.id}">Modifier</button><button class="btn small danger" data-del="${s.id}">✕</button></td></tr>`).join("")}</tbody></table></div>
    <div class="panel"><div class="panel-body small muted">La <b>capacité</b> est la durée publicitaire maximale de l'écran par jour (en secondes). Le planning signale tout dépassement.
      Les supports (TV, Radio, Web, affichage…) et les positions se gèrent dans « Listes de référence ».</div></div>`;
  const form = (s = null) => {
    const sups = R("supports").filter((x) => x.active || x.code === s?.media);
    const catsFor = (m) => R("slot_categories").filter((c) => (c.active || c.code === s?.category) && (!c.parent || c.parent === m));
    const fields = [
      { name: "media", label: "Support *", type: "select", options: sups.map((x) => [x.code, x.name]) },
      { name: "category", label: "Position *", type: "select", options: [] },
      { name: "name", label: "Nom *", required: true, full: true },
      { name: "start_time", label: "Heure de début", type: "time" }, { name: "end_time", label: "Heure de fin", type: "time" },
      { name: "capacity_sec", label: "Capacité (secondes / jour)", type: "number", min: 0 }, { name: "sort_order", label: "Ordre d'affichage", type: "number" },
      { name: "active", label: "Créneau actif", type: "checkbox", full: true },
    ];
    formModal({ title: s ? `Modifier ${s.name}` : "Nouveau créneau", fields, values: s ? { ...s, active: !!s.active } : { media: sups[0]?.code, capacity_sec: 180, sort_order: 100, active: true },
      onMount: (el) => {
        const m = $("[name=media]", el), c = $("[name=category]", el);
        const sync = () => {
          const cur = c.value || s?.category;
          const list = catsFor(m.value);
          c.innerHTML = list.map((x) => `<option value="${esc(x.code)}" ${x.code === cur ? "selected" : ""}>${esc(x.name)}</option>`).join("") || `<option value="">— aucune position pour ce support —</option>`;
        };
        m.onchange = sync; sync();
      },
      onSubmit: async (d) => { await api(s ? "PUT" : "POST", s ? `/api/slots/${s.id}` : "/api/slots", d); } });
  };
  $("#new-slot").onclick = () => form();
  $$("[data-edit]", view).forEach((b) => b.onclick = () => form(slots.find((s) => s.id === Number(b.dataset.edit))));
  $$("[data-del]", view).forEach((b) => b.onclick = async () => {
    if (!(await confirmBox("Supprimer ce créneau ?", "Supprimer"))) return;
    try { await api("DELETE", `/api/slots/${b.dataset.del}`); toast("Créneau supprimé", "ok"); } catch (e) { toast(e.message, "error"); }
  });
}

/** Listes de référence : supports, positions d'écran, formats, langues de voix off, intitulés de poste. */
async function viewReference(view) {
  const lists = await GET("/api/reference");
  const kinds = S.meta.ref_kinds;
  const tab = S.filters.refTab && kinds[S.filters.refTab] ? S.filters.refTab : "supports";
  const items = lists[tab] || [];
  const coded = ["supports", "slot_categories", "voice_langs"].includes(tab);
  const help = {
    supports: "Supports de diffusion : Télévision, Radio… Ajoutez Web, réseaux sociaux, affichage, cinéma… Le code ne change plus après la création ; le nom peut être modifié à tout moment.",
    slot_categories: "Positions d'écran (Avant les Journaux, Après les Journaux, Dans les programmes…), rattachées à un support ou communes à tous.",
    formats: "Formats proposés sur les fiches de production. La durée par défaut remplit automatiquement la durée de la production.",
    voice_langs: "Langues proposées dans les cases « Voix off » des productions.",
    job_titles: "Intitulés de poste attribués aux utilisateurs (fonction des commerciaux, de la production…).",
  }[tab];
  view.innerHTML = `<div class="page-head"><h1>Listes de référence</h1><div class="spacer"></div><button class="btn primary" id="ref-new">+ Ajouter</button></div>
    <div class="panel"><div class="tabs">${Object.entries(kinds).map(([k, l]) => `<button data-tab="${k}" class="${k === tab ? "on" : ""}">${esc(l)} (${(lists[k] || []).length})</button>`).join("")}</div>
      <div class="panel-body small muted">${esc(help)}</div>
      <div class="table-wrap"><table><thead><tr><th>Nom</th>${coded ? "<th>Code</th>" : ""}${tab === "slot_categories" ? "<th>Support</th>" : ""}${tab === "formats" ? "<th>Durée</th>" : ""}${tab === "supports" ? "<th>Couleur</th>" : ""}<th>Ordre</th><th>État</th><th>Utilisé</th><th></th></tr></thead><tbody>
      ${items.map((it) => `<tr class="${it.active ? "" : "row-expired"}"><td class="title">${tab === "supports" ? mediaBadge(it.code) + " " : ""}${esc(it.name)}</td>
        ${coded ? `<td class="num small">${esc(it.code)}</td>` : ""}
        ${tab === "slot_categories" ? `<td>${it.parent ? mediaBadge(it.parent) : `<span class="muted small">tous</span>`}</td>` : ""}
        ${tab === "formats" ? `<td class="num">${it.duration_sec ? it.duration_sec + " s" : "—"}</td>` : ""}
        ${tab === "supports" ? `<td><span class="swatch" style="background:${esc(it.color || "#64748b")}"></span></td>` : ""}
        <td class="num">${it.sort_order}</td><td>${it.active ? `<span class="badge ok">Actif</span>` : `<span class="badge none">Désactivé</span>`}</td>
        <td class="num">${it.used || "—"}</td>
        <td class="actions"><button class="btn small" data-edit="${it.id}">Modifier</button>${it.used ? "" : `<button class="btn small danger" data-del="${it.id}">✕</button>`}</td></tr>`).join("") || `<tr><td colspan="8" class="empty">Liste vide</td></tr>`}
      </tbody></table></div></div>`;
  const form = (it = null) => {
    const fields = [
      { name: "name", label: "Nom *", required: true, full: !coded },
      ...(coded ? [{ name: "code", label: it ? "Code (ne peut plus changer)" : "Code * (ex. WEB, AFFICHAGE)", placeholder: "LETTRES_CHIFFRES" }] : []),
      ...(tab === "slot_categories" ? [{ name: "parent", label: "Support", type: "select", options: [["", "Tous les supports"], ...R("supports").map((x) => [x.code, x.name])] }] : []),
      ...(tab === "formats" ? [{ name: "duration_sec", label: "Durée par défaut (secondes)", type: "number", min: 1 }] : []),
      ...(tab === "supports" ? [{ name: "color", label: "Couleur", type: "color" }] : []),
      { name: "sort_order", label: "Ordre d'affichage", type: "number" },
      { name: "active", label: "Actif (proposé dans les listes)", type: "checkbox", full: true },
    ];
    formModal({ title: it ? `Modifier « ${it.name} »` : `Ajouter — ${kinds[tab]}`, fields,
      values: it ? { ...it, active: !!it.active } : { active: true, color: "#0ea5e9", sort_order: (items.at(-1)?.sort_order || 0) + 10 },
      onMount: (el) => { if (it && coded) $("[name=code]", el).disabled = true; },
      onSubmit: async (d) => {
        if (d.code) d.code = d.code.toUpperCase();
        if (!d.color) delete d.color;
        await api(it ? "PUT" : "POST", it ? `/api/reference/${tab}/${it.id}` : `/api/reference/${tab}`, d);
        await reloadMeta();
      } });
  };
  $$("[data-tab]", view).forEach((b) => b.onclick = () => { S.filters.refTab = b.dataset.tab; render(); });
  $("#ref-new").onclick = () => form();
  $$("[data-edit]", view).forEach((b) => b.onclick = () => form(items.find((x) => x.id === Number(b.dataset.edit))));
  $$("[data-del]", view).forEach((b) => b.onclick = async () => {
    const it = items.find((x) => x.id === Number(b.dataset.del));
    if (!(await confirmBox(`Supprimer « ${it.name} » de la liste ?`, "Supprimer"))) return;
    try { await api("DELETE", `/api/reference/${tab}/${it.id}`); await reloadMeta(); toast("Supprimé", "ok"); render(); } catch (e) { toast(e.message, "error"); }
  });
}

// ====================================================================== Événements annuels
const MONTHS_SHORT = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."];

/** Carte d'un événement qui approche : grande date, nom, période, compte à rebours. */
function eventCard(e) {
  const d = parseISO(e.start);
  const when = e.end !== e.start ? `${weekday(e.start)} ${fmtDate(e.start)} → ${weekday(e.end)} ${fmtDate(e.end)}` : `${weekday(e.start)} ${fmtDate(e.start)}`;
  const est = e.kind === "HIJRI" && !e.corrected;
  const count = e.level === "now" ? `<b>En cours</b><span>jusqu'au ${fmtDate(e.end).slice(0, 5)}</span>`
    : `<b>J-${e.days_left}</b><span>${e.days_left === 1 ? "demain" : `dans ${e.days_left} jours`}</span>`;
  return `<div class="ev-card ${e.level}" style="--ec:${esc(e.color)}" data-go-ev="1" title="${esc(e.message || "")}">
    <div class="ev-date"><b>${d.getDate()}</b><span>${MONTHS_SHORT[d.getMonth()]}</span><i>${d.getFullYear()}</i></div>
    <div class="ev-body"><div class="ev-name">${esc(e.name)}</div>
      <div class="ev-when">${when}${est ? ` <span class="badge warning" title="Date calculée (calendrier hégirien) : à confirmer">estimée</span>` : ""}</div>
      ${e.notes ? `<div class="ev-notes-txt">${esc(e.notes)}</div>` : ""}</div>
    <div class="ev-count">${count}</div></div>`;
}

function eventsPanel(list) {
  return `<div class="panel ev-panel"><div class="panel-head"><h2>★ Événements à venir</h2>
      <span class="muted small">fêtes et temps forts annoncés selon le préavis de chacun (1 ou 2 mois…)</span><div class="spacer"></div>
      <a href="#/evenements" class="small">Tous les événements →</a></div>
    ${list.length ? `<div class="ev-grid">${list.map(eventCard).join("")}</div>` : `<div class="empty">Aucun événement annoncé pour le moment</div>`}</div>`;
}

/** Planning : événements de la période affichée, en bas du planning. */
function planEventsBanner(data) {
  const seen = new Map();
  for (const d of Object.keys(data.events || {}).sort()) for (const e of data.events[d]) {
    const cur = seen.get(e.event_id) || { ...e, from: d };
    cur.to = d; seen.set(e.event_id, cur);
  }
  if (!seen.size) return "";
  return `<div class="panel ev-panel no-print"><div class="panel-head"><h2>★ Événements sur la période</h2><div class="spacer"></div><a href="#/evenements" class="small">Événements annuels →</a></div>
    <div class="ev-list">${[...seen.values()].map((e) => `<div class="ev-line" style="--ec:${esc(e.color)}"><i></i><b>${esc(e.name)}</b>
      <span class="muted">${e.from === e.to ? `${weekday(e.from)} ${fmtDate(e.from)}` : `du ${weekday(e.from)} ${fmtDate(e.from)} au ${weekday(e.to)} ${fmtDate(e.to)}`}${e.days > 1 ? ` · ${e.days} jours au total` : ""}</span></div>`).join("")}</div></div>`;
}

let _evShown = false;
async function eventsReminder() {
  await refreshEventsBadge();
  if (_evShown) return;
  _evShown = true;
  const n = S.eventNotes || [];
  const soon = n.filter((e) => e.level !== "notice").slice(0, 2);  // en cours ou dans moins d'un mois
  soon.forEach((e) => toast(`★ ${e.name} : ${e.message}`, "ok"));
}

async function refreshEventsBadge() {
  try { S.eventNotes = await GET("/api/events/notifications"); } catch { S.eventNotes = []; }
  const a = $('#nav a[data-path="evenements"] .count');
  if (a) { a.textContent = S.eventNotes.length; a.classList.toggle("hidden", !S.eventNotes.length); }
}

async function viewEvents(view) {
  const [evs, notes, prods] = await Promise.all([GET("/api/events"), GET("/api/events/notifications"), GET("/api/productions")]);
  const editable = can.events();
  const today = iso(new Date());
  const rec = prods.filter((p) => p.recur && p.diffusion_status !== "TERMINEE");
  view.innerHTML = `<div class="page-head"><h1>Événements annuels</h1><span class="muted">Fêtes, temps forts et vidéos qui reviennent</span><div class="spacer"></div>
      ${can.diffusion() ? `<button class="btn" id="ev-monthly">↻ Vidéo chaque mois</button>` : ""}
      ${editable ? `<button class="btn primary" id="ev-new">+ Nouvel événement</button>` : ""}</div>
    <div class="panel table-wrap"><table><thead><tr><th>Événement</th><th>Règle</th><th>Prochaine date</th><th>Durée</th><th>Préavis</th><th>Vidéos</th><th>État</th><th></th></tr></thead><tbody>
    ${evs.map((e) => {
      const n = e.next;
      const left = n ? Math.round((parseISO(n.start) - parseISO(today)) / 86400000) : null;
      return `<tr class="${e.active ? "" : "row-expired"}"><td><span class="swatch" style="background:${esc(e.color)}"></span> <b>${esc(e.name)}</b>${e.notes ? `<div class="sub">${esc(e.notes)}</div>` : ""}</td>
        <td class="small">${e.kind === "HIJRI" ? `<span class="badge none">Hégirien</span> ` : ""}${esc(e.date_label)}</td>
        <td>${n ? `<b>${weekday(n.start)} ${fmtDate(n.start)}</b>${n.end !== n.start ? ` → ${fmtDate(n.end)}` : ""}
          ${n.corrected ? `<span class="badge ok" title="${esc(n.override_note || "")}">date corrigée</span>` : e.kind === "HIJRI" ? `<span class="badge warning" title="Date calculée (calendrier hégirien tabulaire) : à confirmer selon l'annonce officielle">estimée</span>` : ""}
          <div class="sub">${left > 0 ? `dans ${left} jour(s)` : left !== null && left <= 0 ? "en cours" : ""}</div>` : "—"}</td>
        <td class="num">${e.duration_days} j</td><td class="num">${e.notice_days ? `${e.notice_days} j${e.notice_days >= 55 ? " (2 mois)" : e.notice_days >= 28 ? " (1 mois)" : ""}` : "aucun"}</td>
        <td class="num">${e.productions ? `<span class="badge ok">${e.productions}</span>` : `<span class="muted">0</span>`}</td>
        <td>${e.active ? `<span class="badge ok">Actif</span>` : `<span class="badge none">Désactivé</span>`}</td>
        <td class="actions">${can.diffusion() && e.active ? `<button class="btn small" data-ev-prog="${e.id}" title="Faire passer une vidéo pendant cet événement, chaque année">▶ Programmer une vidéo</button>` : ""}${editable ? `${e.kind === "HIJRI" || e.occurrences.length ? `<button class="btn small" data-fix="${e.id}">Corriger une date</button>` : ""}<button class="btn small" data-edit="${e.id}">Modifier</button><button class="btn small danger" data-del="${e.id}">✕</button>` : ""}</td></tr>`;
    }).join("") || `<tr><td colspan="8" class="empty">Aucun événement</td></tr>`}</tbody></table></div>
    <div class="panel"><div class="panel-head"><h2>↻ Vidéos qui reviennent</h2><span class="muted small">chaque mois à dates fixes ou pendant un événement annuel</span></div>
      ${rec.length ? `<div class="table-wrap"><table><thead><tr><th>Support</th><th>Production</th><th>Répétition</th><th>Période</th><th>Prochain passage</th><th>Diffusion</th></tr></thead><tbody>
        ${rec.map((p) => `<tr class="click" data-prod="${p.id}"><td>${mediaBadge(p.media)}</td>
          <td><div class="title">${esc(p.title)}</div><div class="sub">${esc(p.client_name)} · ${p.duration_sec}s · ${p.placements.map((x) => esc(x.slot_name)).join(", ") || "aucun écran"}</div></td>
          <td><span class="recur">↻ ${esc(p.recur.label)}</span><div class="sub">${p.recur.days} jour(s) sur la période</div></td>
          <td class="num small">${fmtDate(p.start_date)} → <b>${fmtDate(p.end_date)}</b></td>
          <td class="num">${p.recur.today ? `<span class="badge EN_COURS live">aujourd'hui</span>` : p.recur.next ? `${weekday(p.recur.next)} ${fmtDate(p.recur.next)}` : "—"}</td>
          <td>${diffBadge(p.diffusion_status)}</td></tr>`).join("")}</tbody></table></div>`
        : `<div class="empty">Aucune vidéo répétée. ${can.diffusion() ? "Utilisez « ↻ Vidéo chaque mois » (ex. du 15 au 20 de chaque mois) ou « ▶ Programmer une vidéo » sur un événement." : ""}</div>`}
    </div>
    <div class="panel"><div class="panel-body small muted">Les fêtes du calendrier hégirien (Ramadan, Aïd el-Fitr, Aïd el-Adha…) sont <b>calculées automatiquement</b> chaque année.
      Le début réel dépend de l'observation du croissant lunaire : quand la date officielle est annoncée, utilisez « Corriger une date » pour l'année concernée.
      Une <b>notification</b> apparaît sur le tableau de bord et dans le planning dès que l'événement entre dans son délai de préavis (1 ou 2 mois…).
      Une vidéo programmée « pendant un événement » passe automatiquement chaque année aux dates de l'événement, dans sa période de diffusion.</div></div>
    ${eventsPanel(notes)}`;

  const form = (e = null) => {
    const fields = [
      { name: "name", label: "Nom *", required: true, full: true },
      { name: "kind", label: "Calendrier", type: "select", options: [["FIXE", "Date fixe (calendrier grégorien)"], ["HIJRI", "Calendrier hégirien (Ramadan, Aïd…)"]] },
      { name: "month", label: "Mois *", type: "select", options: [], num: true },
      { name: "day", label: "Jour *", type: "number", min: 1, max: 31, required: true },
      { name: "duration_days", label: "Durée (jours)", type: "number", min: 1, max: 60 },
      { name: "notice_days", label: "Prévenir à l'avance", type: "select", options: [[60, "2 mois avant"], [45, "6 semaines avant"], [30, "1 mois avant"], [15, "2 semaines avant"], [7, "1 semaine avant"], [0, "Pas de notification"]], num: true },
      { name: "color", label: "Couleur", type: "color" },
      { name: "notes", label: "Notes (ex. offres spéciales à préparer)", type: "textarea", full: true },
      { name: "active", label: "Actif", type: "checkbox", full: true },
    ];
    formModal({ title: e ? `Modifier « ${e.name} »` : "Nouvel événement annuel", fields,
      values: e ? { ...e, active: !!e.active } : { kind: "FIXE", month: 6, day: 27, duration_days: 1, notice_days: 60, color: "#0d9488", active: true },
      onMount: (el) => {
        const k = $("[name=kind]", el), m = $("[name=month]", el);
        const sync = () => {
          const cur = Number(m.value) || e?.month || 6;
          const names = k.value === "HIJRI" ? S.meta.hijri_months : MONTHS.map((x) => x[0].toUpperCase() + x.slice(1));
          m.innerHTML = names.map((n, i) => `<option value="${i + 1}" ${i + 1 === cur ? "selected" : ""}>${esc(n)}</option>`).join("");
        };
        k.onchange = sync; sync();
        if (e && ![60, 45, 30, 15, 7, 0].includes(e.notice_days)) $("[name=notice_days]", el).insertAdjacentHTML("beforeend", `<option value="${e.notice_days}" selected>${e.notice_days} jours avant</option>`);
      },
      onSubmit: async (d) => { await api(e ? "PUT" : "POST", e ? `/api/events/${e.id}` : "/api/events", d); refreshEventsBadge(); } });
  };
  const fix = (e) => {
    const occ = e.occurrences.filter((o) => o.end >= iso(addDays(new Date(), -400)));
    modal({ title: `Corriger une date — ${e.name}`, wide: true,
      body: `<p class="small muted" style="margin-top:0">${e.kind === "HIJRI" ? "Date calculée avec le calendrier hégirien ; corrigez-la quand la date officielle est annoncée (observation du croissant)." : "Corrigez la date d'une année particulière (ex. jour férié déplacé)."}</p>
        <table class="vo-table"><thead><tr><th>Année</th><th>Date calculée</th><th>Date retenue</th><th>Note</th><th></th></tr></thead><tbody>
        ${occ.map((o) => `<tr><td><b>${o.occ_year}${e.kind === "HIJRI" ? " H" : ""}</b></td><td class="num">${fmtDate(o.computed)}</td>
          <td><input type="date" data-y="${o.occ_year}" value="${o.start}"></td><td><input data-note="${o.occ_year}" value="${esc(o.override_note)}" placeholder="ex. annonce officielle"></td>
          <td class="actions"><button class="btn small primary" data-save="${o.occ_year}">Enregistrer</button>${o.corrected ? `<button class="btn small" data-reset="${o.occ_year}">Date calculée</button>` : ""}</td></tr>`).join("")}</tbody></table>`,
      buttons: [{ label: "Fermer" }],
      onMount: (el, close) => {
        const send = async (y, start) => {
          try { await api("PUT", `/api/events/${e.id}/override`, { occ_year: Number(y), start_date: start, note: $(`[data-note="${y}"]`, el).value }); toast("Date enregistrée", "ok"); close(); refreshEventsBadge(); }
          catch (err) { toast(err.message, "error"); }
        };
        $$("[data-save]", el).forEach((b) => b.onclick = () => send(b.dataset.save, $(`[data-y="${b.dataset.save}"]`, el).value || null));
        $$("[data-reset]", el).forEach((b) => b.onclick = () => send(b.dataset.reset, null));
      } });
  };
  $("#ev-new") && ($("#ev-new").onclick = () => form());
  $("#ev-monthly") && ($("#ev-monthly").onclick = () => pickForDiffusion({ recur_kind: "MENSUEL", recur_from: 15, recur_to: 20 }, "Vidéo qui revient chaque mois — choisir la production"));
  $$("[data-ev-prog]", view).forEach((b) => b.onclick = () => {
    const e = evs.find((x) => x.id === Number(b.dataset.evProg));
    pickForDiffusion({ recur_kind: "EVENEMENT", recur_event_id: e.id }, `Vidéo pendant « ${e.name} » — choisir la production`);
  });
  $$("[data-go-ev]", view).forEach((el) => el.onclick = () => el.scrollIntoView({ behavior: "smooth", block: "center" }));
  bindRows(view);
  $$("[data-edit]", view).forEach((b) => b.onclick = () => form(evs.find((x) => x.id === Number(b.dataset.edit))));
  $$("[data-fix]", view).forEach((b) => b.onclick = () => fix(evs.find((x) => x.id === Number(b.dataset.fix))));
  $$("[data-del]", view).forEach((b) => b.onclick = async () => {
    const e = evs.find((x) => x.id === Number(b.dataset.del));
    if (!(await confirmBox(`Supprimer l'événement « ${e.name} » ?`, "Supprimer"))) return;
    try { await api("DELETE", `/api/events/${e.id}`); toast("Événement supprimé", "ok"); refreshEventsBadge(); } catch (err) { toast(err.message, "error"); }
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
