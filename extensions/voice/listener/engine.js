'use strict';
// Local speech engine: SenseVoice recognizer + Silero VAD + wake-word/command matching.
// Shared by the microphone listener and the offline pipeline test.
const {existsSync, readFileSync} = require('node:fs');
const {dirname, join} = require('node:path');

// Optional pinyin support: without it matching still works, just without homophone tolerance.
let pinyinModule;
function loadPinyin() {
  if (pinyinModule !== undefined) return pinyinModule;
  pinyinModule = null;
  for (const candidate of [join(__dirname, 'vendor', 'pinyin-pro'), join(__dirname, '..', 'vendor', 'pinyin-pro')]) {
    try { pinyinModule = require(candidate); break; } catch { /* try the next layout */ }
  }
  return pinyinModule;
}

/** @returns {string[]|null} one toneless pinyin syllable per character. */
function syllables(text) {
  const module = loadPinyin();
  if (!module || typeof module.pinyin !== 'function') return null;
  try { return module.pinyin(text, {toneType: 'none', type: 'array', nonZh: 'spaced'}); } catch { return null; }
}

const DEFAULTS = {
  wakeWords: ['守岸人', '爱米斯', '艾米斯', '爱密斯', '爱弥思', '艾迷斯', '爱迷斯', '艾弥斯', '埃米斯', '艾密斯', '小爱', '小艾', '晓爱'],
  requireWakeWord: true,
  vadThreshold: 0.5,
  minSilenceSeconds: 0.25,
  minSpeechSeconds: 0.3,
  maxSpeechSeconds: 12,
  commands: [
    {phrases: ['摸摸头', '摸摸', '抱抱', '摸一下', '拍拍'], state: 'pet', label: '摸摸头'},
    {phrases: ['奶茶', '递奶茶', '休息一下', '喝杯奶茶'], state: 'feed', label: '递一杯奶茶'},
    {phrases: ['双击', '逗一下', '看看你'], state: 'doubleclick', label: '双击回应'},
    {phrases: ['坐下', '落座', '坐这儿'], state: 'drop', label: '落座'},
    {phrases: ['在吗', '出来', '看看我'], state: 'hover', label: '探出头来'},
  ],
};

function normalize(text) {
  return String(text || '').normalize('NFKC').toLowerCase()
    .replace(/<\|[^|]*\|>/g, '')
    .replace(/[\s\p{P}\p{S}]/gu, '');
}

function editDistance(a, b) {
  if (!a.length) return b.length;
  if (!b.length) return a.length;
  let previous = Array.from({length: b.length + 1}, (_, i) => i);
  for (let i = 1; i <= a.length; i++) {
    const current = [i];
    for (let j = 1; j <= b.length; j++) {
      current[j] = Math.min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
    }
    previous = current;
  }
  return previous[b.length];
}

/**
 * How well `text` matches `phrase`: exact characters, a near miss, or a homophone.
 * Homophones are compared by pinyin, because 「磨磨」 vs 「摸摸」 differs in every character.
 * The window must be close to the phrase length, so 「随便说点什么」 cannot match 「点头」.
 * @returns {{distance: number, exact: boolean}|null}
 */
function matchScore(text, phrase) {
  if (!text || !phrase) return null;
  if (text.includes(phrase)) return {distance: 0, exact: true};
  if (phrase.length < 2) return null;
  if (text.length > phrase.length + 2) return null;
  const size = phrase.length;
  const allowed = phrase.length >= 6 ? 2 : 1;
  const phraseSyllables = syllables(phrase);
  let best = null;
  for (let i = 0; i + size <= text.length; i++) {
    const window = text.slice(i, i + size);
    const edit = editDistance(window, phrase);
    let score = edit <= allowed ? edit : null;
    if (phraseSyllables) {
      const windowSyllables = syllables(window);
      if (windowSyllables && windowSyllables.length === phraseSyllables.length) {
        let diff = 0;
        for (let k = 0; k < phraseSyllables.length; k++) if (windowSyllables[k] !== phraseSyllables[k]) diff++;
        // Same sound (0.5) outranks a one-character mishear (1), both below an exact hit (0).
        const pinyinScore = diff === 0 ? 0.5 : diff === 1 ? 1.5 : null;
        if (pinyinScore !== null && (score === null || pinyinScore < score)) score = pinyinScore;
      }
    }
    if (score !== null && (best === null || score < best)) best = score;
  }
  return best === null ? null : {distance: best, exact: false};
}

/** Backwards-compatible boolean form of {@link matchScore}. */
function matchesPhrase(text, phrase) {
  return matchScore(text, phrase) !== null;
}

/**
 * Find the wake word, tolerating homophones: the recognizer often writes 守岸人 as 艾迷斯,
 * 爱米斯 or 艾弥斯. The last syllable must still match, otherwise「爱你妈」would be read as
 * the name and a nearby 「同意不同意」 would fire a command out of nowhere.
 */
function findWakeWord(text, wakeWords) {
  let best = null;
  // Prefer the closest match; on a tie prefer the latest one so the command body stays short.
  const consider = (at, length, distance) => {
    if (!best || distance < best.distance || (distance === best.distance && at > best.at)) {
      best = {at, length, distance};
    }
  };
  const lastSyllable = value => {
    const list = syllables(value);
    return list && list.length ? list[list.length - 1] : null;
  };
  for (const candidate of wakeWords) {
    const word = normalize(candidate);
    if (!word) continue;
    const exact = text.lastIndexOf(word);
    if (exact >= 0) { consider(exact, word.length, 0); continue; }
    const size = word.length;
    if (size < 3) continue;
    const tailSyllable = lastSyllable(word);
    const tailChar = word.slice(-1);
    for (let i = 0; i + size <= text.length; i++) {
      const window = text.slice(i, i + size);
      if (tailSyllable !== null) {
        if (lastSyllable(window) !== tailSyllable) continue;
      } else if (window.slice(-1) !== tailChar) continue;
      const distance = editDistance(window, word);
      if (distance <= 2) consider(i, size, distance);
    }
  }
  return best;
}

/**
 * Decide what a transcript means.
 * @returns {{matched: string, state?: string, label?: string, body?: string}}
 */
function interpret(text, options = {}) {
  const config = {...DEFAULTS, ...options};
  const normalized = normalize(text);
  if (!normalized) return {matched: 'empty'};
  let body = normalized;
  if (config.requireWakeWord) {
    const wake = findWakeWord(normalized, config.wakeWords);
    if (!wake) return {matched: 'no-wake-word'};
    body = normalized.slice(wake.at + wake.length);
    if (!body) return {matched: 'wake-word-only'};
  }
  let best = null;
  for (const command of config.commands) {
    for (const phrase of command.phrases || []) {
      const normalized = normalize(phrase);
      const score = matchScore(body, normalized);
      if (!score) continue;
      // Exact beats fuzzy; then the smallest distance; then the longest phrase.
      const better = !best
        || (score.exact && !best.exact)
        || (score.exact === best.exact && score.distance < best.distance)
        || (score.exact === best.exact && score.distance === best.distance && normalized.length > best.length);
      if (better) best = {command, length: normalized.length, ...score};
    }
  }
  if (best) return {matched: 'command', state: best.command.state, label: best.command.label || best.command.state, body};
  return {matched: 'no-command', body};
}

/**
 * Locate `sherpa-onnx-node`, which ships with Harness rather than with this listener.
 * @param {string} [explicit] - caller-provided path or module name.
 * @returns {string} something `require()` accepts.
 */
function resolveSherpa(explicit) {
  const bare = 'sherpa-onnx-node';
  const paths = [];
  const add = value => { if (value && value !== bare && !paths.includes(value)) paths.push(value); };
  add(explicit);
  add(process.env.PET_VOICE_SHERPA);
  if (process.env.DSH_INSTALL_DIR) {
    add(join(dirname(dirname(process.env.DSH_INSTALL_DIR)), 'sherpa-onnx-node'));
  }
  const execDir = dirname(process.execPath);
  for (const root of [join(execDir, 'resources', 'app.asar'), join(execDir, 'resources', 'app.asar.unpacked')]) {
    add(join(root, 'dsh', 'node_modules', 'sherpa-onnx-node'));
  }
  if (process.resourcesPath) add(join(process.resourcesPath, 'app.asar', 'dsh', 'node_modules', 'sherpa-onnx-node'));
  for (const candidate of paths) {
    try { if (existsSync(candidate)) return candidate; } catch { /* keep looking */ }
  }
  return bare;
}

/**
 * Load the local recognizer and VAD.
 * @param {object} options
 * @param {string} options.modelDir - directory with model.int8.onnx, tokens.txt, silero_vad.onnx.
 * @param {string} [options.sherpaPath] - resolved `sherpa-onnx-node` module.
 * @param {object} [options.vad] - VAD tuning overrides.
 */
function openEngine({modelDir, sherpaPath, vad = {}}) {
  const model = join(modelDir, 'model.int8.onnx');
  const tokens = join(modelDir, 'tokens.txt');
  const silero = join(modelDir, 'silero_vad.onnx');
  for (const required of [model, tokens, silero]) {
    if (!existsSync(required)) throw new Error(`missing model file: ${required}`);
  }
  const sherpa = require(resolveSherpa(sherpaPath));
  const settings = {...DEFAULTS, ...vad};
  const recognizer = new sherpa.OfflineRecognizer({
    featConfig: {sampleRate: 16000, featureDim: 80},
    modelConfig: {
      senseVoice: {model, language: 'zh', useInverseTextNormalization: 1},
      tokens, numThreads: Math.max(1, Number(settings.threads) || 4), provider: 'cpu', debug: 0,
    },
  });
  const detector = new sherpa.Vad({
    sileroVad: {model: silero, threshold: settings.vadThreshold,
      minSilenceDuration: settings.minSilenceSeconds, minSpeechDuration: settings.minSpeechSeconds,
      maxSpeechDuration: settings.maxSpeechSeconds, windowSize: 512},
    sampleRate: 16000, numThreads: 1, provider: 'cpu', debug: 0,
  }, 30);
  return {
    version: sherpa.version,
    runtime: sherpa.onnxruntimeVersion,
    recognizer,
    vad: detector,
    /**
     * Pop one finished speech segment as a JS-owned Float32Array.
     * `front(false)` is required: the default hands back a native external buffer, which
     * this Node build refuses to wrap ("External buffers are not allowed").
     * @returns {Float32Array|null}
     */
    popSegment() {
      if (detector.isEmpty()) return null;
      const segment = detector.front(false);
      detector.pop();
      if (!segment || !segment.samples || segment.samples.length === 0) return null;
      return Float32Array.from(segment.samples);
    },
    /** @param {Float32Array} samples 16 kHz mono */
    recognize(samples) {
      const stream = recognizer.createStream();
      stream.acceptWaveform({sampleRate: 16000, samples});
      recognizer.decode(stream);
      const result = recognizer.getResult(stream);
      return {text: (result && result.text) || '', raw: result};
    },
  };
}

function readConfig(path) {
  try { return JSON.parse(readFileSync(path, 'utf8')); } catch { return {}; }
}

module.exports = {DEFAULTS, normalize, editDistance, matchesPhrase, findWakeWord, interpret, openEngine, readConfig};
