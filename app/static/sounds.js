/* STC 3.0 — notifications sonores : message reçu (messagerie, réunion) et nouvel élément sur le tableau de bord.
   Sons générés par le navigateur (Web Audio), aucun fichier à télécharger. Chargé en dernier. */
"use strict";

const SND = {
  ctx: null,
  on: localStorage.getItem("stc_sound") !== "off",
  last: {},
  snap: null,        // éléments du tableau de bord déjà connus : clé -> libellé
  snapUser: null,
  lastWrite: 0,      // dernière modification faite sur ce poste (pas de son pour ses propres ajouts)
  checking: false,
};

// Les navigateurs n'autorisent le son qu'après un premier clic ou une touche : on prépare le son à ce moment-là.
function soundUnlock() {
  try {
    if (!SND.ctx) SND.ctx = new (window.AudioContext || window.webkitAudioContext)();
    if (SND.ctx.state === "suspended") SND.ctx.resume();
  } catch { /* navigateur sans Web Audio */ }
}
["pointerdown", "keydown", "touchstart"].forEach((ev) => document.addEventListener(ev, soundUnlock, { passive: true }));

const SOUNDS = {
  chat: { wave: "sine", vol: 0.28, notes: [[988, 0, 0.16], [1319, 0.13, 0.32]] },                 // « ding-dong » : message
  meeting: { wave: "sine", vol: 0.28, notes: [[784, 0, 0.18], [988, 0.14, 0.18], [1319, 0.28, 0.4]] }, // invitation à une réunion
  dashboard: { wave: "triangle", vol: 0.3, notes: [[523, 0, 0.18], [659, 0.12, 0.18], [784, 0.24, 0.35]] }, // nouvel élément
};

function playSound(kind) {
  if (!SND.on) return;
  const now = Date.now();
  if (now - (SND.last[kind] || 0) < 1200) return;  // pas de rafale de sons
  SND.last[kind] = now;
  soundUnlock();
  const ctx = SND.ctx, s = SOUNDS[kind];
  if (!ctx || !s || ctx.state !== "running") return;
  const t0 = ctx.currentTime + 0.02;
  for (const [freq, at, dur] of s.notes) {
    const o = ctx.createOscillator(), g = ctx.createGain();
    o.type = s.wave; o.frequency.value = freq;
    g.gain.setValueAtTime(0.0001, t0 + at);
    g.gain.exponentialRampToValueAtTime(s.vol, t0 + at + 0.015);
    g.gain.exponentialRampToValueAtTime(0.0001, t0 + at + dur);
    o.connect(g).connect(ctx.destination);
    o.start(t0 + at); o.stop(t0 + at + dur + 0.05);
  }
}

// ---------------------------------------------------------------- Messagerie et réunions
(() => {
  const base = onChatEvent;
  onChatEvent = (ev) => {
    const mine = ev.from_id === S.user?.id;
    if (ev.meeting_started && !mine) playSound("meeting");
    else if (ev.message && !mine && ev.message.kind !== "system") playSound("chat");
    return base(ev);
  };
})();

// ---------------------------------------------------------------- Tableau de bord
// Ses propres ajouts ne sonnent pas : on note l'heure de chaque modification faite depuis ce poste.
(() => {
  const base = api;
  api = (method, ...rest) => { if (method !== "GET") SND.lastWrite = Date.now(); return base(method, ...rest); };
})();

/** Tous les éléments affichés sur le tableau de bord, avec un libellé pour la notification. */
async function dashboardItems() {
  const [d, mails, ct] = await Promise.all([GET("/api/dashboard"), GET("/api/mails?limit=6").catch(() => ({ items: [] })),
    GET("/api/contracts/alerts").catch(() => [])]);
  const m = new Map();
  d.on_air.forEach((p) => m.set(`air:${p.id}`, `à l'antenne : ${p.title}`));
  d.upcoming.forEach((p) => m.set(`up:${p.id}`, `prochaine entrée à l'antenne : ${p.title}`));
  d.recently_ended.forEach((p) => m.set(`end:${p.id}`, `sortie d'antenne : ${p.title}`));
  d.productions.forEach((p) => m.set(`prod:${p.id}`, `production : ${p.title}`));
  d.issues.forEach((i) => m.set(`iss:${i.production_id}:${i.msg}`, `alerte : ${i.title}`));
  d.overloads.forEach((o) => m.set(`ov:${o.date}:${o.slot_id}`, `écran saturé le ${fmtDate(o.date)}`));
  d.events.forEach((e) => m.set(`ev:${e.event_id}:${e.start}`, `événement : ${e.name}`));
  (mails.items || []).forEach((x) => m.set(`mail:${x.id}`, `courrier : ${x.subject}`));
  (ct || []).forEach((c) => m.set(`ct:${c.id}`, `contrat à renouveler : ${c.client_name}`));
  return m;
}

async function checkDashboard(silent = false) {
  if (!S.user || SND.checking) return;
  SND.checking = true;
  try {
    const items = await dashboardItems();
    if (SND.snap && SND.snapUser === S.user.id && !silent && Date.now() - SND.lastWrite > 4000) {
      const added = [...items.keys()].filter((k) => !SND.snap.has(k));
      if (added.length) {
        playSound("dashboard");
        toast(`🔔 Nouveau sur le tableau de bord — ${items.get(added[0])}${added.length > 1 ? ` (+${added.length - 1})` : ""}`, "ok");
      }
    }
    SND.snap = items; SND.snapUser = S.user.id;
  } catch { /* hors ligne */ }
  finally { SND.checking = false; }
}
const checkDashboardSoon = debounce(() => checkDashboard(), 700);

// Chaque modification reçue en temps réel (invalidate est appelé à chaque changement diffusé par le serveur)
(() => {
  const base = invalidate;
  invalidate = () => { base(); checkDashboardSoon(); };
})();
// Premier relevé à la connexion, puis contrôle régulier (éléments qui apparaissent avec la date : événements, contrats…)
(() => {
  const base = eventsReminder;
  eventsReminder = async (...a) => { await base(...a); if (!SND.snap || SND.snapUser !== S.user?.id) checkDashboard(true); };
})();
setInterval(() => checkDashboard(), 3 * 60 * 1000);

// ---------------------------------------------------------------- Activer / couper le son (menu utilisateur)
function drawSoundToggle() {
  const dd = $("#user-dropdown");
  if (!dd) return;
  let b = $("#sound-toggle", dd);
  if (!b) {
    b = document.createElement("button");
    b.id = "sound-toggle";
    dd.prepend(b);
    b.onclick = (e) => {
      e.stopPropagation();
      SND.on = !SND.on;
      localStorage.setItem("stc_sound", SND.on ? "on" : "off");
      drawSoundToggle();
      if (SND.on) { soundUnlock(); setTimeout(() => playSound("chat"), 60); }
    };
  }
  b.textContent = SND.on ? "🔔 Sons activés (cliquer pour couper)" : "🔕 Sons coupés (cliquer pour activer)";
}
document.addEventListener("DOMContentLoaded", drawSoundToggle);
