/* Katphi Translator - worker del motor de traducción.
 *
 * Adaptado de translations-engine.worker.js de Firefox (MPL-2.0):
 * https://github.com/mozilla-firefox/firefox/tree/main/toolkit/components/translations
 *
 * Ejecuta Bergamot (Marian NMT compilado a WebAssembly) con uno o dos modelos
 * (dos = traducción pivote a través del inglés). Todo ocurre en este equipo:
 * el worker solo lee archivos de su propio origen (katphi-app://translator/).
 */
"use strict";

importScripts("vendor/fzstd.js", "vendor/bergamot-translator.js");

const MODEL_FILE_ALIGNMENTS = { model: 256, lex: 64, vocab: 64, srcvocab: 64, trgvocab: 64 };
const WHITESPACE_REGEX = /^(\s*)(.*?)(\s*)$/s;
const FULL_WIDTH_PUNCTUATION_REGEX = /([。！？])“/g;
const FULL_WIDTH_LANGS = ["ja", "ko", "zh"];

let bergamot = null;
let models = [];
let service = null;
let sourceLanguage = "";

function cleanText(text) {
  const m = WHITESPACE_REGEX.exec(text);
  let core = m[2].replaceAll("­", "");
  if (FULL_WIDTH_LANGS.includes(sourceLanguage.split("-")[0])) {
    core = core.replaceAll(FULL_WIDTH_PUNCTUATION_REGEX, "$1 “");
  }
  return { before: m[1], after: m[3], core };
}

async function fetchFile(hash) {
  const resp = await fetch("files/" + hash);
  if (!resp.ok) {
    throw new Error("No se pudo leer el archivo del modelo (" + resp.status + ")");
  }
  const raw = new Uint8Array(await resp.arrayBuffer());
  // Los archivos de Remote Settings v2 vienen comprimidos con zstd
  return self.fzstd.decompress(raw);
}

function initWasm(wasmBinary) {
  return new Promise((resolve, reject) => {
    const mod = loadBergamot({
      INITIAL_MEMORY: 41_943_040,
      print: () => {},
      onAbort() { reject(new Error("Error al cargar el módulo WASM de Bergamot")); },
      onRuntimeInitialized: async () => { await Promise.resolve(); resolve(mod); },
      wasmBinary,
    });
  });
}

function textConfig(gemm) {
  const cfg = {
    "beam-size": "1", normalize: "1.0", "word-penalty": "0", "max-length-break": "128",
    "mini-batch-words": "1024", workspace: "128", "max-length-factor": "2.0",
    "skip-cost": "true", "cpu-threads": "0", quiet: "true", "quiet-translation": "true",
    "gemm-precision": gemm, alignment: "soft",
  };
  let out = "\n";
  for (const [k, v] of Object.entries(cfg)) out += `            ${k}: ${v}\n`;
  return out + "            ";
}

async function buildModel(spec) {
  // spec = {from, to, gemm, files: {model: hash, lex: hash, vocab: hash, ...}}
  const mem = {};
  for (const [type, hash] of Object.entries(spec.files)) {
    const align = MODEL_FILE_ALIGNMENTS[type];
    if (!align) throw new Error("Tipo de archivo desconocido: " + type);
    const bytes = await fetchFile(hash);
    const m = new bergamot.AlignedMemory(bytes.byteLength, align);
    m.getByteArrayView().set(bytes);
    mem[type] = m;
  }
  const vocabs = new bergamot.AlignedMemoryList();
  if (mem.vocab) {
    vocabs.push_back(mem.vocab);
  } else if (mem.srcvocab && mem.trgvocab) {
    vocabs.push_back(mem.srcvocab);
    vocabs.push_back(mem.trgvocab);
  } else {
    throw new Error("Falta el vocabulario del modelo");
  }
  return new bergamot.TranslationModel(
    spec.from, spec.to, textConfig(spec.gemm), mem.model, mem.lex ?? null, vocabs, null);
}

function translateOne(text, isHTML) {
  const messages = new bergamot.VectorString();
  const options = new bergamot.VectorResponseOptions();
  try {
    messages.push_back(text);
    options.push_back({ qualityScores: false, alignment: true, html: !!isHTML });
    const responses = models.length === 1
      ? service.translate(models[0], messages, options)
      : service.translateViaPivoting(models[0], models[1], messages, options);
    return responses.get(0).getTranslatedText();
  } finally {
    messages.delete();
    options.delete();
  }
}

function translateBatch(items) {
  // items = [{text, html}] -> [string|null]
  const prepared = items.map(it => ({ ...cleanText(it.text), html: !!it.html }));
  const out = new Array(items.length).fill(null);
  const todo = [];
  prepared.forEach((p, i) => { if (p.core) todo.push(i); else out[i] = items[i].text; });
  if (!todo.length) return out;

  // Un solo paso por Bergamot para todo el lote (más rápido que uno a uno)
  const messages = new bergamot.VectorString();
  const options = new bergamot.VectorResponseOptions();
  try {
    for (const i of todo) {
      messages.push_back(prepared[i].core);
      options.push_back({ qualityScores: false, alignment: true, html: prepared[i].html });
    }
    const responses = models.length === 1
      ? service.translate(models[0], messages, options)
      : service.translateViaPivoting(models[0], models[1], messages, options);
    todo.forEach((i, k) => {
      out[i] = prepared[i].before + responses.get(k).getTranslatedText() + prepared[i].after;
    });
    return out;
  } catch (e) {
    // Un elemento con HTML raro puede tumbar el lote: se reintenta uno a uno
  } finally {
    messages.delete();
    options.delete();
  }
  for (const i of todo) {
    try {
      out[i] = prepared[i].before + translateOne(prepared[i].core, prepared[i].html) + prepared[i].after;
    } catch (e) {
      out[i] = null;
    }
  }
  return out;
}

self.onmessage = async ({ data }) => {
  const { id, type } = data;
  try {
    if (type === "init") {
      sourceLanguage = data.from;
      bergamot = await initWasm(await fetchFile(data.wasm));
      models = [];
      for (const spec of data.models) models.push(await buildModel(spec));
      service = new bergamot.BlockingService({ cacheSize: 0 });
      postMessage({ id, ok: true, result: true });
    } else if (type === "translate") {
      const t0 = performance.now();
      const result = translateBatch(data.items);
      postMessage({ id, ok: true, result, ms: Math.round(performance.now() - t0) });
    } else {
      throw new Error("Mensaje desconocido: " + type);
    }
  } catch (e) {
    postMessage({ id, ok: false, error: String((e && e.message) || e) });
  }
};
