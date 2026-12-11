/* RégieMédia — module « Contrats annuels » : contrats des clients, alerte de renouvellement sur le tableau de bord.
   Chargé après app.js : il ajoute sa page au menu et complète le tableau de bord et la fiche client. */
"use strict";

const CONTRACT_STATUS = { A_VENIR: "Pas encore commencé", EN_COURS: "En cours", A_RENOUVELER: "À renouveler", EXPIRE: "Expiré", RENOUVELE: "Renouvelé" };
const CONTRACT_CLS = { A_VENIR: "none", EN_COURS: "ok", A_RENOUVELER: "warning", EXPIRE: "expired", RENOUVELE: "TERMINE" };
const NOTICE_OPTIONS = [[90, "3 mois avant"], [60, "2 mois avant"], [45, "6 semaines avant"], [30, "1 mois avant"], [15, "2 semaines avant"]];

const money = (v) => (v == null || v === "" ? "—" : Number(v).toLocaleString("fr-FR") + " FDJ");
const contractStatus = (c) => `<span class="badge ${CONTRACT_CLS[c.status] || ""}">${esc(CONTRACT_STATUS[c.status] || c.status)}</span>`;
const daysBadge = (c) => (c.status === "RENOUVELE" ? "" : `<span class="badge ${c.level}">${esc(c.label)}</span>`);
const contractName = (c) => esc(c.reference || c.title || "Contrat annuel");
function addYear(iso0) { const d = parseISO(iso0); const e = new Date(d.getFullYear() + 1, d.getMonth(), d.getDate() - 1); return iso(e); }

// ---------------------------------------------------------------- Menu
(() => {
  const i = ROUTES.findIndex((r) => r.path === "campagnes");
  ROUTES.splice(i + 1, 0, { path: "contrats", label: "Contrats annuels", ico: "▤", view: viewContracts });
})();

async function refreshContractsBadge(list) {
  try { S.contractAlerts = list || await GET("/api/contracts/alerts"); } catch { S.contractAlerts = []; }
  const a = $('#nav a[data-path="contrats"] .count');
  if (a) { a.textContent = S.contractAlerts.length; a.classList.toggle("hidden", !S.contractAlerts.length); }
  return S.contractAlerts;
}

// ---------------------------------------------------------------- Tableau de bord : alerte de renouvellement
/** Carte d'alerte : jours restants, client, contact à appeler et actions. */
function contractAlertCard(c) {
  const left = c.days_left;
  const big = left < 0 ? `<b>Expiré</b><span>depuis ${-left} j</span>` : left === 0 ? `<b>Aujourd'hui</b><span>dernier jour</span>` : `<b>J-${left}</b><span>${left === 1 ? "demain" : `${left} jours restants`}</span>`;
  const who = c.contact_name ? `<b>${esc(c.contact_name)}</b>` : `le client`;
  const how = [c.phone ? `<a href="tel:${esc(c.phone.replace(/\s/g, ""))}">☎ ${esc(c.phone)}</a>` : "", c.email ? `<a href="mailto:${esc(c.email)}">✉ ${esc(c.email)}</a>` : ""].filter(Boolean).join(" · ");
  const msg = left < 0
    ? `Le contrat a expiré le ${fmtDate(c.end_date)} sans être renouvelé : contactez ${who} au plus vite pour proposer le renouvellement.`
    : `Le contrat se termine ${left === 0 ? "aujourd'hui" : `dans <b>${left} jour${left > 1 ? "s" : ""}</b>, le ${fmtDate(c.end_date)}`} : contactez ${who} pour le renouveler.`;
  return `<div class="ct-alert ${c.level}">
    <div class="ct-count">${big}</div>
    <div class="ct-body"><div class="ct-title"><a href="#/clients/${c.client_id}">${esc(c.client_name)}</a> <span class="muted small">· ${contractName(c)}</span></div>
      <div class="ct-msg">${msg}</div>
      ${how ? `<div class="ct-how small">${how}</div>` : ""}</div>
    <div class="ct-actions">${can.clients() ? `<button class="btn small primary" data-ct-renew="${c.id}">↻ Renouveler</button>` : ""}
      ${can.prospection() ? `<button class="btn small" data-ct-visit="${c.id}">◎ Planifier un rendez-vous</button>` : ""}
      <button class="btn small ghost" data-ct-open="${c.id}">Détails</button></div>
  </div>`;
}

function contractAlertsPanel(list) {
  if (!list.length) return "";
  return `<div class="panel ct-panel"><div class="panel-head"><h2>▤ Contrats annuels à renouveler</h2>
      <span class="muted small">${list.length} contrat(s) arrivent à échéance — contactez les clients avant l'expiration</span>
      <div class="spacer"></div><a href="#/contrats" class="small">Tous les contrats →</a></div>
    <div class="ct-list">${list.map(contractAlertCard).join("")}</div></div>`;
}

function bindContractActions(root, list) {
  const find = (id) => list.find((c) => c.id === Number(id));
  $$("[data-ct-renew]", root).forEach((b) => b.onclick = (e) => { e.stopPropagation(); renewForm(find(b.dataset.ctRenew)); });
  $$("[data-ct-open]", root).forEach((b) => b.onclick = (e) => { e.stopPropagation(); openContract(Number(b.dataset.ctOpen)); });
  $$("[data-ct-visit]", root).forEach((b) => b.onclick = (e) => {
    e.stopPropagation();
    const c = find(b.dataset.ctVisit);
    visitForm(null, { client_id: c.client_id, contact_name: c.contact_name || "", phone: c.phone || "",
      objective: `Renouvellement du contrat annuel ${c.reference || c.title || ""} (fin le ${fmtDate(c.end_date)})`.replace(/\s+/g, " ") });
  });
}

(() => {
  const dash = ROUTES.find((r) => r.path === "tableau-de-bord");
  const base = dash.view;
  dash.view = async (view, param) => {
    const [, list] = await Promise.all([base(view, param), refreshContractsBadge()]);
    if (!list.length) return;
    // KPI + panneau juste sous les indicateurs : c'est une action commerciale à ne pas manquer
    const urgent = list.filter((c) => c.days_left <= 15).length;
    $(".kpis", view)?.insertAdjacentHTML("beforeend", `<div class="kpi ${urgent ? "alert" : "warn"}" data-go-ct="1"><div class="label">Contrats à renouveler</div>
      <div class="value">${list.length}</div><div class="hint">${urgent ? `${urgent} dans moins de 15 j` : `le plus proche : J-${Math.max(0, list[0].days_left)}`}</div></div>`);
    $(".kpis", view)?.insertAdjacentHTML("afterend", contractAlertsPanel(list));
    $("[data-go-ct]", view) && ($("[data-go-ct]", view).onclick = () => go("#/contrats"));
    bindContractActions(view, list);
  };
})();

// Rappel à la connexion pour les contrats qui expirent dans moins de 15 jours
(() => {
  const base = eventsReminder;
  let shown = false;
  eventsReminder = async (...a) => {
    await base(...a);
    const list = await refreshContractsBadge();
    if (shown) return;
    shown = true;
    list.filter((c) => c.days_left <= 15).slice(0, 2).forEach((c) =>
      toast(`▤ Contrat ${c.client_name} : ${c.days_left < 0 ? "expiré" : c.days_left === 0 ? "expire aujourd'hui" : `expire dans ${c.days_left} j`} — à renouveler`, "error"));
  };
})();

// ---------------------------------------------------------------- Fiche client : ses contrats
(() => {
  const r = ROUTES.find((x) => x.path === "clients");
  const base = r.view;
  r.view = async (view, param) => {
    await base(view, param);
    if (!param) return;
    const list = await GET(`/api/contracts?client_id=${Number(param)}`);
    view.insertAdjacentHTML("beforeend", `<div class="panel" style="margin-top:16px"><div class="panel-head"><h2>Contrats annuels (${list.length})</h2><div class="spacer"></div>
      ${can.clients() ? `<button class="btn small" id="ct-new-client">+ Contrat annuel</button>` : ""}</div>${contractsTable(list, false)}</div>`);
    $("#ct-new-client") && ($("#ct-new-client").onclick = () => contractForm(null, { client_id: Number(param) }));
    bindContractRows(view);
  };
})();

// ---------------------------------------------------------------- Page « Contrats annuels »
function contractsTable(list, withClient = true) {
  if (!list.length) return `<div class="empty">Aucun contrat annuel</div>`;
  return `<div class="table-wrap"><table><thead><tr>${withClient ? "<th>Client</th>" : ""}<th>Contrat</th><th>Période</th><th>Avancement</th><th>Montant</th><th>État</th><th>Échéance</th></tr></thead><tbody>
    ${list.map((c) => `<tr class="click ${c.status === "EXPIRE" ? "row-expired" : ""}" data-ct="${c.id}">
      ${withClient ? `<td><div class="title">${esc(c.client_name)}</div><div class="sub">${esc(c.contact_name || "")}${c.phone ? " · " + esc(c.phone) : ""}</div></td>` : ""}
      <td><div class="title">${contractName(c)}</div>${c.title && c.reference ? `<div class="sub">${esc(c.title)}</div>` : ""}</td>
      <td class="num small">${fmtDate(c.start_date)} → <b>${fmtDate(c.end_date)}</b></td>
      <td><div class="ct-bar ${c.level}"><span style="width:${c.progress}%"></span></div></td>
      <td class="num">${money(c.amount)}</td>
      <td>${contractStatus(c)}${c.renewed_by_reference || c.renewed_by_start ? `<div class="sub">→ ${esc(c.renewed_by_reference || "")} dès le ${fmtDate(c.renewed_by_start)}</div>` : ""}</td>
      <td>${daysBadge(c)}</td></tr>`).join("")}</tbody></table></div>`;
}
function bindContractRows(root) { $$("[data-ct]", root).forEach((r) => r.onclick = (e) => { e.stopPropagation(); openContract(Number(r.dataset.ct)); }); }

async function viewContracts(view) {
  const f = S.filters.contracts || (S.filters.contracts = { q: "", status: "", archived: false });
  const [list, alerts] = await Promise.all([GET(`/api/contracts?archived=${f.archived}`), refreshContractsBadge()]);
  const counts = Object.fromEntries(Object.keys(CONTRACT_STATUS).map((k) => [k, list.filter((c) => c.status === k).length]));
  view.innerHTML = `
    <div class="page-head"><h1>Contrats annuels</h1><span class="muted">Clients sous contrat et renouvellements</span><div class="spacer"></div>
      ${can.clients() ? `<button class="btn primary" id="ct-new">+ Nouveau contrat</button>` : ""}</div>
    ${contractAlertsPanel(alerts)}
    <div class="toolbar" style="margin-top:16px">
      <div class="seg wrap" id="ct-status">${[["", `Tous (${list.length})`], ["A_RENOUVELER", `À renouveler (${counts.A_RENOUVELER})`], ["EN_COURS", `En cours (${counts.EN_COURS})`],
        ["A_VENIR", `À venir (${counts.A_VENIR})`], ["EXPIRE", `Expirés (${counts.EXPIRE})`], ["RENOUVELE", `Renouvelés (${counts.RENOUVELE})`]].map(([v, l]) => `<button data-v="${v}" class="${f.status === v ? "on" : ""}">${l}</button>`).join("")}</div>
      <input type="search" id="ct-q" placeholder="Filtrer : client, référence, objet…" value="${esc(f.q)}" class="grow-input">
      <label class="inline"><input type="checkbox" id="ct-arch" ${f.archived ? "checked" : ""}> Archivés</label>
    </div>
    <div class="panel" id="ct-table"></div>
    <div class="panel"><div class="panel-body small muted">Chaque contrat a un <b>préavis</b> (2 mois par défaut) : dès qu'il entre dans cette période, il apparaît en haut du
      tableau de bord avec le nombre de jours restants et le contact du client. « Renouveler » crée le contrat de l'année suivante et arrête l'alerte.</div></div>`;
  const draw = () => {
    const q = f.q.toLowerCase();
    const items = list.filter((c) => (!f.status || c.status === f.status) && (!q || [c.client_name, c.reference, c.title, c.contact_name, c.notes].join(" ").toLowerCase().includes(q)));
    $("#ct-table").innerHTML = contractsTable(items);
    bindContractRows(view);
  };
  draw();
  bindContractActions(view, alerts);
  $$("#ct-status button").forEach((b) => b.onclick = () => { f.status = b.dataset.v; $$("#ct-status button").forEach((x) => x.classList.toggle("on", x === b)); draw(); });
  $("#ct-q").oninput = debounce((e) => { f.q = e.target.value; draw(); }, 120);
  $("#ct-arch").onchange = (e) => { f.archived = e.target.checked; render(); };
  $("#ct-new") && ($("#ct-new").onclick = () => contractForm());
}

async function openContract(id) {
  const c = await GET(`/api/contracts/${id}`);
  const btns = [];
  if (can.admin()) btns.push({ label: "Supprimer", cls: "danger", left: true, action: async () => {
    if (!(await confirmBox(`Supprimer définitivement le contrat ${c.reference || ""} de ${c.client_name} ?`, "Supprimer"))) return false;
    await api("DELETE", `/api/contracts/${id}`); toast("Contrat supprimé", "ok"); } });
  if (can.clients()) {
    btns.push({ label: c.archived ? "Désarchiver" : "Archiver", left: true, action: async () => { await api("POST", `/api/contracts/${id}/archive?archived=${!c.archived}`); toast("Fait", "ok"); } });
    btns.push({ label: "Modifier", action: () => { contractForm(c); } });
    if (!c.renewed_by_id) btns.push({ label: "↻ Renouveler", cls: "primary", action: () => { renewForm(c); } });
  }
  if (!btns.some((b) => !b.left)) btns.push({ label: "Fermer" });
  modal({
    title: `${c.client_name} — ${c.reference || c.title || "Contrat annuel"}`, wide: true, buttons: btns,
    body: `<div class="ct-head ${c.level}">${contractStatus(c)} ${daysBadge(c)}<div class="ct-bar ${c.level}" style="flex:1"><span style="width:${c.progress}%"></span></div></div>
      <dl class="props">
        <dt>Client</dt><dd><a href="#/clients/${c.client_id}" data-close-link>${esc(c.client_name)}</a></dd>
        <dt>Contact</dt><dd>${esc(c.contact_name || "—")}${c.phone ? ` · <a href="tel:${esc(c.phone.replace(/\s/g, ""))}">${esc(c.phone)}</a>` : ""}${c.email ? ` · <a href="mailto:${esc(c.email)}">${esc(c.email)}</a>` : ""}</dd>
        <dt>Référence</dt><dd class="num">${esc(c.reference || "—")}</dd><dt>Objet</dt><dd>${esc(c.title || "—")}</dd>
        <dt>Période</dt><dd class="num">${fmtDate(c.start_date)} → <b>${fmtDate(c.end_date)}</b></dd>
        <dt>Montant</dt><dd class="num">${money(c.amount)}</dd>
        <dt>Alerte</dt><dd>${c.notice_days} jours avant la fin</dd>
        ${c.renewed_by_id ? `<dt>Renouvelé par</dt><dd><a data-ct-go="${c.renewed_by_id}">${esc(c.renewed_by_reference || "nouveau contrat")}</a> à partir du ${fmtDate(c.renewed_by_start)}</dd>` : ""}
        ${c.previous.length ? `<dt>Renouvelle</dt><dd>${c.previous.map((p) => `<a data-ct-go="${p.id}">${esc(p.reference || "contrat précédent")}</a> (${fmtDate(p.start_date)} → ${fmtDate(p.end_date)})`).join("<br>")}</dd>` : ""}
        <dt>Notes</dt><dd style="white-space:pre-wrap">${esc(c.notes || "—")}</dd>
      </dl>`,
    onMount: (el, close) => {
      $$("[data-close-link]", el).forEach((a) => a.addEventListener("click", close));
      $$("[data-ct-go]", el).forEach((a) => a.onclick = () => { close(); openContract(Number(a.dataset.ctGo)); });
    },
  });
}

async function contractForm(c = null, preset = {}) {
  const clients = await ref("clients", true);
  if (!clients.length) { toast("Créez d'abord un client.", "error"); return; }
  const start0 = iso(new Date());
  const fields = [
    { name: "client_id", label: "Client *", type: "select", options: clients.map((x) => [x.id, x.name]), required: true, num: true, full: true },
    { name: "reference", label: "Référence du contrat", placeholder: "ex. CA-2027-001" },
    { name: "title", label: "Objet", placeholder: "ex. Contrat annuel TV + Radio" },
    { name: "start_date", label: "Date de début *", type: "date", required: true },
    { name: "end_date", label: "Date de fin *", type: "date", required: true },
    { name: "amount", label: "Montant annuel", type: "number", min: 0, step: "any" },
    { name: "notice_days", label: "Prévenir avant la fin", type: "select", options: NOTICE_OPTIONS, num: true },
    { name: "notes", label: "Notes (conditions, écrans inclus…)", type: "textarea", full: true },
  ];
  const values = c || { client_id: clients[0].id, start_date: start0, end_date: addYear(start0), notice_days: 60, ...preset };
  if (c && !NOTICE_OPTIONS.some(([v]) => v === c.notice_days)) fields[6].options = [...NOTICE_OPTIONS, [c.notice_days, `${c.notice_days} jours avant`]];
  formModal({ title: c ? "Modifier le contrat annuel" : "Nouveau contrat annuel", fields, values,
    onMount: (el) => {
      const s = $("[name=start_date]", el), e = $("[name=end_date]", el);
      s.addEventListener("change", () => { if (s.value && (!c || !e.value || e.value <= s.value)) e.value = addYear(s.value); });
    },
    onSubmit: async (d) => {
      if (d.end_date && d.start_date && d.end_date <= d.start_date) throw new Error("La date de fin doit être après la date de début");
      await api(c ? "PUT" : "POST", c ? `/api/contracts/${c.id}` : "/api/contracts", d);
    } });
}

function renewForm(c) {
  const start = iso(addDays(parseISO(c.end_date), 1));
  const fields = [
    { name: "start_date", label: "Début du nouveau contrat", type: "date", required: true },
    { name: "end_date", label: "Fin du nouveau contrat", type: "date", required: true },
    { name: "reference", label: "Nouvelle référence" },
    { name: "amount", label: "Montant annuel", type: "number", min: 0, step: "any" },
    { name: "notes", label: "Notes (conditions négociées…)", type: "textarea", full: true },
  ];
  modal({
    title: `Renouveler le contrat de ${c.client_name}`, wide: true,
    body: `<p class="muted small" style="margin-top:0">Contrat actuel : ${contractName(c)}, du ${fmtDate(c.start_date)} au <b>${fmtDate(c.end_date)}</b> ${daysBadge(c)}.
      Le nouveau contrat est enregistré et l'alerte de renouvellement disparaît du tableau de bord.</p>${fieldsHTML(fields, { start_date: start, end_date: addYear(start), reference: c.reference, amount: c.amount })}`,
    onMount: (el) => { const s = $("[name=start_date]", el); s.addEventListener("change", () => { if (s.value) $("[name=end_date]", el).value = addYear(s.value); }); },
    buttons: [{ label: "Annuler" }, { label: "Enregistrer le renouvellement", cls: "primary", action: async (el) => {
      const d = readForm(el, fields);
      if (d.end_date <= d.start_date) throw new Error("La date de fin doit être après la date de début");
      const n = await api("POST", `/api/contracts/${c.id}/renew`, d);
      toast(`Contrat renouvelé jusqu'au ${fmtDate(n.end_date)}`, "ok");
    } }],
  });
}
