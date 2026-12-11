/* Katphi Translator - script de contenido.
 *
 * Se ejecuta en el ApplicationWorld (mundo aislado): la página no ve ni puede
 * tocar este objeto. Python lo maneja con runJavaScript:
 *   __katphiTr.info()            -> idioma declarado y muestra de texto
 *   __katphiTr.start()           -> empieza a recoger bloques (y vigila el DOM)
 *   __katphiTr.pull(chars, n)    -> siguiente lote [{id, text, html}] (lo visible primero)
 *   __katphiTr.apply(results)    -> coloca las traducciones [{id, out}]
 *   __katphiTr.restore()         -> vuelve al texto original sin recargar
 *
 * Como en Firefox, cada bloque se traduce con su HTML interno para que el
 * motor conserve negritas, enlaces, etc. Los elementos originales se
 * reutilizan (no se recrean), así que sus eventos y estilos siguen vivos.
 */
(() => {
  if (window.__katphiTr) return;

  const EXCLUDED = "script,style,noscript,template,code,pre,textarea,kbd,samp,var,svg,math," +
    "select,option,input,iframe,object,embed,canvas,video,audio," +
    "[translate='no'],.notranslate,[contenteditable=''],[contenteditable='true']";
  const VOID = new Set(["area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "source", "track", "wbr"]);
  const ATTRS = ["title", "alt", "placeholder", "aria-label"];
  const MAX_BLOCK_CHARS = 6000;

  let active = false;
  let seq = 0;
  const items = new Map();       // id -> item
  const queue = [];              // ids pendientes en orden del documento
  const visible = new Set();     // ids pendientes que están en pantalla
  const seenBlocks = new WeakSet();
  const seenAttr = new WeakMap(); // el -> Set(attr)
  // Para restaurar: elemento -> hijos originales; nodo de texto -> texto original
  const childSnap = new Map();
  const textSnap = new Map();
  const attrSnap = [];           // [el, attr, valor]
  let titleSnap = null;
  let dirtyRoots = new Set();
  let observer = null, io = null;
  let stats = { total: 0, done: 0, failed: 0 };

  const esc = s => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  const inlineCache = new WeakMap();

  function isInline(el) {
    let v = inlineCache.get(el);
    if (v === undefined) {
      const d = getComputedStyle(el).display;
      v = d === "inline" || d === "contents" || d === "inline-block" && !el.querySelector("div,p,li,ul,ol,table,h1,h2,h3,h4,h5,h6");
      inlineCache.set(el, v);
    }
    return v;
  }

  function excluded(el) {
    return !el || !!el.closest(EXCLUDED);
  }

  function blockOf(el) {
    while (el && el !== document.body && el !== document.documentElement && isInline(el)) {
      el = el.parentElement;
    }
    return el;
  }

  // Un hijo es "opaco" si no se traduce dentro de este bloque: excluidos,
  // elementos vacíos (img, br...) y bloques anidados (se traducen aparte).
  // Los elementos sin letras ([7], 2024, iconos) también: no hay nada que
  // traducir y el motor a veces descoloca sus corchetes.
  function opaque(el) {
    return VOID.has(el.localName) || el.matches(EXCLUDED) || !isInline(el) ||
      !/\p{L}/u.test(el.textContent || "");
  }

  const elIds = new WeakMap();   // elemento -> ids pendientes (para el IntersectionObserver)
  const pendingSet = new Set();
  const ours = new WeakSet();    // nodos de texto escritos por el traductor

  function addItem(item) {
    const id = ++seq;
    item.id = id;
    items.set(id, item);
    queue.push(id);
    pendingSet.add(id);
    stats.total++;
    if (item.el) {
      let s = elIds.get(item.el);
      if (!s) { s = new Set(); elIds.set(item.el, s); }
      s.add(id);
      if (io) io.observe(item.el);
    }
    return id;
  }

  function serialize(node, map) {
    let s = "";
    for (const c of node.childNodes) {
      if (c.nodeType === 3) {
        s += esc(c.data);
      } else if (c.nodeType === 1) {
        const prev = c.previousSibling, next = c.nextSibling;
        const k = map.push({
          el: c, parent: node,
          before: !!(prev && prev.nodeType === 3 && /\s$/.test(prev.data)),
          after: !!(next && next.nodeType === 3 && /^\s/.test(next.data)),
        }) - 1;
        const tag = /^[a-z][a-z0-9]*$/.test(c.localName) ? c.localName : "span";
        if (VOID.has(tag)) s += `<${tag} data-k="${k}">`;
        else if (opaque(c)) {
          // El texto va como contexto para que el motor coloque bien la etiqueta
          // y los espacios; al reconstruir se reutiliza el elemento original intacto.
          const inner = isInline(c) ? (c.textContent || "").slice(0, 200) : "";
          s += `<${tag} data-k="${k}">${esc(inner)}</${tag}>`;
        }
        else s += `<${tag} data-k="${k}">${serialize(c, map)}</${tag}>`;
      }
    }
    return s;
  }

  function queueBlock(block) {
    if (seenBlocks.has(block)) return;
    seenBlocks.add(block);
    const hasElement = Array.from(block.childNodes).some(c => c.nodeType === 1);
    const texts = Array.from(block.childNodes).filter(c => c.nodeType === 3);
    if (!hasElement && texts.length === 1) {
      const t = texts[0];
      if (/\S/.test(t.data) && t.data.length <= MAX_BLOCK_CHARS) {
        addItem({ kind: "text", el: block, node: t, text: t.data, html: false });
      }
      return;
    }
    const map = [];
    const html = serialize(block, map);
    if (!/\S/.test(block.textContent || "")) return;
    if (html.length > MAX_BLOCK_CHARS) {
      // Bloque enorme: se traducen sus nodos de texto por separado
      for (const t of texts) {
        if (/\S/.test(t.data)) addItem({ kind: "text", el: block, node: t, text: t.data, html: false });
      }
      for (const { el } of map) {
        if (!opaque(el)) queueInlineTexts(el);
      }
      return;
    }
    addItem({ kind: "block", el: block, map, text: html, html: true });
  }

  function queueInlineTexts(el) {
    const w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    for (let n = w.nextNode(); n; n = w.nextNode()) {
      if (/\S/.test(n.data) && !excluded(n.parentElement)) {
        addItem({ kind: "text", el: n.parentElement, node: n, text: n.data, html: false });
      }
    }
  }

  function scanAttrs(root) {
    const els = root.nodeType === 1 ? [root, ...root.querySelectorAll("[title],[alt],[placeholder],[aria-label],input[type=submit],input[type=button]")] : [];
    for (const el of els) {
      if (el.closest("[translate='no'],.notranslate,script,style,code,pre")) continue;
      const names = ATTRS.filter(a => el.hasAttribute(a));
      if (el.localName === "input" && /^(submit|button)$/i.test(el.type) && el.hasAttribute("value")) names.push("value");
      let done = seenAttr.get(el);
      for (const a of names) {
        const v = el.getAttribute(a);
        if (!v || !/\p{L}/u.test(v) || (done && done.has(a))) continue;
        if (!done) { done = new Set(); seenAttr.set(el, done); }
        done.add(a);
        addItem({ kind: "attr", el, attr: a, text: v, html: false });
      }
    }
  }

  function scan(root) {
    if (!root || !document.body) return;
    if (root.nodeType === 3) root = root.parentElement;
    if (!root || root.nodeType !== 1 || !document.body.contains(root) && root !== document.body) return;
    if (excluded(root)) return;
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
      acceptNode(n) {
        if (!/\p{L}/u.test(n.data)) return NodeFilter.FILTER_REJECT;
        return excluded(n.parentElement) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT;
      },
    });
    for (let n = w.nextNode(); n; n = w.nextNode()) {
      const b = blockOf(n.parentElement);
      if (b && b !== document.documentElement) queueBlock(b);
    }
    scanAttrs(root);
  }

  // ---------------------------------------------------------------------
  // Aplicar traducciones
  // ---------------------------------------------------------------------

  function rebuild(target, src, map, used) {
    if (!childSnap.has(target)) childSnap.set(target, Array.from(target.childNodes));
    const nodes = [];
    for (const c of src.childNodes) {
      if (c.nodeType === 3) {
        const t = document.createTextNode(c.data);
        ours.add(t);
        nodes.push(t);
      } else if (c.nodeType === 1) {
        const k = c.getAttribute("data-k");
        const entry = k !== null ? map[+k] : null;
        if (entry && !used.has(entry.el)) {
          used.add(entry.el);
          if (!opaque(entry.el)) rebuild(entry.el, c, map, used);
          nodes.push(entry.el);
        } else if (c.textContent) {
          nodes.push(document.createTextNode(c.textContent));
        }
      }
    }
    target.replaceChildren(...nodes);
  }

  // El motor a veces se come el espacio junto a una etiqueta («como <code>x</code>No…»):
  // se repone si el original lo tenía.
  function fixSpaces(entry) {
    const el = entry.el;
    const prev = el.previousSibling, next = el.nextSibling;
    if (next && next.nodeType === 3 && ours.has(next)) {
      if (entry.after && /^[^\s.,;:!?)\]}»”'"]/.test(next.data)) next.data = " " + next.data;
    }
    if (prev && prev.nodeType === 3 && ours.has(prev)) {
      if (entry.before && /[^\s(\[{«“'"]$/.test(prev.data)) prev.data += " ";
      else if (/\s{2,}$/.test(prev.data)) prev.data = prev.data.replace(/\s{2,}$/, " ");
    }
  }

  function applyBlock(item, out) {
    const tpl = document.createElement("template");
    tpl.innerHTML = out; // contenido inerte: no ejecuta scripts ni carga nada
    const used = new Set();
    rebuild(item.el, tpl.content, item.map, used);
    for (const entry of item.map) if (used.has(entry.el)) fixSpaces(entry);
    // Imágenes, saltos de línea o bloques anidados que el motor haya perdido
    // vuelven a su sitio original para no borrar contenido.
    for (const { el, parent } of item.map) {
      if (!used.has(el) && opaque(el) && !el.isConnected && parent.isConnected) parent.appendChild(el);
    }
  }

  function applyOne(item, out) {
    if (item.kind === "text") {
      if (!item.node.isConnected || item.node.data !== item.text) return false;
      if (!textSnap.has(item.node)) textSnap.set(item.node, item.node.data);
      item.node.data = out;
      ours.add(item.node);
    } else if (item.kind === "attr") {
      if (item.el.getAttribute(item.attr) !== item.text) return false;
      attrSnap.push([item.el, item.attr, item.text]);
      item.el.setAttribute(item.attr, out);
    } else if (item.kind === "title") {
      if (document.title !== item.text) return false;
      if (titleSnap === null) titleSnap = item.text;
      document.title = out;
    } else {
      if (!item.el.isConnected) return false;
      applyBlock(item, out);
    }
    return true;
  }

  // ---------------------------------------------------------------------
  // Vigilancia del DOM (contenido que llega después, scroll)
  // ---------------------------------------------------------------------

  function onMutations(records) {
    for (const r of records) {
      if (r.type === "childList") {
        for (const n of r.addedNodes) {
          if (n.nodeType === 1 || n.nodeType === 3) dirtyRoots.add(n);
        }
      } else if (r.type === "characterData") {
        const n = r.target;
        if (ours.has(n)) {
          // La web ha cambiado un texto ya traducido: se traduce solo ese texto
          ours.delete(n);
          if (/\p{L}/u.test(n.data) && !excluded(n.parentElement)) {
            addItem({ kind: "text", el: n.parentElement, node: n, text: n.data, html: false });
          }
        } else if (n.parentElement) {
          dirtyRoots.add(n.parentElement);
        }
      }
    }
  }

  function flushDirty() {
    if (!dirtyRoots.size) return;
    const roots = Array.from(dirtyRoots);
    dirtyRoots = new Set();
    for (const r of roots) {
      if (r.isConnected) scan(r);
    }
  }

  function watch() {
    observer = new MutationObserver(onMutations);
    observer.observe(document.documentElement, { childList: true, subtree: true, characterData: true });
    // Lo que está en pantalla (o a una pantalla de distancia) pasa delante
    io = new IntersectionObserver(entries => {
      for (const e of entries) {
        if (!e.isIntersecting) continue;
        io.unobserve(e.target);
        const ids = elIds.get(e.target);
        if (ids) for (const id of ids) if (pendingSet.has(id)) visible.add(id);
      }
    }, { rootMargin: "100% 0px" });
  }

  // ---------------------------------------------------------------------
  // API para Python
  // ---------------------------------------------------------------------

  function sampleText(max) {
    const out = [];
    let len = 0;
    const root = document.body || document.documentElement;
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
      acceptNode(n) {
        if (!/\p{L}{2}/u.test(n.data)) return NodeFilter.FILTER_REJECT;
        return excluded(n.parentElement) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT;
      },
    });
    for (let n = w.nextNode(); n && len < max; n = w.nextNode()) {
      const t = n.data.trim();
      out.push(t);
      len += t.length + 1;
    }
    return out.join("\n").slice(0, max);
  }

  window.__katphiTr = {
    info() {
      const html = document.documentElement;
      return {
        lang: (html.getAttribute("lang") || html.getAttribute("xml:lang") || "").trim(),
        contentLang: (document.querySelector("meta[http-equiv='content-language' i]") || {}).content || "",
        sample: sampleText(6000),
        active,
      };
    },
    start() {
      if (active) return this.state();
      active = true;
      if (!observer) watch();
      if (document.title && /\p{L}/u.test(document.title)) addItem({ kind: "title", el: null, text: document.title, html: false });
      scan(document.body);
      return this.state();
    },
    pull(maxChars, maxItems) {
      if (!active) return [];
      flushDirty();
      const batch = [];
      let chars = 0;
      const take = id => {
        const it = items.get(id);
        pendingSet.delete(id);
        visible.delete(id);
        if (!it) return;
        batch.push({ id, text: it.text, html: it.html });
        chars += it.text.length;
      };
      // Primero lo que está en pantalla (o cerca), luego el resto en orden
      for (const id of Array.from(visible)) {
        if (batch.length >= maxItems || chars >= maxChars) break;
        take(id);
      }
      while (queue.length && batch.length < maxItems && chars < maxChars) {
        const id = queue.shift();
        if (pendingSet.has(id)) take(id);
      }
      return batch;
    },
    apply(results) {
      if (!active) return this.state();
      for (const { id, out } of results) {
        const it = items.get(id);
        if (!it) continue;
        items.delete(id);
        let ok = false;
        if (typeof out === "string") {
          try { ok = applyOne(it, out); } catch (e) { ok = false; }
        }
        ok ? stats.done++ : stats.failed++;
      }
      // Los cambios propios no deben volver a la cola
      if (observer) observer.takeRecords();
      return this.state();
    },
    restore() {
      active = false;
      if (observer) { observer.disconnect(); observer = null; }
      if (io) { io.disconnect(); io = null; }
      for (const [el, kids] of childSnap) el.replaceChildren(...kids);
      for (const [node, text] of textSnap) node.data = text;
      for (let i = attrSnap.length - 1; i >= 0; i--) {
        const [el, a, v] = attrSnap[i];
        el.setAttribute(a, v);
      }
      if (titleSnap !== null) document.title = titleSnap;
      delete window.__katphiTr;
      return true;
    },
    state() {
      return { active, pending: pendingSet.size + dirtyRoots.size, ...stats };
    },
    selection() {
      const s = window.getSelection();
      return s ? s.toString() : "";
    },
  };
})();
