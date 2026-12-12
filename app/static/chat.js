/* STC 3.0 — module « Messagerie » (messages et fichiers entre utilisateurs) et « Réunions » (réunion par chat,
   durée et fin décidées par l'administrateur, compte rendu PDF). Chargé après app.js. */
"use strict";

const CHAT = { drafts: {}, conv: null, timer: null, users: null };

(() => {
  const i = ROUTES.findIndex((r) => r.path === "courrier");
  ROUTES.splice(i + 1, 0,
    { path: "messages", label: "Messagerie", ico: "💬", view: viewMessages },
    { path: "reunions", label: "Réunions", ico: "👥", view: viewMeetings });
})();

// ---------------------------------------------------------------- Utilitaires
const initials = (n) => String(n || "?").trim().split(/\s+/).slice(0, 2).map((x) => x[0] || "").join("").toUpperCase();
const avatar = (name, color, online) => `<span class="ch-av" style="--c:${esc(color || "#64748b")}">${esc(initials(name))}${online ? `<i class="ch-on" title="Connecté"></i>` : ""}</span>`;
const hhmm = (s) => (s || "").slice(11, 16);
const chatFileUrl = (id, inline = false) => `/api/chat/files/${id}?token=${encodeURIComponent(S.token)}${inline ? "&inline=1" : ""}`;
function fsize(n) { return !n ? "" : n >= 1048576 ? `${(n / 1048576).toFixed(1)} Mo` : `${Math.max(1, Math.round(n / 1024))} Ko`; }
function linkify(t) { return esc(t).replace(/(https?:\/\/[^\s<]+)/g, '<a href="$1" target="_blank" rel="noopener">$1</a>').replace(/\n/g, "<br>"); }
function dayLabel(d) {
  const today = iso(new Date()), yest = iso(addDays(new Date(), -1));
  return d === today ? "Aujourd'hui" : d === yest ? "Hier" : `${weekday(d)} ${fmtDate(d)}`;
}
function clock(sec) { sec = Math.max(0, sec); const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60; return `${h ? h + ":" : ""}${String(m).padStart(h ? 2 : 1, "0")}:${String(s).padStart(2, "0")}`; }

async function chatSend(url, body, file) {
  const fd = new FormData();
  fd.append("body", body || "");
  if (file) fd.append("file", file);
  let res;
  try { res = await fetch(url, { method: "POST", headers: { Authorization: `Bearer ${S.token}` }, body: fd }); }
  catch { throw new Error("Serveur injoignable : vérifiez le réseau."); }
  const data = await res.json().catch(() => null);
  if (!res.ok) { let m = data?.detail ?? `Erreur ${res.status}`; if (Array.isArray(m)) m = m.map((d) => d.msg).join(" · "); throw new Error(m); }
  return data;
}

function msgHTML(m, prev) {
  const me = m.sender_id === S.user.id;
  const day = m.created_at.slice(0, 10);
  const sep = !prev || prev.created_at.slice(0, 10) !== day ? `<div class="cm-day"><span>${esc(dayLabel(day))}</span></div>` : "";
  if (m.kind === "system") return `${sep}<div class="cm sys" data-mid="${m.id}"><span>${esc(m.body)} · ${hhmm(m.created_at)}</span></div>`;
  const grouped = prev && prev.kind !== "system" && prev.sender_id === m.sender_id && prev.created_at.slice(0, 10) === day && !sep;
  const file = m.has_file ? ((m.file_mime || "").startsWith("image/")
    ? `<a href="${chatFileUrl(m.id, true)}" target="_blank" rel="noopener"><img class="cm-img" src="${chatFileUrl(m.id, true)}" alt="${esc(m.file_name)}" loading="lazy"></a>
       <a class="cm-dl" href="${chatFileUrl(m.id)}" download>⬇ ${esc(m.file_name)} <span>${fsize(m.file_size)}</span></a>`
    : `<a class="cm-file" href="${chatFileUrl(m.id)}" download><span class="cm-fi">📎</span><span class="cm-fn">${esc(m.file_name)}<small>${fsize(m.file_size)}</small></span></a>`) : "";
  return `${sep}<div class="cm ${me ? "mine" : ""} ${grouped ? "grouped" : ""}" data-mid="${m.id}">
    ${!me && !grouped ? `<div class="cm-who" style="color:${esc(m.color)}">${esc(m.sender)}</div>` : ""}
    <div class="cm-bubble">${m.body ? `<div class="cm-text">${linkify(m.body)}</div>` : ""}${file}<span class="cm-time">${hhmm(m.created_at)}</span></div></div>`;
}

/** Fil de messages + zone de saisie (pièces jointes), commun aux conversations et aux réunions. */
function mountThread(box, { conv, messages, sendUrl, readonly = false, readonlyText = "" }) {
  CHAT.conv = conv;
  box.innerHTML = `<div class="ch-msgs" id="ch-msgs"></div>
    ${readonly ? `<div class="ch-ro">${esc(readonlyText)}</div>` : `<form class="ch-compose" id="ch-form">
      <label class="btn ghost ch-attach" title="Joindre un ou plusieurs fichiers">📎<input type="file" id="ch-file" multiple hidden></label>
      <div class="ch-input"><div class="ch-files" id="ch-files"></div><textarea id="ch-text" rows="1" placeholder="Écrire un message…"></textarea></div>
      <button class="btn primary ch-send" type="submit" title="Envoyer">➤</button></form>`}`;
  const list = $("#ch-msgs", box);
  const shown = [];
  const draw = () => { list.innerHTML = shown.map((m, i) => msgHTML(m, shown[i - 1])).join("") || `<div class="empty">Aucun message pour l'instant</div>`; list.scrollTop = list.scrollHeight; };
  const add = (m) => {
    if (shown.some((x) => x.id === m.id)) return;
    shown.push(m);
    const near = list.scrollHeight - list.scrollTop - list.clientHeight < 120;
    if (shown.length === 1) return draw();
    list.insertAdjacentHTML("beforeend", msgHTML(m, shown[shown.length - 2]));
    if (near || m.sender_id === S.user.id) list.scrollTop = list.scrollHeight;
    $$("img.cm-img", list).forEach((img) => img.onload = () => { if (near) list.scrollTop = list.scrollHeight; });
  };
  messages.forEach((m) => shown.push(m));
  draw();
  $$("img.cm-img", list).forEach((img) => img.onload = () => { list.scrollTop = list.scrollHeight; });
  const thread = { conv, add };
  CHAT.thread = thread;
  if (readonly) return thread;

  const ta = $("#ch-text", box), fileIn = $("#ch-file", box), chips = $("#ch-files", box);
  let files = [];
  ta.value = CHAT.drafts[conv] || "";
  const grow = () => { ta.style.height = "auto"; ta.style.height = Math.min(ta.scrollHeight, 160) + "px"; };
  grow();
  ta.oninput = () => { CHAT.drafts[conv] = ta.value; grow(); };
  const drawFiles = () => {
    chips.innerHTML = files.map((f, i) => `<span class="ch-chip">📎 ${esc(f.name)} <small>${fsize(f.size)}</small><button type="button" data-rm="${i}">✕</button></span>`).join("");
    $$("[data-rm]", chips).forEach((b) => b.onclick = () => { files.splice(Number(b.dataset.rm), 1); drawFiles(); });
  };
  fileIn.onchange = () => { files = files.concat(Array.from(fileIn.files)); fileIn.value = ""; drawFiles(); ta.focus(); };
  ta.onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey && !isMobile()) { e.preventDefault(); $("#ch-form", box).requestSubmit(); } };
  ta.addEventListener("paste", (e) => {
    const pasted = Array.from(e.clipboardData?.files || []);
    if (pasted.length) { e.preventDefault(); files = files.concat(pasted); drawFiles(); }
  });
  $("#ch-form", box).onsubmit = async (e) => {
    e.preventDefault();
    const text = ta.value.trim();
    if (!text && !files.length) return;
    const btn = $(".ch-send", box); btn.disabled = true;
    try {
      if (!files.length) add(await chatSend(sendUrl, text, null));
      for (let i = 0; i < files.length; i++) add(await chatSend(sendUrl, i === 0 ? text : "", files[i]));
      ta.value = ""; CHAT.drafts[conv] = ""; files = []; drawFiles(); grow();
    } catch (err) { toast(err.message, "error"); }
    finally { btn.disabled = false; ta.focus(); }
  };
  if (!isMobile()) ta.focus();
  return thread;
}

// ---------------------------------------------------------------- Compteurs du menu
async function refreshChatBadges() {
  try {
    const u = await GET("/api/chat/unread");
    const set = (path, n) => { const a = $(`#nav a[data-path="${path}"] .count`); if (a) { a.textContent = n; a.classList.toggle("hidden", !n); } };
    set("messages", u.messages); set("reunions", u.meetings);
  } catch { /* hors ligne */ }
}
(() => {
  const base = eventsReminder;
  eventsReminder = async (...a) => { await base(...a); refreshChatBadges(); };
})();

/** Événements temps réel privés (messages reçus, réunion ouverte / modifiée / terminée). */
function onChatEvent(ev) {
  const [path, param] = location.hash.replace(/^#\//, "").split("/");
  const here = CHAT.thread && CHAT.conv === ev.conv && document.body.contains($("#ch-msgs"));
  if (ev.message) {
    if (here) {
      CHAT.thread.add(ev.message);
      api("POST", `/api/chat/read?conv=${encodeURIComponent(ev.conv)}`).catch(() => {});
    } else if (ev.from_id !== S.user.id) {
      const what = ev.message.body ? ev.message.body.slice(0, 80) : `📎 ${ev.message.file_name || "fichier"}`;
      toast(`💬 ${ev.from}${ev.conv.startsWith("m:") ? " (réunion)" : ""} : ${what}`, "ok");
    }
    if (path === "messages" && !here) render(true);
    else if (path === "messages") refreshConvList();
  }
  if (ev.meeting_started && ev.from_id !== S.user.id) toast(`👥 ${ev.from} vous invite à une réunion : ouvrez « Réunions » pour la rejoindre`, "ok");
  if (ev.meeting_started || ev.meeting_ended || ev.meeting_updated || ev.presence) {
    if (path === "reunions" && (!param || Number(param) === (ev.meeting_ended || ev.meeting_updated || ev.presence))) render(true);
    if (ev.meeting_ended && !here) toast("👥 Une réunion est terminée : son compte rendu PDF est disponible dans « Réunions »", "ok");
  }
  refreshChatBadges();
}

// ---------------------------------------------------------------- Messagerie
function convItem(c, active) {
  const last = c.last ? (c.last.kind === "system" ? c.last.body : `${c.last.sender_id === S.user.id ? "Vous : " : ""}${c.last.body || "📎 " + (c.last.file_name || "fichier")}`) : (c.job_title || "Démarrer une conversation");
  return `<a class="ch-item ${active ? "on" : ""}" href="#/messages/${c.user_id}">${avatar(c.name, c.color, c.online)}
    <span class="ch-it-main"><b>${esc(c.name)}</b><span class="ch-prev">${esc(last)}</span></span>
    <span class="ch-it-side">${c.last ? `<small>${c.last.created_at.slice(0, 10) === iso(new Date()) ? hhmm(c.last.created_at) : fmtDate(c.last.created_at).slice(0, 5)}</small>` : ""}
      ${c.unread ? `<span class="ch-badge">${c.unread}</span>` : ""}</span></a>`;
}

async function refreshConvList() {
  const box = $("#ch-list");
  if (!box) return;
  const [convs, users] = await Promise.all([GET("/api/chat/conversations"), GET("/api/chat/users")]);
  drawConvList(box, convs, users);
}

function drawConvList(box, convs, users) {
  const param = Number(location.hash.split("/")[2] || 0);
  const q = (S.filters.chatQ || "").toLowerCase();
  const withConv = new Set(convs.map((c) => c.user_id));
  const others = users.filter((u) => !withConv.has(u.id)).map((u) => ({ user_id: u.id, name: u.name, color: u.color, online: u.online, job_title: u.job_title }));
  const match = (c) => !q || c.name.toLowerCase().includes(q);
  box.innerHTML = `${convs.filter(match).map((c) => convItem(c, c.user_id === param)).join("")}
    ${others.filter(match).length ? `<div class="ch-sep">Collègues</div>${others.filter(match).map((c) => convItem(c, c.user_id === param)).join("")}` : ""}
    ${!convs.length && !others.length ? `<div class="empty">Aucun autre utilisateur</div>` : ""}`;
}

async function viewMessages(view, param) {
  const other = Number(param || 0);
  const [convs, users, thread] = await Promise.all([GET("/api/chat/conversations"), GET("/api/chat/users"),
    other ? GET(`/api/chat/dm/${other}`) : null]);
  CHAT.thread = null; CHAT.conv = null;
  view.innerHTML = `
    <div class="page-head ch-head-page"><h1>Messagerie</h1><span class="muted">Messages et fichiers entre collègues</span></div>
    <div class="ch-layout ${other ? "has-thread" : ""}">
      <div class="panel ch-side">
        <div class="ch-search"><input type="search" id="ch-q" placeholder="Rechercher un collègue…" value="${esc(S.filters.chatQ || "")}"></div>
        <div class="ch-list" id="ch-list"></div>
      </div>
      <div class="panel ch-main">${thread ? `
        <div class="ch-top"><a class="btn ghost ch-back" href="#/messages">←</a>${avatar(thread.user.name, thread.user.color, thread.user.online)}
          <div><b>${esc(thread.user.name)}</b><div class="small muted">${thread.user.online ? "connecté(e)" : "hors ligne — recevra vos messages à sa connexion"}</div></div></div>
        <div class="ch-thread" id="ch-thread"></div>` : `<div class="ch-empty"><div>💬</div><b>Choisissez un collègue</b><span class="muted">pour lui écrire ou lui envoyer des fichiers (photos, PDF, documents…).</span></div>`}
      </div>
    </div>`;
  drawConvList($("#ch-list"), convs, users);
  $("#ch-q").oninput = debounce((e) => { S.filters.chatQ = e.target.value; drawConvList($("#ch-list"), convs, users); }, 100);
  if (thread) mountThread($("#ch-thread"), { conv: thread.conv, messages: thread.messages, sendUrl: `/api/chat/dm/${other}` });
  refreshChatBadges();
}

// ---------------------------------------------------------------- Réunions
async function viewMeetings(view, param) {
  if (CHAT.timer) { clearInterval(CHAT.timer); CHAT.timer = null; }
  CHAT.thread = null; CHAT.conv = null;
  if (param) return viewMeetingRoom(view, Number(param));
  const d = await GET("/api/meetings");
  view.innerHTML = `
    <div class="page-head"><h1>Réunions</h1><span class="muted">Réunions du service commercial par chat · comptes rendus PDF</span><div class="spacer"></div>
      ${d.can_create ? `<button class="btn primary" id="mt-new">👥 Lancer une réunion</button>` : ""}</div>
    <div class="panel"><div class="panel-head"><h2>En cours</h2><span class="muted small">${d.active.length} réunion(s)</span></div>
      ${d.active.length ? `<div class="mt-grid">${d.active.map((m) => `<div class="mt-card" data-room="${m.id}">
        <div class="mt-live"><span class="onair-dot"></span>En cours · <b data-left="${m.seconds_left}">${clock(m.seconds_left)}</b> restantes</div>
        <div class="mt-title">${esc(m.title)}</div>
        ${m.agenda ? `<div class="mt-agenda">${esc(m.agenda)}</div>` : ""}
        <div class="small muted">Ouverte par ${esc(m.organizer || "—")} à ${hhmm(m.started_at)} · ${m.duration_min} min · ${m.present}/${m.members.length} présent(s)</div>
        <div class="mt-people">${m.members.map((x) => `<span class="mt-p ${x.joined_at ? "in" : ""}" title="${x.joined_at ? "présent(e)" : "pas encore arrivé(e)"}">${avatar(x.name, x.color)}${esc(x.name)}</span>`).join("")}</div>
        <div class="mt-act">${m.unread ? `<span class="ch-badge">${m.unread}</span>` : ""}<button class="btn primary small">${m.is_member ? "Rejoindre la réunion" : "Voir la réunion"}</button></div></div>`).join("")}</div>`
        : `<div class="empty">Aucune réunion en cours${d.can_create ? " — « Lancer une réunion » pour réunir des collègues par chat" : ""}.</div>`}</div>
    <div class="panel"><div class="panel-head"><h2>Comptes rendus</h2><span class="muted small">${d.past.length} réunion(s) terminée(s)</span>
      <div class="spacer"></div><input type="search" id="mt-q" placeholder="Filtrer : date, participant, ordre du jour…" value="${esc(S.filters.mtQ || "")}"></div>
      <div class="table-wrap" id="mt-past"></div></div>`;
  const drawPast = () => {
    const q = (S.filters.mtQ || "").toLowerCase();
    const list = d.past.filter((m) => !q || [fmtDate(m.started_at), m.agenda, m.organizer, ...m.members.map((x) => x.name)].join(" ").toLowerCase().includes(q));
    $("#mt-past").innerHTML = list.length ? `<table><thead><tr><th>Date</th><th>Horaire</th><th>Ordre du jour</th><th>Organisée par</th><th>Présents</th><th></th></tr></thead><tbody>
      ${list.map((m) => `<tr class="click" data-room="${m.id}"><td><div class="title">${esc(weekday(m.started_at.slice(0, 10)))} ${fmtDate(m.started_at)}</div></td>
        <td class="num small">${hhmm(m.started_at)} → ${hhmm(m.ended_at)}</td><td class="small">${esc(m.agenda || "—")}</td><td>${esc(m.organizer || "—")}</td>
        <td><span title="${esc(m.members.filter((x) => x.joined_at).map((x) => x.name).join(", "))}">${m.present}/${m.members.length}</span></td>
        <td class="actions"><a class="btn small primary" href="/api/meetings/${m.id}/pdf?token=${encodeURIComponent(S.token)}" target="_blank" data-stop>📄 PDF</a></td></tr>`).join("")}</tbody></table>`
      : `<div class="empty">Aucun compte rendu${q ? " pour ce filtre" : ""}.</div>`;
    $$("[data-room]", $("#mt-past")).forEach((r) => r.onclick = (e) => { if (!e.target.closest("[data-stop]")) go(`#/reunions/${r.dataset.room}`); });
  };
  drawPast();
  $("#mt-q").oninput = debounce((e) => { S.filters.mtQ = e.target.value; drawPast(); }, 120);
  $$(".mt-card[data-room]", view).forEach((c) => c.onclick = () => go(`#/reunions/${c.dataset.room}`));
  $("#mt-new") && ($("#mt-new").onclick = () => meetingForm(d));
  const t0 = Date.now();
  CHAT.timer = setInterval(() => {
    const els = $$("[data-left]", view);
    if (!document.body.contains(view) || !els.length || !location.hash.startsWith("#/reunions")) { clearInterval(CHAT.timer); CHAT.timer = null; return; }
    els.forEach((el) => { el.textContent = clock(Number(el.dataset.left) - Math.floor((Date.now() - t0) / 1000)); });
  }, 1000);
}

async function meetingForm(d) {
  const users = await GET("/api/chat/users");
  const admin = can.admin();
  const durations = [15, 30, 45, 60, 90, 120, 180];
  modal({
    title: "Lancer une réunion du service commercial", wide: true,
    body: `<div class="form-grid">
      <label class="full">Ordre du jour<textarea name="agenda" placeholder="ex. Bilan des ventes, offres de fin d'année, relances clients…"></textarea></label>
      ${admin ? `<label>Durée de la réunion<select name="duration">${durations.map((m) => `<option value="${m}" ${m === d.default_duration ? "selected" : ""}>${m < 60 ? m + " min" : (m / 60) + " h" + (m % 60 ? " " + (m % 60) : "")}</option>`).join("")}</select></label>
        <div class="small muted" style="align-self:end">Vous pourrez la prolonger ou mettre fin à la réunion à tout moment.</div>`
        : `<div class="full small muted">Durée : ${d.default_duration} min. L'administrateur peut la modifier ou mettre fin à la réunion.</div>`}
      <div class="full"><label style="margin-bottom:6px">Participants * <button type="button" class="btn small ghost" id="mt-all">Tout sélectionner</button></label>
        <div class="mt-pick">${users.map((u) => `<label class="inline mt-pick-row"><input type="checkbox" data-uid="${u.id}"> ${avatar(u.name, u.color, u.online)} <span>${esc(u.name)}<small class="muted"> ${esc(u.job_title || "")}</small></span></label>`).join("") || `<div class="empty">Aucun autre utilisateur</div>`}</div></div>
    </div><div class="form-error" style="margin-top:12px"></div>`,
    onMount: (el) => { $("#mt-all", el).onclick = () => { const all = $$("[data-uid]", el); const on = !all.every((c) => c.checked); all.forEach((c) => c.checked = on); }; },
    buttons: [{ label: "Annuler" }, { label: "Lancer la réunion", cls: "primary", action: async (el) => {
      const member_ids = $$("[data-uid]", el).filter((c) => c.checked).map((c) => Number(c.dataset.uid));
      if (!member_ids.length) throw new Error("Choisissez au moins un participant");
      const m = await api("POST", "/api/meetings", { agenda: $("[name=agenda]", el).value.trim(), member_ids,
        duration_min: admin ? Number($("[name=duration]", el).value) : null });
      toast("Réunion ouverte : les participants sont prévenus", "ok");
      go(`#/reunions/${m.id}`);
    } }],
  });
}

async function viewMeetingRoom(view, id) {
  const m = await GET(`/api/meetings/${id}`);
  const live = m.status === "EN_COURS";
  view.innerHTML = `
    <div class="page-head"><a href="#/reunions">← Réunions</a><h1>${esc(m.title)}</h1>
      ${live ? `<span class="badge EN_COURS live">En cours</span>` : `<span class="badge none">Terminée</span>`}<div class="spacer"></div>
      ${m.can_manage ? `<button class="btn" id="mt-dur">⏱ Durée</button><button class="btn danger" id="mt-end">■ Mettre fin à la réunion</button>` : ""}
      ${!live ? `<a class="btn primary" href="/api/meetings/${m.id}/pdf?token=${encodeURIComponent(S.token)}" target="_blank">📄 Compte rendu PDF</a>` : ""}</div>
    <div class="mt-room">
      <div class="panel mt-info">
        <div class="mt-clock ${live ? "" : "done"}">${live ? `<span>Temps restant</span><b id="mt-left">${clock(m.seconds_left)}</b><small>fin prévue à ${hhmm(m.ends_at)} · ${m.duration_min} min</small>`
          : `<span>Réunion terminée</span><b>${hhmm(m.started_at)} → ${hhmm(m.ended_at)}</b><small>${esc(weekday(m.started_at.slice(0, 10)))} ${fmtDate(m.started_at)}</small>`}</div>
        ${m.agenda ? `<div class="mt-block"><h3>Ordre du jour</h3><div>${linkify(m.agenda)}</div></div>` : ""}
        <div class="mt-block mt-people-block"><h3>Participants · ${m.present}/${m.members.length} présent(s)</h3>
          ${m.members.map((x) => `<div class="mt-member ${x.joined_at ? "in" : ""}">${avatar(x.name, x.color)}<span>${esc(x.name)}<small>${esc(x.job_title || "")}</small></span>
            <em>${x.joined_at ? `présent · ${hhmm(x.joined_at)}` : live ? "attendu" : "absent"}</em></div>`).join("")}</div>
        <div class="mt-block small muted">Organisée par ${esc(m.organizer || "—")}${m.ended_by ? ` · clôture : ${esc(m.ended_by)}` : ""}</div>
      </div>
      <div class="panel mt-chat" id="mt-thread"></div>
    </div>`;
  mountThread($("#mt-thread"), {
    conv: m.conv, messages: m.messages, sendUrl: `/api/meetings/${m.id}/messages`,
    readonly: !live || !m.is_member,
    readonlyText: !live ? "La réunion est terminée : le compte rendu PDF reprend la liste des présents et tous les échanges." : "Vous consultez cette réunion sans y participer.",
  });
  if (live) {
    const t0 = Date.now(), left0 = m.seconds_left;
    CHAT.timer = setInterval(() => {
      const el = $("#mt-left");
      if (!el) { clearInterval(CHAT.timer); CHAT.timer = null; return; }
      const left = left0 - Math.floor((Date.now() - t0) / 1000);
      el.textContent = clock(left);
      el.closest(".mt-clock").classList.toggle("soon", left <= 300);
      if (left <= -5) { clearInterval(CHAT.timer); CHAT.timer = null; render(true); }
    }, 1000);
  }
  $("#mt-end") && ($("#mt-end").onclick = async () => {
    if (!(await confirmBox("Mettre fin à la réunion maintenant ? Le compte rendu PDF sera créé avec la liste des présents et les échanges.", "Mettre fin"))) return;
    try { await api("POST", `/api/meetings/${m.id}/end`); toast("Réunion terminée : compte rendu PDF créé", "ok"); render(); } catch (e) { toast(e.message, "error"); }
  });
  $("#mt-dur") && ($("#mt-dur").onclick = () => {
    const elapsed = Math.ceil((m.duration_min * 60 - m.seconds_left) / 60);
    modal({ title: "Durée de la réunion",
      body: `<p class="muted small" style="margin-top:0">Commencée à ${hhmm(m.started_at)} (il y a ${elapsed} min). Durée actuelle : ${m.duration_min} min.</p>
        <div class="form-grid"><label>Nouvelle durée totale (minutes)<input type="number" name="dur" min="${Math.max(5, elapsed + 1)}" max="600" value="${m.duration_min + 15}"></label>
        <div style="align-self:end;display:flex;gap:6px;flex-wrap:wrap">${[15, 30, 60].map((k) => `<button type="button" class="btn small" data-add="${k}">+${k} min</button>`).join("")}</div></div>
        <div class="form-error" style="margin-top:12px"></div>`,
      onMount: (el) => $$("[data-add]", el).forEach((b) => b.onclick = () => { $("[name=dur]", el).value = m.duration_min + Number(b.dataset.add); }),
      buttons: [{ label: "Annuler" }, { label: "Enregistrer", cls: "primary", action: async (el) => {
        await api("PUT", `/api/meetings/${m.id}/duration`, { duration_min: Number($("[name=dur]", el).value) });
        toast("Durée modifiée", "ok"); render();
      } }] });
  });
  refreshChatBadges();
}
