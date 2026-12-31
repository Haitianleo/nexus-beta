"use strict";
/* Idiomas de NEXUS Desktop.

   La interfaz (app.js) está escrita en español. Con otro idioma elegido, este archivo
   traduce lo que se pinta en pantalla usando el catálogo de ese idioma
   (nexus_agent/i18n/locales/<código>.json, que entrega el puente). En español no hace
   nada. Los identificadores de la API (DETECTADO, SE_APLICARA…) no cambian: solo se
   traducen aquí, al mostrarlos.

   El traductor es el mismo que usa el agente (nexus_agent/i18n): frase exacta, frase
   con valores dentro, o mensaje hecho de varias frases. */
(function () {
  const LETTERS = /[A-Za-zÁÉÍÓÚÑÜáéíóúñü]{2}/;
  const BREAK = /(\n+|(?:\s+|^)[·•→—✓]\s+|(?<=[.!?…:;»)])\s+|,\s+|\s+\/\s+|\s{2,})/;
  const SENTENCE_END = /[.!?…]\s/;
  const WRAPPED = /^(.*\S)(\s+\()([^()]+)(\))$/s;      // «texto (aclaración)»
  const OPEN = "(«¿¡", CLOSE = ".:;,!?…)»";
  const MAX_PIECES = 60, MAX_SPAN = 16, MAX_DEPTH = 4;
  const bareOf = (core) => {
    let start = 0, end = core.length;
    while (start < end && OPEN.includes(core[start])) start += 1;
    while (end > start && CLOSE.includes(core[end - 1])) end -= 1;
    return [start, end];
  };
  const ATTRIBUTES = ["title", "placeholder", "aria-label"];
  const SKIP = new Set(["SCRIPT", "STYLE"]);
  const norm = (text) => text.replace(/\s+/g, " ").trim();

  function makeTranslator(catalog) {
    const exact = catalog.exact || {}, labels = catalog.labels || {};
    const templates = (catalog.templates || []).map(([anchor, pattern, value]) => [anchor, new RegExp("^(?:" + pattern + ")$", "s"), value]);
    const cache = new Map();

    function whole(core, withLabels, depth, strict = true) {
      const flat = norm(core);
      if (Object.prototype.hasOwnProperty.call(exact, flat)) return exact[flat];
      if (withLabels && Object.prototype.hasOwnProperty.call(labels, core)) return labels[core];
      const [from, to] = bareOf(core), bare = core.slice(from, to);
      if (bare && bare !== core) {
        let inner = Object.prototype.hasOwnProperty.call(exact, norm(bare)) ? exact[norm(bare)] : null;
        if (inner === null && withLabels && Object.prototype.hasOwnProperty.call(labels, bare)) inner = labels[bare];
        if (inner !== null) return core.slice(0, from) + inner + core.slice(to);
      }
      if (depth >= MAX_DEPTH) return null;
      for (const [anchor, regex, value] of templates) {
        if (!flat.includes(anchor)) continue;
        const match = regex.exec(core);
        if (match) {
          if (strict && match.slice(1).some((group) => SENTENCE_END.test(group))) continue;
          return value.replace(/\{(\d+)\}/g, (slot, index) => (Number(index) + 1 < match.length ? any(match[Number(index) + 1], true, depth + 1) : slot));
        }
      }
      return null;
    }
    function pieces(core, depth) {
      const tokens = core.split(BREAK), parts = [], seps = [];
      tokens.forEach((token, index) => (index % 2 ? seps : parts).push(token));
      const count = parts.length;
      if (count < 2 || depth >= MAX_DEPTH) return null;
      const span = count <= MAX_PIECES ? MAX_SPAN : 1;
      const best = new Array(count + 1).fill(null).map(() => [0, ""]);
      for (let start = count - 1; start >= 0; start -= 1) {
        const tail = start < count - 1 ? seps[start] : "";
        let choice = [best[start + 1][0], parts[start] + tail + best[start + 1][1]];
        for (let end = start + 1; end <= Math.min(count, start + span); end += 1) {
          if (end - start === count) continue;
          let chunk = "";
          for (let i = start; i < end; i += 1) chunk += parts[i] + (i < end - 1 ? seps[i] : "");
          if (!LETTERS.test(chunk)) continue;
          const done = whole(chunk, true, depth + 1);
          if (done === null) continue;
          const gap = end < count ? seps[end - 1] : "";
          const total = chunk.length + best[end][0];
          if (total > choice[0]) choice = [total, done + gap + best[end][1]];
        }
        best[start] = choice;
      }
      return best[0][0] ? best[0][1] : null;
    }
    function wrapped(core, depth) {
      const match = WRAPPED.exec(core);
      if (!match || depth >= MAX_DEPTH) return null;
      const [, outer, gap, inner, close] = match;
      const newOuter = any(outer, true, depth + 1), newInner = any(inner, true, depth + 1);
      if (newOuter === outer && newInner === inner) return null;
      return newOuter + gap + newInner + close;
    }
    function any(text, withLabels, depth) {
      const core = text.trim();
      if (!core || !LETTERS.test(core)) return text;
      let done = whole(core, withLabels, depth);
      if (done === null) done = pieces(core, depth);
      if (done === null) done = whole(core, withLabels, depth, false);
      if (done === null) done = wrapped(core, depth);
      if (done === null) return text;
      const start = text.indexOf(core);
      return text.slice(0, start) + done + text.slice(start + core.length);
    }
    return function translate(text, withLabels = true) {
      if (typeof text !== "string" || !LETTERS.test(text)) return text;
      const key = (withLabels ? "1" : "0") + text;
      let hit = cache.get(key);
      if (hit === undefined) {
        hit = any(text, withLabels, 0);
        if (cache.size > 6000) cache.clear();
        cache.set(key, hit);
      }
      return hit;
    };
  }

  // ---- en pantalla
  let translate = null, observer = null;

  function skipped(node) {
    for (let el = node.nodeType === 1 ? node : node.parentNode; el && el.nodeType === 1; el = el.parentNode) {
      if (SKIP.has(el.nodeName.toUpperCase()) || el.hasAttribute("data-no-i18n")) return true;
    }
    return false;
  }
  function textNode(node) {
    if (node.parentNode && node.parentNode.nodeName === "TEXTAREA") return;     // lo que escribe la persona
    const before = node.nodeValue, after = translate(before);
    if (after !== before) node.nodeValue = after;
  }
  function attributes(el) {
    for (const name of ATTRIBUTES) {
      const before = el.getAttribute(name);
      if (before) { const after = translate(before); if (after !== before) el.setAttribute(name, after); }
    }
  }
  function sweep(root) {
    if (root.nodeType === 3) { if (!skipped(root)) textNode(root); return; }
    if (root.nodeType !== 1 || skipped(root)) return;
    attributes(root);
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, {
      acceptNode: (node) => (node.nodeType === 1 && (SKIP.has(node.nodeName.toUpperCase()) || node.hasAttribute("data-no-i18n")) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT),
    });
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      if (node.nodeType === 3) textNode(node); else attributes(node);
    }
  }
  function watch() {
    if (observer) observer.disconnect();
    observer = new MutationObserver((records) => {
      for (const record of records) {
        if (record.type === "characterData") { if (!skipped(record.target)) textNode(record.target); }
        else if (record.type === "attributes") { if (!skipped(record.target)) attributes(record.target); }
        else for (const node of record.addedNodes) sweep(node);
      }
    });
    observer.observe(document.documentElement, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ATTRIBUTES });
    sweep(document.documentElement);
  }

  // ---- idioma elegido
  const store = {
    get(key) { try { return localStorage.getItem(key); } catch (error) { return null; } },
    set(key, value) { try { localStorage.setItem(key, value); } catch (error) { /* sin almacenamiento: se pregunta al puente cada vez */ } },
  };
  function use(info) {
    const language = info.language || "es";
    window.NEXUS_LANG = language;
    document.documentElement.lang = language;
    if (info.catalog) { translate = makeTranslator(info.catalog); watch(); }
    drawSwitch(info.languages || {}, language);
  }
  function drawSwitch(languages, current) {
    const box = document.getElementById("lang-switch");
    if (!box) return;
    box.innerHTML = "";
    const codes = Object.keys(languages);
    if (codes.length < 2) return;
    for (const code of codes) {
      const button = document.createElement("button");
      button.textContent = languages[code];
      button.className = code === current ? "on" : "";
      button.onclick = async () => {
        if (code === current) return;
        if (!(await window.pywebview.api.set_language(code))) return;
        store.set("nexus.i18n", "");          // lo guardado ya no vale: se pide al arrancar
        location.reload();
      };
      box.appendChild(button);
    }
  }

  // Para las pruebas (Node): mismo traductor, sin pantalla.
  if (typeof module !== "undefined" && module.exports) { module.exports = { makeTranslator }; return; }

  window.NEXUS_LANG = "es";
  window.nexusTranslate = (text) => (translate ? translate(text) : text);
  // Lo último que se usó se aplica al instante, para no enseñar un idioma y cambiar a otro.
  let cached = null;
  try { cached = JSON.parse(store.get("nexus.i18n") || "null"); } catch (error) { cached = null; }
  if (cached && cached.language) {
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => use(cached), { once: true }); else use(cached);
  }
  // Primer arranque (nada guardado): la pantalla se pinta ya, en español, y se traduce en cuanto el
  // puente dice el idioma. No se oculta nada mientras tanto: así la ventana nunca puede quedarse vacía.
  const ready = () => new Promise((resolve) => {
    if (window.pywebview && window.pywebview.api) return resolve();
    window.addEventListener("pywebviewready", () => resolve(), { once: true });
  });
  ready().then(async () => {
    try {
      const info = await window.pywebview.api.language();
      const changed = !cached || cached.language !== info.language || cached.version !== info.version;
      store.set("nexus.i18n", JSON.stringify(info));
      // Lo pintado ya esta traducido con el catalogo anterior: se recarga, pero una sola vez.
      let reloaded = false;
      try { reloaded = sessionStorage.getItem("nexus.i18n.reloaded") === "1"; sessionStorage.setItem("nexus.i18n.reloaded", "1"); } catch (error) { reloaded = true; }
      if (changed && cached && cached.language && cached.language !== "es" && !reloaded) { location.reload(); return; }
      if (changed || !cached) use(info);
    } catch (error) { /* puente antiguo o sin idiomas: se queda en español */ }
  }).catch(() => {});
})();
