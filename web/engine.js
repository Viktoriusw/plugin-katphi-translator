/* Katphi Translator - página oculta del motor (katphi-app://translator/engine.html).
 *
 * Python le pide operaciones con KT.call({id, op, ...}) y recibe la respuesta
 * por QWebChannel (bridge.onResult). Aquí viven:
 *  - un worker de Bergamot por par de idiomas (se cierra tras un rato sin uso)
 *  - el worker de detección de idioma (CLD2, el mismo que usa Firefox)
 * Ningún texto sale del equipo: los workers solo leen archivos de este origen.
 */
"use strict";

const ENGINE_IDLE_MS = 3 * 60 * 1000;
const CLD_IDLE_MS = 30 * 1000;

let bridge = null;
const early = [];

new QWebChannel(qt.webChannelTransport, ch => {
  bridge = ch.objects.bridge;
  for (const m of early.splice(0)) bridge.onResult(m);
  bridge.onReady();
});

function reply(obj) {
  const s = JSON.stringify(obj);
  if (bridge) bridge.onResult(s); else early.push(s);
}

// ---------------------------------------------------------------------------
// Workers con peticiones numeradas
// ---------------------------------------------------------------------------

class WorkerClient {
  constructor(url, idleMs) {
    this.url = url;
    this.idleMs = idleMs;
    this.worker = null;
    this.pending = new Map();
    this.seq = 0;
    this.timer = null;
  }
  start() {
    if (this.worker) return;
    this.worker = new Worker(this.url);
    this.worker.onmessage = ({ data }) => {
      const p = this.pending.get(data.id);
      if (!p) return;
      this.pending.delete(data.id);
      data.ok ? p.resolve(data.result) : p.reject(new Error(data.error));
      this.touch();
    };
    this.worker.onerror = ev => {
      const err = new Error(ev.message || "Error en el worker");
      for (const p of this.pending.values()) p.reject(err);
      this.pending.clear();
      this.stop();
    };
  }
  send(msg) {
    this.start();
    const id = ++this.seq;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.worker.postMessage({ ...msg, id });
      this.touch();
    });
  }
  touch() {
    clearTimeout(this.timer);
    this.timer = setTimeout(() => {
      if (this.pending.size === 0) this.stop(); else this.touch();
    }, this.idleMs);
  }
  stop() {
    clearTimeout(this.timer);
    if (this.worker) this.worker.terminate();
    this.worker = null;
    if (this.onStop) this.onStop();
  }
}

// --- Detección de idioma (CLD2) -------------------------------------------

class CldClient {
  constructor() { this.worker = null; this.ready = null; this.queue = []; this.timer = null; }
  start() {
    if (this.ready) return this.ready;
    this.ready = new Promise((resolve, reject) => {
      const w = new Worker("vendor/cld-worker.js");
      w.onmessage = ({ data }) => {
        if (data === "ready") { resolve(w); return; }
        const r = this.queue.shift();
        if (r) r.resolve(data);
      };
      w.onerror = ev => {
        const e = new Error(ev.message || "Error en el detector de idioma");
        reject(e);
        for (const r of this.queue.splice(0)) r.reject(e);
        this.stop();
      };
      this.worker = w;
    });
    return this.ready;
  }
  async detect(text, isHTML) {
    const w = await this.start();
    const result = await new Promise((resolve, reject) => {
      this.queue.push({ resolve, reject });
      w.postMessage({ text, isHTML: !!isHTML });
    });
    clearTimeout(this.timer);
    this.timer = setTimeout(() => { if (!this.queue.length) this.stop(); }, CLD_IDLE_MS);
    return result;
  }
  stop() {
    if (this.worker) this.worker.terminate();
    this.worker = null;
    this.ready = null;
  }
}

const cld = new CldClient();

// Firefox da a Bergamot multiplicaciones de matrices nativas (mozIntGemm);
// aquí el motor usa la versión WASM, más lenta, así que se compensa con
// varios workers en paralelo cuando hay cola. Los extra se cierran antes.
const POOL_MAX = Math.max(1, Math.min(4, Math.floor((navigator.hardwareConcurrency || 2) / 2)));
const EXTRA_IDLE_MS = 60 * 1000;

class EnginePool {
  constructor(spec) {
    this.spec = spec;
    this.workers = [];
    this.first = this.spawn(ENGINE_IDLE_MS);
  }
  spawn(idleMs) {
    const client = new WorkerClient("translator.worker.js", idleMs);
    const w = { client, ready: false, busy: 0 };
    client.onStop = () => {
      this.workers = this.workers.filter(x => x !== w);
      if (!this.workers.length) engines.delete(this.spec.key);
    };
    this.workers.push(w);
    const { from, wasm, models } = this.spec;
    w.init = client.send({ type: "init", from, wasm, models })
      .then(() => { w.ready = true; return w; })
      .catch(err => { client.stop(); throw err; });
    return w.init;
  }
  async translate(items) {
    await this.first;
    let ready = this.workers.filter(w => w.ready);
    if (!ready.length) ready = [await this.spawn(ENGINE_IDLE_MS)];
    const best = ready.reduce((a, b) => (b.busy < a.busy ? b : a));
    if (best.busy > 0 && this.workers.length < POOL_MAX) {
      this.spawn(EXTRA_IDLE_MS).catch(() => {});
    }
    best.busy++;
    try {
      return await best.client.send({ type: "translate", items });
    } finally {
      best.busy--;
    }
  }
  stop() {
    for (const w of this.workers.slice()) w.client.stop();
  }
}

const engines = new Map(); // key -> EnginePool

function getEngine(m) {
  let pool = engines.get(m.key);
  if (!pool) {
    pool = new EnginePool(m);
    engines.set(m.key, pool);
    pool.first.catch(() => engines.delete(m.key));
  }
  return pool.first.then(() => pool);
}

async function handle(m) {
  switch (m.op) {
    case "ping":
      return true;
    case "detect":
      return cld.detect(m.text, m.isHTML);
    case "load":
      await getEngine(m);
      return true;
    case "translate": {
      const pool = await getEngine(m);
      return pool.translate(m.items);
    }
    case "unload": {
      for (const [k, pool] of Array.from(engines)) {
        if (!m.key || m.key === k) pool.stop();
      }
      return true;
    }
    default:
      throw new Error("Operación desconocida: " + m.op);
  }
}

window.KT = {
  call(m) {
    handle(m).then(
      result => reply({ id: m.id, ok: true, result }),
      err => reply({ id: m.id, ok: false, error: String((err && err.message) || err) }));
  },
};
