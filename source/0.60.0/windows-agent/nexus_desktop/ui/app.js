"use strict";
/* NEXUS Desktop. Toda la información viene del agente a través del puente
   (window.pywebview.api). Lo que el agente no puede medir se muestra como "—"
   con su motivo; aquí no se calcula ni se inventa ningún dato. */

// ------------------------------------------------------------------ utilidades
const $ = (selector, root = document) => root.querySelector(selector);
const ESCAPES = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ESCAPES[c]);
const DASH = "—";
const isNum = (v) => typeof v === "number" && Number.isFinite(v);
const num = (v, unit = "", digits = 0) => (isNum(v) ? `${v.toFixed(digits)}${unit ? " " + unit : ""}` : DASH);
const pct = (v) => (isNum(v) ? `${Math.round(v)} %` : DASH);
const gb = (bytes) => (isNum(bytes) ? `${(bytes / 1073741824).toFixed(1)} GB` : DASH);
const when = (iso) => { try { return new Date(iso).toLocaleString(window.NEXUS_LANG || "es"); } catch { return DASH; } };

function bridgeReady() {
  return new Promise((resolve) => {
    if (window.pywebview && window.pywebview.api) return resolve();
    window.addEventListener("pywebviewready", () => resolve(), { once: true });
  });
}
async function call(method, path, body) {
  const reply = await window.pywebview.api.request(method, path, body ?? null);
  if (!reply.ok) {
    const error = new Error(reply.error || "Error");
    error.status = reply.status;
    throw error;
  }
  return reply.data;
}
const api = {
  get: (path) => call("GET", path),
  post: (path, body = {}) => call("POST", path, body),
  put: (path, body) => call("PUT", path, body),
  del: (path) => call("DELETE", path),
};

// ------------------------------------------------------------------ avisos y diálogos
let toastTimer = null;
function toast(message, isError = false) {
  const el = $("#toast");
  el.textContent = message;
  el.className = "toast" + (isError ? " error" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), isError ? 7000 : 3500);
}
function closeModal() { $("#modal").classList.add("hidden"); }
function modal({ title, html, buttons }) {
  $("#modal-title").textContent = title;
  $("#modal-body").innerHTML = html;
  const bar = $("#modal-buttons");
  bar.innerHTML = "";
  for (const b of buttons) {
    const button = document.createElement("button");
    button.className = "btn " + (b.kind || "");
    button.textContent = b.label;
    button.onclick = () => b.onClick();
    bar.appendChild(button);
  }
  $("#modal").classList.remove("hidden");
}
function confirmDialog(title, text, okLabel = "Confirmar", kind = "primary", cancelLabel = "Cancelar") {
  return new Promise((resolve) => {
    modal({
      title, html: `<p>${esc(text)}</p>`,
      buttons: [
        { label: cancelLabel, onClick: () => { closeModal(); resolve(false); } },
        { label: okLabel, kind, onClick: () => { closeModal(); resolve(true); } },
      ],
    });
  });
}
// ---- Autorización en un solo panel (0.43)
// Antes, AUTO AI en un juego con antitrampas podía encadenar tres ventanas (avisos de riesgo, permisos ampliados y
// la confirmación de Engine.ini). Ahora es un panel: qué hará NEXUS, qué puede cambiar, el aviso que corresponda
// y una casilla «Autorizo». Solo cambia la presentación: los permisos se guardan con las mismas llamadas de siempre,
// el agente sigue decidiendo qué es SAFE/UNKNOWN/WARNING/RESTRICTED, y cada permiso aparte sigue siendo una casilla
// aparte y desmarcada. RESTRICTED nunca se ofrece. Todo es de ESTE juego.
// ¿Se puede ofrecer el permiso del archivo de ajustes en este juego? En la Beta, no en juegos con antitrampas
// que no son de Unreal (solo probado en simulado); la Dev lo ofrece siempre, para probarlo.
function fileOffer(d) {
  return !d || d.file_permission_possible !== false;
}
// <auth-plan>  (funciones puras: tests/test_authorization_panel.py las ejecuta con Node)
const AUTH_CONSENTABLE = ["UNKNOWN", "WARNING"];
// opts: { title, game, does, changes[], anticheat, fileOn, engineOn, enginePossible, filePossible, doorTest, offer, risk, allowSkip, detail }
function authPlan(opts) {
  const o = { allowSkip: true, offer: false, changes: [], detail: false, ...opts };
  const plan = { title: o.title || "Autorizar optimización", game: o.game || "", does: o.does || "",
    changes: (o.changes || []).filter(Boolean), anticheat: null, boxes: [], risk: null, detail: Boolean(o.detail), untested: Boolean(o.untested),
    // Prueba de puertas: se avisa ANTES de autorizar, bien visible.
    blurry: o.doorTest ? "En tu próxima partida la imagen se verá borrosa. Es una prueba; NEXUS la quita sola al cerrar el juego." : "",
    scope: o.game ? `Los cambios quedan asociados a ${o.game} y puedes restaurarlos con «Restaurar todo».` : "Los cambios quedan asociados a este juego y puedes restaurarlos con «Restaurar todo».",
    confirm: o.game ? `Autorizo a NEXUS a realizar estos cambios en ${o.game}.` : "Autorizo a NEXUS a realizar estos cambios." };
  if (o.anticheat) {
    const limited = !o.fileOn && !o.engineOn;
    plan.anticheat = { name: o.anticheat, limited,
      known: `Este juego usa ${o.anticheat}.`,
      unknown: "Eso por sí solo no significa que estos cambios estén prohibidos: NEXUS no ha podido comprobar qué permiten sus reglas.",
      scope: limited && o.filePossible === false && !o.enginePossible ? "En este juego NEXUS solo cambia el controlador de la gráfica y Windows, no los archivos del juego."
        : limited ? "Sin permisos ampliados, NEXUS solo cambia el controlador de la gráfica y Windows, no los archivos del juego."
        : "Tienes permisos ampliados activos en este juego." };
    if (o.offer && !o.fileOn && o.filePossible !== false) plan.boxes.push({ id: "file", label: "Permitir también el archivo de ajustes del juego",
      note: "Son las mismas opciones de su menú de gráficos, con copia para restaurarlas." });
    if (o.offer && !o.engineOn && o.enginePossible) plan.boxes.push({ id: "engine", label: "Permitir también Engine.ini (entiendo el riesgo)", sensitive: true,
      note: "Permite cambios que el menú no ofrece (niebla, hierba…). En juegos online algunas reglas lo consideran trampa y NEXUS no sabe si las de este juego lo permiten. NEXUS no esquiva el antitrampas: solo escribe ese archivo, con copia." });
  }
  const review = o.risk;
  const pending = ((review && review.pending) || []).filter((a) => AUTH_CONSENTABLE.includes(a.level));
  const restricted = [...((review && review.restricted) || []), ...((review && review.pending) || []).filter((a) => a.level === "RESTRICTED")];
  if (pending.length || restricted.length) {
    const warn = pending.filter((a) => a.level === "WARNING"), unknown = pending.filter((a) => a.level === "UNKNOWN");
    const kinds = [...new Set(warn.flatMap((a) => a.kinds || []))].map((k) => k.toLowerCase());
    const lines = [];
    if (warn.length) lines.push({ level: "WARNING", count: warn.length, text: `Cambian lo que se ve${kinds.length ? ": " + kinds.join(", ") : ""}. ${review.mode_text || "Modo de juego sin confirmar"}: algunas reglas de juego podrían considerarlo una ventaja.` });
    if (unknown.length) lines.push({ level: "UNKNOWN", count: unknown.length, text: "Sin confirmar: no consta que el juego permita estos cambios ni que los prohíba." });
    if (pending.length) lines.push({ level: "", count: 0, text: "NEXUS no tiene constancia de sanciones por ellos, pero no puede garantizar que estén permitidos." });
    plan.risk = { lines, optional: o.allowSkip !== false, ids: pending.map((a) => a.id),
      items: pending.map((a) => ({ id: a.id, name: a.name, level: a.level, level_name: a.level_name, kinds: a.kinds || [], reasons: a.reasons || [], evidence: a.evidence || [] })),
      restricted: restricted.map((a) => ({ id: a.id, name: a.name, reasons: a.reasons || [], evidence: a.evidence || [] })),
      text: (review && review.text) || "", mode_text: (review && review.mode_text) || "", policy_url: (review && review.policy_url) || "",
      label: "Incluir también los cambios con aviso" };
    if (!pending.length) plan.risk.optional = false;
  }
  return plan;
}
// Lo que la persona marcó → qué peticiones se hacen. Cancelar (choice null) no hace ninguna.
function authRequests(gameId, plan, choice) {
  if (!choice) return [];
  const base = `/game_config/games/${gameId}`, out = [];
  if (plan.risk && plan.risk.ids.length && (choice.risks || !plan.risk.optional))
    out.push([`${base}/risk-consent`, { ids: plan.risk.ids, accept: true, confirm: true }]);
  if (choice.file && plan.boxes.some((b) => b.id === "file")) out.push([`${base}/allow-settings-file`, plan.untested ? { allow: true, confirm: true, untested: true } : { allow: true, confirm: true }]);
  if (choice.engine && plan.boxes.some((b) => b.id === "engine")) out.push([`${base}/allow-engine-ini`, { allow: true, confirm: true }]);
  return out;
}
// </auth-plan>
function authHtml(plan) {
  const p = (t) => `<p>${esc(t)}</p>`;
  let html = plan.does ? p(plan.does) : "";
  if (plan.changes.length) html += `<div class="subhead">Puede cambiar</div><ul class="auth-list">${plan.changes.map((c) => `<li>${esc(c)}</li>`).join("")}</ul>`;
  if (plan.blurry) html += `<div class="auth-warn auth-blurry"><b>⚠ ${esc(plan.blurry)}</b></div>`;
  if (plan.anticheat) html += `<div class="perm-line">${esc(plan.anticheat.known)} ${esc(plan.anticheat.unknown)} ${esc(plan.anticheat.scope)}</div>`;
  for (const b of plan.boxes) html += `<label class="perm"><input type="checkbox" id="auth-${b.id}"><span>${esc(b.label)} <span class="dim small">(opcional)</span><span class="dim small auth-note${b.sensitive ? " warn" : ""}">${esc(b.note)}</span></span></label>`;
  const r = plan.risk;
  if (r) {
    html += `<div class="auth-warn">${r.items.length ? `<b>${r.items.length === 1 ? "1 cambio necesita tu permiso" : `${r.items.length} cambios necesitan tu permiso`}</b>` : ""}
      ${r.lines.map((l) => `<div class="small">${l.level ? `<span class="pill warn">${esc(l.level === "WARNING" ? "Aviso" : "Desconocido")} · ${l.count}</span> ` : ""}${esc(l.text)}</div>`).join("")}
      ${r.restricted.length ? `<div class="small"><span class="pill bad">Restringido · ${r.restricted.length}</span> ${r.restricted.length === 1 ? "NEXUS no aplicará este cambio: hay evidencia de que el desarrollador lo prohíbe." : "NEXUS no aplicará estos cambios: hay evidencia de que el desarrollador los prohíbe."}</div>` : ""}
      ${r.items.length || r.restricted.length ? `<details><summary class="dim small">Ver cuáles</summary><ul class="auth-list small">${r.restricted.map((a) => `<li>${esc(a.name)} <span class="pill bad">Restringido</span></li>`).join("")}${r.items.map((a) => `<li>${esc(a.name)} <span class="pill warn">${esc(a.level_name)}</span>${plan.detail ? `<div class="dim small">${esc(a.id)}${a.kinds.length ? " · " + esc(a.kinds.join(" · ")) : ""}</div><ul class="dim small">${a.reasons.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}</li>`).join("")}</ul></details>` : ""}
      ${plan.detail ? `<details><summary class="dim small">Detalle técnico</summary>${r.text.split("\n").map((t) => `<p class="dim small">${esc(t)}</p>`).join("")}<p class="dim small">${esc(r.mode_text)}${r.policy_url ? " · " + esc(r.policy_url) : ""}</p>${r.restricted.map((a) => `<div class="dim small">${esc(a.name)} · ${esc(a.id)} · ${a.evidence.map((e) => esc(`${e.summary || ""} ${e.source || ""} ${e.date || ""}`)).join(" · ")}</div>`).join("")}</details>` : ""}
      ${r.items.length && r.optional ? `<label class="perm"><input type="checkbox" id="auth-risks"><span>${esc(r.label)} <span class="dim small">(si no, se aplica todo lo demás sin ellos)</span></span></label>` : ""}
    </div>`;
  }
  html += `<p class="dim small">${esc(plan.scope)}</p><label class="perm auth-ok"><input type="checkbox" id="auth-ok"><span>${esc(plan.confirm)}</span></label>`;
  return html;
}
// Devuelve null si cancela, o { risks, file, engine } con lo que la persona marcó.
function authorizeDialog(plan) {
  return new Promise((resolve) => {
    modal({
      title: plan.title, html: authHtml(plan),
      buttons: [
        { label: "Cancelar", onClick: () => { closeModal(); resolve(null); } },
        { label: "Autorizar", kind: "primary", onClick: () => {
          if (!$("#auth-ok").checked) return;
          const on = (id) => Boolean($("#auth-" + id) && $("#auth-" + id).checked);
          const choice = { risks: on("risks"), file: on("file"), engine: on("engine") };
          closeModal(); resolve(choice);
        } },
      ],
    });
    const ok = $("#modal-buttons").lastElementChild;
    ok.disabled = true;
    $("#auth-ok").onchange = () => { ok.disabled = !$("#auth-ok").checked; };
  });
}
// Guarda lo autorizado con las llamadas de siempre. Devuelve false si algo falla (y lo dice).
async function grantAuthorization(gameId, plan, choice) {
  for (const [path, body] of authRequests(gameId, plan, choice)) {
    try {
      const done = await api.post(path, body);
      if ((done.ignored || []).length) toast(`${done.ignored.length} avisos ya no estaban pendientes: vuelve a revisarlos.`, true);
    } catch (error) { toast(error.message, true); return false; }
  }
  return true;
}
// Pide permiso (un solo panel) para lo pendiente de un juego y guarda lo que la persona autorice.
// Devuelve false si cancela. store=false: solo pregunta; el permiso viaja con la propia petición (accept_risk).
// extra: { game, does, title, changes } para decir en el mismo panel qué se va a hacer.
async function reviewRisks(gameId, pending = null, allowSkip = true, store = true, extra = {}) {
  let review = pending;
  if (!review) {
    try { review = await api.get(`/game_config/games/${gameId}/risk`); } catch { return true; }
  }
  if (!review || !(review.pending || []).some((a) => AUTH_CONSENTABLE.includes(a.level))) return true;
  const plan = authPlan({ title: "Autorizar cambios con aviso", ...extra, risk: review, allowSkip, detail: SHOW_TECH });
  const choice = await authorizeDialog(plan);
  if (!choice) return false;
  return store ? grantAuthorization(gameId, plan, choice) : true;
}
async function act(fn, okMessage) {
  try {
    const result = await fn();
    if (okMessage) toast(typeof okMessage === "function" ? okMessage(result) : okMessage);
    return result;
  } catch (error) {
    toast(error.message, true);
    return null;
  }
}

// ------------------------------------------------------------------ navegación
const ICONS = {
  community: '<path d="M21 11a8.5 8.5 0 0 1-9 8.5 11 11 0 0 1-4-.7L3 21l1.4-5A8 8 0 0 1 3 11a9 8.5 0 0 1 18 0Z"/><path d="M8 11h.2m3.7 0h.2m3.7 0h.2" stroke-width="2.4" stroke-linecap="round"/>',
  dashboard: '<path d="M3 10 12 2.5 21 10v10.5a1 1 0 0 1-1 1h-5.5V15h-5v6.5H4a1 1 0 0 1-1-1Z"/>',
  games: '<path d="M7 5h10q3 0 4 5l1.3 7.2q.5 4-3 2.6L15 16H9l-4.3 3.8q-3.5 1.4-3-2.6L3 10q1-5 4-5Z"/><path d="M6 10.5h4M8 8.5v4m7-1h.1m2.5-2h.1"/>',
  graphics: '<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9z"/><path d="M12 12l8-4.5M12 12v9M12 12L4 7.5"/>',
  display: '<rect x="3" y="4.5" width="18" height="12" rx="2"/><path d="M8.5 20h7M12 16.5V20"/>',
  pc: '<rect x="2" y="3" width="20" height="14" rx="1.5"/><path d="M8 21h8m-4 0v-4"/>',
  gamepad: '<circle cx="12" cy="12" r="9"/><path d="M12 7.5v9M7.5 12h9"/>',
  streaming: '<path d="M4.5 9a11 11 0 0 1 15 0"/><path d="M7.5 12.5a6.5 6.5 0 0 1 9 0"/><circle cx="12" cy="16.5" r="1.4"/>',
  brain: '<circle cx="12" cy="12" r="3.2"/><path d="M12 2.5v4M12 17.5v4M2.5 12h4M17.5 12h4M5.3 5.3l2.8 2.8M15.9 15.9l2.8 2.8M18.7 5.3l-2.8 2.8M8.1 15.9l-2.8 2.8"/>',
  remote: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c2.8 3 2.8 15 0 18M12 3c-2.8 3-2.8 15 0 18"/>',
  security: '<path d="m10 2-.6 2.5-2 .9L5.1 4 2.8 7l1.5 2.1-.6 1.8L1.5 12l1 3.4 2.5.2 1.4 1.8-.3 2.5 3.2 1.5 1.6-1.9h2.2l1.6 1.9 3.2-1.5-.3-2.5 1.4-1.8 2.5-.2 1-3.4-2.2-1.1-.6-1.8L21.2 7l-2.3-3-2.3 1.4-2-.9L14 2Z"/><circle cx="12" cy="12" r="3.5"/>',
};
const VIEWS = [
  { id: "community", title: "Comunidad", module: "community" },
  { id: "dashboard", title: "Panel", module: "pc_control" },
  { id: "games", title: "Mis juegos", module: "game_center" },
  { id: "graphics", title: "Smart Graphics AI", module: "smart_graphics" },
  { id: "display", title: "Pantalla", module: "smart_display" },
  { id: "pc", title: "Equipo", module: "pc_control" },
  { id: "gamepad", title: "Mandos", module: "gamepad" },
  { id: "streaming", title: "Game Streaming", module: "game_streaming", phone: true },
  { id: "remote", title: "Acceso remoto", module: "remote_access", phone: true },
  { id: "brain", title: "Asistente local", module: "ai_brain" },
  { id: "security", title: "Conexión y seguridad", module: "security_core" },
];
const state = { view: null, timer: null, modules: {}, covers: {}, history: { cpu: [], gpu: [], cpuTemp: [], gpuTemp: [] } };

// Vista sencilla (por defecto): se esconden el banco de pruebas, la investigación profunda y los
// permisos delicados. En la Dev, el enlace de opciones avanzadas los vuelve a enseñar; la Beta es siempre sencilla.
// Los bloques marcados como DEV solo existen en la edición Dev: al compilar la Beta se quitan, y las
// líneas BETA se descomentan en su lugar (packaging/edition_build.py). Desde el código fuente es la Dev.
function simpleView() { return true; }
const tech = () => "";
const SHOW_TECH = false;
// Lo que limita a un juego, en palabras de todos los días. Sale de las causas que mide el agente (confirmada o
// probable); nunca se inventa: sin datos suficientes, se dice.
const PLAIN_CAUSE = {
  "gpu:confirmed": "Tu tarjeta gráfica es la que marca los FPS en este juego.",
  "gpu:probable": "Tu tarjeta gráfica podría estar limitando el rendimiento. Se necesitan más mediciones para confirmarlo.",
  "cpu:confirmed": "Tu procesador está limitando el rendimiento en este juego.",
  "cpu:probable": "Tu procesador podría estar limitando el rendimiento. Se necesitan más mediciones para confirmarlo.",
  "vram:confirmed": "La memoria gráfica se llena y provoca tirones.",
  "vram:probable": "La memoria gráfica está cerca de su capacidad.",
  "ram:confirmed": "La memoria RAM se llena y provoca tirones.",
  "ram:probable": "La memoria RAM está cerca de su capacidad.",
  "thermal:confirmed": "La tarjeta gráfica se calienta tanto que baja su velocidad.",
  "thermal:probable": "La tarjeta gráfica va caliente. Revisa que el PC ventile bien.",
  "fps_cap:confirmed": "Los FPS los limita un tope (límite de FPS o sincronización vertical), no la potencia de tu PC.",
  "fps_cap:probable": "Puede haber un límite de FPS activo.",
  "storage:probable": "El juego está en un disco duro mecánico y se notan tirones al cargar.",
};
function plainCauses(causes) {
  const list = causes || [];
  const found = list.map((c) => PLAIN_CAUSE[`${c.cause}:${c.status}`]).filter(Boolean);
  if (found.length) return found;
  if (list.some((c) => c.cause === "insufficient")) return ["Todavía no hay datos suficientes: juega unos minutos con NEXUS abierto y sabrá qué limita a este juego."];
  return list.length ? ["No se ha encontrado ningún problema claro de rendimiento."] : [];
}
function applySimpleView() { document.body.classList.toggle("simple", simpleView()); }
function setSimpleView(on) { try { localStorage.setItem("nexus.simple", on ? "1" : "0"); } catch (error) { /* sin almacenamiento: se queda la sencilla */ } applySimpleView(); }

// ---- Opinión, valoración y apoyo al proyecto
// Las direcciones no están en la interfaz: las conoce y las abre el puente (nexus_desktop/bridge.py).
function openFeedback(prefill = "") {
  let stars = 0;
  modal({
    title: "Tu opinión sobre NEXUS",
    html: `<p class="dim small" style="margin-top:0">Estás probando una beta. Lo que cuentes aquí decide qué se arregla primero.</p>
      <div class="stars" id="fb-stars">${[1, 2, 3, 4, 5].map((n) => `<button data-star="${n}" title="${n} de 5">★</button>`).join("")}</div>
      <textarea class="input area" id="fb-text" maxlength="1500" placeholder="¿Qué te gusta? ¿Qué falla? ¿Qué debería mejorar?"></textarea>
      <p class="dim small">Al enviar se abre en tu navegador el formulario de opiniones de NEXUS, con tus estrellas y tu texto ya escritos: revísalo y pulsa Enviar. No hace falta cuenta. NEXUS no envía nada por su cuenta.</p>`,
    buttons: [
      { label: "Cancelar", onClick: closeModal },
      { label: "Enviar opinión", kind: "primary", onClick: async () => {
        const text = $("#fb-text").value.trim();
        if (!stars && !text) { toast("Pon una valoración o escribe algo.", true); return; }
        if (await window.pywebview.api.open_feedback(stars, text)) { closeModal(); toast("Se abrió el navegador con tu opinión lista para enviar. ¡Gracias!"); }
        else toast("No se pudo abrir el navegador.", true);
      } },
    ],
  });
  if (prefill) { $("#fb-text").value = prefill; $("#fb-text").focus(); }
  for (const button of document.querySelectorAll("#fb-stars button")) button.onclick = () => {
    stars = Number(button.dataset.star);
    for (const other of document.querySelectorAll("#fb-stars button")) other.classList.toggle("on", Number(other.dataset.star) <= stars);
  };
}

// ---- Funciones del teléfono: en la Beta llegan en una versión próxima («Próximamente»). El agente de
// la Beta solo escucha en este PC y el instalador no crea las reglas del firewall. En la Dev, todo igual.
function phoneSoon() { return state.edition === "beta"; }
function comingSoon(title, text, extra = "") {
  return `<div class="panel soon"><div class="soon-head"><h3>${esc(title)}</h3><span class="pill soon-pill">Próximamente</span></div>
    <p>${esc(text)}</p>${extra}
    <div class="note keep">En esta Beta, NEXUS funciona solo en este PC: no acepta conexiones de fuera ni abre puertos en el firewall de Windows.</div></div>`;
}
const SOON = {
  streaming: ["Juega en el teléfono", "Ver y jugar en el teléfono lo que pasa en el PC, en casa o fuera, con un mando. Llegará con la app NEXUS para el teléfono en una versión próxima."],
  remote: ["Tu PC desde fuera de casa", "Entrar en NEXUS desde el teléfono estés donde estés, por una red privada y cifrada, sin abrir puertos en el router. Llegará en una versión próxima."],
  security: ["Acceso desde el teléfono", "Emparejar el teléfono con este PC para ver su estado, optimizar juegos o encenderlo y apagarlo a distancia. Llegará con la app NEXUS para el teléfono en una versión próxima."],
};

const SECTIONS = [
  { id: "dashboard", title: "Inicio", pages: ["dashboard"] },
  { id: "games", title: "Juegos", pages: ["games", "graphics"] },
  { id: "pc", title: "Mi PC", pages: ["pc", "display", "gamepad"] },
  { id: "community", title: "Comunidad", pages: ["community"] },
  { id: "security", title: "Ajustes", pages: ["security", "remote", "streaming", "brain"] },
];
function buildNav() {
  const section = SECTIONS.find((s) => s.pages.includes(state.view));
  const nav = $("#nav");
  if (!nav.childElementCount) {
    for (const item of SECTIONS) {
      const button = document.createElement("button");
      button.className = "nav-item";
      button.dataset.section = item.id;
      button.innerHTML = `<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">${ICONS[item.id]}</svg><span>${esc(item.title)}</span>`;
      button.onclick = () => setView(item.id);
      nav.appendChild(button);
    }
  }
  for (const button of nav.children) {
    const active = section?.id === button.dataset.section;
    button.classList.toggle("active", active);
    if (active) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  }
  if (!section) return;
  const tabs = $("#section-pages");
  // En la biblioteca las herramientas se abren desde el menú de la cabecera.
  const pages = state.view === "games" ? [] : section.pages.map((id) => VIEWS.find((v) => v.id === id))
    .filter((v) => v && !(v.phone && phoneSoon()) && state.modules[v.module]?.state !== "planned");
  const key = [state.view, ...pages.map((v) => v.id)].join("|");
  if (tabs.dataset.key !== key) {
    tabs.dataset.key = key;
    tabs.innerHTML = pages.length < 2 ? "" : pages.map((v) =>
      `<button class="chip${v.id === state.view ? " active" : ""}" data-page="${v.id}" aria-pressed="${v.id === state.view}">${esc(v.title)}</button>`).join("");
    for (const button of tabs.children) button.onclick = () => setView(button.dataset.page);
    tabs.classList.toggle("nx-tabs",section.id==="pc");
    if(section.id==="pc")studio.pcTabs(tabs);
  }
  $("#preferences").hidden = state.view !== "security";
  $("#feedback").onclick = () => openFeedback();
  applySimpleView();

}

// ---- Apoyar NEXUS (solo Beta): un botón propio y fijo, y como mucho un agradecimiento cada 30 días.
// Nunca bloquea nada ni insiste.
const SUPPORT_ICON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M4 9h13v5a5 5 0 0 1-5 5H9a5 5 0 0 1-5-5z"/><path d="M17 10.5h1.5a2.5 2.5 0 0 1 0 5H17"/><path d="M8 3.5c-.8 1 .8 2 0 3M12 3.5c-.8 1 .8 2 0 3"/></svg>';
async function openSupport() {
  if (!(await window.pywebview.api.open_support())) toast("No se pudo abrir el navegador.", true);
}
// «Dale una ⭐ en GitHub» (solo Beta): como mucho una vez cada 30 días y nunca si ya la pulsó.
async function starDue() {
  if (state.edition !== "beta") return false;
  let due = false;
  try { due = await window.pywebview.api.star_due(); } catch { return false; }
  if (due) { try { await window.pywebview.api.star_asked(); } catch { /* se intentó */ } }
  return due;
}
async function openStar() {
  if (!(await window.pywebview.api.open_star())) toast("No se pudo abrir el navegador.", true);
}
function setActions(html = "") { delete $("#view-actions").dataset.html; $("#view-actions").innerHTML = html; }
function setView(id,option) {
  NXCommunity.navigate(id);
  clearInterval(state.timer);
  state.loop = null;
  state.timer = null;
  state.view = id;
  state.pcRequest = null;
  document.body.classList.remove("nx-game-open");
  state.libraryRequest = null;
  stopLibrary();
  $("#view").scrollTop = 0;
  delete $("#view").dataset.painted;
  $("#view").classList.remove("steady");
  const view = VIEWS.find((v) => v.id === id);
  const section = SECTIONS.find((s) => s.pages.includes(id));
  $("#view-title").textContent = section.id === "games" ? view.title : section.title;
  setActions();
  buildNav();
  const module = state.modules[view.module];
  if (module && module.state === "planned") return renderPlanned(module);
  if(id==="games" && option?.id) return renderGame(option);
  if(id==="pc" && option) return ["processes","apps","power"].includes(option) ? renderPc(option) : renderPc("hardware","memory",option);
  RENDER[id]();
}
function every(ms, fn) { fn(); state.timer = setInterval(fn, ms); }
/* Sondeo rápido encadenado: la siguiente consulta sale cuando llega la respuesta
   de la anterior, así nunca se acumulan aunque el agente tarde. */
function poll(ms, fn) {
  const token = {};
  state.loop = token;
  (async () => {
    while (state.loop === token) {
      await fn();
      await new Promise((resolve) => setTimeout(resolve, ms));
    }
  })();
}
/* Vistas que se refrescan solas (mando, procesos): si el contenido no cambió no
   se toca la pantalla, y tras el primer pintado los paneles no repiten la
   animación de entrada. Sin esto la vista parpadea en cada refresco. */
function paint(html) {
  const view = $("#view");
  if (view.dataset.painted === html) return;
  const first = view.dataset.painted === undefined;
  view.dataset.painted = html;
  view.innerHTML = html;
  view.classList.toggle("steady", !first);
}

function renderPlanned(module) {
  $("#view").innerHTML = `<div class="panel"><h3>Todavía no disponible</h3>
    <div class="lead">${esc(module.name)}</div>
    <p class="dim">${esc(module.description)}</p>
    <p class="note">${esc(module.detail)}. Esta sección no muestra datos porque el módulo aún no está implementado.</p></div>`;
}

// ------------------------------------------------------------------ estado del agente
async function refreshAgent() {
  try {
    const modules = await api.get("/modules");
    state.modules = Object.fromEntries(modules.map((m) => [m.id, m]));
    $("#agent-dot").className = "dot on";
    $("#agent-label").textContent = "Agente conectado";
    $("#banner").classList.add("hidden");
    return true;
  } catch (error) {
    $("#agent-dot").className = "dot off";
    $("#agent-label").textContent = "Agente sin conexión";
    $("#banner").textContent = error.message;
    $("#banner").classList.remove("hidden");
    return false;
  }
}

// ------------------------------------------------------------------ panel
const RING = 2 * Math.PI * 54;
function gaugeHtml(id, label) {
  return `<div class="gauge"><svg viewBox="0 0 132 132">
      <defs><linearGradient id="ring" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#00e5ff"/><stop offset="1" stop-color="#1a73ff"/></linearGradient></defs>
      <circle class="track" cx="66" cy="66" r="54"/>
      <circle class="value" id="${id}-ring" cx="66" cy="66" r="54" stroke-dasharray="${RING}" stroke-dashoffset="${RING}"/>
      <text x="66" y="66" id="${id}-text">${DASH}</text></svg>
    <div class="label">${label}</div><div class="dim small num" id="${id}-detail">&nbsp;</div></div>`;
}
function setGauge(id, value, detail) {
  const v = isNum(value) ? Math.max(0, Math.min(100, value)) : 0;
  $(`#${id}-ring`).style.strokeDashoffset = String(RING * (1 - v / 100));
  $(`#${id}-text`).textContent = isNum(value) ? `${Math.round(value)}%` : DASH;
  $(`#${id}-detail`).textContent = detail;
}
function sparkline(values, max) {
  const points = values.filter(isNum);
  if (points.length < 2) return '<svg class="spark" viewBox="0 0 100 40" preserveAspectRatio="none"></svg>';
  const top = max || Math.max(...points, 1);
  const step = 100 / (points.length - 1);
  const coords = points.map((v, i) => `${(i * step).toFixed(2)},${(40 - (v / top) * 36 - 2).toFixed(2)}`).join(" ");
  return `<svg class="spark" viewBox="0 0 100 40" preserveAspectRatio="none"><polygon class="fill" points="0,40 ${coords} 100,40"/><polyline points="${coords}"/></svg>`;
}
function push(list, value) { list.push(value); if (list.length > 90) list.shift(); }

function renderDashboard() { studio.dashboard(); }

// ------------------------------------------------------------------ juegos
// Sin portada: un degradado propio de cada juego con sus iniciales y su nombre (no el nombre del lanzador).
function coverPlaceholder(game) {
  const name = String(game.name || "");
  let hash = 0;
  for (const ch of name) hash = (hash * 31 + ch.codePointAt(0)) >>> 0;
  const hue = hash % 360;
  const words = name.replace(/[^\p{L}\p{N} ]/gu, " ").split(/\s+/).filter(Boolean);
  const initials = (words.length > 1 ? words[0][0] + words[1][0] : (words[0] || "?").slice(0, 2)).toUpperCase();
  return `<div class="cover-placeholder" style="--hue:${hue}"><b>${esc(initials)}</b><span>${esc(name)}</span><small>${esc(game.launcher_name || game.launcher)}</small></div>`;
}
async function coverOf(id, landscape = false) {
  const key = (landscape ? "wide:" : "box:") + id;
  if (!(key in state.covers)) {
    state.covers[key] = window.pywebview.api.cover(id, landscape).catch(() => { delete state.covers[key]; return null; });
  }
  return state.covers[key];
}
// Añadir a mano un juego que ningún lanzador conoce (Battle.net, emuladores, juegos sueltos…).
async function addGameDialog() {
  let path = null;
  try { path = await window.pywebview.api.pick_game_exe(); } catch { /* sin diálogo de Windows */ }
  if (!path) return;
  const guess = path.split("\\").pop().replace(/\.exe$/i, "");
  modal({
    title: "Añadir un juego",
    html: `<p class="dim small" style="margin-top:0">NEXUS abrirá este programa cuando pulses «Iniciar juego» y medirá sus FPS mientras juegas.</p>
      <div class="small selectable" style="margin-bottom:10px">${esc(path)}</div>
      <input class="input" id="add-game-name" maxlength="120" value="${esc(guess)}" placeholder="Nombre del juego" style="width:100%;letter-spacing:0">`,
    buttons: [
      { label: "Cancelar", onClick: closeModal },
      { label: "Añadir", kind: "primary", onClick: async () => {
        const name = $("#add-game-name").value.trim();
        if (!name) { toast("Escribe el nombre del juego.", true); return; }
        try {
          await api.post("/game_center/games/manual", { name, exe: path });
          closeModal(); toast("Juego añadido."); state.launcherFilter = null; state.runningOnly = false; state.search = "";
          if (state.libraryRequest) renderGames();
        } catch (error) { toast(error.message, true); }
      } },
    ],
  });
}
function libraryKey(value) {
  return value.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().trim();
}

function visualMenu(info) {
  if (!info?.enabled) return "";
  const rows = info.menu || [];
  const mapped = rows.filter(r => r.key).length;
  return `<details class="discovery visual-menu" id="menu-book">
    <summary><b>Menú gráfico</b> · <span>Opciones guardadas</span> ${rows.length} · <span>Vinculadas</span> ${mapped}</summary>
    <p class="small">Usa una captura actual de la misma página del menú cada vez. Cambia solo una opción, aplica y espera a que el juego guarde. Prueba tres niveles y vuelve al inicial.</p>
    <div class="menu-actions"><button class="btn primary" id="read-menu">Leer captura</button>
      <button class="btn" id="type-menu">Anotar valores</button>
      ${rows.length ? '<button class="btn" id="forget-menu">Borrar lecturas</button>' : ""}</div>
    <p class="dim small">La imagen se procesa en este PC. Solo se guardan las filas que confirmes y los valores locales usados para compararlas.</p>
    <div class="discovery-list">${rows.map(row => `<div class="discovery-row"><b>${esc(row.name)}</b>
      <div>${row.key ? `<span class="pill on">Vínculo inferido</span><div class="small">${esc(row.key)} · ${esc(row.levels.join(" → "))}</div>` :
        row.changes ? `<span>Comparaciones</span> · ${row.changes}` : '<span class="dim">Sin vínculo</span>'}</div>
      <b class="num">${esc(row.value)}</b></div>`).join("")}</div>
    </details>`;
}

function bindVisualMenu(el, game, info, reload) {
  if (!el.querySelector("#menu-book")) return;
  const post = async (rows, clear = false) => {
    await api.post(`/game_config/games/${game.id}/menu-reading`, {rows, clear, confirm:true});
    closeModal();
    if (!el.isConnected) return;
    await reload();
    const panel = el.querySelector("#menu-book");
    if (panel) panel.open = true;
  };
  const review = (rows, message) => {
    const row = r => `<div class="menu-pair"><input class="input" maxlength="80" aria-label="Nombre del ajuste" placeholder="Nombre del ajuste" value="${esc(r.name)}">
      <input class="input" maxlength="48" aria-label="Valor visible" placeholder="Valor visible" value="${esc(r.value)}">
      <button class="btn" aria-label="Quitar fila">×</button></div>`;
    const save = async () => {
      const values = [...document.querySelectorAll("#menu-pairs .menu-pair")].map(r => [...r.querySelectorAll("input")].map(i => i.value.trim()));
      if (!values.length || values.some(([k,v]) => k.length < 2 || !v)) {
        toast("Completa o quita las filas vacías.", true); return;
      }
      const button = $("#modal-buttons").lastElementChild;
      button.disabled = true;
      try { await post(values); } catch (error) { toast(error.message, true); button.disabled = false; }
    };
    modal({title: game.name, html: `<p>${esc(message)}</p>
      <div id="menu-pairs">${(rows.length ? rows : [{name:"",value:""}]).map(row).join("")}</div>
      <button class="btn" id="menu-add">Añadir fila</button>`, buttons: [
        {label:"Cancelar",onClick:closeModal},{label:"Guardar lectura",kind:"primary",onClick:save}]});
    $("#menu-pairs").onclick = e => { if (e.target.matches("button")) e.target.parentElement.remove(); };
    $("#menu-add").onclick = () => {
      if ($("#menu-pairs").children.length >= 64) return;
      $("#menu-pairs").insertAdjacentHTML("beforeend",row({name:"",value:""}));
      $("#menu-pairs").lastElementChild.querySelector("input").focus();
    };
  };
  const pick = el.querySelector("#read-menu");
  pick.onclick = async () => {
    pick.disabled = true;
    try {
      const rows = await window.pywebview.api.pick_graphics_menu();
      if (rows && el.isConnected) review(rows, rows.length ? "Corrige el texto y elimina todo lo que no sea un ajuste gráfico." : "No se distinguieron las filas. Puedes anotarlas aquí.");
    } catch {
      if (el.isConnected) review([], "No se pudo leer la captura con Windows. Puedes anotar las opciones.");
    } finally { pick.disabled = false; }
  };
  el.querySelector("#type-menu").onclick = () => review(info.menu || [], "Anota los valores actuales del menú del juego.");
  const forget = el.querySelector("#forget-menu");
  if (forget) forget.onclick = async () => {
    if (!await confirmDialog("Borrar lecturas", "Se eliminarán las lecturas del menú y sus vínculos para este juego.", "Borrar")) return;
    try { await post([], true); } catch (error) { toast(error.message, true); }
  };
}

function discoveryPanel(info) {
  if (!info || !info.items.length) return "";
  const sources = {menu: "Menú del juego", perfil: "Por perfil gráfico", declarado: "Declarados por el juego", aprendido: "Observados", motor: "Motor", archivo: "Estimados por el formato"};
  const items = info.items.slice().sort((a, b) => Number(!!b.seen.length) - Number(!!a.seen.length));
  const rows = items.map(s => {
    const decision = {testing:"En prueba", kept:"Cambio conservado", quality:"Calidad aumentada", reverted:"Cambio revertido",
      solo_menu:"Cambio rechazado por el juego", problem:"Revisar restauración", skipped:"Omitido"}[s.decision];
    const order = s.scale?.values || [];
    const source = sources[s.scale?.source] || (s.events ? "Orden por confirmar" : "Sin escala confirmada");
    const values = order.length ? order : s.choices.length ? s.choices : s.seen;
    return `<div class="discovery-row">
      <div><b>${esc(s.name)}</b><div class="dim small selectable">${esc([s.file, s.section, s.key].filter(Boolean).join(" · "))}</div></div>
      <div><span class="pill">${esc(source)}</span><div class="small">${values.map(v => v === s.current ? "<strong>" + esc(v) + "</strong>" : esc(v)).join(order.length ? " → " : " · ")}</div></div>
      <div><b class="num">${esc(s.current)}</b><div class="dim small">${esc(s.state)}</div>${decision ? `<div class="small">${esc(decision)}</div>` : ""}</div></div>`;
  });
  return `<details class="discovery"><summary><b>Ajustes descubiertos</b> · ${items.length} <span class="dim">· <span>Con cambios observados</span> ${items.filter(s => s.seen.length).length}</span></summary>
    <div class="note">${info.enabled ? "NEXUS observa los archivos durante la partida y compara los ajustes al cerrar. Solo prueba cambios con el juego cerrado." : "Aprendizaje local desactivado."}</div>
    ${info.dynamic ? '<div class="note">El archivo incluye resolución dinámica. Su funcionamiento durante la partida depende del juego.</div>' : ""}
    ${info.preset_files?.length ? `<div class="dim small"><span>Perfiles de calidad detectados</span> · ${esc(info.preset_files.join(", "))}</div>` : ""}
    ${info.testing?.length ? `<div class="note"><b>Prueba conjunta</b> · ${esc(info.testing.join(" + "))}</div>` : ""}
    ${info.last_group?.names?.length ? `<div class="note"><b>${info.last_group.kept ? "Grupo conservado" : "Prueba revertida"}</b> · ${esc(info.last_group.names.join(" + "))}
      ${info.last_group.after != null ? `<div class="small">${esc(info.last_group.before)} → ${esc(info.last_group.after)} FPS</div>` : ""}</div>` : ""}
    <input type="search" class="input" id="discovery-query" aria-label="Buscar ajuste" placeholder="Buscar ajuste">
    <div class="discovery-list">${rows.join("")}</div><div class="dim" id="discovery-empty" hidden>Sin coincidencias</div></details>`;
}

function fpsTrace(summary) {
  const rows = summary.fps_trace || [];
  const values = rows.map(r => r[1]).filter(isNum);
  if (!values.length) return "";
  const top = Math.max(10, Math.ceil(Math.max(...values) / 10) * 10);
  const interval = (summary.interval_seconds || 5) * 1000;
  let path = "", dots = "", prev = null;
  rows.forEach(([ts, fps], i) => {
    if (!isNum(fps)) { prev = null; return; }
    const time = Date.parse(ts), x = 4 + 472 * i / Math.max(1, rows.length - 1);
    const y = 82 - 76 * fps / top;
    const join = prev !== null && time > prev && time - prev <= interval * 1.8;
    path += (join ? "L" : "M") + x + " " + y;
    dots += `<circle cx="${x}" cy="${y}" r="2.6"><title>${esc(when(ts))} · ${num(fps, "FPS", 1)}</title></circle>`;
    prev = time;
  });
  return `<section class="fps-trace">
    <div class="line"><strong>FPS recientes</strong><span><span class="dim">Último valor válido</span> <b class="num">${num(values[values.length - 1], "FPS", 1)}</b></span></div>
    <div class="trace-plot"><div class="num dim"><span>${top}</span><span>${top / 2}</span><span>0</span></div>
    <svg viewBox="0 0 480 88" preserveAspectRatio="none" aria-label="FPS recientes" role="img">
      <path d="M0 6H480M0 44H480M0 82H480" stroke="var(--line)" />
      <path d="${path}" stroke="currentColor" stroke-width="2" fill="none" vector-effect="non-scaling-stroke"/>${dots}
    </svg></div>
    <div class="line dim"><span>${esc(when(rows[0][0]))}</span><span>${esc(when(rows[rows.length - 1][0]))}</span></div>
    <div class="small"><span>Muestras válidas</span> <b>${values.length} / ${rows.length}</b> · <span class="dim">Los huecos indican pausas o muestras descartadas.</span></div>
  </section>`;
}


// Biblioteca. Las respuestas de una selección anterior sólo se escriben en su propio nodo.
function libraryHeader() {
  setActions(`<label class="library-search">
    <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/></svg>
    <input type="search" id="game-search" placeholder="Buscar juego" aria-label="Buscar juego" autocomplete="off" value="${esc(state.search || "")}">
  </label>
    <button id="add-game" class="btn">${studio.ic("plus",17)}<span>Añadir juego</span></button>
  <details id="game-tools"><summary title="Opciones de la biblioteca" aria-label="Opciones de la biblioteca">•••</summary>
    <div class="library-menu">

      <button id="game-graphics">Smart Graphics AI</button>
      <button id="game-auto">AUTO AI en todos los juegos</button>
      <button id="library-running" aria-pressed="${!!state.runningOnly}">Solo abiertos</button><div id="launcher-filter"></div>
    </div></details>`);
  const menu = $("#game-tools");
  menu.onkeydown = (event) => {
    if (event.key === "Escape") { menu.open = false; $("summary", menu).focus(); }
  };
  menu.onfocusout = (e) => { if (!menu.contains(e.relatedTarget)) menu.open = false; };
  $("#game-graphics").onclick = () => setView("graphics");
  $("#add-game").onclick = () => { menu.open = false; addGameDialog(); };
  $("#game-auto").disabled = true;
}

function libraryArt(el, game) {
  if (!game.cover_url) return;
  coverOf(game.id, true).then((uri) => {
    if (!uri || !el.isConnected) return;
    const image = new Image();
    image.alt = "";
    image.onload = () => {
      if (el.isConnected) el.replaceChildren(image);
    };
    image.src = uri;
  }).catch(() => {}); // Se conservan las iniciales si la portada no está disponible.
}

async function libraryPerformance(el, id) {
  const base = `/game_center/games/${id}`;
  try {
    const s = await api.get(base + "/summary");
    if (!el.isConnected) return;
    if (!s.samples) {
      el.innerHTML = '<strong>Rendimiento</strong><span class="dim">Juega una partida para ver tus mediciones.</span>';
      return;
    }
    // El agente resume hasta 720 muestras. No necesariamente son de una sola partida.
    if (!(s.fps?.samples > 1)) {
      el.innerHTML = `<strong>Rendimiento</strong><div><b>${num(s.fps?.avg, "FPS", 1)}</b><span>${s.fps?.samples ? "Última lectura válida" : "Sin muestras"}</span></div><span class="dim">Faltan datos para calcular la media</span>`;
      return;
    }
    el.innerHTML = `<strong>Rendimiento</strong>
      <div><b>${num(s.fps?.avg, "FPS")}</b><span>Media</span></div>
      <div><b>${num(s.fps_1pct_low, "FPS")}</b><span>${s.fps_low_method === "typical" ? "FPS bajos típicos" : "1 % low"}</span></div>
      <div><b>${pct(s.gpu_usage_percent?.avg)}</b><span>Uso medio de GPU</span></div>`;
    if (s.fps?.samples > 1) {
      const rows = await api.get(base + "/history?limit=60").catch(() => []);
      const fps = rows.map((r) => r.fps).filter(isNum);
      if (el.isConnected && fps.length > 1) el.insertAdjacentHTML("beforeend", `<aside title="Últimas muestras de FPS">${sparkline(fps)}</aside>`);
    }
  } catch { el.textContent = "Mediciones no disponibles."; }
}

async function libraryPlan(el, game) {
  // Consulta de sólo lectura y sólo para el juego destacado, nunca para la lista completa.
  try {
    const plan = await api.get(`/game_config/games/${game.id}/library-status`);
    if (!el.isConnected) return;
    nexusPanels.libraryInfo(el,game,plan);
  } catch { /* Sin el plan se conserva el perfil conocido. */ }
}

function stopLibrary() {
  clearTimeout(state.featureTimer);
  state.coversObserver?.disconnect();
  state.coversObserver = null;
  state.refreshFeatured = null;
}

function showLibrary(games) {
  stopLibrary();
  const root = $("#library");
  const fold = (s) => s.normalize("NFD").replace(/\p{M}/gu, "").toLocaleLowerCase();
  const query = fold((state.search || "").trim());
  const shown = games.filter((g) => (!state.launcherFilter || g.launcher === state.launcherFilter) && (!state.runningOnly || g.running) && fold(g.name + " " + (g.launcher_name || g.launcher)).includes(query));
  const game = shown.find((g) => g.id === state.featured) || shown.find((g) => g.running) || shown[0];
  if (!game) {
    root.innerHTML = '<div class="empty">No se encontraron juegos.<br><button class="btn" id="reset-search">Quitar filtros</button></div>';
    $("#reset-search").onclick = () => { state.launcherFilter = null; state.runningOnly = false; state.search = ""; renderGames(); };
    return;
  }
  const cards = shown;
  const tags = (g, showRunning = true) => `${showRunning && g.running ? '<span class="pill on">Juego abierto</span>' : ""}
    ${g.anticheat ? `<span class="pill warn">${esc(g.anticheat)}</span>` : ""}
    ${g.detection?.level === "probable" ? `<span class="pill warn" title="${esc((g.detection.reasons || []).join(". "))}">Detección probable</span>` : ""}`;
  root.innerHTML = `<article class="featured">
      <div class="library-art" aria-hidden="true">${coverPlaceholder(game)}</div>
      <div class="featured-info">
        <h2 data-no-i18n>${esc(game.name)}</h2>
        <div class="featured-summary"><span data-no-i18n>${esc(game.launcher_name || game.launcher)}</span><span>${esc(game.graphics_profile?.mode_name || "perfil original")}</span></div>
        <div class="library-tags">${tags(game, false)}</div>
        <div class="actions">
          <button class="btn primary" id="play-game" ${game.running ? "disabled" : ""}><svg viewBox="0 0 18 18" aria-hidden="true"><path fill="currentColor" d="M3 2Q3 0 5 1L16 8Q18 9 16 10L5 17Q3 18 3 16Z"/></svg>${game.running ? "Juego abierto" : "Jugar"}</button>
          <button class="btn" id="game-analysis">Configurar</button>
        </div>
      </div>
    </article>
    <div class="nx-library-data"><section class="performance-strip"><strong>Rendimiento</strong><span class="dim">Leyendo…</span></section></div>
    <div class="library-cards">${cards.map((g) => `<button class="library-card" aria-pressed="${g===game}" title="${esc(g.name)} · ${esc(g.launcher_name || g.launcher)}">
      <span class="library-art" aria-hidden="true">${coverPlaceholder(g)}</span><span class="library-tags">${tags(g)}</span>
      <b data-no-i18n>${esc(g.name)}</b><small>${esc(g.graphics_profile?.mode_name||g.launcher_name||g.launcher)}</small>
      ${g===game?`<i>${studio.ic("check",15)}</i>`:""}</button>`).join("")}</div>`;
  nexusPanels.library(game,shown.length);
  $("#game-analysis").onclick = () => renderGame(game);
  $("#play-game").onclick = async ({currentTarget}) => {
    currentTarget.disabled = true;
    try {
      await api.post(`/game_center/games/${game.id}/launch`);
      toast("Orden de inicio enviada.");
    } catch (error) { toast(error.message, true); }
    finally { currentTarget.disabled = false; }
  };
  libraryArt($(".featured .library-art"), game);
  const summary = $(".featured-summary"), strip = $(".performance-strip");
  // Al volver del juego, sincroniza el botón y las mediciones sin perder el filtro o la posición.
  let checking = false;
  state.refreshFeatured = async () => {
    if (checking || document.hidden || !strip.isConnected) return;
    checking = true;
    try {
      const current = await api.get(`/game_center/games/${game.id}`);
      if (!strip.isConnected || game.running === current.running) return;
      game.running = current.running;
      const play = $("#play-game");
      play.disabled = game.running;
      play.lastChild.textContent = game.running ? "Juego abierto" : "Jugar";
      libraryPerformance(strip, game.id);
      libraryPlan(summary, game);
    } catch { /* Vuelve a intentarlo cuando responda el agente. */ }
    finally { checking = false; }
  };
  state.featureTimer = setTimeout(() => {
    if (!summary.isConnected) return;
    libraryPerformance(strip, game.id);
    libraryPlan(summary, game);
  }, 180);
  const observer = new IntersectionObserver((entries) => {
    for (const {target, isIntersecting} of entries) {
      if (!isIntersecting) continue;
      observer.unobserve(target);
      libraryArt($(".library-art", target), cards[Number(target.dataset.index)]);
    }
  }, {root: $("#view"), rootMargin: "160px"});
  state.coversObserver = observer;
  root.querySelectorAll(".library-card").forEach((card, i) => {
    card.dataset.index = i;
    card.onclick = () => {
      state.featured = cards[i].id;
      showLibrary(games);
      $("#view").scrollTop = 0;
      $("#game-analysis").focus({preventScroll: true});
    };
    observer.observe(card);
  });
}

async function renderGames(tool = "") {
  const request = state.libraryRequest = {};
  stopLibrary();
  $("#view").innerHTML = '<div class="empty">Leyendo la biblioteca…</div>';
  libraryHeader();
  let games;
  try { games = await api.get("/game_center/games"); }
  catch (error) {
    if (request === state.libraryRequest) $("#view").innerHTML = `<div class="empty bad">${esc(error.message)}</div>`;
    return;
  }
  if (request !== state.libraryRequest) return;
  if (!games.length) {
    // Biblioteca vacía: se dice dónde busca NEXUS de verdad (la lista sale del agente) y cómo añadir lo demás.
    let stores = [];
    try { stores = (await api.get("/game_center/launchers")).filter((l) => l.id !== "manual" && l.id !== "steamsc").map((l) => l.name); } catch { /* sin lista */ }
    if (request !== state.libraryRequest) return;
    $("#view").innerHTML = `<div class="empty">NEXUS no ha encontrado juegos instalados en este PC.
      ${stores.length ? `<div class="dim small" style="margin-top:8px">Busca en ${esc(stores.join(", "))}.</div>` : ""}
      <div class="dim small" style="margin-top:8px">Si tu juego es de otro sitio, añádelo con «Añadir un juego».</div></div>`;
    return;
  }
  // Filtro por lanzador: solo cuando hay juegos de más de uno.
  const stores = [...new Map(games.map((g) => [g.launcher, g.launcher_name || g.launcher])).entries()];
  if (state.launcherFilter && !stores.some(([id]) => id === state.launcherFilter)) state.launcherFilter = null;
  const libraryAuto = await api.get("/game_config/library-auto").catch(() => null);
  const modeNotes = {
    auto: "Ajusta la calidad según tu PC, los FPS y la estabilidad de cada juego.",
    max_fps: "Busca más FPS incluso por encima de los Hz de tu pantalla. Prueba bajar la calidad y comprueba la mejora.",
    balanced: "Busca fluidez hasta alcanzar tu objetivo de FPS y conserva la calidad si ya llegas.",
    ultra: "Prueba subir la calidad cuando hay margen. Revierte la prueba si pierde fluidez."
  };
  if (request !== state.libraryRequest) return;
  const search = $("#game-search");
  state.search = search.value;
  search.oninput = () => {
    state.search = search.value;
    $("#view").scrollTop = 0;
    showLibrary(games);
  };
  const filters = $("#launcher-filter");
  if (stores.length > 1) {
    filters.innerHTML = `<button data-launcher="">Todos <span>${games.length}</span></button>` +
      stores.map(([id, name]) => `<button data-launcher="${esc(id)}">${esc(name)} <span>${games.filter((g) => g.launcher === id).length}</span></button>`).join("");
    for (const button of filters.children) {
      button.classList.toggle("current", button.dataset.launcher === (state.launcherFilter || ""));
      button.onclick = () => { state.launcherFilter = button.dataset.launcher || null; renderGames(); };
    }
  }
  $("#library-running").classList.toggle("current", !!state.runningOnly);
  $("#library-running").onclick = () => { state.runningOnly = !state.runningOnly; renderGames(); };
  $("#game-tools").classList.toggle("filtered", !!state.launcherFilter || !!state.runningOnly);
  const auto = state.autoResult;
  const autoGame = (r) => `<div class="change"><div class="line"><span>${esc(r.name)}${r.anticheat ? ` <span class="pill warn">${esc(r.anticheat)}</span>` : ""}</span><span class="pill ${r.state === "OPTIMIZADO" ? "on" : ""}">${esc(r.state || "SIN ANALIZAR")}</span></div>
      ${SHOW_TECH && r.research ? `<div class="dim small">Investigación ${r.research.complete ? "completa" : "incompleta"}: ${r.research.counts.ANALIZADO} archivos entendidos, ${r.research.counts.OPACO} sin entender.</div>` : ""}
      ${(r.applied || []).map((a) => `<div class="note keep" style="color:var(--ok)">✓ ${esc(a)}</div>`).join("")}
      ${!(r.applied || []).length && !r.skipped && !(r.problems || []).length ? '<div class="note keep">Nada nuevo que aplicar: ya estaba como pide AUTO AI o no hay nada que NEXUS pueda cambiar.</div>' : ""}
      ${r.skipped ? `<div class="note warn">${esc(r.skipped)}</div>` : ""}
      ${(r.problems || []).map((a) => `<div class="note warn">${esc(a)}</div>`).join("")}
      ${r.manual ? `<div class="note warn">${r.manual} ajuste(s) solo se pueden cambiar en el menú del juego.${(r.menu || []).length ? " " + esc(r.menu[0]) : ""}</div>` : ""}
      ${r.explore ? `${r.explore.decisions.map((a) => `<div class="note">${esc(a)}</div>`).join("")}${r.explore.message ? `<div class="note">${esc(r.explore.message)}</div>` : ""}` : ""}
      ${r.next ? `<div class="dim small">Siguiente paso: ${esc(r.next)}</div>` : ""}</div>`;
  $("#view").innerHTML = `<div id="library-tools-auto" class="panel tool-panel" hidden><div class="opt-head">
      <div><b>AUTO AI en todos los juegos</b><div class="dim small">Investiga a fondo cada juego y aplica lo que NEXUS puede cambiar: ajustes del juego, controlador de la gráfica y Windows.</div></div>
      <span style="flex:1"></span><button class="btn primary" id="auto-all">AUTO AI · optimizar todo</button></div>
      ${libraryAuto ? `<div class="line" style="margin-top:14px;border-top:1px solid var(--line);padding-top:14px">
        <div><b>Optimización continua</b> <span class="pill ${libraryAuto.enabled ? "on" : ""}">${libraryAuto.enabled ? "Activa" : "Inactiva"}</span>
        <div class="dim small"><span id="library-goal-note">${esc(modeNotes[libraryAuto.goal || "auto"])}</span></div></div>
        <select class="input" style="width:170px;letter-spacing:0" id="library-goal" aria-label="Objetivo de la biblioteca">
          ${MODES.map(([id,label]) => `<option value="${id}"${id === (libraryAuto.goal || "auto") ? " selected" : ""}>${label}</option>`).join("")}
        </select>
        <button class="btn" id="library-auto" aria-pressed="${libraryAuto.enabled}">${libraryAuto.enabled ? "Pausar" : "Activar para la biblioteca"}</button></div>` : ""}
      ${auto ? `<div class="subhead">Resultado (${esc(when(auto.at))})</div>${auto.games.map(autoGame).join("")}<div class="note">${esc(auto.note)}</div>` : ""}</div>
    <div id="library"></div>`;
  const toggle = (id) => {
    const panel = document.getElementById("library-tools-" + id);
    panel.hidden = !panel.hidden;
    $("#game-tools").open = false;
    $("#view").scrollTop = 0;
  };
  $("#game-auto").disabled = false;
  $("#game-auto").onclick = () => toggle("auto");
  if (tool === "auto" || state.autoBusy) toggle("auto");
  showLibrary(games);
  if (libraryAuto) $("#library-auto").onclick = async (e) => {
    const button = e.currentTarget;
    const enabled = !libraryAuto.enabled;
    if (enabled && !await confirmDialog("Optimización continua", "Incluye los juegos compatibles actuales y futuros. NEXUS guarda una copia y comprueba los resultados en la siguiente partida. Se excluyen los juegos con antitrampas y los que hayas restaurado. Tus modos individuales tienen prioridad.", "Activar")) return;
    button.disabled = true;
    try {
      const goal = $("#library-goal").value;
      await api.post("/game_config/library-auto", {enabled, goal, confirm:true});
      if (!enabled) toast("Se terminarán de evaluar las pruebas pendientes sin iniciar otras. Los modos individuales siguen activos.");
      if (state.view === "games") await renderGames();
    } catch (error) { button.disabled = false; toast(error.message, true); }
  };
  if (libraryAuto) $("#library-goal").onchange = async e => {
    const select = e.currentTarget;
    const goal = select.value;
    if (!libraryAuto.enabled) {
      $("#library-goal-note").textContent = modeNotes[goal];
      return;
    }
    select.disabled = $("#library-auto").disabled = true;
    try {
      if (!await confirmDialog("Cambiar el objetivo de la biblioteca", modeNotes[goal], "Aplicar")) {
        select.value = libraryAuto.goal || "auto";
        return;
      }
      await api.post("/game_config/library-auto", {enabled:true, goal, confirm:true});
      libraryAuto.goal = goal;
      $("#library-goal-note").textContent = modeNotes[goal];
    } catch (error) {
      select.value = libraryAuto.goal || "auto";
      toast(error.message, true);
    } finally { select.disabled = $("#library-auto").disabled = false; }
  };
  if (state.autoBusy) { $("#auto-all").disabled = true; $("#auto-all").innerHTML = '<span class="spinner"></span> Investigando y aplicando…'; }
  $("#auto-all").onclick = async () => {
    if (!(await confirmDialog("AUTO AI en todos los juegos", `NEXUS investigará a fondo los ${games.length} juegos y aplicará a cada uno lo que pueda cambiar con seguridad. Guarda cómo estaba todo: «Restaurar todo» en cada juego lo deshace. Los juegos abiertos no se tocan, y en los que tienen antitrampas el archivo de ajustes solo se cambia si lo autorizaste en ese juego.`, "Optimizar todo"))) return;
    state.autoBusy = true;
    $("#auto-all").disabled = true; $("#auto-all").innerHTML = '<span class="spinner"></span> Investigando y aplicando…';
    try { state.autoResult = await api.post("/game_config/auto", { confirm: true }); toast("AUTO AI terminó. Mira el resultado de cada juego."); }
    catch (error) { toast(error.message, true); }
    state.autoBusy = false;
    if (state.libraryRequest) renderGames("auto");
  };
}


const MODES = [["auto", "AUTO AI"], ["ultra", "ULTRA QUALITY"], ["balanced", "BALANCED"], ["max_fps", "MAX FPS"]];
async function renderGame(game, mode = "auto") {
  clearInterval(state.timer);
  state.libraryRequest = null;
  stopLibrary();
  state.featured = game.id;
  $("#view").scrollTop = 0;
  state.loop = null;
  document.body.classList.add("nx-game-open");
  $("#view-title").textContent = game.name;
  setActions(`<button class="btn" id="back">← Mis juegos</button>${game.launcher === "manual" ? ' <button class="btn" id="remove-manual">Quitar de NEXUS</button>' : ""}`);
  $("#back").onclick = () => setView(state.view);
  if ($("#remove-manual")) $("#remove-manual").onclick = async () => {
    // Un juego añadido a mano se puede quitar de la lista: el juego y sus archivos no se tocan.
    if (!(await confirmDialog("Quitar de NEXUS", `${game.name} dejará de salir en NEXUS. El juego y sus archivos no se tocan.`, "Quitar", "danger"))) return;
    try { await api.del(`/game_center/games/manual/${game.id}`); toast("Juego quitado de NEXUS."); setView("games"); }
    catch (error) { toast(error.message, true); }
  };
  const FIT_TITLE = "Cómo va este juego en tu PC", FIT_BUTTON = "Ver cómo va";
  const FIT_TEXT = "Lo que NEXUS ha visto al jugar, lo que conviene cambiar y el resultado medido.";
  const INTEL_TITLE = "Permisos de este juego", INTEL_BUTTON = "Ver permisos";
  const INTEL_TEXT = "Los avisos que has aceptado y los que esperan tu decisión. Puedes retirar cualquiera.";
  $("#view").innerHTML = studio.gamePanel(game) + `<div class="grid cols-3 nx-sections" hidden>
    <details class="span-3" id="studio-review"><summary>Revisar cambios</summary>
    <div class="panel" id="optimize"><h3>Optimización</h3><div class="empty">Analizando el juego…</div></div></details>
    <details class="span-3" id="nx-measurements"><summary>Rendimiento medido</summary>
    <div class="panel" id="perf"></div></details>
    <details class="span-3" id="nx-guide"><summary>Guía de ajustes</summary>
    <div class="panel span-3" id="guide"><h3>Guía de ajustes</h3><div class="empty">Leyendo la guía de este juego…</div></div></details>
    <details class="span-3"><summary>${FIT_TITLE}</summary>
    <div class="panel span-3" id="pcfit"><h3>${FIT_TITLE}</h3><p class="dim small">${FIT_TEXT}</p><button class="btn" id="pcfit-load">${FIT_BUTTON}</button></div></details>
    <details class="span-3"><summary>${INTEL_TITLE}</summary>
    <div class="panel span-3" id="intel"><h3>${INTEL_TITLE}</h3><p class="dim small">${INTEL_TEXT}</p><button class="btn" id="intel-load">${INTEL_BUTTON}</button></div></details></div>`;
  studio.initGame(game);
  $("#launch").onclick = () => act(() => api.post(`/game_center/games/${game.id}/launch`), "Orden de inicio enviada.");

  const perfPanel = $("#perf");
  let loadingPerf = false;
  const loadPerf = async () => {
    if (loadingPerf || !perfPanel.isConnected) return;
    loadingPerf = true;
    let s;
    try { s = await api.get(`/game_center/games/${game.id}/summary`); } catch {
      if(perfPanel.isConnected)$("#nx-score").textContent="Mediciones no disponibles.";
      perfPanel.innerHTML = '<h3>Rendimiento medido</h3><p class="dim">No se pudo leer el rendimiento. Se volverá a intentar.</p>';
      return;
    } finally { loadingPerf = false; }
    const el = perfPanel;
    if (!el.isConnected) return;
    studio.score(s);
    if (!(s.fps?.samples > 1)) {
      el.innerHTML = `<h3>Rendimiento medido</h3><p class="dim">${esc(s.fps_note||"Faltan datos para calcular la media")}</p>${fpsTrace(s)}`;
      return;
    }
    el.innerHTML = `<h3>Rendimiento medido</h3>` + (s.samples ? `<div class="grid cols-2"><div>
        <div class="row"><span>FPS medios</span><b class="num">${num(s.fps && s.fps.avg, "FPS", 1)}</b></div>
        <div class="row"><span>FPS mínimo / máximo</span><b class="num">${num(s.fps && s.fps.min, "", 0)} / ${num(s.fps && s.fps.max, "FPS", 0)}</b></div>
        ${s.fps_low_method === "typical"
          ? `<div class="row" title="Mediana del 1 % más bajo de cada muestra de 5 s de juego real (sin cargas, arranque ni Alt+Tab). No es el 1 % low estándar: con el historial anterior no se guardaban los tiempos de cada fotograma."><span>FPS bajos típicos <span class="dim">ⓘ</span></span><b class="num">${num(s.fps_1pct_low, "FPS", 1)}</b></div>`
          : `<div class="row" title="1 % low estándar: media de FPS del 1 % de fotogramas más lentos de la última hora de juego medida, sin cargas, arranque ni Alt+Tab (método por número de fotogramas, como CapFrameX)."><span>1 % low <span class="dim">ⓘ</span></span><b class="num">${num(s.fps_1pct_low, "FPS", 1)}</b></div>`}
        <div class="row"><span>Muestras</span><b class="num">${s.samples}</b></div></div><div>
        <div class="row"><span>Uso medio de GPU</span><b class="num">${pct(s.gpu_usage_percent && s.gpu_usage_percent.avg)}</b></div>
        <div class="row"><span>VRAM máxima</span><b class="num">${gb(s.vram_used_bytes && s.vram_used_bytes.max)}</b></div>
        <div class="row"><span>Temperatura máxima de GPU</span><b class="num">${num(s.gpu_temperature_c && s.gpu_temperature_c.max, "°C")}</b></div>
        <div class="row"><span>Última medición</span><b>${esc(s.to ? when(s.to) : DASH)}</b></div></div></div>
        ${fpsTrace(s)}
        ${s.fps ? "" : `<div class="note">${esc(s.fps_note || "")}</div>`}`
      : '<p class="dim">Aún no hay sesiones registradas de este juego. Se graban solas mientras juegas.</p>');
  };
  loadPerf();
  state.timer = setInterval(loadPerf, 5000);

  const loadPlan = () => {};
  loadPlan();

  // ---- Optimización: una tabla «actual → recomendado» por los tres métodos y un solo botón
  const SLIDER = ["max_fps", "balanced", "ultra"];
  const STATUS = { SE_APLICARA: ["on", "Se aplicará"], YA_ESTA: ["", "Ya está así"], SOLO_RECOMENDACION: ["warn", "Solo recomendación"] };
  let optMode = ["auto",...SLIDER].includes(mode) ? mode : "auto";
  const ownPanel = $("#optimize");
  let optRevision=0, planKey="";
  const planStamp = d=>JSON.stringify([d.coach?.status,d.coach?.mode,d.coach?.current,d.coach?.message,d.running,d.auto_follow,d.library_auto,d.last_auto?.at,d.batch_check?.checked_at,d.activity?.[0]?.at]);
  let autoOutcome = null, autoBusy = false, lastAutoAt = null;
  // Si NEXUS hizo algo sola (al cerrar el juego) mientras esta pantalla estaba abierta, se enseña sin tocar nada.
  const followTimer = setInterval(async () => {
    if (!ownPanel.isConnected) { clearInterval(followTimer); return; }
    if (autoBusy || !$("#modal").classList.contains("hidden")) return;
    try {
      const fresh = await api.get(`/game_config/games/${game.id}/optimize?mode=${optMode}`);
      if (ownPanel.isConnected && planKey && planStamp(fresh)!==planKey) { loadOptimize(); loadPlan(); loadUgc(true); }
    } catch (error) { /* el agente puede estar ocupado: se reintenta en la siguiente vuelta */ }
  }, 20000);
  // Respuesta a «¿y si AUTO AI deja las sombras borrosas?»: cualquier tipo de ajuste se puede dejar como estaba.
  const KEEP_HINT = "¿Algo se ve peor? Márcalo abajo en «Lo que NEXUS no toca»: vuelve a como estaba y NEXUS no lo vuelve a cambiar.";
  // Lo aplicado antes y que sigue en vigor: «nada nuevo que cambiar» no quiere decir que no haya nada hecho.
  let inForce = [];
  const inForceNote = () => (inForce.length ? `<div class="note keep">Sigue aplicado: ${inForce.map((i) => esc(i.name)
    + (i.verified && i.fps_before != null && i.fps_after != null ? ` (${esc(i.fps_before)} → ${esc(i.fps_after)} FPS medidos)` : " (aceptado por el juego)")).join(", ")}.</div>` : "");
  const autoBlockFull = (r) => `<div class="auto-result"><div class="line"><b>AUTO AI · ${r.automatic ? "hecho sola al cerrar el juego" : "resultado"}</b><span class="dim small">${esc(when(r.at))}</span></div>
      ${SHOW_TECH && r.research ? `<div class="note">Investigación: ${r.research.counts.ANALIZADO} archivos entendidos, ${r.research.counts.OPACO} sin entender.</div>` : ""}
      ${(r.applied || []).map((a) => `<div class="note" style="color:var(--ok)">✓ ${esc(a)}</div>`).join("")}
      ${r.pc && r.pc.available ? plainCauses((r.pc.bottleneck || {}).causes).map((x) => `<div class="note keep">${esc(x)}</div>`).join("") : ""}
      ${(r.pc_held || []).length ? `<div class="note keep">No aplicado porque en tu PC no compensaba: ${esc(r.pc_held.join(", "))}.</div>` : ""}
      ${((r.start || {}).show || []).map((x) => `<div class="note keep">${esc(x)}</div>`).join("")}
      ${!(r.applied || []).length && !(r.problems || []).length && !r.skipped ? '<div class="note">No había nada nuevo que aplicar: lo que NEXUS puede cambiar ya estaba puesto.</div>' + inForceNote() : ""}
      ${r.skipped ? `<div class="note warn">${esc(r.skipped)}</div>` : ""}
      ${(r.problems || []).map((a) => `<div class="note warn">${esc(a)}</div>`).join("")}
      ${(r.checks || []).map((a) => `<div class="note">${esc(a)}</div>`).join("")}
      ${r.explore ? `${r.explore.decisions.map((a) => `<div class="note">${esc(a)}</div>`).join("")}${r.explore.message ? `<div class="note${r.explore.started ? " warn" : ""}">${esc(r.explore.message)}</div>` : ""}` : ""}
      ${r.manual ? `<div class="note warn">${r.manual} ajuste(s) solo se pueden cambiar en el menú del juego.</div>` : ""}
      ${(r.risk_pending || []).length ? `<div class="note warn">Pendiente de que aceptes su aviso de riesgo: ${esc(r.risk_pending.join(", "))}.</div>` : ""}
      ${r.goal_name ? `<div class="note">Objetivo: <b>${esc(r.goal_name)}</b></div>` : ""}
      ${r.state ? `<div class="note">Estado del juego: <b>${esc(r.state)}</b>${r.next ? " · siguiente paso: " + esc(r.next) : ""}</div>` : ""}
      ${(r.applied || []).length ? `<div class="note keep dim">${KEEP_HINT}</div>` : ""}</div>`;
  // Vista sencilla: qué cambió y qué toca hacer ahora. Lo demás, en «Ver detalles».
  const autoBlockShort = (r) => {
    const applied = r.applied || [], problems = r.problems || [], decisions = (r.explore && r.explore.decisions) || [];
    const todo = (r.explore && r.explore.message) || r.next || "";
    const details = [
      SHOW_TECH && r.research ? `Investigación: ${r.research.counts.ANALIZADO} archivos entendidos, ${r.research.counts.OPACO} sin entender.` : "",
      ...(r.checks || []),
      r.manual ? `${r.manual} ajuste(s) solo se pueden cambiar en el menú del juego.` : "",
      r.goal_name ? `Objetivo: ${r.goal_name}.` : "",
      r.state ? `Estado del juego: ${r.state}.` : "",
    ].filter(Boolean);
    return `<div class="auto-result"><div class="line"><b>AUTO AI · ${r.automatic ? "hecho sola al cerrar el juego" : "resultado"}</b><span class="dim small">${esc(when(r.at))}</span></div>
      ${applied.map((x) => `<div class="note keep" style="color:var(--ok)">✓ ${esc(x)}</div>`).join("")}
      ${r.pc && r.pc.available ? plainCauses((r.pc.bottleneck || {}).causes).map((x) => `<div class="note keep">${esc(x)}</div>`).join("") : ""}
      ${(r.pc_held || []).length ? `<div class="note keep">No aplicado porque en tu PC no compensaba: ${esc(r.pc_held.join(", "))}.</div>` : ""}
      ${((r.start || {}).show || []).map((x) => `<div class="note keep">${esc(x)}</div>`).join("")}
      ${!applied.length && !problems.length && !r.skipped && !decisions.length ? '<div class="note keep">Nada nuevo que cambiar.</div>' + inForceNote() : ""}
      ${r.skipped ? `<div class="note warn">${esc(r.skipped)}</div>` : ""}
      ${problems.map((x) => `<div class="note warn">${esc(x)}</div>`).join("")}
      ${decisions.map((x) => `<div class="note keep">${esc(x)}</div>`).join("")}
      ${todo ? `<div class="note keep"><b>Ahora:</b> ${esc(todo)}</div>` : ""}
      ${(r.risk_pending || []).length ? `<div class="note keep warn">Pendiente de que aceptes su aviso de riesgo: ${esc(r.risk_pending.join(", "))}.</div>` : ""}
      ${applied.length ? `<div class="note keep dim">${KEEP_HINT}</div>` : ""}
      ${details.length ? `<details style="margin-top:6px"><summary class="dim small" style="cursor:pointer">Ver detalles</summary>${details.map((x) => `<div class="note">${esc(x)}</div>`).join("")}</details>` : ""}</div>`;
  };
  const autoBlock = (r) => (simpleView() ? autoBlockShort(r) : autoBlockFull(r));
  const loadOptimize = async (outcome = null) => {
    const el = ownPanel, revision = ++optRevision;
    if (!el.isConnected) return;
    el.inert=true;
    $("#nx-game").setAttribute("aria-busy","true");
    $("#nx-restore").disabled=true;
    for (const area of [$("#nx-profile"), $("#nx-follow"), $("#nx-coach")]) {
      for (const button of area.querySelectorAll("button")) button.disabled=true;
    }
    let d;
    try { d = await api.get(`/game_config/games/${game.id}/optimize?mode=${optMode}`); }
    catch (error) {
      if (el.isConnected && revision===optRevision) {
        $("#nx-game").removeAttribute("aria-busy");
        $("#nx-profile").innerHTML=`<p>${esc(error.message)}</p><button class="btn" id="nx-retry">Reintentar</button>`;
        $("#nx-retry").onclick=()=>loadOptimize();
        el.innerHTML = `<h3>Optimización</h3><p class="dim">${esc(error.message)}</p>`;
      }
      return;
    }
    if (!el.isConnected || revision!==optRevision) return;
    el.inert=false;
    $("#nx-game").removeAttribute("aria-busy");
    $("#nx-target")?.replaceChildren();
    planKey=planStamp(d);
    inForce = d.in_force || [];


    const check = d.batch_check;
    const proof = (r) => r.proof === "VERIFICADO" ? ' <span class="pill on" title="El juego lo conserva y se midió su efecto en los FPS">verificado</span>'
      : r.proof === "ACEPTADO" ? ' <span class="pill on" title="El juego conservó este valor; su efecto en los FPS no está medido">aceptado</span>' : "";
    // Misma fila que usa Smart Graphics: nombre, «actual → recomendado» y el motivo debajo.
    const row = (r) => r.status === "YA_ESTA"
      ? `<div class="change same"><div class="line"><span>${esc(r.name)}${proof(r)}</span><b class="num">${esc(r.current)}</b></div></div>`
      : `<div class="change"><div class="line"><span>${esc(r.name)}${proof(r)}${r.timing?` <span class="pill">${esc(studio.timingName(r.timing))}</span>`:r.status === "SOLO_RECOMENDACION" ? ' <span class="pill warn">hazlo en el juego</span>' : ""}${r.risk && r.risk.level !== "SAFE" ? ` <span class="pill warn" title="${esc((r.risk.reasons || []).join(" "))}">${esc(r.risk.level_name)}${r.risk.may_apply ? "" : " · falta tu permiso"}</span>` : ""}</span>
          <b class="num"><span class="was">${esc(r.current)}</span> <span class="arrow">→</span> ${esc(r.recommended)}</b></div><div class="dim small">${esc(r.note)}</div></div>`;
    const block = (list, empty) => { const moving = list.filter((r) => r.status !== "YA_ESTA"), same = list.filter((r) => r.status === "YA_ESTA");
      return (moving.map(row).join("") || `<p class="dim small" style="margin:8px 0">${empty}</p>`)
        + (same.length ? `<details style="margin-top:8px"><summary class="dim small" style="cursor:pointer">Ya están como pide este objetivo (${same.length})</summary>${same.map(row).join("")}</details>` : ""); };
    const internal = d.rows.filter((r) => r.internal), external = d.rows.filter((r) => !r.internal);
    const engineRisk = () => `${game.name} usa ${d.anticheat}. Engine.ini permite cambios que el menú del juego no ofrece (niebla, hierba…). En juegos online algunas reglas lo consideran trampa, y NEXUS no sabe si las de este juego lo permiten. NEXUS no esquiva el antitrampas: solo escribe ese archivo, con copia para restaurarlo. Puedes retirarlo cuando quieras.`;
    // Qué puede tocar NEXUS en este juego con los permisos que tiene ahora (para el panel de autorización).
    const authChanges = () => ["Opciones del controlador de la gráfica para este juego", "Preferencias de Windows para este juego",
      !d.anticheat || d.anticheat_authorized ? "Su archivo de ajustes (las mismas opciones de su menú de gráficos)" : "",
      d.engine_authorized ? "Engine.ini (ya lo permitiste)" : ""];
    const extended = [d.anticheat_authorized ? "archivo de ajustes del juego" : "", d.engine_authorized ? "Engine.ini" : ""].filter(Boolean);

    const fpsOn = d.fps_target_enabled !== false;   // interruptor del objetivo de FPS (0.40.1)
    const latest = [autoOutcome, d.last_auto].filter(Boolean).sort((a, b) => String(b.at).localeCompare(String(a.at)))[0];
    el.innerHTML = `${discoveryPanel(d.discovery)}
      ${visualMenu(d.discovery)}
      <div hidden>
        <span style="display:flex;gap:6px"><button class="btn" id="opt-fps-on" title="Apagado, NEXUS no limita los FPS de este juego">${fpsOn ? "Encendido" : "Apagado"}</button><input class="input" id="opt-fps" maxlength="3" inputmode="numeric" value="${d.fps_target || ""}" placeholder="${d.fps_target_screen}" style="width:74px;letter-spacing:0"${fpsOn && optMode !== "max_fps" ? "" : " disabled"}><button class="btn" id="opt-fps-save"${fpsOn && optMode !== "max_fps" ? "" : " disabled"}>Guardar</button></span></div>
      <div class="nx-review-body">
        ${nexusPanels.reviewTop(d,optMode,autoBusy)}
        <div class="nx-alerts">
      ${autoBusy ? '<div class="auto-working"><span class="spinner"></span><div><b>AUTO AI está trabajando…</b><div class="dim small">Investiga los archivos y el programa del juego, decide y aplica. Tarda unos segundos; no cierres esta pantalla.</div></div></div>' : ""}
      ${outcome ? `${(outcome.applied || outcome.restored || []).map((a) => `<div class="note keep" style="color:var(--ok)">✓ ${esc(a)}</div>`).join("")}${(outcome.problems || []).map((a) => `<div class="note warn">${esc(a)}</div>`).join("")}${(outcome.risk_held || []).length ? `<div class="note warn">Sin aplicar hasta que aceptes su aviso: ${esc(outcome.risk_held.map((h) => h.name).join(", "))}.</div>` : ""}` : ""}
      ${simpleView() && (autoOutcome || d.last_auto) ? "" : `${check ? `<div class="note${check.state === "CONCLUIDO" && (check.lost || []).length ? " warn" : ""}">${esc(check.message)}</div>` : ""}
      ${(d.engine_check || []).map((m) => `<div class="note">${esc(m)}</div>`).join("")}`}
      ${d.anticheat_kept ? `<div class="note warn">${esc(d.anticheat_kept)}</div>` : ""}
      ${d.running ? '<div class="note warn">El juego está abierto: sus ajustes no se pueden cambiar hasta que lo cierres.</div>' : ""}
      ${d.anticheat && extended.length ? `<div class="perm-on"><span><b>Permisos ampliados activos (bajo tu responsabilidad)</b><span class="dim small"> · ${esc(d.anticheat)} · NEXUS puede cambiar también: ${esc(extended.join(" · "))}</span></span><button class="btn" id="opt-perm-off">Quitar permisos</button></div>`
        : d.anticheat && simpleView() ? `<div class="note keep">Este juego usa <b>${esc(d.anticheat)}</b>: NEXUS solo cambia el controlador de la gráfica y Windows, no los archivos del juego.</div>` : ""}
      ${d.anticheat && !simpleView() ? `<div class="row" style="margin-top:8px"><span class="small">Este juego usa <b>${esc(d.anticheat)}</b>. ${d.anticheat_authorized ? "Autorizaste a NEXUS a cambiar su archivo de ajustes." : "NEXUS solo cambia el controlador y Windows; su archivo de ajustes no se toca."}
          <span class="dim">Solo los archivos de ajustes que el propio juego escribe (su .ini y, si los guarda ahí, su .sav de ajustes); nunca partidas, ejecutables ni nada del antitrampas.</span></span>
          <button class="btn" id="opt-allow">${d.anticheat_authorized ? "Retirar permiso" : "Permitir cambiar su archivo"}</button></div>
        <div class="row" style="margin-top:6px"><span class="small">${d.engine_authorized ? "Autorizaste a NEXUS a cambiar su Engine.ini." : "NEXUS no cambia su Engine.ini."}
          <span class="dim">Engine.ini puede cambiar cosas que el menú no deja; en un juego online eso puede verse como trampa.</span></span>
          <button class="btn" id="opt-allow-engine">${d.engine_authorized ? "Retirar permiso" : "Permitir Engine.ini"}</button></div>` : ""}
        </div>
        <div class="nx-proposals">
          <section><h3>${nexusPanels.caption("pad","Gráficos del juego")}</h3>
        ${block(internal, internal.length ? "Nada que cambiar en el juego para este objetivo." : "NEXUS no ha encontrado ajustes gráficos internos de este juego.")}
        ${d.menu.length ? `<div class="subhead">Hazlo tú en el menú del juego</div>${d.menu.map((m) => `<div class="note keep">${esc(m)}</div>`).join("")}` : ""}
        ${d.manual_file ? '<div class="note keep">Usas el archivo de ajustes que elegiste tú. <a href="#" id="opt-unpick">Que lo busque NEXUS</a></div>'
          : d.settings_found ? "" : '<div class="note keep">¿NEXUS no encontró los ajustes de tu juego? <button class="btn" id="opt-pick" style="margin-left:6px">Elige el archivo</button></div>'}</section><section>
          <h3>${nexusPanels.caption("gpu","Controlador de la gráfica y Windows")}</h3>
        ${block(external, "Nada que cambiar fuera del juego.")}
        ${simpleView() ? "" : '<div class="note">Van aparte: ayudan, pero no son gráficos del juego y no cambian su estado.</div>'}
        ${d.notes.length ? (simpleView()
          ? `<details style="margin-top:8px"><summary class="dim small" style="cursor:pointer">Por qué eligió esto</summary>${d.notes.map((n) => `<div class="note">${esc(n)}</div>`).join("")}</details>`
          : `<div class="subhead">Por qué</div>${d.notes.map((n) => `<div class="note">${esc(n)}</div>`).join("")}`) : ""}</section></div>
        ${d.locks?.lockable?.length?`<details class="nx-locks">
          <summary>${nexusPanels.caption("lock","Ajustes protegidos")}<span>${d.locks.locked.length} / ${d.locks.lockable.length}</span>${studio.ic("down",16)}</summary>
        <div class="chips">${d.locks.lockable.map((c) => `<button class="chip${d.locks.locked.includes(c) ? " active" : ""}" data-lock="${esc(c)}" title="${d.locks.locked.includes(c) ? "Fijado por ti: pulsa para que NEXUS pueda volver a cambiarlo" : "Pulsa para que NEXUS no lo cambie nunca en este juego"}">${d.locks.locked.includes(c) ? '<span aria-hidden="true">✓ </span>' : ""}<span>${esc(c)}</span></button>`).join("")}</div>
        <div class="note keep dim small">Marca lo que quieras dejar como está, por ejemplo el trazado de rayos. Si NEXUS ya lo había cambiado, vuelve a como estaba.</div></details>` : ""}
        ${nexusPanels.follow(d,autoBusy)}
        ${latest&&!autoBusy?nexusPanels.recent(latest,autoBlock(latest)):""}
      </div>`;
    bindVisualMenu(el, game, d.discovery, () => loadOptimize());
    const query = el.querySelector("#discovery-query");
    if (query) query.oninput = () => {
      const terms = libraryKey(query.value).split(/\s+/);
      let visible = 0;
      for (const row of query.closest(".discovery").querySelectorAll(".discovery-row")) {
        const content = libraryKey(row.textContent);
        row.hidden = !terms.every(term => content.includes(term));
        if (!row.hidden) visible++;
      }
      el.querySelector("#discovery-empty").hidden = visible > 0;
    };


    if ($("#opt-pick")) $("#opt-pick").onclick = async () => {
      let path = null;
      try { path = await window.pywebview.api.pick_config_file(); } catch { /* sin diálogo */ }
      if (!path) return;
      try {
        const r = await api.post(`/game_config/games/${game.id}/config-file`, { path });
        toast(r.chosen.warning || "Archivo elegido: NEXUS leerá los ajustes de ahí.", Boolean(r.chosen.warning));
      } catch (error) { toast(error.message, true); }
      loadOptimize(); loadUgc();
    };
    if ($("#opt-unpick")) $("#opt-unpick").onclick = async (event) => {
      event.preventDefault();
      await act(() => api.post(`/game_config/games/${game.id}/config-file/clear`), "Hecho: NEXUS vuelve a buscar el archivo.");
      loadOptimize(); loadUgc();
    };
    $("#opt-fps-save").onclick = async () => {
      const raw = $("#opt-fps").value.trim();
      if (raw && !/^\d{2,3}$/.test(raw)) { toast("Escribe un número de FPS, por ejemplo 90.", true); return; }
      try { await api.post(`/game_config/games/${game.id}/fps-target`, { fps: raw ? Number(raw) : null, enabled: true }); toast(raw ? "Objetivo de FPS guardado." : "Objetivo de FPS quitado: se usan los Hz de tu pantalla."); }
      catch (error) { toast(error.message, true); return; }
      loadOptimize();
    };
    // El interruptor se guarda al pulsarlo y conserva el número que hubiera.
    $("#opt-fps-on").onclick = async () => {
      try { await api.post(`/game_config/games/${game.id}/fps-target`, { fps: d.fps_target || null, enabled: !fpsOn }); toast(fpsOn ? "Objetivo de FPS apagado: NEXUS no limita los FPS de este juego." : "Objetivo de FPS encendido."); }
      catch (error) { toast(error.message, true); return; }
      loadOptimize();
    };
    if ($("#opt-notice")) $("#opt-notice").onclick = async () => {
      const shown = await window.pywebview.api.test_notice();
      toast(shown ? "Aviso enviado a Windows. Si no lo ves, revisa que las notificaciones no estén silenciadas (No molestar)." : "No se pudo enviar el aviso a Windows.", !shown);
    };
    $("#opt-auto").onclick = async () => {
      const goal = optMode, goalText = { max_fps: " Objetivo MAX FPS: seguirá bajando opciones mientras alguna suba los FPS.", ultra: " Objetivo ULTRA QUALITY: no bajará la calidad.", balanced: " Objetivo BALANCED: parará al llegar a los Hz de tu pantalla sin tirones." }[goal] || " Parará al llegar a los Hz de tu pantalla sin tirones.";
      const autoTitle = "AUTO AI" + (goal === "auto" ? "" : " · " + d.mode_name);
      const autoText = `NEXUS aplicará en ${game.name} lo que puede cambiar con seguridad y, si no llega al objetivo, dejará UNA opción en prueba para medirla en tu próxima partida. Lo repetirá cada vez que cierres el juego.${goalText}`;
      let review = null;
      try { review = await api.get(`/game_config/games/${game.id}/risk`); } catch { review = null; }
      // En la Beta no se ofrece el permiso del archivo en juegos con antitrampas que no son de Unreal (solo simulado).
      const filePossible = fileOffer(d);
      let untested = false;
      const plan = authPlan({ title: autoTitle, game: game.name, does: autoText, changes: authChanges(), anticheat: d.anticheat,
        fileOn: d.anticheat_authorized, engineOn: d.engine_authorized, enginePossible: d.engine_ini_possible, filePossible, untested, doorTest: d.door_test_pending, offer: true,
        risk: review, detail: SHOW_TECH });
      const choice = await authorizeDialog(plan);
      if (!choice || !(await grantAuthorization(game.id, plan, choice))) { loadOptimize(); return; }
      autoBusy = true; autoOutcome = null; await loadOptimize();
      try { autoOutcome = await api.post(`/game_config/games/${game.id}/auto`, { confirm: true, goal }); toast(autoOutcome.problems.length ? "AUTO AI terminó con avisos." : "AUTO AI terminó.", Boolean(autoOutcome.problems.length)); }
      catch (error) { toast(error.message, true); autoOutcome = { at: new Date().toISOString(), applied: [], problems: [error.message], skipped: "" }; }
      autoBusy = false;
      await loadOptimize(); loadPlan(); loadUgc(true); loadResearch();
    };
    if ($("#opt-allow")) $("#opt-allow").onclick = async () => {
      const allow = !d.anticheat_authorized;
      if (allow && !(await confirmDialog("Permitir cambiar el archivo de ajustes", `${game.name} usa ${d.anticheat}. NEXUS cambiará solo sus archivos de ajustes (los mismos que el juego escribe cuando cambias los gráficos en su menú: su .ini y, si los guarda ahí, su .sav de ajustes), con copia para restaurarlos. No toca ejecutables, memoria ni el antitrampas. La decisión es tuya y puedes retirarla cuando quieras.`, "Permitir"))) return;
      try { await api.post(`/game_config/games/${game.id}/allow-settings-file`, { allow, confirm: true, untested: SHOW_TECH }); toast(allow ? "Permiso concedido para este juego." : "Permiso retirado."); }
      catch (error) { toast(error.message, true); }
      await loadOptimize(); loadPlan(); loadUgc(true);
    };
    if ($("#opt-perm-off")) $("#opt-perm-off").onclick = async () => {
      if (!(await confirmDialog("Quitar permisos ampliados", `NEXUS dejará de cambiar ${extended.join(", ")} en ${game.name} y deshará lo que cambió con esos permisos: vuelve a como estaba. Lo del controlador de la gráfica y Windows se queda.`, "Quitar permisos", "danger"))) return;
      const back = [];
      try {
        if (d.engine_authorized && (await api.post(`/game_config/games/${game.id}/allow-engine-ini`, { allow: false })).restored) back.push("Engine.ini");
        if (d.anticheat_authorized) back.push(...((await api.post(`/game_config/games/${game.id}/allow-settings-file`, { allow: false })).restored || []));
        toast(back.length ? `Permisos quitados. Ha vuelto a como estaba: ${back.join(", ")}.` : "Permisos quitados.");
      } catch (error) { toast(error.message, true); }
      await loadOptimize(); loadPlan(); loadUgc(true); loadGuide();
    };
    if ($("#opt-allow-engine")) $("#opt-allow-engine").onclick = async () => {
      const allow = !d.engine_authorized;
      if (allow && !(await confirmDialog("Permitir cambiar Engine.ini", engineRisk(), "Entiendo el riesgo", "danger"))) return;
      try {
        const done = await api.post(`/game_config/games/${game.id}/allow-engine-ini`, { allow, confirm: true });
        toast(allow ? "Permiso para Engine.ini concedido en este juego." : done.restored ? "Permiso retirado: su Engine.ini ha vuelto a como estaba." : "Permiso para Engine.ini retirado.");
      } catch (error) { toast(error.message, true); }
      await loadOptimize(); loadPlan(); loadUgc(true); loadGuide();
    };
    for (const chip of el.querySelectorAll("[data-lock]")) chip.onclick = async () => {
      const name = chip.dataset.lock, on = !d.locks.locked.includes(name);
      const next = on ? [...d.locks.locked, name] : d.locks.locked.filter((x) => x !== name);
      try {
        const done = await api.post(`/game_config/games/${game.id}/locks`, { categories: next });
        toast(!on ? "NEXUS vuelve a poder cambiarlo." : done.restored.length ? "Hecho: NEXUS no lo tocará, y lo que había cambiado ha vuelto a como estaba." : "NEXUS no lo tocará en este juego.", Boolean(done.problems && done.problems.length));
      } catch (error) { toast(error.message, true); }
      await loadOptimize(); loadPlan(); loadGuide();
    };
    $("#opt-apply").onclick = async () => {
      const parts = Object.entries(d.by_method).filter(([, n]) => n).map(([m, n]) => `${m}: ${n}`);
      const plan = authPlan({ title: `Optimizar para ${d.mode_name}` + (d.pending === 1 ? " · 1 cambio" : ""), game: game.name,
        does: d.pending === 1 ? `Se aplicará 1 cambio en ${game.name}. Después juega un par de minutos y cierra el juego para que NEXUS mida el resultado.`
          : `Se aplicarán ${d.pending} cambios en ${game.name}. Después juega un par de minutos y cierra el juego para que NEXUS mida el resultado.`,
        changes: parts, anticheat: d.anticheat, fileOn: d.anticheat_authorized, engineOn: d.engine_authorized,
        enginePossible: d.engine_ini_possible, filePossible: fileOffer(d), risk: d.risk, detail: SHOW_TECH });
      const choice = await authorizeDialog(plan);
      if (!choice || !(await grantAuthorization(game.id, plan, choice))) return;
      $("#opt-apply").disabled = true;
      let result = null;
      try { result = await api.post(`/game_config/games/${game.id}/optimize`, { mode: optMode, confirm: true, coached: true }); toast(result.problems.length ? "Revisa los avisos." : "Ajustes aplicados. Falta medir.", Boolean(result.problems.length)); }
      catch (error) { toast(error.message, true); }
      await loadOptimize(result); loadPlan(); loadUgc(true);
    };
    $("#opt-restore").onclick = async () => {
      if (!(await confirmDialog("Restaurar todo", `Se devolverán a su valor original los ajustes de ${game.name} que NEXUS cambió: archivo del juego, controlador de la gráfica y Windows.`, "Restaurar todo", "danger"))) return;
      let result = null;
      try { result = await api.post(`/game_config/games/${game.id}/optimize/restore`); toast(result.problems.length ? "Restaurado con avisos." : "Todo restaurado.", Boolean(result.problems.length)); }
      catch (error) { toast(error.message, true); }
      autoOutcome = null;
      await loadOptimize(result); loadPlan(); loadUgc(true);
    };
    studio.bindGame(game,d,optMode,(nextMode)=>{optMode=nextMode;loadOptimize();},autoBusy);
    nexusPanels.refreshGame(outcome);
  };
  loadOptimize();
  // Permisos del juego (Beta y Dev): avisos aceptados, que se pueden retirar, y los que esperan.
  const permissionsHtml = (rv) => `${(rv.given || []).length ? rv.given.map((g) => `<div class="row"><span>${esc(g.name || g.id)} <span class="pill warn">${esc(g.level)}</span></span><button class="btn" data-unrisk="${esc(g.id)}">Retirar</button></div>`).join("") : '<div class="dim small">No has aceptado ningún aviso en este juego.</div>'}
          ${(rv.pending || []).length ? `<div class="note warn">${rv.pending.length === 1 ? "1 modificación espera que aceptes su aviso antes de aplicarse." : `${rv.pending.length} modificaciones esperan que aceptes su aviso antes de aplicarse.`}</div><button class="btn" id="intel-risks">Revisar avisos</button>` : ""}`;
  const bindPermissions = (el, rv, reload) => {
    for (const b of el.querySelectorAll("[data-unrisk]")) b.onclick = async () => {
      try { await api.post(`/game_config/games/${game.id}/risk-consent`, { ids: [b.dataset.unrisk], accept: false }); toast("Aviso retirado: NEXUS volverá a preguntar antes de aplicarlo."); }
      catch (error) { toast(error.message, true); }
      reload(); loadOptimize();
    };
    if ($("#intel-risks")) $("#intel-risks").onclick = async () => { if (await reviewRisks(game.id, rv, false, true, { game: game.name })) { reload(); loadOptimize(); } };
  };
  const loadPermissions = async () => {
    const el = $("#intel");
    el.innerHTML = `<h3>${INTEL_TITLE}</h3><div class="empty">Leyendo…</div>`;
    let rv;
    try { rv = await api.get(`/game_config/games/${game.id}/risk`); }
    catch (error) { el.innerHTML = `<h3>${INTEL_TITLE}</h3><p class="warn">${esc(error.message)}</p>`; return; }
    el.innerHTML = `<h3>${INTEL_TITLE}</h3>
      <p class="dim small">Cambios que van más allá del menú del juego: NEXUS solo los aplica con tu permiso, y puedes retirarlo cuando quieras. Retirar un permiso no deshace lo ya aplicado; para eso está «Restaurar todo».</p>
      ${permissionsHtml(rv)}`;
    bindPermissions(el, rv, loadPermissions);
  };
  const loadIntel = loadPermissions;
  $("#intel-load").onclick = loadIntel;
  const FIT_PILL = { recommended: "on", optional: "", untested: "warn", not_recommended: "", incompatible: "" };
  const CAUSE = { gpu: "Gráfica", cpu: "Procesador", vram: "Falta de memoria de vídeo", ram: "Presión de RAM", thermal: "Límite térmico", fps_cap: "Límite de FPS o V-Sync", storage: "Disco", insufficient: "Datos insuficientes", undetermined: "Sin causa clara" };
  const causePill = (s) => s === "confirmed" ? '<span class="pill on">Confirmado</span>' : s === "probable" ? '<span class="pill warn">Probable</span>' : s === "ruled_out" ? '<span class="pill">Descartado</span>' : '<span class="pill">Sin datos</span>';
  const BASIS = { measured: "Medido", real: "Real", estimated: "Estimado" };
  // «Cómo va este juego en tu PC» (Beta): lo que limita, en palabras sencillas; qué conviene cambiar y qué no, con lo
  // que se nota en la imagen; y el resultado medido solo si los datos valen. Mismos datos que la vista de la Dev.
  const loadFitSimple = async () => {
    const el = $("#pcfit");
    el.innerHTML = `<h3>${FIT_TITLE}</h3><div class="empty">Leyendo…</div>`;
    let d;
    try { d = await api.get(`/game_config/games/${game.id}/pcfit?mode=${optMode}`); }
    catch (error) { el.innerHTML = `<h3>${FIT_TITLE}</h3><p class="warn">${esc(error.message)}</p>`; return; }
    const bm = d.benchmark, recs = d.recommendations;
    const good = recs.filter((r) => r.status === "recommended"), skip = recs.filter((r) => r.status === "not_recommended" || r.status === "incompatible");
    const pending = recs.filter((r) => r.status === "untested" || r.status === "optional");
    const item = (r) => `<div class="row"><span><b>${esc(r.category)}</b> <span class="dim small">${esc(String(r.current))} → ${esc(String(r.proposed))}</span><div class="dim small">Se nota en la imagen: ${esc(r.visual_loss)}</div></span><span class="pill ${r.basis === "measured" ? "on" : ""}">${r.basis === "measured" ? "Medido en tu PC" : "Estimado"}</span></div>`;
    const valid = bm.available && bm.comparable && bm.before.samples && bm.after.samples && bm.before.fps_avg != null && bm.after.fps_avg != null;
    el.innerHTML = `<h3>${FIT_TITLE}</h3>
      ${d.pc_changed ? '<div class="note warn">Tu PC ha cambiado desde la última vez: NEXUS ha vuelto a calcularlo todo.</div>' : ""}
      <div class="grid cols-2" style="gap:18px"><div>
        <div class="subhead">Lo que NEXUS ha visto</div>
        ${plainCauses(d.bottleneck.causes).map((x) => `<div class="note keep">${esc(x)}</div>`).join("")}
        ${d.findings.filter((f) => f.basis === "real" && !/HDD|°C/.test(f.text)).map((f) => `<div class="note keep warn">${esc(f.text)}</div>`).join("")}
        <div class="subhead">Lo que conviene cambiar</div>
        ${good.length ? good.map(item).join("") : '<div class="dim small">Ahora mismo nada: con lo que se sabe, cambiar ajustes no compensa.</div>'}
        ${pending.length ? `<details style="margin-top:6px"><summary class="dim small" style="cursor:pointer">Por comprobar (${pending.length}): hace falta jugar para saber si ayudan</summary>${pending.map(item).join("")}</details>` : ""}
        ${skip.length ? `<details style="margin-top:6px"><summary class="dim small" style="cursor:pointer">No compensan en tu PC (${skip.length})</summary>${skip.map(item).join("")}</details>` : ""}
      </div><div>
        <div class="subhead">Resultado medido</div>
        ${valid ? `<div class="row"><span>FPS de media</span><b class="num">${esc(bm.before.fps_avg)} → ${esc(bm.after.fps_avg)}</b></div>
          ${bm.before.fps_1pct_low != null && bm.after.fps_1pct_low != null ? `<div class="row"><span>1 % más lento</span><b class="num">${esc(bm.before.fps_1pct_low)} → ${esc(bm.after.fps_1pct_low)}</b></div>` : ""}
          <div class="note ${bm.credited ? "" : "warn"}">${esc(bm.text)}</div>`
          : `<div class="dim small">${esc(bm.available ? bm.text : bm.reason)}</div>`}
        <div class="subhead">Mejorar futuras optimizaciones</div>
        <div class="dim small">${d.learning.enabled ? "NEXUS recuerda lo que ha medido en este juego en tu PC para afinar las próximas veces." : "Apagado: NEXUS optimiza igual, pero no guarda lo que mide para la próxima vez."}</div>
        ${d.learning.enabled && d.learning.experiments ? '<button class="btn" id="pcfit-forget">Borrar lo aprendido de este juego</button>' : ""}
      </div></div>
      <div class="dim small">Para aplicar, usa AUTO AI u «Optimizar»: te pedirán permiso para lo que lo necesite y «Restaurar todo» lo deshace.</div>`;
    if ($("#pcfit-forget")) $("#pcfit-forget").onclick = async () => {
      if (!(await confirmDialog("Borrar lo aprendido", `Se borra lo que NEXUS ha aprendido de ${game.name} en este PC. No toca el juego ni sus ajustes.`, "Borrar"))) return;
      await act(() => api.post("/game_config/learning/erase", { game_id: game.id, confirm: true }), "Borrado lo aprendido de este juego.");
      loadFitSimple();
    };
  };
  const loadFit = loadFitSimple;
  $("#pcfit-load").onclick = () => loadFit(optMode);

  // ---- Guía de ajustes: cada ajuste por separado, medido en este PC; eliges tú qué aplicar
  const GUIDE_STATUS = { PENDIENTE: "pendiente", EN_PRUEBA: "en prueba", MEDIDO: "medido", DUDOSO: "dudoso",
    NO_ACEPTADO: "el juego no lo aceptó", FALLO: "no se pudo probar", APLICADO: "aplicado" };
  const GUIDE_VERDICT = { MEJORA: "mejora clara", EMPEORA: "baja los FPS", SIN_EFECTO: "sin efecto medible", DUDOSO: "dudoso" };
  const signed = (value, unit = "") => (value === null || value === undefined ? DASH : `${value > 0 ? "+" : ""}${value}${unit}`);
  let guideSeen = "", guideActive = false;
  const loadGuide = async (outcome = null) => {
    const el = $("#guide");
    if (!el) return;
    let d;
    try { d = await api.get(`/game_config/games/${game.id}/guide`); }
    catch (error) { el.innerHTML = `<h3>Guía de ajustes</h3><p class="dim">${esc(error.message)}</p>`; return; }
    if (!$("#guide")) return;
    guideSeen = JSON.stringify([d.guide, d.message]);
    guideActive = d.active;
    const g = d.guide, finished = Boolean(g) && g.phase === "TERMINADA";
    const steps = g ? g.steps : [];
    const selectable = (step) => finished && (step.status === "MEDIDO" || step.status === "DUDOSO");
    const position = g && g.phase === "PRUEBAS" && g.current !== null ? `Prueba ${g.current + 1} de ${steps.length}`
      : g && g.phase === "REFERENCIA" ? "Partida de referencia" : "";
    const result = (step) => {
      const r = step.result || {};
      const label = step.status === "MEDIDO" ? GUIDE_VERDICT[r.verdict] : GUIDE_STATUS[step.status];
      const tone = step.status === "MEDIDO" && r.verdict === "MEJORA" || step.status === "APLICADO" ? "on"
        : ["NO_ACEPTADO", "FALLO", "DUDOSO"].includes(step.status) || r.verdict === "EMPEORA" ? "warn" : "";
      const warn = ((step.judgement || {}).warnings || []);
      return `<span class="pill ${warn.length ? "warn" : tone}">${esc(label || step.status)}</span>${warn.length ? `<div class="dim small">${esc(warn.join(" "))} Aplícalo solo si lo quieres así.</div>` : ""}`;
    };
    const row = (step) => {
      // Rechazada por el juego: sus FPS no miden el ajuste, así que no se enseñan como resultado.
      const r = step.status === "NO_ACEPTADO" ? {} : step.result || {};
      return `<tr><td>${selectable(step) ? `<input type="checkbox" data-guide="${esc(step.id)}">` : ""}</td>
        <td>${esc(step.name)}${step.cvar && !step.group && tech(step.cvar) ? ` <span class="dim small">${esc(tech(step.cvar))}</span>` : ""}</td>
        <td class="small">${esc(step.before_text)} <span class="arrow">→</span> ${esc(step.target_text)}${step.group ? ` <span class="dim small">${step.definition && SHOW_TECH ? `por Engine.ini · ${step.definition.count} variables ${step.definition.own ? "del juego" : "de Unreal"}` : "por Engine.ini"}</span>` : ""}</td>
        <td class="r"><b class="num">${signed(r.fps_delta)}</b>${r.fps_pct !== null && r.fps_pct !== undefined ? ` <span class="dim small">(${signed(r.fps_pct, " %")})</span>` : ""}</td>
        <td class="r num">${signed(r.low_delta)}</td>
        <td>${result(step)}</td></tr>`;
    };
    el.innerHTML = `<h3>Guía de ajustes</h3>
      <div class="note keep">Prueba los ajustes uno a uno, mide cuántos FPS gana o pierde cada uno en tu PC y te deja elegir cuáles aplicar. Cada ajuste vuelve a como estaba después de medirlo.</div>
      ${!d.available && !g ? `<div class="note warn">${esc(d.reason)}</div>` : ""}
      ${!g && d.available ? `<div class="note keep">Se probarán: ${esc(d.names.join(", "))}.</div>` : ""}
      ${!d.active && d.skipped && d.skipped.length ? `<div class="note keep dim">Ya están en el mínimo y no se prueban: ${esc(d.skipped.join(", "))}.</div>` : ""}
      ${d.message ? `<div class="opt-head" style="margin-top:10px"><div class="note keep" style="margin-top:0;flex:1"><b>Ahora:</b> ${esc(d.message)}</div>${position ? `<span class="pill">${esc(position)}</span>` : ""}</div>` : ""}
      ${outcome ? `${(outcome.applied || []).map((a) => `<div class="note keep" style="color:var(--ok)">✓ ${esc(a)}</div>`).join("")}${(outcome.problems || []).map((a) => `<div class="note warn">${esc(a)}</div>`).join("")}` : ""}
      ${steps.length ? `<table class="guide-table" style="margin-top:10px"><thead><tr><th></th><th>Ajuste</th><th>Prueba</th><th class="r">FPS de media</th><th class="r">1 % más bajo</th><th>Resultado</th></tr></thead>
        <tbody>${steps.map(row).join("")}</tbody></table>` : ""}
      ${g && g.reference ? `<div class="note keep dim">Referencia: ${esc(g.reference.fps_avg)} FPS de media, 1 % más bajo ${esc(g.reference.fps_1pct_low_avg ?? DASH)}.</div>` : ""}
      <div class="opt-head" style="margin-top:12px">
        ${d.active ? '<button class="btn" id="guide-stop">Detener guía</button>' : ""}
        ${finished && steps.some(selectable) ? '<button class="btn primary" id="guide-apply" disabled>Aplicar los marcados</button>' : ""}
        ${!d.active && d.available ? `<button class="btn${g ? "" : " primary"}" id="guide-start"${d.running ? " disabled" : ""}>${g ? "Empezar de nuevo" : "Empezar la guía"}</button>` : ""}
        ${!d.active && d.learned ? '<span style="flex:1"></span><button class="btn" id="guide-forget">Olvidar lo aprendido</button>' : ""}
      </div>
      ${d.previous && d.previous.length ? `<details style="margin-top:10px"><summary class="dim small" style="cursor:pointer">Medido antes por AUTO AI (${d.previous.length})</summary>
        ${d.previous.map((p) => `<div class="row"><span class="small">${esc(p.name)}${tech(p.change || "") ? ` <span class="dim">· ${esc(tech(p.change))}</span>` : ""}</span><b class="num small">${signed(p.fps_delta)} FPS</b></div>`).join("")}
        <div class="note">Medido con otras partidas de referencia: sirve de pista, no se compara directamente con la tabla.</div></details>` : ""}
      <div class="note keep dim small">${esc(d.note)}</div>`;
    const apply = $("#guide-apply");
    for (const box of el.querySelectorAll("[data-guide]")) {
      box.onchange = () => { if (apply) apply.disabled = !el.querySelector("[data-guide]:checked"); };
    }
    if ($("#guide-start")) $("#guide-start").onclick = async () => {
      let review = null;
      try { review = await api.get(`/game_config/games/${game.id}/risk`); } catch { review = null; }
      const plan = authPlan({ title: "Guía de ajustes", game: game.name,
        does: `NEXUS probará ${d.count} ajustes de ${game.name}, uno por partida, después de una partida de referencia sin cambios. Cada ajuste vuelve a como estaba al medirlo. Mientras dure, AUTO AI espera: no cambies los gráficos en el menú del juego hasta terminar.`,
        risk: review, detail: SHOW_TECH });
      const choice = await authorizeDialog(plan);
      if (!choice || !(await grantAuthorization(game.id, plan, choice))) return;
      try { await api.post(`/game_config/games/${game.id}/guide/start`, { confirm: true }); toast("Guía en marcha. Juega una partida y cierra el juego."); }
      catch (error) { toast(error.message, true); }
      loadGuide(); loadOptimize();
    };
    if ($("#guide-forget")) $("#guide-forget").onclick = async () => {
      if (!(await confirmDialog("Olvidar lo aprendido", `NEXUS olvidará lo que comprobó en este PC sobre ${game.name}: qué ajustes obedece el juego, cuáles devuelve a su valor y el resultado de la última guía. No cambia nada del juego ni deshace lo aplicado (para eso está «Restaurar todo»). Sirve para repetir la guía desde cero.`, "Olvidar", "danger"))) return;
      try { await api.post(`/game_config/games/${game.id}/guide/forget`, { confirm: true }); toast("NEXUS ha olvidado lo aprendido de este juego."); }
      catch (error) { toast(error.message, true); }
      loadGuide(); loadOptimize();
    };
    if ($("#guide-stop")) $("#guide-stop").onclick = async () => {
      if (!(await confirmDialog("Detener la guía", "Lo que está en prueba vuelve a como estaba. Lo ya medido se conserva y puedes aplicarlo.", "Detener", "danger"))) return;
      try { await api.post(`/game_config/games/${game.id}/guide/stop`); toast("Guía detenida."); }
      catch (error) { toast(error.message, true); }
      loadGuide(); loadOptimize();
    };
    if (apply) apply.onclick = async () => {
      const ids = [...el.querySelectorAll("[data-guide]:checked")].map((box) => box.dataset.guide);
      if (!ids.length) return;
      if (!(await confirmDialog("Aplicar los marcados", `Se aplicarán ${ids.length} ajustes en ${game.name}. NEXUS guarda cómo estaba todo: «Restaurar todo» lo deshace.`, "Aplicar"))) return;
      let done = null;
      try { done = await api.post(`/game_config/games/${game.id}/guide/apply`, { ids, confirm: true }); toast(done.problems.length ? "Aplicado con avisos." : "Aplicado."); }
      catch (error) { toast(error.message, true); }
      loadGuide(done); loadOptimize(); loadPlan(); loadUgc(true);
    };
  };
  loadGuide();
  // Con la guía en marcha, lo que NEXUS mida al cerrar el juego se ve aquí sin tocar nada.
  const guideTimer = setInterval(async () => {
    if (!$("#guide")) { clearInterval(guideTimer); return; }
    if (!guideActive || !$("#modal").classList.contains("hidden")) return;
    try {
      const fresh = await api.get(`/game_config/games/${game.id}/guide`);
      if (JSON.stringify([fresh.guide, fresh.message]) !== guideSeen) { loadGuide(); loadOptimize(); }
    } catch (error) { /* el agente puede estar ocupado: se reintenta en la siguiente vuelta */ }
  }, 20000);

  const loadUgc = () => {};
  loadUgc();

  const loadResearch = () => {};
  loadResearch();
}

async function renderGraphics() {
  $("#view").innerHTML = '<div class="empty">Analizando los juegos…</div>';
  let games;
  try { games = await api.get("/game_center/games"); } catch (error) { $("#view").innerHTML = `<div class="empty bad">${esc(error.message)}</div>`; return; }
  const rows = await Promise.all(games.map(async (g) => {
    try { return [g, await api.get(`/smart_graphics/games/${g.id}/analysis`)]; } catch { return [g, null]; }
  }));
  if (state.view !== "graphics") return;
  const display = rows.map(([, a]) => a && a.hardware && a.hardware.display).find(Boolean);
  const vram = rows.map(([, a]) => a && a.hardware && a.hardware.vram_gb).find(isNum);
  let learning = null;
  try { learning = await api.get("/game_config/learning"); } catch { learning = null; }
  const LEARN_TITLE = "Mejorar futuras optimizaciones";
  const LEARN_TEXT = "NEXUS puede recordar lo que ha medido al optimizar tus juegos en este PC para acertar más las próximas veces. Si lo apagas, AUTO AI sigue optimizando igual; solo deja de guardar lo que mide para la próxima vez.";
  const LEARN_COUNTS = () => "";
  if (state.view !== "graphics") return;
  $("#view").innerHTML = `<div class="grid">
    ${learning ? `<div class="panel" id="learning"><h3>${LEARN_TITLE}</h3>
      <p class="dim small">${LEARN_TEXT} ${esc(learning.note)}</p>
      <div class="row"><span>Estado</span><b>${learning.enabled ? "Encendido" : "Apagado"}</b></div>
      ${LEARN_COUNTS(learning)}
      <div class="actions"><button class="btn" id="learning-toggle">${learning.enabled ? "Apagar el aprendizaje" : "Encender el aprendizaje"}</button><button class="btn danger" id="learning-erase">Borrar lo aprendido</button></div></div>` : ""}
    <div class="panel"><h3>Con qué se calcula</h3>
      <div class="row"><span>VRAM de la GPU</span><b class="num">${num(vram, "GB", 0)}</b></div>
      <div class="row"><span>Pantalla de destino</span><b>${display ? `${esc(display.name)} · ${display.width}×${display.height} a ${display.refresh_hz} Hz` : DASH}</b></div>
      ${display && display.is_gaming_display === false ? '<div class="note warn">La TV de juego no está activa en Windows: los planes se calculan para la pantalla actual.</div>' : ""}</div>
    <div class="panel"><h3>Juegos</h3><table><thead><tr><th>Juego</th><th>Motor</th><th>Ajuste automático</th><th>Perfil activo</th><th></th></tr></thead><tbody>
      ${rows.map(([g, a]) => `<tr><td><b>${esc(g.name)}</b></td><td>${esc((a && a.engine) || DASH)}</td>
        <td>${!a ? DASH : a.external_config ? (a.apply_allowed ? '<span class="good">Sí</span>' : `<span class="warn">Solo recomendaciones (${esc(a.anticheat)})</span>`) : '<span class="dim">Solo desde el menú del juego</span>'}</td>
        <td>${esc((g.graphics_profile && g.graphics_profile.mode_name) || "original")}</td>
        <td class="r"><button class="btn" data-id="${esc(g.id)}">Ver plan</button></td></tr>`).join("")}</tbody></table>
      ${rows.length ? "" : '<div class="empty">No hay juegos detectados.</div>'}</div></div>`;
  for (const button of document.querySelectorAll("button[data-id]")) {
    button.onclick = () => renderGame(games.find((g) => g.id === button.dataset.id));
  }
  if ($("#learning-toggle")) $("#learning-toggle").onclick = async () => {
    await act(() => api.post("/game_config/learning", { enabled: !learning.enabled }), learning.enabled ? "Aprendizaje apagado: NEXUS no guarda ni usa lo medido." : "Aprendizaje encendido.");
    renderGraphics();
  };
  if ($("#learning-erase")) $("#learning-erase").onclick = async () => {
    if (!(await confirmDialog("Borrar lo aprendido", "Se borran los perfiles de rendimiento de todos los juegos y equipos guardados en este PC. No toca los juegos ni sus ajustes, y no se puede deshacer.", "Borrar"))) return;
    await act(() => api.post("/game_config/learning/erase", { confirm: true }), "Aprendizaje borrado.");
    renderGraphics();
  };
}

// ------------------------------------------------------------------ pantalla
async function renderDisplay() {
  $("#view").innerHTML = '<div class="empty">Leyendo las pantallas…</div>';
  let overview;
  try { overview = await api.get("/smart_display/displays"); } catch (error) { $("#view").innerHTML = `<div class="empty bad">${esc(error.message)}</div>`; return; }
  let profiles = [], profilesNote = "";
  try { profiles = await api.get("/smart_display/profiles"); } catch (error) { profilesNote = error.message; }
  if (state.view !== "display") return;
  setActions('<button class="btn" id="restore-display">Restaurar el modo original</button>');
  $("#restore-display").onclick = async () => {
    await act(() => api.post("/smart_display/restore"), (r) => (r.restored ? `Restaurado: ${r.mode}` : r.detail || "No hay nada que restaurar."));
    renderDisplay();
  };
  const hdr = (h) => (h.supported === null ? DASH : !h.supported ? "No admitido" : h.enabled ? "Activado" : "Desactivado");
  $("#view").innerHTML = `<div class="grid cols-2">
    ${overview.displays.map((d) => `<div class="panel"><h3>${d.primary ? "Pantalla principal" : "Pantalla"}</h3>
      <div class="lead">${esc([d.manufacturer, d.name].filter(Boolean).join(" ") || d.device)}</div>
      <div class="row"><span>Modo actual</span><b class="num">${esc(d.current.label)}</b></div>
      <div class="row"><span>Conexión</span><b>${esc(d.connection || DASH)}</b></div>
      <div class="row"><span>HDR</span><b>${hdr(d.hdr)}</b></div>
      <div class="row"><span>Color</span><b>${esc(d.hdr.color_encoding || DASH)}${d.hdr.bits_per_channel ? ` · ${d.hdr.bits_per_channel} bits` : ""}</b></div></div>`).join("")}
    <div class="panel span-2"><h3>Perfiles de la TV de juego</h3>
      ${profilesNote ? `<p class="note warn">${esc(profilesNote)}</p>` : `<div class="grid cols-2">${profiles.map((p) => `<div class="panel">
        <div class="lead">${esc(p.name)}</div><div class="dim small">${esc(p.description)}</div>
        ${p.available ? `<div class="row" style="margin-top:8px"><span>Modo</span><b class="num">${esc(p.mode.label)}</b></div>
          ${p.hdr === null ? "" : `<div class="row"><span>HDR</span><b>${p.hdr ? "Activar" : "Desactivar"}</b></div>`}
          <button class="btn primary" data-profile="${esc(p.id)}" style="margin-top:10px">Aplicar</button>`
        : `<div class="note warn">No disponible: ${esc(p.reason)}</div>`}</div>`).join("")}</div>`}</div></div>`;
  for (const button of document.querySelectorAll("button[data-profile]")) {
    button.onclick = () => applyDisplayProfile(profiles.find((p) => p.id === button.dataset.profile));
  }
}
async function applyDisplayProfile(profile) {
  if (!(await confirmDialog(`Aplicar ${profile.name}`, `La pantalla cambiará a ${profile.mode.label}. Si la imagen no se ve bien, no hagas nada: el cambio se deshace solo en unos segundos.`, "Aplicar"))) return;
  const result = await act(() => api.post(`/smart_display/profiles/${profile.id}/apply`, { confirm: true }));
  if (!result) return;
  if (!result.changed) { toast(result.detail || "Sin cambios."); return; }
  let left = Math.round(result.confirm_within_seconds || 15);
  let countdown = null;
  const finish = async (path, message) => {
    clearInterval(countdown);
    closeModal();
    await act(() => api.post(path), message);
    renderDisplay();
  };
  const draw = () => modal({
    title: "¿Conservar el cambio?",
    html: `<p>Ahora: <b>${esc(result.mode)}</b>. Antes: ${esc(result.previous)}.</p><p class="dim">Si no confirmas, se deshace solo en <b class="num">${left}</b> s.</p>`,
    buttons: [
      { label: "Deshacer", onClick: () => finish("/smart_display/restore", "Cambio deshecho.") },
      { label: "Conservar", kind: "primary", onClick: () => finish("/smart_display/keep", "Cambio conservado.") },
    ],
  });
  draw();
  countdown = setInterval(() => {
    left -= 1;
    if (left <= 0) { clearInterval(countdown); closeModal(); toast("El cambio se deshizo solo."); renderDisplay(); } else draw();
  }, 1000);
}

// ------------------------------------------------------------------ PC
// Un dato del inventario de hardware: valor legible y, al lado, si es real, estimado o desconocido.
// Resumen del PC para la Beta: lo que tiene, sus temperaturas y qué tecnologías admite su gráfica.
async function renderHardwareSimple(force = false) {
  $("#view").innerHTML = '<div class="panel"><h3>Tu PC</h3><div class="empty">Leyendo el hardware de este PC…</div></div>';
  let d;
  try { d = await api.get(`/pc_control/hardware${force ? "?force=true" : ""}`); }
  catch (error) { $("#view").innerHTML = `<div class="panel"><h3>Tu PC</h3><p class="warn">${esc(error.message)}</p></div>`; return; }
  if (state.view !== "pc") return;
  const main = d.gpus.find((g) => g.integrated === false) || d.gpus[0];
  const value = (facts, key) => ((facts || {})[key] || {}).value;
  const temp = (v) => (v === null || v === undefined ? "No disponible" : `${Math.round(v)} °C`);
  const row = (label, text) => `<div class="row"><span class="dim">${esc(label)}</span><b>${esc(text || DASH)}</b></div>`;
  const disk = d.storage.map((s) => `${s.drive} ${s.kind || ""}`.trim()).join(" · ");
  const screen = (d.system.displays || []).map((x) => x.width ? `${x.width}×${x.height} a ${Math.round(x.refresh || 0)} Hz` : "").filter(Boolean).join(" · ");
  const techs = d.technologies.filter((t) => t.status === "supported").map((t) => t.name);
  $("#view").innerHTML = `<div class="grid cols-2">
    <div class="panel"><h3>Tu PC</h3>
      ${row("Gráfica", main ? `${main.name}${main.vram_total ? " · " + gb(main.vram_total) : ""}` : "No detectada")}
      ${row("Procesador", `${d.cpu.name || DASH}${d.cpu.cores ? ` · ${d.cpu.cores} núcleos` : ""}`)}
      ${row("Memoria", `${gb(d.ram.total)} ${value(d.ram.facts, "Tipo") || ""}`)}
      ${row("Almacenamiento", disk)}
      ${row("Pantalla", screen)}
      ${row("Equipo", value(d.system.facts, "Equipo") || "No se sabe")}</div>
    <div class="panel"><h3>Temperaturas</h3>
      ${row("Gráfica", temp(main && main.temperature))}
      ${row("Procesador", temp(d.cpu.temperature))}
      ${main && main.thermal_slowdown ? '<div class="note warn">La gráfica está bajando su velocidad por calor.</div>' : ""}
      <div class="subhead">Tu gráfica admite</div>
      <div class="small">${esc(techs.join(" · ") || "No se ha podido saber")}</div></div>
    <div class="panel span-2"><p class="dim small">AUTO AI usa estos datos para decidir qué ajustes convienen en cada juego. Se leen en este PC y NEXUS no los envía; si tú exportas un diagnóstico, lleva un resumen (procesador, gráfica y memoria).</p>
      <button class="btn" id="hw-reload">Volver a leer</button></div></div>`;
  $("#hw-reload").onclick = () => renderHardwareSimple(true);
}
const renderHardware = renderHardwareSimple;

async function renderPc(tab = "hardware", sort = "memory", first = null) {
  clearInterval(state.timer);
  delete $("#view").dataset.painted;
  $("#view").classList.remove("steady");
  state.loop=null;
  const token=state.pcRequest={};
  $("#view").scrollTop=0;
  setActions();
  studio.highlightPc(tab);
  if (tab === "hardware") {
    await renderHardware(false,first,token);
  } else if (tab === "processes") {
    const load = async () => {
      let list;
      try { list = await api.get(`/pc_control/processes?limit=25&sort=${sort}`); } catch { return; }
      if (state.view !== "pc" || state.pcRequest!==token) return;
      paint(`<div class="panel"><h3>Procesos con más uso</h3>
        <div class="chips" style="margin-bottom:10px"><button class="chip ${sort === "memory" ? "active" : ""}" data-sort="memory">Por memoria</button><button class="chip ${sort === "cpu" ? "active" : ""}" data-sort="cpu">Por CPU</button></div>
        <table><thead><tr><th>Proceso</th><th class="r">PID</th><th class="r">Memoria</th><th class="r">CPU</th></tr></thead><tbody>
        ${list.map((p) => `<tr><td>${esc(p.name)}</td><td class="r num dim">${p.pid}</td><td class="r num">${gb(p.memory_bytes)}</td><td class="r num">${isNum(p.cpu_percent) ? p.cpu_percent.toFixed(1) + " %" : DASH}</td></tr>`).join("")}</tbody></table></div>`);
      for (const chip of document.querySelectorAll("button[data-sort]")) chip.onclick = () => renderPc("processes", chip.dataset.sort);
    };
    every(4000, load);
  } else if (tab === "apps") {
    let windows = [], allowed = { apps: {}, config_file: "" };
    try { [windows, allowed] = await Promise.all([api.get("/pc_control/applications"), api.get("/pc_control/apps")]); } catch (error) { toast(error.message, true); }
    if(state.pcRequest!==token)return;
    const names = Object.keys(allowed.apps);
    $("#view").innerHTML = `<div class="grid cols-2"><div class="panel"><h3>Aplicaciones autorizadas</h3>
      ${names.length ? names.map((n) => `<div class="row"><span>${esc(n)}</span><button class="btn" data-app="${esc(n)}">Abrir</button></div>`).join("")
        : '<p class="dim">La lista está vacía. NEXUS solo abre los programas que tú añadas a este archivo:</p>'}
      <div class="note selectable">${esc(allowed.config_file)}</div></div>
      <div class="panel"><h3>Ventanas abiertas</h3><table><tbody>
      ${windows.map((w) => `<tr><td>${esc(w.title)}</td><td class="dim">${esc(w.process || DASH)}</td></tr>`).join("") || '<tr><td class="dim">Ninguna</td></tr>'}</tbody></table></div></div>`;
    for (const button of document.querySelectorAll("button[data-app]")) {
      button.onclick = () => act(() => api.post(`/pc_control/apps/${encodeURIComponent(button.dataset.app)}/launch`), "Aplicación abierta.");
    }
  } else {
    $("#view").innerHTML = `<div class="panel"><h3>Energía</h3><p class="dim">Apagar o reiniciar pide confirmación y deja 30 segundos para cancelar.</p>
      <div class="actions"><button class="btn danger" data-power="restart">Reiniciar el PC</button><button class="btn danger" data-power="shutdown">Apagar el PC</button>
      <button class="btn" id="power-cancel">Cancelar un apagado programado</button></div></div>`;
    for (const button of document.querySelectorAll("button[data-power]")) {
      button.onclick = async () => {
        const action = button.dataset.power;
        const label = action === "restart" ? "Reiniciar" : "Apagar";
        const request = await act(() => api.post("/pc_control/power/request", { action }));
        if (!request) return;
        if (!(await confirmDialog(`${label} el PC`, `El PC se ${action === "restart" ? "reiniciará" : "apagará"} en 30 segundos. Guarda tu trabajo antes de confirmar.`, label, "danger"))) return;
        await act(() => api.post("/pc_control/power/confirm", { token: request.token }), (r) => `Programado: en ${r.executes_in_seconds} s. Puedes cancelarlo desde aquí.`);
      };
    }
    $("#power-cancel").onclick = () => act(() => api.post("/pc_control/power/cancel"), (r) => (r.scheduled_shutdown_aborted ? "Apagado cancelado." : "No había ningún apagado programado."));
  }
}

// ------------------------------------------------------------------ mando
/* Ilustraciones propias de los mandos (sin logotipos). Cada botón se ilumina
   cuando el agente informa de que está pulsado; sticks y gatillos se mueven con
   su valor real. */
const PAD_DEFS = `<defs>
  <linearGradient id="pad-shell" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#2a3a5c"/><stop offset="0.55" stop-color="#172238"/><stop offset="1" stop-color="#0b111e"/></linearGradient>
  <linearGradient id="pad-light" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#f4f8ff"/><stop offset="0.6" stop-color="#c9d6ea"/><stop offset="1" stop-color="#8fa2c0"/></linearGradient>
  <linearGradient id="pad-dark" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#1a2233"/><stop offset="1" stop-color="#070a12"/></linearGradient>
  <radialGradient id="pad-cap" cx="0.4" cy="0.35" r="0.8"><stop offset="0" stop-color="#3a4a6b"/><stop offset="0.7" stop-color="#131b2c"/><stop offset="1" stop-color="#0a0f1a"/></radialGradient>
  <linearGradient id="pad-edge" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#00e5ff"/><stop offset="1" stop-color="#1a73ff"/></linearGradient>
  <filter id="pad-glow" x="-30%" y="-30%" width="160%" height="160%"><feGaussianBlur stdDeviation="5" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
</defs>`;

function padParts(c) {
  const pressed = new Set(c.buttons || []);
  const hit = (name) => pressed.has(name);
  const cls = (name, base = "key") => base + (hit(name) ? " hit" : "");
  // Stick: base hundida, anillo y seta que se desplaza con el valor real.
  const stick = (cx, cy, s, name) => {
    const dx = s ? s.x * 10 : 0, dy = s ? -s.y * 10 : 0;
    const x = (cx + dx).toFixed(1), y = (cy + dy).toFixed(1);
    return `<circle class="socket" cx="${cx}" cy="${cy}" r="27"/>
      <circle class="${cls(name, "cap")}" cx="${x}" cy="${y}" r="19.5"/>
      <circle class="cap-top" cx="${x}" cy="${y}" r="12.5"/>`;
  };
  const trigger = (x, value, mirror) => {
    const amount = isNum(value) ? Math.max(0, Math.min(1, value)) : 0;
    const d = mirror
      ? `M${x} 40 L${x} 22 Q${x} 6 ${x + 20} 5 L${x + 50} 9 Q${x + 60} 12 ${x + 60} 24 L${x + 60} 40 Z`
      : `M${x + 60} 40 L${x + 60} 22 Q${x + 60} 6 ${x + 40} 5 L${x + 10} 9 Q${x} 12 ${x} 24 L${x} 40 Z`;
    return `<path class="trigger" d="${d}"/><path class="trigger-fill" d="${d}" style="opacity:${amount.toFixed(2)}"/>`;
  };
  return { hit, cls, stick, trigger };
}

function xboxPadSvg(c) {
  const { cls, stick, trigger } = padParts(c);
  const face = (cx, cy, name, label) => `<circle class="${cls(name)}" cx="${cx}" cy="${cy}" r="12.5"/><text x="${cx}" y="${cy + 0.5}">${label}</text>`;
  const arm = (name, d) => `<path class="${cls(name, "dkey")}" d="${d}"/>`;
  return `<svg class="pad" viewBox="0 0 400 262" role="img" aria-label="Mando Xbox">${PAD_DEFS}
    ${trigger(82, c.left_trigger, true)}${trigger(258, c.right_trigger, false)}
    <path class="${cls("lb", "bumper")}" d="M70 62 Q76 44 104 40 L168 36 Q176 36 176 44 L176 52 L84 62 Z"/>
    <path class="${cls("rb", "bumper")}" d="M330 62 Q324 44 296 40 L232 36 Q224 36 224 44 L224 52 L316 62 Z"/>
    <path class="shell" d="M112 50 C142 43 172 41 200 41 C228 41 258 43 288 50 C318 56 336 70 346 100
      C360 142 376 190 370 222 C365 246 340 252 322 234 C303 214 290 186 264 180 L136 180
      C110 186 97 214 78 234 C60 252 35 246 30 222 C24 190 40 142 54 100 C64 70 82 56 112 50 Z"/>
    <path class="sheen" d="M118 57 C146 50 174 48 200 48 C226 48 254 50 282 57 C304 62 320 72 330 90"/>
    ${stick(128, 104, c.left_stick, "left_stick")}
    <circle class="socket" cx="164" cy="156" r="27"/>
    ${arm("dpad_up", "M156 132 h16 v17 l-8 7 l-8 -7 Z")}${arm("dpad_down", "M156 180 h16 v-17 l-8 -7 l-8 7 Z")}
    ${arm("dpad_left", "M140 148 v16 h17 l7 -8 l-7 -8 Z")}${arm("dpad_right", "M188 148 v16 h-17 l-7 -8 l7 -8 Z")}
    ${stick(236, 156, c.right_stick, "right_stick")}
    ${face(284, 80, "y", "Y")}${face(308, 104, "b", "B")}${face(284, 128, "a", "A")}${face(260, 104, "x", "X")}
    <circle class="${cls("view")}" cx="178" cy="104" r="7"/><path class="glyph thin" d="M175 102.5 h4.5 v3.5 h-4.5 Z M177.5 104.5 h4 v3 h-4 Z"/>
    <circle class="${cls("menu")}" cx="222" cy="104" r="7"/><path class="glyph thin" d="M218.5 101.5 h7 M218.5 104 h7 M218.5 106.5 h7"/>
    <circle class="home" cx="200" cy="72" r="14"/><circle class="home-ring" cx="200" cy="72" r="9"/>
    <rect class="key" x="192" y="118" width="16" height="8" rx="4"/></svg>`;
}

function playstationPadSvg(c) {
  const { cls, stick, trigger } = padParts(c);
  const at = (cx, cy, name, shape) => `<circle class="${cls(name)}" cx="${cx}" cy="${cy}" r="12.5"/>${shape}`;
  const arm = (name, d) => `<path class="${cls(name, "dkey")}" d="${d}"/>`;
  return `<svg class="pad" viewBox="0 0 400 262" role="img" aria-label="Mando DualSense">${PAD_DEFS}
    ${trigger(78, c.left_trigger, true)}${trigger(262, c.right_trigger, false)}
    <path class="${cls("l1", "bumper")}" d="M66 64 Q72 46 100 42 L160 38 Q168 38 168 46 L168 54 L80 64 Z"/>
    <path class="${cls("r1", "bumper")}" d="M334 64 Q328 46 300 42 L240 38 Q232 38 232 46 L232 54 L320 64 Z"/>
    <path class="shell light" d="M92 54 C128 46 166 44 200 44 C234 44 272 46 308 54 C336 60 350 78 356 106
      C366 152 380 200 372 232 C366 254 338 258 324 238 C308 214 296 192 276 180 L124 180
      C104 192 92 214 76 238 C62 258 34 254 28 232 C20 200 34 152 44 106 C50 78 64 60 92 54 Z"/>
    <path class="core" d="M128 58 L272 58 C270 96 268 130 262 152 C256 172 246 180 232 180 L168 180
      C154 180 144 172 138 152 C132 130 130 96 128 58 Z"/>
    <path class="${cls("touchpad", "touch")}" d="M146 50 L254 50 Q258 50 257.5 56 C256 84 254 98 250 106 Q248 110 242 110
      L158 110 Q152 110 150 106 C146 98 144 84 142.500 56 Q142 50 146 50 Z"/>
    <path class="lightbar" d="M139 62 C140 86 142 100 146 110 M261 62 C260 86 258 100 254 110"/>
    <rect class="${cls("create")}" x="126" y="62" width="7" height="17" rx="3.5"/><rect class="${cls("options")}" x="267" y="62" width="7" height="17" rx="3.5"/>
    ${arm("dpad_up", "M90 80 h18 v15 l-9 9 l-9 -9 Z")}${arm("dpad_down", "M90 136 h18 v-15 l-9 -9 l-9 9 Z")}
    ${arm("dpad_left", "M71 99 v18 h15 l9 -9 l-9 -9 Z")}${arm("dpad_right", "M127 99 v18 h-15 l-9 -9 l9 -9 Z")}
    ${at(302, 82, "triangle", '<path class="glyph" d="M302 75 L308.500 86.500 L295.500 86.500 Z"/>')}
    ${at(326, 108, "circle", '<circle class="glyph" cx="326" cy="108" r="6.200"/>')}
    ${at(302, 134, "cross", '<path class="glyph" d="M296.500 128.500 L307.500 139.500 M307.500 128.500 L296.500 139.500"/>')}
    ${at(278, 108, "square", '<rect class="glyph" x="272.500" y="102.500" width="11" height="11"/>')}
    ${stick(156, 154, c.left_stick, "l3")}${stick(244, 154, c.right_stick, "r3")}
    <circle class="${cls("ps", "home small")}" cx="200" cy="152" r="8.500"/>
    <rect class="${cls("mute")}" x="192.500" y="168" width="15" height="6" rx="3"/></svg>`;
}
function batteryHtml(c) {
  if (isNum(c.battery_percent)) {
    const low = c.battery_percent <= 20;
    const state = c.charging === true ? " · cargando" : "";
    return `<div class="battery ${low ? "low" : ""}"><div class="cell"><i style="width:${c.battery_percent}%"></i></div>
      <b class="num">${c.battery_percent} %</b><span class="dim small">${state}${c.family === "playstation" ? " · en pasos de 10 %" : ""}</span></div>`;
  }
  const text = c.battery_level || c.battery_type;
  return `<div class="dim">${text ? esc(text) : "Windows no informa de la batería de este mando"}</div>`;
}
const BUTTON_NAMES = {
  a: "A", b: "B", x: "X", y: "Y", lb: "LB", rb: "RB", view: "Vista", menu: "Menú",
  left_stick: "Stick izq.", right_stick: "Stick der.", dpad_up: "↑", dpad_down: "↓", dpad_left: "←", dpad_right: "→",
  cross: "✕", circle: "○", square: "□", triangle: "△", l1: "L1", r1: "R1", l2: "L2", r2: "R2",
  create: "Create", options: "Options", l3: "L3", r3: "R3", ps: "PS", touchpad: "Panel táctil", mute: "Micro",
};
function renderGamepad() {
  poll(35, async () => {
    let data;
    try { data = await api.get("/gamepad/controllers"); } catch { await new Promise((r) => setTimeout(r, 800)); return; }
    if (state.view !== "gamepad") return;
    const stick = (s) => (s ? `${s.x.toFixed(2)}, ${s.y.toFixed(2)}` : DASH);
    const card = (c) => {
      const ps = c.family === "playstation";
      const title = ps ? `${c.model} · ${c.connection}` : `Mando Xbox${c.model ? " · " + c.model : ""} · ${c.wireless ? "inalámbrico" : "cable"}`;
      const names = (c.buttons || []).map((b) => BUTTON_NAMES[b] || b);
      return `<div class="panel"><h3>${esc(title)}</h3>
        <div class="pad-wrap">${ps ? playstationPadSvg(c) : xboxPadSvg(c)}</div>
        <div class="row"><span>Batería</span>${batteryHtml(c)}</div>
        <div class="row"><span>Botones pulsados</span><b>${names.length ? esc(names.join("  ")) : '<span class="dim">ninguno</span>'}</b></div>
        <div class="row"><span>Gatillos</span><b class="num">${isNum(c.left_trigger) ? c.left_trigger.toFixed(2) + " / " + c.right_trigger.toFixed(2) : DASH}</b></div>
        <div class="row"><span>Sticks</span><b class="num">${stick(c.left_stick)}  ·  ${stick(c.right_stick)}</b></div>
        ${c.state_note ? `<div class="note warn">${esc(c.state_note)}</div>` : ""}</div>`;
    };
    paint(`<div class="grid cols-2">
      ${data.controllers.length ? data.controllers.map(card).join("")
        : '<div class="panel span-2"><h3>Sin mandos activos</h3><p class="dim">Windows no ve ningún mando encendido ahora mismo. Enciende el mando y aparecerá aquí.</p></div>'}
      <div class="panel span-2"><h3>Mandos Xbox conocidos por Windows</h3>
        ${data.known_xbox_controllers.map((k) => `<div class="row"><span>${esc(k.name)}${k.model ? " · " + esc(k.model) : ""}</span><b>${esc(k.connection)}${k.connected === true ? " · conectado" : k.connected === false ? " · apagado" : ""}</b></div>`).join("") || '<p class="dim">Ninguno emparejado.</p>'}
        <div class="note">El botón central del mando Xbox y el de compartir no se iluminan: Windows los reserva para sí y no los comunica a las aplicaciones.</div>
        ${data.duplicate_input_warning ? `<div class="note warn">${esc(data.duplicate_input_warning)}</div>` : ""}</div></div>`);
  });
}

// ------------------------------------------------------------------ transmisión
function renderStreaming() {
  if (phoneSoon()) { setActions(); paint(comingSoon(...SOON.streaming)); return; }
  const draft = { pin: "", focus: false };   // lo que se está escribiendo sobrevive a los refrescos
  let busy = false;
  const refresh = async () => {
    let s;
    try { s = await api.get("/game_streaming/status"); } catch (error) { paint(`<div class="empty bad">${esc(error.message)}</div>`); return; }
    if (state.view !== "streaming") return;
    if (!s.installed) { setActions(); paint(`<div class="panel"><h3>No disponible</h3><p class="dim">${esc(s.note)}</p></div>`); return; }
    const label = s.running ? (s.starting ? "Arrancando…" : "Activa") : "Apagada";
    const tone = s.running ? (s.starting ? "warn" : "good") : "dim";
    const actions = `<button class="btn ${s.running ? "danger" : "primary"}" id="stream-toggle"${busy ? " disabled" : ""}>${s.running ? "Apagar transmisión" : "Encender transmisión"}</button>`;
    if ($("#view-actions").dataset.html !== actions) { setActions(actions); $("#view-actions").dataset.html = actions; }
    $("#stream-toggle").onclick = async () => {
      if (!s.running && !(await confirmDialog("Encender la transmisión",
        "El PC aceptará conexiones de la app NEXUS del teléfono desde tu red local o desde el acceso remoto, solo de los dispositivos que emparejes. NEXUS la arrancará también en los próximos inicios hasta que la apagues.", "Encender"))) return;
      busy = true;
      await act(() => api.post(s.running ? "/game_streaming/stop" : "/game_streaming/start"), s.running ? "Transmisión apagada." : "Arrancando la transmisión…");
      busy = false;
      refresh();
    };
    const pending = s.pending_pairings || [];
    const pairing = !s.running ? '<p class="dim">Enciende la transmisión para emparejar un dispositivo.</p>'
      : s.starting ? '<p class="dim">Preparando la tarjeta gráfica; tarda unos 30 segundos.</p>'
      : pending.length ? pending.map((p) => `<div class="change"><div class="line"><b>${esc(p.name || "Dispositivo")}</b><span class="pill warn">esperando PIN</span></div>
          <div class="line" style="margin-top:8px"><input class="input num" id="stream-pin" inputmode="numeric" maxlength="4" placeholder="PIN de 4 cifras" autocomplete="off" style="width:150px">
          <button class="btn primary" data-pair="${esc(p.id)}">Aceptar dispositivo</button></div></div>`).slice(0, 1).join("")
        + (pending.length > 1 ? `<div class="note warn">Hay ${pending.length} solicitudes; se muestra la primera.</div>` : "")
      : '<p class="dim">Ninguna solicitud ahora mismo.</p>';
    paint(`<div class="grid cols-2">
      <div class="panel"><h3>Transmisión al teléfono</h3>
        <div class="row"><span>Estado</span><b class="${tone}">${label}</b></div>
        <div class="row"><span>Nombre del PC</span><b>${esc(s.host_name)}</b></div>
        ${s.addresses.map((a) => `<div class="row"><span>${a.network === "tailscale" ? "Tailscale" : "Red local"} · ${esc(a.interface)}</span><b class="num selectable">${esc(a.address)}</b></div>`).join("")}
        <div class="row"><span>Firewall de Windows</span><b class="${s.firewall_rule ? "good" : s.firewall_rule === false ? "warn" : "dim"}">${s.firewall_rule ? "Regla creada" : s.firewall_rule === false ? "Falta la regla" : "Sin comprobar"}</b></div>
        <div class="row"><span>Motor</span><b class="dim">Sunshine ${esc(s.version || "")}</b></div>
        ${s.firewall_note ? `<div class="note warn">${esc(s.firewall_note)}</div>` : ""}
        ${s.last_error ? `<div class="note warn">${esc(s.last_error)}</div>` : ""}</div>
      <div class="panel"><h3>Emparejar un dispositivo</h3>${pairing}
        <div class="note">${esc(s.client_note)}</div></div>
      <div class="panel"><h3>Dispositivos emparejados</h3>
        ${(s.clients || []).map((c) => `<div class="row"><span>${esc(c.name)}</span><button class="btn danger" data-unpair="${esc(c.uuid)}">Quitar</button></div>`).join("") || `<p class="dim">${s.running && !s.starting ? "Ninguno todavía." : "Se muestran con la transmisión encendida."}</p>`}</div>
      <div class="panel"><h3>Mando durante la transmisión</h3>
        <div class="row"><span>Mando virtual</span><b class="${s.gamepad.available ? "good" : s.gamepad.available === false ? "warn" : "dim"}">${s.gamepad.available ? "Disponible" : s.gamepad.available === false ? "No disponible" : DASH}</b></div>
        <div class="note${s.gamepad.available === false ? " warn" : ""}">${esc(s.gamepad.detail)}</div>
        ${(s.limits || []).map((l) => `<div class="note">${esc(l)}</div>`).join("")}</div></div>`);
    const pin = $("#stream-pin");
    if (pin) {
      if (pin.value !== draft.pin) pin.value = draft.pin;
      if (draft.focus && document.activeElement !== pin) pin.focus();
      pin.oninput = () => { pin.value = pin.value.replace(/\D/g, ""); draft.pin = pin.value; };
      pin.onfocus = () => { draft.focus = true; };
      pin.onblur = () => { draft.focus = false; };
    }
    for (const button of document.querySelectorAll("button[data-pair]")) {
      button.onclick = async () => {
        if (!/^\d{4}$/.test(draft.pin)) { toast("Escribe las 4 cifras que muestra Moonlight.", true); return; }
        button.disabled = true;
        const done = await act(() => api.post("/game_streaming/pair", { pin: draft.pin, pairing_id: button.dataset.pair, name: "Teléfono" }), "Dispositivo emparejado.");
        if (done) draft.pin = "";
        button.disabled = false;
        refresh();
      };
    }
    for (const button of document.querySelectorAll("button[data-unpair]")) {
      button.onclick = async () => {
        if (!(await confirmDialog("Quitar dispositivo", "Ese dispositivo dejará de poder ver la pantalla del PC hasta emparejarlo de nuevo.", "Quitar", "danger"))) return;
        await act(() => api.post("/game_streaming/clients/unpair", { uuid: button.dataset.unpair }), "Dispositivo quitado.");
        refresh();
      };
    }
  };
  poll(1500, refresh);
}

// ------------------------------------------------------------------ acceso remoto
function renderRemote() {
  if (phoneSoon()) { setActions(); paint(comingSoon(...SOON.remote)); return; }
  let busy = false;
  const refresh = async () => {
    let s;
    try { s = await api.get("/remote_access/status"); } catch (error) { paint(`<div class="empty bad">${esc(error.message)}</div>`); return; }
    if (state.view !== "remote") return;
    if (!s.installed) { setActions(); paint(`<div class="panel"><h3>No disponible</h3><p class="dim">${esc(s.state_text)}</p></div>`); return; }
    const connected = s.state === "Running";
    const actions = `<button class="btn ${s.running ? "danger" : "primary"}" id="remote-toggle"${busy ? " disabled" : ""}>${s.running ? "Apagar acceso remoto" : "Encender acceso remoto"}</button>`;
    if ($("#view-actions").dataset.html !== actions) { setActions(actions); $("#view-actions").dataset.html = actions; }
    $("#remote-toggle").onclick = async () => {
      if (!s.running && !(await confirmDialog("Encender el acceso remoto",
        "NEXUS unirá este PC a tu red privada de Tailscale para que tu teléfono pueda entrar desde fuera de casa. No se abre ningún puerto en el router ni se instala nada más. Seguirá encendido en los próximos inicios hasta que lo apagues.", "Encender"))) return;
      busy = true;
      await act(() => api.post(s.running ? "/remote_access/disable" : "/remote_access/enable"), s.running ? "Acceso remoto apagado." : "Acceso remoto encendido.");
      busy = false;
      refresh();
    };
    const tone = connected ? "good" : s.running ? "warn" : "dim";
    const account = !s.running ? '<p class="dim">Enciende el acceso remoto para iniciar sesión.</p>'
      : connected ? `<div class="row"><span>Red privada</span><b>${esc(s.tailnet || DASH)}</b></div>
          <div class="row"><span>Nombre de este PC</span><b>${esc(s.name || DASH)}</b></div>
          <div class="row"><span>Dirección privada</span><b class="num selectable">${esc((s.addresses || [])[0] || DASH)}</b></div>
          <div style="margin-top:10px"><button class="btn danger" id="remote-logout">Cerrar sesión</button></div>`
      : s.needs_login ? `<p class="dim">Falta iniciar sesión con tu cuenta de Tailscale (es gratuita). Se abre la página oficial en el navegador; la cuenta y la contraseña las pones tú allí, NEXUS no las ve.</p>
          <div style="margin-top:10px"><button class="btn primary" id="remote-login">Iniciar sesión en Tailscale</button></div>`
      : `<p class="dim">${esc(s.state_text)}</p>`;
    paint(`<div class="grid cols-2">
      <div class="panel"><h3>Acceso desde fuera de casa</h3>
        <div class="row"><span>Estado</span><b class="${tone}">${esc(s.state_text)}</b></div>
        <div class="note">${esc(s.note || "")}</div>
        <div class="note">En el teléfono: pestaña Conexión › Acceso remoto, e inicia sesión con la misma cuenta.</div>
        ${s.error ? `<div class="note warn">${esc(s.error)}</div>` : ""}</div>
      <div class="panel"><h3>Cuenta</h3>${account}</div>
      <div class="panel"><h3>Modo viaje</h3><div id="away-box"><p class="dim">Consultando…</p></div></div>
      <div class="panel"><h3>Dispositivos de tu red privada</h3>
        ${(s.devices || []).map((d) => `<div class="row"><span>${esc(d.name)}${d.os ? " · " + esc(d.os) : ""}</span><b class="${d.online ? "good" : "dim"}">${d.online ? (d.route === "direct" ? "conectado · directo" : d.route === "relay" ? "conectado · por repetidor" : "conectado · en espera") : "desconectado"}</b></div>`).join("") || `<p class="dim">${connected ? "Todavía no hay ningún otro dispositivo." : "Se muestran al conectar."}</p>`}
        <div class="note">«Directo» significa que los dos equipos se hablan sin intermediarios; «por repetidor», que el tráfico pasa por un servidor de Tailscale y la transmisión va más lenta. «En espera» es que ahora no hay tráfico y todavía no se sabe qué camino usará.</div></div></div>`);
    const awayBox = $("#away-box");
    if (awayBox) {
      try {
        const a = await api.get("/pc_control/power/away");
        awayBox.innerHTML = `<div class="row"><span>Estado</span><b class="${a.enabled ? "good" : "dim"}">${a.enabled ? "Activo · cada " + a.interval_minutes + " min" : "Apagado"}</b></div>
          ${a.enabled ? `<div class="row"><span>Ahora</span><b>${esc(a.held ? "Despierto: el móvil lo está usando" : a.sleeps_in_seconds != null ? "Se suspende en " + a.sleeps_in_seconds + " s" : a.last_event)}</b></div>` : ""}
          <div class="row"><span>Despertadores de Windows</span><b class="${a.wake_timers_allowed ? "good" : a.wake_timers_allowed === false ? "warn" : "dim"}">${a.wake_timers_allowed ? "Permitidos" : a.wake_timers_allowed === false ? "Desactivados en el plan de energía" : "Sin dato"}</b></div>
          <div class="note">${esc(a.note)}</div>
          ${a.error ? `<div class="note warn">${esc(a.error)}</div>` : ""}
          <div style="margin-top:10px"><button class="btn ${a.enabled ? "danger" : "primary"}" id="away-toggle">${a.enabled ? "Apagar modo viaje" : "Activar modo viaje"}</button></div>`;
        $("#away-toggle").onclick = async () => {
          if (!a.enabled && !(await confirmDialog("Activar el modo viaje",
            "Para cuando te vas por días. El PC se suspenderá dentro de 1 minuto y se despertará solo cada 15 minutos por si lo llamas desde el móvil. Guarda antes lo que tengas abierto. Se apaga solo si alguien usa el teclado o el ratón.", "Activar"))) return;
          await act(() => api.post("/pc_control/power/away", { enabled: !a.enabled, interval_minutes: 15 }), a.enabled ? "Modo viaje apagado." : "Modo viaje activado: el PC se suspende en 1 minuto.");
          refresh();
        };
      } catch (error) { awayBox.innerHTML = `<p class="dim">${esc(error.message)}</p>`; }
    }
    const login = $("#remote-login");
    if (login) login.onclick = async () => {
      login.disabled = true;
      try {
        const result = await api.post("/remote_access/login");
        if (result.already_connected) toast("Ya estaba conectado.");
        else if (await window.pywebview.api.open_login(result.url)) toast("Se abrió la página de Tailscale en el navegador.");
        else toast("No se pudo abrir el navegador.", true);
      } catch (error) { toast(error.message, true); }
      login.disabled = false;
    };
    const logout = $("#remote-logout");
    if (logout) logout.onclick = async () => {
      if (!(await confirmDialog("Cerrar sesión", "Este PC saldrá de tu red privada y el teléfono dejará de poder entrar desde fuera hasta que inicies sesión de nuevo.", "Cerrar sesión", "danger"))) return;
      await act(() => api.post("/remote_access/logout"), "Sesión cerrada.");
      refresh();
    };
  };
  poll(2000, refresh);
}

// ------------------------------------------------------------------ AI Brain
const brainLog = [];   // la conversación se conserva mientras la app esté abierta
async function renderBrain() {
  let examples = [];
  try { examples = (await api.get("/ai_brain/examples")).examples; } catch { /* sin ejemplos */ }
  if (state.view !== "brain") return;
  const draw = () => {
    $("#view").innerHTML = `<div class="grid nx-assistant">
      <div class="panel"><h3>${studio.ic("spark",22)}<span>Asistente local</span></h3>
        <div class="line" style="display:flex;gap:10px">
          <input class="input" id="brain-text" maxlength="300" autocomplete="off" style="flex:1;letter-spacing:0"
            placeholder="Por ejemplo: ¿qué temperatura tiene la gráfica?">
          <button class="btn primary" id="brain-send">Enviar</button></div>
        <div class="chips" style="margin-top:10px">${examples.map((e) => `<button class="chip" data-example="${esc(e)}">${esc(e)}</button>`).join("")}</div>
        <div class="note keep">Las consultas se procesan en este PC. Tú decides qué cambios aplicar.</div></div>
      <div class="panel"><h3>Conversación</h3>
        ${brainLog.length ? brainLog.map((entry, index) => `<div class="change">
          <div class="dim small">Tú: ${esc(entry.text)}</div>
          <div class="${entry.understood ? "" : "warn"}" style="margin-top:4px">${esc(entry.reply)}</div>
          ${entry.action && !entry.done ? `<div style="margin-top:8px"><button class="btn primary" data-run="${index}">${esc(entry.action.label)}</button></div>` : ""}
          ${entry.result ? `<div class="note ${entry.failed ? "warn" : ""}">${esc(entry.result)}</div>` : ""}</div>`).join("")
          : '<p class="dim">Todavía no has preguntado nada.</p>'}</div></div>`;
    const input = $("#brain-text");
    const send = async (text) => {
      const question = (text ?? input.value).trim();
      if (!question) return;
      const reply = await act(() => api.post("/ai_brain/command", { text: question }));
      if (!reply) return;
      brainLog.unshift({ text: question, reply: reply.reply, understood: reply.understood, action: reply.action });
      if (brainLog.length > 30) brainLog.pop();
      if (state.view === "brain") { draw(); $("#brain-text").focus(); }
    };
    $("#brain-send").onclick = () => send();
    input.onkeydown = (event) => { if (event.key === "Enter") send(); };
    for (const chip of document.querySelectorAll("button[data-example]")) chip.onclick = () => send(chip.dataset.example);
    for (const button of document.querySelectorAll("button[data-run]")) {
      button.onclick = async () => {
        const entry = brainLog[Number(button.dataset.run)];
        const action = entry.action;
        if (action.needs_confirmation && !(await confirmDialog(action.label, entry.reply, "Ejecutar"))) return;
        try {
          // Se ejecuta por la ruta normal de NEXUS: mismos permisos y mismo registro.
          await call(action.method, action.path, action.body);
          entry.result = "Hecho." + (action.path.startsWith("/smart_display/") ? " Consérvalo en Smart Display antes de 15 segundos o se deshace solo." : "");
        } catch (error) {
          entry.result = "No se pudo: " + error.message;
          entry.failed = true;
        }
        entry.done = true;
        if (state.view === "brain") draw();
      };
    }
  };
  draw();
  $("#brain-text").focus();
}

// ------------------------------------------------------------------ conexión y seguridad
const NOTIFY_KINDS = [
  ["update", "Versiones nuevas", "Con «Actualizar ahora» y «Más tarde». Una vez por versión."],
  ["auto_ai", "Resultados de AUTO AI", "Solo cuando sube de verdad los FPS de un juego, medido al jugar."],
  ["new_game", "Juegos nuevos", "Cuando instalas un juego, por si quieres optimizarlo."],
  ["temperature", "Temperatura peligrosa al jugar", "Solo si el procesador pasa de su máximo o la tarjeta gráfica frena por calor durante más de un minuto."],
];
async function renderSecurity() {
  $("#view").innerHTML = '<div class="empty">Leyendo…</div>';
  let status, devices, scopes;
  try { [status, devices, scopes] = await Promise.all([api.get("/security_core/status"), api.get("/security_core/devices"), api.get("/security_core/scopes")]); }
  catch (error) { $("#view").innerHTML = `<div class="empty bad">${esc(error.message)}</div>`; return; }
  if (state.view !== "security") return;
  const privacy = { update: true, usage: true };
  let notify = {};
  try { notify = await window.pywebview.api.notify_prefs(); } catch { /* sin puente: todos encendidos */ }
  try { privacy.update = (await window.pywebview.api.update_info()).enabled; privacy.usage = (await window.pywebview.api.usage_status()).enabled; } catch { /* sin puente: valores por defecto */ }
  if (state.view !== "security") return;
  const soon = phoneSoon();
  setActions(soon ? "" : '<button class="btn primary" id="pair">Emparejar un teléfono</button>');
  if (!soon) $("#pair").onclick = pairDevice;
  $("#view").innerHTML = `<div class="grid cols-2">
    ${soon ? "" : `<div class="panel"><h3>Acceso desde el teléfono</h3>
      <div class="row"><span>Estado</span><b class="${status.remote_enabled ? "good" : "warn"}">${status.remote_enabled ? "Activo, con HTTPS" : "Solo este PC"}</b></div>
      ${status.addresses.map((a) => `<div class="row"><span>${a.network === "tailscale" ? "Tailscale" : "Red local"} · ${esc(a.interface)}</span><b class="num selectable">${esc(a.address)}:${status.port}</b></div>`).join("")}
      <div class="row"><span>Huella del certificado</span><b class="num selectable">${esc(status.tls_fingerprint_sha256.slice(0, 16))}…</b></div>
      <div class="row"><span>Tailscale</span><b>${status.tailscale.connected ? "Conectado" : status.tailscale.installed ? "Instalado, sin conectar" : "No instalado"}</b></div>
      ${status.tailscale.note ? `<div class="note">${esc(status.tailscale.note)}</div>` : ""}</div>
    <div class="panel"><h3>Dispositivos emparejados</h3>
      ${devices.length ? devices.map((d) => `<div class="change"><div class="line"><b>${esc(d.name)}</b><button class="btn danger" data-revoke="${esc(d.id)}">Revocar</button></div>
        <div class="dim small">Emparejado el ${esc(when(d.paired_at))}</div>
        <div class="chips" style="margin-top:8px">${Object.keys(scopes).map((s) => `<button class="chip ${d.scopes.includes(s) ? "active" : ""}" data-device="${esc(d.id)}" data-scope="${esc(s)}" title="${esc(scopes[s])}">${esc(s)}</button>`).join("")}</div></div>`).join("")
        : '<p class="dim">Ningún dispositivo emparejado.</p>'}
      <div class="note">Cada permiso se activa o desactiva al pulsarlo. «power» permite apagar el PC y «admin» gestionar dispositivos: concédelos solo si los necesitas.</div></div>`}
    <div class="panel"><h3>Privacidad</h3>
      <div class="row"><span>Iniciar NEXUS con Windows</span>
        <button class="btn" id="startup" disabled>${DASH}</button></div>
      <div class="row"><span>Avisar de versiones nuevas<div class="dim small">Al abrir NEXUS y cada 30 minutos mientras está abierto, mira en GitHub si hay una versión nueva. No envía nada tuyo.</div></span>
        <button class="btn" id="priv-update" aria-pressed="${privacy.update}">${privacy.update ? "Encendido" : "Apagado"}</button></div>
      <div class="row"><span>Contar uso de forma anónima<div class="dim small">NEXUS envía un ID aleatorio, la versión y la edición. Cada 5 minutos comunica actividad, búsquedas de versiones, apoyos, estrellas y votos. No envía tus juegos ni datos del PC.</div></span>
        <button class="btn" id="priv-usage" aria-pressed="${privacy.usage}">${privacy.usage ? "Encendido" : "Apagado"}</button></div></div>
    <div class="panel"><h3>Avisos de Windows</h3>
      ${NOTIFY_KINDS.map(([kind, label, hint]) => `<div class="row"><span>${label}<div class="dim small">${hint}</div></span>
        <button class="btn" data-notify="${kind}" aria-pressed="${notify[kind] !== false}">${notify[kind] === false ? "Apagado" : "Encendido"}</button></div>`).join("")}
      <div class="note keep dim small">Llegan aunque la ventana esté cerrada (NEXUS sigue en la bandeja). Nunca dos seguidos del mismo tipo.</div></div>
    <div class="panel"><h3>Ayuda</h3>
      <div class="row"><span>Exportar diagnóstico<div class="dim small">Guarda un .zip con dónde buscó NEXUS los ajustes de tus juegos y los datos básicos del PC, para enviarlo si algo no va bien. Sin tu nombre, el del PC ni rutas completas. NEXUS no lo envía: lo mandas tú.</div></span>
        <button class="btn" id="diag-export">Exportar…</button></div></div></div>`;
  nexusPanels.settings();
  for (const button of document.querySelectorAll("button[data-notify]")) button.onclick = async () => {
    const kind = button.dataset.notify;
    try { await window.pywebview.api.set_notify(kind, notify[kind] === false); } catch { return; }
    renderSecurity();
  };
  $("#diag-export").onclick = async () => {
    $("#diag-export").disabled = true; $("#diag-export").innerHTML = '<span class="spinner"></span> Preparando…';
    let r = null;
    try { r = await window.pywebview.api.export_diagnostics(); } catch (error) { toast(error.message || String(error), true); }
    if (r && r.saved) toast(`Diagnóstico guardado: ${r.name}`);
    else if (r && r.error) toast(r.error, true);
    if ($("#diag-export")) { $("#diag-export").disabled = false; $("#diag-export").textContent = "Exportar…"; }
  };
  const startup = $("#startup");
  const showStartup = (enabled) => {
    startup.textContent = enabled ? "Encendido" : "Apagado";
    startup.setAttribute("aria-pressed",String(enabled));
    startup.disabled = false;
    startup.onclick = async () => {
      startup.disabled = true;
      try { showStartup(await window.pywebview.api.set_autostart(!enabled)); }
      catch (error) { toast(error.message, true); startup.disabled = false; }
    };
  };
  window.pywebview.api.autostart?.().then(showStartup).catch(() => { startup.disabled = true; });
  $("#priv-update").onclick = async () => { await window.pywebview.api.set_update_check(!privacy.update); toast(privacy.update ? "NEXUS no buscará versiones nuevas." : "NEXUS te avisará de las versiones nuevas."); renderSecurity(); showUpdate(); };
  $("#priv-usage").onclick = async () => { await window.pywebview.api.set_usage(!privacy.usage); if (!privacy.usage) window.pywebview.api.usage_ping().catch(() => {}); toast(privacy.usage ? "Entendido: NEXUS no enviará nada." : "Gracias: NEXUS contará este PC de forma anónima."); renderSecurity(); };
  for (const button of document.querySelectorAll("button[data-revoke]")) {
    button.onclick = async () => {
      if (!(await confirmDialog("Revocar dispositivo", "Ese dispositivo dejará de poder conectarse y habrá que emparejarlo de nuevo.", "Revocar", "danger"))) return;
      await act(() => api.del(`/security_core/devices/${button.dataset.revoke}`), "Dispositivo revocado.");
      renderSecurity();
    };
  }
  for (const chip of document.querySelectorAll("button[data-scope]")) {
    chip.onclick = async () => {
      const device = devices.find((d) => d.id === chip.dataset.device);
      const scope = chip.dataset.scope;
      const next = device.scopes.includes(scope) ? device.scopes.filter((s) => s !== scope) : [...device.scopes, scope];
      if ((scope === "power" || scope === "admin") && !device.scopes.includes(scope)
        && !(await confirmDialog(`Conceder «${scope}»`, scopes[scope] + ". ¿Dar este permiso al dispositivo?", "Conceder", "danger"))) return;
      await act(() => api.put(`/security_core/devices/${device.id}/scopes`, { scopes: next }), "Permisos actualizados.");
      renderSecurity();
    };
  }
}
async function pairDevice() {
  const started = await act(() => api.post("/security_core/pairing/start", {}));
  if (!started) return;
  let left = Math.round(started.expires_in_seconds);
  let countdown = null;
  const close = () => { clearInterval(countdown); closeModal(); renderSecurity(); };
  modal({
    title: "Emparejar un teléfono",
    html: `<p>Abre NEXUS en el teléfono, pulsa «Escanear QR» y apunta a este código.</p>
      <div class="qr">${started.qr_svg}</div>
      <p class="dim small">Un solo uso. Caduca en <b class="num" id="pair-left">${left}</b> s. Permisos que recibirá: ${esc(started.scopes.join(", "))}.</p>
      ${started.remote_enabled ? "" : '<p class="note warn">El agente está en modo local: el teléfono no podrá conectar.</p>'}`,
    buttons: [{ label: "Cerrar", onClick: close }],
  });
  countdown = setInterval(() => {
    left -= 1;
    const el = $("#pair-left");
    if (el) el.textContent = String(left);
    if (left <= 0) close();
  }, 1000);
}

const RENDER = {
  community: () => NXCommunity.render(),
  dashboard: renderDashboard, games: renderGames, graphics: renderGraphics, display: renderDisplay,
  pc: () => renderPc(), gamepad: renderGamepad, security: renderSecurity,
  streaming: renderStreaming, remote: renderRemote,
  brain: renderBrain,
};

// ------------------------------------------------------------------ arranque
// ---- Versión nueva (como mucho una consulta al día) y contador de uso anónimo (solo con permiso)
// ---- Versión nueva: aviso propio de NEXUS con sus notas (en el idioma de la ventana). «Actualizar ahora»
// descarga el instalador, comprueba su huella SHA-256 y lo abre; «Más tarde» (un día) y «Saltar esta versión».
function notesHtml(text) {
  const lines = String(text || "").split("\n").map((line) => line.trim()).filter(Boolean);
  if (!lines.length) return '<p class="dim">Esta versión no trae notas.</p>';
  let html = "", inList = false;
  for (const line of lines) {
    const item = /^[-*•]\s+/.test(line), heading = /^#{1,6}\s/.test(line);
    if (item && !inList) { html += '<ul class="notes-list">'; inList = true; }
    if (!item && inList) { html += "</ul>"; inList = false; }
    const text = esc(line.replace(/^[-*•]\s+/, "").replace(/^#{1,6}\s*/, "")).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>")
      .replace(NOTES_REPO_TEXT, '$1<a href="#" class="notes-link">$2</a>');
    html += item ? `<li>${text}</li>` : heading ? `<div class="subhead">${text}</div>` : `<p>${text}</p>`;
  }
  return html + (inList ? "</ul>" : "");
}
// La página de la beta en GitHub, cuando sale escrita en las notas («Notas completas en …»), se puede
// pulsar. Solo esa portada, no una dirección más larga; la abre el puente, que es quien sabe la dirección.
const NOTES_REPO_TEXT = /(^|[\s(«“])(github\.com\/Haitianleo\/nexus-beta)(?![\w\/-])/g;
document.addEventListener("click", (event) => {
  const link = event.target instanceof Element ? event.target.closest("a.notes-link") : null;
  if (!link) return;
  event.preventDefault();
  window.pywebview.api.open_full_notes().catch(() => { /* sin navegador: se queda el texto */ });
});
async function openReleasePage() {
  if (!(await window.pywebview.api.open_update())) toast("No se pudo abrir el navegador.", true);
}
let updateForced = false;   // al abrir la ventana se consulta siempre; después, cada 30 minutos como mucho
async function showUpdate(open = false) {
  if (NXNews.active) { return; }
  let info;
  const force = !updateForced;
  updateForced = true;
  try { info = await window.pywebview.api.update_info(force); } catch { return; }
  if (pendingUpdate && info?.available && info.latest === pendingUpdate) return;
  pendingUpdate = null;
  let el = $("#update-banner");
  if (!info || !info.available) { if (el) el.remove(); return; }
  if (!el) { el = document.createElement("div"); el.id = "update-banner"; el.className = "update-banner"; $("#view").before(el); }
  el.innerHTML = `<span>Hay una versión nueva de NEXUS: <b>${esc(info.latest)}</b></span><span class="dim small">Tienes la ${esc(info.current)}.</span><span style="flex:1"></span><button class="btn primary" id="update-open">Ver novedades y actualizar</button>`;
  $("#update-open").onclick = () => updateDialog(info);
  // Se ofrece sola una vez por sesión, salvo «Más tarde» (un día) y si hay otra ventana abierta.
  if (open || (!info.later && !state.updateAsked && $("#modal").classList.contains("hidden"))) {
    state.updateAsked = true;
    if (!open && await gameActivity() === true) return;
    if ($("#modal").classList.contains("hidden")) updateDialog(info);
  }
}
async function gameActivity() {
  try {
    const active = await api.get("/game_center/active");
    return Array.isArray(active.games) ? active.games.length > 0 : null;
  } catch { return null; }
}

// El aplazamiento sólo vive en esta ventana y sólo sirve para la versión elegida.
let pendingUpdate = null;
function deferUpdate(info) {
  closeModal();
  pendingUpdate = info.latest;
  const banner = $("#update-banner");
  if (!banner) { pendingUpdate = null; return; }
  banner.innerHTML = '<span>NEXUS se actualizará cuando cierres los juegos. Mantén abierta esta ventana.</span><button class="btn" id="cancel-update">Cancelar</button>';
  $("#cancel-update").onclick = () => { pendingUpdate = null; banner.remove(); showUpdate(); };
}
async function resumeUpdate() {
  const version = pendingUpdate;
  if (!version || state.checkingGames || !$("#modal").classList.contains("hidden")) return;
  state.checkingGames = true;
  try {
    if (await gameActivity() !== false) return;
    const info = await window.pywebview.api.update_info();
    if (version !== pendingUpdate || !$("#modal").classList.contains("hidden")) return;
    pendingUpdate = null;
    $("#update-banner")?.remove();
    if (!info?.available || info.latest !== version || !info.can_install) { showUpdate(); return; }
    updateDialog(info, true);
    await installUpdate();
  } catch { /* Si el agente no responde, se comprueba en el siguiente ciclo. */ }
  finally { state.checkingGames = false; }
}
function updateDialog(info, installing = false) {
  modal({
    title: "Actualizar NEXUS",
    html: `<div class="update-art" aria-hidden="true">
        <svg viewBox="0 0 120 120" fill="none"><defs><linearGradient id="refresh-blue" x1="0" y1="0" x2=".5" y2="1"><stop stop-color="#83eaff"/><stop offset="1" stop-color="#1391f9"/></linearGradient></defs>
          <g stroke="url(#refresh-blue)" stroke-width="11" stroke-linecap="round" stroke-linejoin="round">
          <path d="M14 50A47 47 0 0 1 101 36L104 16M101 36l-20-1"/><path d="M106 70A47 47 0 0 1 19 84L16 104M19 84l20 1"/></g></svg>
      </div>
      <div class="update-versions" data-no-i18n>${esc(info.current)} <span>→</span> <b>${esc(info.latest)}</b></div>
      <p>Se conservarán tus perfiles y tus copias de seguridad.</p>
      <details class="update-notes"><summary>Ver novedades</summary><div class="notes-box">${notesHtml(info.notes)}</div></details>
      ${info.can_install ? '<p class="dim small">NEXUS verificará la descarga con SHA-256. Windows te pedirá permiso y la aplicación se reiniciará.</p>'
        : '<p class="note warn" style="display:block">Esta versión se descarga desde su página: no tiene publicada la huella con la que NEXUS comprueba la descarga.</p>'}
      <div id="update-progress" role="status"></div>`,
    buttons: [
      { label: "Saltar esta versión", kind: "skip-version", onClick: async () => { await window.pywebview.api.update_skip(info.latest); closeModal(); toast("No volverás a ver el aviso de esta versión."); showUpdate(); } },
      { label: "Más tarde", onClick: async () => { await window.pywebview.api.update_later(info.latest); closeModal(); } },
      info.can_install
        ? { label: "Actualizar ahora", kind: "primary", onClick: () => installUpdate() }
        : { label: "Abrir la página de descarga", kind: "primary", onClick: () => { closeModal(); openReleasePage(); } },
    ],
  });
  if (installing || !info.can_install) return;
  const button = $("#modal-buttons .primary");
  button.disabled = true;
  gameActivity().then((playing) => {
    if (!button.isConnected || $("#modal").classList.contains("hidden")) return;
    if (playing) {
      const afterGame = document.createElement("button");
      afterGame.classList.add("btn", "defer-update");
      afterGame.textContent = "Al cerrar el juego";
      afterGame.onclick = () => deferUpdate(info);
      button.parentElement.prepend(afterGame, button);
    }
    button.disabled = false;
  });
}
async function installUpdate() {
  for (const button of document.querySelectorAll("#modal-buttons button")) button.disabled = true;
  const box = $("#update-progress");
  const draw = (p) => {
    if (!box) return;
    const pct = p.total ? Math.min(100, Math.round(100 * p.received / p.total)) : null;
    const mb = (n) => (n / 1048576).toFixed(1).replace(".", ",");
    const label = { downloading: pct === null ? `Descargando… ${mb(p.received || 0)} MB` : `Descargando… ${pct} % (${mb(p.received)} de ${mb(p.total)} MB)`,
      verifying: "Comprobando la huella SHA-256…", installing: "Abriendo el instalador. Acepta el aviso de Windows (Control de cuentas).",
      done: "Instalando la versión nueva. NEXUS se cerrará y volverá a abrirse sola." }[p.state] || "";
    box.innerHTML = p.state === "error" ? `<div class="note warn" style="display:block">${esc(p.error || "No se pudo actualizar.")}</div>`
      : `<div class="progress"><div style="width:${p.state === "downloading" ? (pct ?? 8) : 100}%"></div></div><div class="dim small">${esc(label)}</div>`;
  };
  let p;
  try { p = await window.pywebview.api.update_install(); } catch (error) { p = { state: "error", error: error.message }; }
  draw(p);
  while (["downloading", "verifying", "installing"].includes(p.state)) {
    await new Promise((resolve) => setTimeout(resolve, 400));
    try { p = await window.pywebview.api.update_progress(); } catch (error) { p = { state: "error", error: error.message }; }
    draw(p);
  }
  if (p.state === "error") {
    $("#modal-buttons").innerHTML = "";
    for (const [label, kind, fn] of [["Cerrar", "", closeModal], ["Abrir la página de descarga", "primary", () => { closeModal(); openReleasePage(); }]]) {
      const button = document.createElement("button");
      button.className = "btn " + kind; button.textContent = label; button.onclick = fn;
      $("#modal-buttons").appendChild(button);
    }
  }
}
// «Novedades»: la primera vez que se abre una versión nueva.
async function showWhatsNew() {
  let news;
  try { news = await window.pywebview.api.whats_new(); } catch { return false; }
  if (!news) return false;
  const star = await starDue();
  modal({
    title: `Novedades de NEXUS ${news.version}`,
    html: `<div class="notes-box">${notesHtml(news.notes)}</div>
      ${state.support ? '<p class="dim small kofi-line">NEXUS es gratis y lo hace una sola persona. <a href="#" id="news-support">Apóyalo en Ko-fi.</a></p>' : ""}
      ${star ? '<p class="dim small star-line">¿Te gusta NEXUS? Dale una ⭐ en GitHub: ayuda a que más gente lo encuentre.</p>' : ""}`,
    // «Dar una ⭐» va con los demás botones, como en «¡Bien jugado!»: en la frase no cabía en español.
    buttons: [...(star ? [{ label: "Dar una ⭐", onClick: () => openStar() }] : []),
      { label: "Entendido", kind: "primary", onClick: closeModal }],
  });
  if ($("#news-support")) $("#news-support").onclick = (event) => { event.preventDefault(); openSupport(); };
  return true;
}
// Pregunta de opinión de esta versión: una sola vez por instalación, después de la primera partida medida
// (nunca al abrir la app; lo decide el puente). Se puede cerrar sin responder y no vuelve a salir.
async function askVersionPoll() {
  if (NXNews.active) { return; }
  if (pendingUpdate || !$("#modal").classList.contains("hidden")) return;
  let poll = null;
  try { poll = await window.pywebview.api.version_poll_due(); } catch { return; }
  if (!poll || pendingUpdate || !$("#modal").classList.contains("hidden")) return;
  modal({
    title: "¿Esta versión te funciona mejor que la anterior?",
    html: `<div class="chips" id="poll-answers" style="justify-content:center;margin:6px 0 14px">
        <button class="chip" data-answer="better">Mejor</button><button class="chip" data-answer="same">Igual</button><button class="chip" data-answer="worse">Peor</button></div>
      <p class="dim small" id="poll-thanks" style="text-align:center;min-height:18px"></p>
      <p class="dim small">Tu respuesta solo se cuenta como un número anónimo, y solo si tienes encendidas las estadísticas. Lo que escribas en «Contar qué falló o qué te gustó» no sale de tu PC hasta que envíes tú el formulario.</p>`,
    buttons: [
      { label: "Cerrar", onClick: async () => { closeModal(); try { await window.pywebview.api.version_poll_close(); } catch { /* ya no sale */ } } },
      { label: "Contar qué falló o qué te gustó", kind: "primary", onClick: async () => {
        let prefill = "";
        try { await window.pywebview.api.version_poll_close(); prefill = await window.pywebview.api.version_feedback_prefill(); } catch { /* sin texto previo */ }
        closeModal();
        openFeedback(prefill);
      } },
    ],
  });
  for (const button of document.querySelectorAll("#poll-answers button")) button.onclick = async () => {
    for (const other of document.querySelectorAll("#poll-answers button")) { other.classList.toggle("active", other === button); other.disabled = true; }
    try { await window.pywebview.api.version_poll_answer(button.dataset.answer); } catch { /* no se pudo apuntar */ }
    $("#poll-thanks").textContent = "¡Gracias! Apuntado.";
  };
}
async function askUsage() {
  if (NXNews.active) { setTimeout(askUsage, 15000); return; }
  let status;
  try { status = await window.pywebview.api.usage_status(); } catch { return; }
  if (!status || status.asked || !$("#modal").classList.contains("hidden")) return;
  const yes = await confirmDialog("NEXUS cuenta su uso de forma anónima",
    "NEXUS envía un ID aleatorio, la versión y la edición. Cada 5 minutos comunica actividad, búsquedas de versiones, apoyos, estrellas y votos. No envía tus juegos ni datos del PC.",
    "Compartir estadísticas", "primary", "No compartir");
  try { await window.pywebview.api.set_usage(yes); toast(yes ? "Gracias: NEXUS contará este PC de forma anónima." : "Las estadísticas de uso están desactivadas."); } catch { /* se volverá a avisar */ }
  if (yes) window.pywebview.api.usage_ping().catch(() => {});      // cuenta desde ya, sin esperar 5 minutos
}

// Botones de los avisos de Windows (nexus-ai://…): los manda __main__ con evaluate_js cuando la persona
// pulsa «Actualizar ahora», «Optimizar»… Esperan a que la interfaz esté lista.
let markReady;
const appReady = new Promise((resolve) => { markReady = resolve; });
window.NexusAction = async (kind, arg) => {
  await appReady;
  if (kind === "update-now") {
    let info = null;
    try { info = await window.pywebview.api.update_info(); } catch { /* sin puente */ }
    if (!info || !info.available) { toast("NEXUS ya está al día."); return; }
    state.updateAsked = true;
    pendingUpdate = null;
    await showUpdate();                       // la barra de arriba, por si cierra la ventana
    const now = info.can_install && await gameActivity() !== true;
    updateDialog(info, now);
    if (now) installUpdate();
  } else if (kind === "dashboard") {
    setView("dashboard");
  } else if (kind === "game") {
    let games = [];
    try { games = await api.get("/game_center/games"); } catch { /* el agente no responde */ }
    const game = games.find((g) => g.id === arg);
    if (!game) { setView("games"); return; }
    state.loop = null;
    state.view = "games";
    buildNav();
    renderGame(game);
  }
};

// La insignia naranja distingue la edición Dev sin cambiar la paleta de la biblioteca.
function devLook() {
  document.body.classList.add("dev");
  document.title = "NEXUS Dev";
  const name = $(".brand-name");
  if (name && !$(".dev-badge")) name.insertAdjacentHTML("afterend", '<span class="dev-badge" data-no-i18n>DEV</span>');
}

(async function start() {
  await bridgeReady();
  try { state.appVersion = await window.pywebview.api.version(); $("#agent-version").textContent = "versión " + state.appVersion; } catch { /* sin versión */ }
  try { state.edition = (await window.pywebview.api.edition()).edition; } catch { state.edition = "beta"; }
  if (state.edition === "dev") devLook();
  try { state.support = await window.pywebview.api.support_available(); if (state.support) buildNav(); } catch { /* sin botón de apoyo */ }
  let online = await refreshAgent();
  setView("dashboard");
  markReady();
  window.addEventListener("focus", () => state.refreshFeatured?.());
  // Tras «Novedades» no se abre encima el aviso grande de otra versión; el pequeño de arriba sí sale.
  if (state.appVersion !== "0.60.0" && await showWhatsNew()) state.updateAsked = true;
  showUpdate();
  setInterval(() => showUpdate(), 30 * 60 * 1000);
  setTimeout(askUsage, 4000);
  NXNews.start();
  setInterval(async () => {
    askVersionPoll();                               // solo sale tras una partida medida y con la ventana ya a la vista
    resumeUpdate();
    const wasOnline = online;
    online = await refreshAgent();
    if (online && !wasOnline && state.view!=="community") setView(state.view);  // el agente volvió: se recarga la vista
    else {
      buildNav();
      if (online) state.refreshFeatured?.();
    }
  }, 5000);
})();
