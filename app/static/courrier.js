/* RégieMédia — module « Courrier arrivé » : enregistrement, scan par téléphone ou texte collé, suivi du traitement.
   Chargé avant app.js : il n'utilise les fonctions communes (api, modal, esc…) qu'au moment des appels. */
"use strict";

const MAIL_STAGES = ["RECU", "ATTRIBUE", "EN_COURS", "ATTENTE", "TRAITE"];
const MAIL_STAGE_LABEL = { RECU: "Reçu / enregistré", ATTRIBUE: "Attribué", EN_COURS: "En traitement", ATTENTE: "En attente de retour", TRAITE: "Traité / classé" };
const MAIL_STAGE_SHORT = { RECU: "Reçu", ATTRIBUE: "Attribué", EN_COURS: "En traitement", ATTENTE: "En attente", TRAITE: "Traité" };
const MAIL_QUICK = [["", "Tous"], ["ouverts", "À traiter"], ["mes", "Mes courriers"], ["retard", "En retard"], ["TRAITE", "Traités"]];

const canEditMail = () => can.production();
const fileUrl = (f, download = false) => `/api/mails/files/${f.id}?token=${encodeURIComponent(S.token)}${download ? "&download=true" : ""}`;
const isImage = (f) => /^image\/(jpeg|png|webp)/.test(f.mime || "");

/** Barre de progression du traitement (5 étapes). */
function mailProgress(m, labels = true) {
  const idx = MAIL_STAGES.indexOf(m.stage);
  return `<div class="stepper ${m.alert.level}">${MAIL_STAGES.map((s, i) => `<div class="step ${i < idx || m.stage === "TRAITE" ? "done" : i === idx ? "cur" : ""}"></div>`).join("")}</div>
    ${labels ? `<div class="step-labels">${MAIL_STAGES.map((s, i) => `<span class="${i === idx ? "cur" : ""}">${MAIL_STAGE_SHORT[s]}</span>`).join("")}</div>` : ""}`;
}

function mailRow(m) {
  return `<div class="mail-row ${m.priority === "URGENTE" ? "urgent" : ""}" data-mail="${m.id}">
    <div class="mr-ref"><b class="num">${esc(m.reference)}</b><span class="muted small">${fmtDate(m.received_date)}</span></div>
    <div class="mr-main"><div class="title">${m.priority === "URGENTE" ? `<span class="badge error">Urgent</span> ` : ""}${esc(m.subject)}</div>
      <div class="sub">${esc(m.sender || "")}${m.client_name && m.client_name !== m.sender ? `${m.sender ? " · " : ""}<b>${esc(m.client_name)}</b>` : ""}${m.campaign_name ? ` · ◆ ${esc(m.campaign_name)}` : ""}${m.spot_title ? ` · ▶ ${esc(m.spot_title)}` : ""}</div></div>
    <div class="mr-who">${m.assignee ? salesPill(m.assignee, m.assignee_color) : `<span class="badge warning">À attribuer</span>`}</div>
    <div class="mr-prog">${mailProgress(m, false)}<div class="small"><b>${esc(MAIL_STAGE_SHORT[m.stage])}</b> <span class="badge ${m.alert.level}">${esc(m.alert.label)}</span></div></div>
    <div class="mr-files muted small">${m.source_type === "TEXTE" ? "📝 texte" : `📎 ${m.files_count}`}</div>
  </div>`;
}

function bindMailRows(root) {
  $$("[data-mail]", root).forEach((el) => el.onclick = (e) => { e.stopPropagation(); openMail(Number(el.dataset.mail)); });
}

async function refreshMailBadge() {
  try {
    const s = await GET("/api/mails/summary");
    const b = $('#nav a[data-path="courrier"] .count');
    if (b) { b.textContent = s.mine; b.classList.toggle("hidden", !s.mine); b.title = `${s.mine} courrier(s) à traiter pour vous`; }
    return s;
  } catch { return null; }
}

// ====================================================================== Liste / recherche
async function viewCourrier(view) {
  const F = S.mailFilters || (S.mailFilters = { quick: "ouverts", q: "", start: "", end: "", client: "", assignee: "", stage: "" });
  const [clients, users, sum] = await Promise.all([ref("clients"), GET("/api/mails/people"), refreshMailBadge()]);
  view.innerHTML = `
    <div class="page-head"><h1>Courrier arrivé</h1><div class="spacer"></div>
      <button class="btn no-print" id="m-print">🖨 Imprimer le registre</button>
      ${canEditMail() ? `<button class="btn primary" id="new-mail">＋ Nouveau courrier arrivé</button>` : ""}</div>
    ${printHead("Registre du courrier arrivé", "")}
    <div class="kpis mini">
      <div class="kpi" data-quick="ouverts"><div class="label">À traiter</div><div class="value">${sum?.open ?? "—"}</div></div>
      <div class="kpi ${sum?.mine ? "warn" : ""}" data-quick="mes"><div class="label">Mes courriers</div><div class="value">${sum?.mine ?? "—"}</div></div>
      <div class="kpi ${sum?.late ? "alert" : ""}" data-quick="retard"><div class="label">En retard</div><div class="value">${sum?.late ?? "—"}</div></div>
      <div class="kpi" data-quick="RECU"><div class="label">Non attribués</div><div class="value">${sum?.unassigned ?? "—"}</div></div>
      <div class="kpi" data-quick=""><div class="label">Reçus aujourd'hui</div><div class="value">${sum?.today ?? "—"}</div></div>
    </div>
    <div class="toolbar">
      <div class="seg wrap" id="m-quick">${MAIL_QUICK.map(([v, l]) => `<button data-v="${v}" class="${F.quick === v ? "on" : ""}">${l}</button>`).join("")}</div>
      <input type="search" id="m-q" placeholder="Rechercher : référence, objet, expéditeur, texte…" value="${esc(F.q)}" class="grow-input">
    </div>
    <details class="filters" ${F.start || F.end || F.client || F.assignee || F.stage ? "open" : ""}><summary>Filtres avancés</summary>
      <div class="toolbar">
        <label class="inline">Du <input type="date" id="m-start" value="${esc(F.start)}"></label>
        <label class="inline">au <input type="date" id="m-end" value="${esc(F.end)}"></label>
        <select id="m-client"><option value="">Tous les clients</option>${clients.map((c) => `<option value="${c.id}" ${String(F.client) === String(c.id) ? "selected" : ""}>${esc(c.name)}</option>`).join("")}</select>
        <select id="m-assignee"><option value="">Suivi par : tous</option>${users.map((u) => `<option value="${u.id}" ${String(F.assignee) === String(u.id) ? "selected" : ""}>${esc(u.full_name || u.username)}</option>`).join("")}</select>
        <select id="m-stage"><option value="">Toutes les étapes</option>${MAIL_STAGES.map((s) => `<option value="${s}" ${F.stage === s ? "selected" : ""}>${MAIL_STAGE_LABEL[s]}</option>`).join("")}</select>
        <button class="btn small" id="m-reset">Effacer les filtres</button>
      </div></details>
    <div class="panel"><div class="panel-head"><h2 id="m-count">…</h2></div><div id="m-list" class="mail-list"></div></div>`;

  const load = async () => {
    const q = new URLSearchParams();
    if (F.q) q.set("q", F.q);
    if (F.start) q.set("start", F.start);
    if (F.end) q.set("end", F.end);
    if (F.client) q.set("client_id", F.client);
    if (F.assignee) q.set("assignee_id", F.assignee);
    const stage = F.stage || (MAIL_STAGES.includes(F.quick) ? F.quick : "");
    if (stage) q.set("stage", stage);
    if (["ouverts", "mes", "retard"].includes(F.quick)) q.set("status", F.quick);
    const res = await GET(`/api/mails?${q}`);
    $("#m-count").textContent = `${res.total} courrier(s)`;
    $("#m-list").innerHTML = res.items.length ? `<div class="mail-row head"><div>Référence</div><div>Objet / expéditeur</div><div>Suivi par</div><div>Progression</div><div></div></div>` + res.items.map(mailRow).join("")
      : `<div class="empty">Aucun courrier ne correspond à la recherche</div>`;
    const ph = $(".ph-sub", view);
    if (ph) ph.textContent = [MAIL_QUICK.find(([v]) => v === F.quick)?.[1], F.start && `du ${fmtDate(F.start)}`, F.end && `au ${fmtDate(F.end)}`, F.q && `« ${F.q} »`].filter(Boolean).join(" · ");
    bindMailRows(view);
  };
  const setQuick = (v) => { F.quick = v; $$("#m-quick button").forEach((b) => b.classList.toggle("on", b.dataset.v === v)); load(); };
  $$("#m-quick button").forEach((b) => b.onclick = () => setQuick(b.dataset.v));
  $$("[data-quick]", view).forEach((k) => k.onclick = () => setQuick(k.dataset.quick));
  $("#m-q").oninput = debounce((e) => { F.q = e.target.value.trim(); load(); }, 250);
  [["m-start", "start"], ["m-end", "end"], ["m-client", "client"], ["m-assignee", "assignee"], ["m-stage", "stage"]]
    .forEach(([id, k]) => $(`#${id}`).onchange = (e) => { F[k] = e.target.value; load(); });
  $("#m-reset").onclick = () => { Object.assign(F, { q: "", start: "", end: "", client: "", assignee: "", stage: "" }); render(); };
  $("#m-print").onclick = () => printPage(`Registre courrier ${iso(new Date())}`);
  $("#new-mail") && ($("#new-mail").onclick = () => mailForm());
  await load();
}

// ====================================================================== Préparation des scans (téléphone)
/** Réduit et (optionnellement) contraste une photo pour un scan lisible et léger (JPEG ≈ 300–800 Ko). */
async function prepareScan(file, enhance) {
  if (!file.type.startsWith("image/") && !/\.(heic|heif)$/i.test(file.name)) return file; // PDF : tel quel
  try {
    const url = URL.createObjectURL(file);
    const img = await new Promise((ok, ko) => { const i = new Image(); i.onload = () => ok(i); i.onerror = ko; i.src = url; });
    const max = 2200, k = Math.min(1, max / Math.max(img.naturalWidth, img.naturalHeight));
    const c = document.createElement("canvas");
    c.width = Math.round(img.naturalWidth * k); c.height = Math.round(img.naturalHeight * k);
    const ctx = c.getContext("2d");
    if (enhance && "filter" in ctx) ctx.filter = "grayscale(1) contrast(1.35) brightness(1.06)";
    ctx.drawImage(img, 0, 0, c.width, c.height);
    URL.revokeObjectURL(url);
    const blob = await new Promise((ok) => c.toBlob(ok, "image/jpeg", 0.82));
    return blob ? new File([blob], file.name.replace(/\.\w+$/, "") + ".jpg", { type: "image/jpeg" }) : file;
  } catch { return file; } // format non lisible par le navigateur : envoyé tel quel
}

/** Envoi des pages avec barre de progression. */
function uploadScans(mailId, files, onProgress) {
  return new Promise((resolve, reject) => {
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f, f.name));
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `/api/mails/${mailId}/files`);
    xhr.setRequestHeader("Authorization", `Bearer ${S.token}`);
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress && onProgress(Math.round(e.loaded / e.total * 100));
    xhr.onload = () => {
      let data = null; try { data = JSON.parse(xhr.responseText); } catch { /* */ }
      if (xhr.status >= 200 && xhr.status < 300) resolve(data);
      else reject(new Error(data?.detail ? (Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join(" · ") : data.detail) : `Erreur ${xhr.status} pendant l'envoi`));
    };
    xhr.onerror = () => reject(new Error("Envoi interrompu : vérifiez le Wi-Fi / la connexion au serveur"));
    xhr.send(fd);
  });
}

/** Zone « scanner » réutilisable : appareil photo du téléphone, fichiers, aperçu des pages. */
function scanZone(container) {
  const pages = [];
  container.innerHTML = `
    <div class="scan-actions">
      <label class="btn primary big-btn">📷 Photographier une page<input type="file" accept="image/*" capture="environment" hidden data-cam></label>
      <label class="btn big-btn">📁 Choisir des fichiers (photos, PDF du scanner)<input type="file" accept="image/*,application/pdf,.heic,.heif" multiple hidden data-files></label>
    </div>
    <label class="inline small"><input type="checkbox" data-enhance checked> Améliorer la lisibilité (noir et blanc contrasté)</label>
    <div class="scan-pages" data-pages><div class="muted small">Aucune page pour l'instant. Sur téléphone, « Photographier une page » ouvre l'appareil photo : recommencez pour chaque page.</div></div>`;
  const draw = () => {
    $("[data-pages]", container).innerHTML = pages.length ? pages.map((p, i) => `<div class="scan-page">
        ${p.file.type.startsWith("image/") ? `<img src="${p.url}" alt="Page ${i + 1}">` : `<div class="pdf-tile">PDF<br><span class="small">${esc(p.file.name)}</span></div>`}
        <span class="pg">${i + 1}</span><button type="button" class="rm" data-rm="${i}" title="Retirer">✕</button></div>`).join("")
      : `<div class="muted small">Aucune page pour l'instant.</div>`;
    $$("[data-rm]", container).forEach((b) => b.onclick = () => { URL.revokeObjectURL(pages[b.dataset.rm].url); pages.splice(Number(b.dataset.rm), 1); draw(); });
  };
  const add = async (fileList) => {
    const enhance = $("[data-enhance]", container).checked;
    for (const f of fileList) {
      const ready = await prepareScan(f, enhance);
      pages.push({ file: ready, url: URL.createObjectURL(ready) });
    }
    draw();
  };
  $$("input[type=file]", container).forEach((inp) => inp.onchange = async () => { await add([...inp.files]); inp.value = ""; });
  return { pages: () => pages.map((p) => p.file) };
}

// ====================================================================== Saisie / modification
async function mailForm(m = null, preset = {}) {
  const [clients, campaigns, spots, users] = await Promise.all([ref("clients", true), ref("campaigns", true), GET("/api/spots"), GET("/api/mails/people")]);
  const v = m || { received_date: iso(new Date()), priority: "NORMALE", source_type: "SCAN", ...preset };
  let mode = v.source_type;
  const body = `
    ${m ? "" : `<div class="seg mode-pick" id="mf-mode"><button type="button" data-v="SCAN">📷 Scanner le courrier</button><button type="button" data-v="TEXTE">📋 Coller le texte</button></div>`}
    <div id="mf-scan" class="scan-box"></div>
    <label id="mf-text" class="full">Texte du courrier *<textarea name="text_content" style="min-height:160px" placeholder="Collez ici le contenu du courrier (e-mail, fax, message reçu sans original papier)…">${esc(v.text_content || "")}</textarea></label>
    <div class="form-grid" style="margin-top:12px">
      <label>Date de réception *<input type="date" name="received_date" value="${esc(v.received_date)}" required></label>
      <label>Priorité<select name="priority"><option value="NORMALE">Normale</option><option value="URGENTE" ${v.priority === "URGENTE" ? "selected" : ""}>Urgente</option></select></label>
      <label class="full">Objet *<input name="subject" value="${esc(v.subject || "")}" placeholder="ex. Bon de commande, réclamation, facture, invitation…" required></label>
      <label>Expéditeur<input name="sender" value="${esc(v.sender || "")}" placeholder="Société ou personne"></label>
      <label>Client<select name="client_id"><option value="">— Aucun —</option>${clients.map((c) => `<option value="${c.id}" ${c.id === v.client_id ? "selected" : ""}>${esc(c.name)}</option>`).join("")}</select></label>
      <label>Campagne liée<select name="campaign_id"></select></label>
      <label>Spot lié<select name="spot_id"></select></label>
      <label>Suivi par<select name="assignee_id"><option value="">— À attribuer —</option>${users.map((u) => `<option value="${u.id}" ${u.id === v.assignee_id ? "selected" : ""}>${esc(u.full_name || u.username)}</option>`).join("")}</select></label>
      <label>Échéance de traitement<input type="date" name="due_date" value="${esc(v.due_date || "")}"></label>
      <label class="full">Description<textarea name="description" placeholder="Résumé du contenu, ce qui est demandé…">${esc(v.description || "")}</textarea></label>
      <label class="full">Notes internes<textarea name="notes">${esc(v.notes || "")}</textarea></label>
    </div>
    <div class="upload-progress hidden"><div class="bar"><span></span></div><div class="small muted">Envoi des pages au serveur…</div></div>
    <div class="form-error" style="margin-top:12px"></div>`;
  let zone = null;
  const md = modal({
    title: m ? `Modifier le courrier ${m.reference}` : "Nouveau courrier arrivé", wide: true, body,
    buttons: [{ label: "Annuler" }, { label: m ? "Enregistrer" : "Enregistrer le courrier", cls: "primary", action: async (el) => {
      const val = (n) => $(`[name=${n}]`, el).value.trim();
      const num = (n) => (val(n) ? Number(val(n)) : null);
      const data = {
        received_date: val("received_date"), priority: val("priority"), subject: val("subject"), sender: val("sender"),
        client_id: num("client_id"), campaign_id: num("campaign_id"), spot_id: num("spot_id"), assignee_id: num("assignee_id"),
        due_date: val("due_date") || null, description: val("description"), notes: val("notes"),
        source_type: mode, text_content: mode === "TEXTE" ? $("[name=text_content]", el).value : "",
      };
      if (!data.received_date) throw new Error("La date de réception est obligatoire");
      if (!data.subject) throw new Error("L'objet du courrier est obligatoire");
      if (mode === "TEXTE" && !data.text_content.trim()) throw new Error("Collez le texte du courrier");
      const files = zone ? zone.pages() : [];
      if (!m && mode === "SCAN" && !files.length && !(await confirmBox("Aucune page scannée : enregistrer quand même (les scans pourront être ajoutés ensuite) ?", "Enregistrer sans scan", "primary"))) return false;
      const saved = await api(m ? "PUT" : "POST", m ? `/api/mails/${m.id}` : "/api/mails", data);
      if (files.length) {
        const pr = $(".upload-progress", el); pr.classList.remove("hidden");
        await uploadScans(saved.id, files, (p) => { $(".bar span", pr).style.width = p + "%"; });
      }
      toast(m ? "Courrier mis à jour" : `Courrier ${saved.reference} enregistré`, "ok");
      if (!m) setTimeout(() => openMail(saved.id), 150);
    } }],
  });
  const el = md.el;
  const syncMode = () => {
    $$("#mf-mode button", el).forEach((b) => b.classList.toggle("on", b.dataset.v === mode));
    $("#mf-scan", el).classList.toggle("hidden", mode !== "SCAN" || !!m);
    $("#mf-text", el).classList.toggle("hidden", mode !== "TEXTE");
  };
  if (!m) zone = scanZone($("#mf-scan", el));
  $$("#mf-mode button", el).forEach((b) => b.onclick = () => { mode = b.dataset.v; syncMode(); });
  syncMode();
  // Listes liées : client → campagnes → spots
  const sync = () => {
    const cid = Number($("[name=client_id]", el).value) || null;
    const curCamp = Number($("[name=campaign_id]", el).value) || v.campaign_id;
    const camps = campaigns.filter((c) => !cid || c.client_id === cid);
    $("[name=campaign_id]", el).innerHTML = `<option value="">— Aucune —</option>` + camps.map((c) => `<option value="${c.id}" ${c.id === curCamp ? "selected" : ""}>${cid ? "" : esc(c.client_name) + " — "}${esc(c.name)}</option>`).join("");
    syncSpots();
  };
  const syncSpots = () => {
    const camp = Number($("[name=campaign_id]", el).value) || null;
    const cid = Number($("[name=client_id]", el).value) || null;
    const curSpot = Number($("[name=spot_id]", el).value) || v.spot_id;
    const list = spots.filter((s) => (camp ? s.campaign_id === camp : !cid || s.client_id === cid));
    $("[name=spot_id]", el).innerHTML = `<option value="">— Aucun —</option>` + list.map((s) => `<option value="${s.id}" ${s.id === curSpot ? "selected" : ""}>${esc(s.title)} (${s.media === "TV" ? "TV" : "Radio"})</option>`).join("");
  };
  $("[name=client_id]", el).onchange = sync;
  $("[name=campaign_id]", el).onchange = () => {
    const c = campaigns.find((x) => x.id === Number($("[name=campaign_id]", el).value));
    if (c && !$("[name=client_id]", el).value) { $("[name=client_id]", el).value = c.client_id; sync(); }
    syncSpots();
  };
  $("[name=spot_id]", el).onchange = () => {
    const s = spots.find((x) => x.id === Number($("[name=spot_id]", el).value));
    if (s) { $("[name=client_id]", el).value = s.client_id; v.campaign_id = s.campaign_id; sync(); $("[name=spot_id]", el).value = s.id; }
  };
  sync();
}

// ====================================================================== Fiche courrier
async function openMail(id) {
  const m = await GET(`/api/mails/${id}`);
  const edit = canEditMail();
  const btns = [];
  if (can.admin()) {
    btns.push({ label: "Supprimer", cls: "danger", left: true, action: async () => {
      if (!(await confirmBox(`Supprimer le courrier ${m.reference} ? Les scans seront déplacés dans la corbeille du dossier courrier.`, "Supprimer"))) return false;
      await api("DELETE", `/api/mails/${id}`); toast("Courrier supprimé", "ok"); } });
    btns.push({ label: m.archived ? "Désarchiver" : "Archiver", left: true, action: async () => { await api("POST", `/api/mails/${id}/archive?archived=${!m.archived}`); toast("Fait", "ok"); } });
  }
  if (edit) btns.push({ label: "Modifier", cls: "primary", action: () => { mailForm(m); } });
  else btns.push({ label: "Fermer" });
  const idx = MAIL_STAGES.indexOf(m.stage);
  const md = modal({
    title: `${m.reference} — ${m.subject}`, wide: true, buttons: btns,
    body: `<div class="mail-head">${m.priority === "URGENTE" ? `<span class="badge error">Urgent</span>` : ""}<span class="badge ${m.alert.level}">${esc(m.alert.label)}</span>
        <span class="badge">${esc(MAIL_STAGE_LABEL[m.stage])}</span>${m.source_type === "TEXTE" ? `<span class="badge">📝 Texte collé</span>` : ""}</div>
      ${mailProgress(m)}
      ${edit ? `<div class="stage-bar"><span class="small muted">Passer à l'étape :</span>${MAIL_STAGES.map((s, i) => `<button class="btn small ${i === idx ? "primary" : ""}" data-mstage="${s}" ${i === idx ? "disabled" : ""}>${MAIL_STAGE_SHORT[s]}</button>`).join("")}
        <input id="mstage-comment" placeholder="Commentaire (ex. réponse envoyée, devis transmis…)"></div>` : ""}
      <div class="detail-grid two">
        <dl class="props">
          <dt>Reçu le</dt><dd>${weekday(m.received_date)} ${fmtDate(m.received_date)}</dd>
          <dt>Expéditeur</dt><dd>${esc(m.sender || "—")}</dd>
          <dt>Client</dt><dd>${m.client_id ? `<a href="#/clients/${m.client_id}" data-close-link>${esc(m.client_name)}</a>` : "—"}</dd>
          <dt>Campagne</dt><dd>${m.campaign_id ? `<a href="#/campagnes" data-close-link>${esc(m.campaign_name)}</a>` : "—"}</dd>
          <dt>Spot</dt><dd>${m.spot_id ? `<a data-open-spot="${m.spot_id}">${esc(m.spot_title)}</a> ${mediaBadge(m.spot_media)}` : "—"}</dd>
        </dl>
        <dl class="props">
          <dt>Suivi par</dt><dd>${m.assignee ? salesPill(m.assignee, m.assignee_color) : `<span class="badge warning">À attribuer</span>`}</dd>
          <dt>Échéance</dt><dd>${fmtDate(m.due_date)}</dd>
          <dt>Enregistré par</dt><dd>${esc(m.created_by_name || "—")} · ${fmtDateTime(m.created_at)}</dd>
          <dt>Dossier serveur</dt><dd class="num small">${esc(m.server_folder)}</dd>
        </dl>
      </div>
      ${m.description ? `<h3>Description</h3><p class="pre">${esc(m.description)}</p>` : ""}
      ${m.notes ? `<h3>Notes</h3><p class="pre">${esc(m.notes)}</p>` : ""}
      ${m.source_type === "TEXTE" ? `<h3>Texte du courrier</h3><div class="mail-text">${esc(m.text_content)}</div>` : ""}
      <h3 style="margin-top:14px">Scans (${m.files.filter((f) => !f.path.endsWith(".txt")).length})</h3>
      <div class="gallery">${m.files.map((f) => `<div class="g-item">
          <a href="${fileUrl(f)}" target="_blank" rel="noopener">${isImage(f) ? `<img loading="lazy" src="${fileUrl(f)}" alt="${esc(f.original_name)}">` : `<div class="pdf-tile">${f.path.endsWith(".txt") ? "TXT" : f.mime.includes("pdf") ? "PDF" : "Fichier"}</div>`}</a>
          <div class="g-cap small"><span>${esc(f.path.split("/").pop())}</span><a href="${fileUrl(f, true)}" title="Télécharger">⬇</a>
          ${edit && !f.path.endsWith(".txt") && (can.admin() || m.created_by === S.user.id) ? `<button class="linklike" data-rmfile="${f.id}" title="Retirer ce scan">✕</button>` : ""}</div></div>`).join("") || `<div class="muted small">Aucun scan.</div>`}</div>
      ${edit ? `<div id="add-scan" class="scan-box" style="margin-top:10px"></div><button class="btn hidden" id="send-scan">Envoyer les pages ajoutées</button>
        <div class="upload-progress hidden"><div class="bar"><span></span></div></div>` : ""}
      <h3 style="margin-top:14px">Historique du traitement</h3>
      <ul class="timeline">${m.history.map((h) => `<li><b>${h.from_stage === h.to_stage ? "Note" : esc(MAIL_STAGE_LABEL[h.to_stage])}</b> — ${esc(h.full_name || h.username || "")} · <span class="muted">${fmtDateTime(h.created_at)}</span>${h.comment ? `<br><span class="small">${esc(h.comment)}</span>` : ""}</li>`).join("")}</ul>`,
    onMount: (el, close) => {
      $$("[data-close-link]", el).forEach((a) => a.addEventListener("click", close));
      $$("[data-open-spot]", el).forEach((a) => a.onclick = () => { close(); openSpot(Number(a.dataset.openSpot)); });
      $$("[data-mstage]", el).forEach((b) => b.onclick = async () => {
        try { await api("POST", `/api/mails/${id}/stage`, { stage: b.dataset.mstage, comment: $("#mstage-comment", el).value }); close(); toast(`Étape : ${MAIL_STAGE_LABEL[b.dataset.mstage]}`, "ok"); openMail(id); }
        catch (e) { toast(e.message, "error"); }
      });
      $$("[data-rmfile]", el).forEach((b) => b.onclick = async () => {
        if (!(await confirmBox("Retirer ce scan du courrier ?", "Retirer"))) return;
        try { await api("DELETE", `/api/mails/${id}/files/${b.dataset.rmfile}`); close(); openMail(id); } catch (e) { toast(e.message, "error"); }
      });
      if (edit) {
        const zone = scanZone($("#add-scan", el));
        const send = $("#send-scan", el);
        const watch = new MutationObserver(() => send.classList.toggle("hidden", !zone.pages().length));
        watch.observe($("[data-pages]", el), { childList: true });
        send.onclick = async () => {
          send.disabled = true;
          const pr = $(".upload-progress", el); pr.classList.remove("hidden");
          try { await uploadScans(id, zone.pages(), (p) => { $(".bar span", pr).style.width = p + "%"; }); close(); toast("Pages ajoutées", "ok"); openMail(id); }
          catch (e) { toast(e.message, "error"); send.disabled = false; }
        };
      }
    },
  });
  return md;
}

/** Bloc « courriers liés » (fiche spot, fiche client, tableau de bord). */
async function linkedMails(container, params, emptyText = "Aucun courrier lié") {
  try {
    const res = await GET(`/api/mails?${new URLSearchParams(params)}`);
    container.innerHTML = res.items.length ? `<div class="mail-list compact">${res.items.map(mailRow).join("")}</div>` : `<div class="muted small">${emptyText}</div>`;
    bindMailRows(container);
    return res;
  } catch (e) { container.innerHTML = `<div class="muted small">${esc(e.message)}</div>`; return null; }
}
