'use strict';
// 守岸人桌宠 · 语音指令监听：麦克风 -> 静音检测 -> 本机识别 -> 唤醒词 -> 指令。
//
// The pet starts this script with DeepSeek Harness's own executable (ELECTRON_RUN_AS_NODE=1), so the
// recognizer (`sherpa-onnx-node`) is the one Harness ships. Nothing leaves this computer.
//
// Protocol, one JSON object per line:
//   stdin  {"type":"config","config":{...}}   the pet's settings; the first one starts listening, later ones apply at once
//   stdout {"type":"status","state":...,"error":...}
//          {"type":"heard","match":...,"text":...}      what was recognized (kept in the pet's memory only)
//          {"type":"command","id":...,"state":...,"label":...,"text":...}
// When stdin closes (the pet quit or crashed) the microphone is released and the listener exits.
//
// Environment: PET_VOICE_MODEL (model folder), PET_VOICE_MIC (mic-capture.exe, or a .js stand-in for tests),
// PET_VOICE_LOG (log file), PET_VOICE_SHERPA (optional module path), PET_VOICE_ENGINE (optional engine module, tests).
const {spawn} = require('node:child_process');
const {appendFileSync, mkdirSync, readFileSync, statSync, writeFileSync} = require('node:fs');
const {dirname} = require('node:path');
const {randomUUID} = require('node:crypto');
const engineModule = require('./engine.js');

const LOG_PATH = process.env.PET_VOICE_LOG || '';
const LOG_LIMIT = 256 * 1024;
const MODEL_DIR = process.env.PET_VOICE_MODEL || '';
const MIC_PATH = process.env.PET_VOICE_MIC || '';
const WAKE_WINDOW_SECONDS = 6;

/** Errors and commands only: speech that is not a command is never written to disk. */
function log(message, level = 'info') {
  if (!LOG_PATH) return;
  try {
    mkdirSync(dirname(LOG_PATH), {recursive: true});
    appendFileSync(LOG_PATH, `${new Date().toISOString()} [${level}] ${message}\n`);
    if (statSync(LOG_PATH).size > LOG_LIMIT) writeFileSync(LOG_PATH, readFileSync(LOG_PATH).subarray(-Math.floor(LOG_LIMIT / 2)));
  } catch { /* logging must never stop listening */ }
}

function send(message) {
  try { process.stdout.write(JSON.stringify(message) + '\n'); } catch { /* the pet is gone; stdin end will stop us */ }
}

let config = null;
let engine = null;
let engineKey = '';
let microphone = null;
let micFailures = 0;
let stopping = false;
let lastFireAt = 0;
let wakeWindowUntil = 0;

function status(state, error = '') { send({type: 'status', state, error: String(error || '')}); }

/** Detector settings decide when the engine must be reopened; matching settings apply on the next phrase. */
function detectorKey(value) {
  return JSON.stringify(['vadThreshold', 'minSilenceSeconds', 'minSpeechSeconds', 'maxSpeechSeconds', 'threads'].map(k => value[k]));
}

function openEngine() {
  const factory = process.env.PET_VOICE_ENGINE ? require(process.env.PET_VOICE_ENGINE) : engineModule;
  return factory.openEngine({modelDir: MODEL_DIR, sherpaPath: process.env.PET_VOICE_SHERPA || '', vad: config});
}

let retry = null;
function startEngine(attempt = 1) {
  retry = null;
  if (stopping || engine) return;
  status('loading-model');
  try {
    engine = openEngine();
    engineKey = detectorKey(config);
  } catch (error) {
    const message = String(error && error.message || error);
    log(`cannot start the recognizer (attempt ${attempt}): ${message}`, 'error');
    status(/missing model file/.test(message) ? 'model-missing' : 'engine-missing', message);
    retry = setTimeout(() => startEngine(attempt + 1), Math.min(60000, 5000 * attempt));
    return;
  }
  log(`recognizer ready: sherpa ${engine.version}, onnxruntime ${engine.runtime}`);
  if (!microphone) startMicrophone();
  status('listening');
}

function handleSpeech(samples) {
  let text = '';
  try {
    text = String((engine.recognize(samples) || {}).text || '').trim();
  } catch (error) {
    log(`recognize failed: ${error.message}`, 'error');
    return;
  }
  if (!text) return;
  const now = Date.now() / 1000;
  let verdict = engineModule.interpret(text, config);
  // 「守岸人……摸摸头」 often arrives as two segments at the pause: keep the name alive for a moment.
  if (verdict.matched === 'wake-word-only') {
    wakeWindowUntil = now + WAKE_WINDOW_SECONDS;
    send({type: 'heard', match: verdict.matched, text});
    return;
  }
  if (verdict.matched === 'no-wake-word' && now < wakeWindowUntil) {
    verdict = engineModule.interpret(text, {...config, requireWakeWord: false});
  }
  if (verdict.matched !== 'command') {
    // After her name but not a command: the pet may write it down for the user's own program (外部程序接口).
    send({type: 'heard', match: verdict.matched, text, ...(verdict.matched === 'no-command' && config.requireWakeWord ? {body: verdict.body} : {})});
    return;
  }
  wakeWindowUntil = 0;
  if (now - lastFireAt < Number(config.cooldownSeconds || 0)) { send({type: 'heard', match: 'cooldown', text}); return; }
  lastFireAt = now;
  log(`command ${verdict.state} (${verdict.label}): ${text}`);
  send({type: 'heard', match: 'command', text, label: verdict.label});
  send({type: 'command', id: randomUUID(), at: now, state: verdict.state, label: verdict.label, text, body: verdict.body});
}

/** 16-bit samples; a chunk may end between the two bytes of a sample, so an odd byte waits for the next chunk. */
function feed(buffer) {
  const samples = new Float32Array(buffer.length / 2);
  for (let i = 0; i < samples.length; i++) samples[i] = buffer.readInt16LE(i * 2) / 32768;
  engine.vad.acceptWaveform(samples);
  let segment;
  while ((segment = engine.popSegment())) {
    if (segment.length >= 1600) handleSpeech(segment);
  }
}

function startMicrophone() {
  if (stopping) return;
  const script = /\.js$/i.test(MIC_PATH);
  let child;
  try {
    child = spawn(script ? process.execPath : MIC_PATH, script ? [MIC_PATH, '--stream'] : ['--stream'],
      {stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true});
  } catch (error) {
    status('mic-error', error.message); log(`microphone failed to start: ${error.message}`, 'error'); return;
  }
  microphone = child;
  let pending = [], pendingBytes = 0, failed = '', heard = false;
  child.stderr.on('data', chunk => {
    const text = chunk.toString('utf8').trim();
    if (/no default capture endpoint|Activate failed|Initialize failed|Start failed/.test(text)) failed = text;
    if (text) log(text, 'mic');
  });
  child.stdout.on('data', chunk => {
    if (!heard) { heard = true; micFailures = 0; }
    if (!engine) { pending = []; pendingBytes = 0; return; }
    pending.push(chunk); pendingBytes += chunk.length;
    if (pendingBytes < 1024) return; // ~32 ms at 16 kHz
    let buffer = Buffer.concat(pending);
    const odd = buffer.length % 2;
    pending = odd ? [buffer.subarray(buffer.length - 1)] : []; pendingBytes = odd;
    if (odd) buffer = buffer.subarray(0, buffer.length - 1);
    try { feed(buffer); } catch (error) { log(`vad failed: ${error.message}`, 'error'); }
  });
  child.on('error', error => { status('mic-error', error.message); log(`microphone error: ${error.message}`, 'error'); });
  child.on('exit', code => {
    if (microphone === child) microphone = null;
    if (stopping) return;
    status('mic-error', failed || `麦克风采集意外退出（${code}）`);
    // Back off while the microphone stays unavailable (privacy setting, no device): 5 s, 10 s, … up to a minute.
    const delay = Math.min(60000, 5000 * 2 ** Math.min(micFailures++, 4));
    log(`microphone exited (${code}); retrying in ${delay / 1000} s`, 'warn');
    setTimeout(() => { if (!microphone && engine && !stopping) { startMicrophone(); if (microphone) status('listening'); } }, delay);
  });
}

function applyConfig(value) {
  const first = config === null;
  config = {...engineModule.DEFAULTS, ...value};
  if (first) { startEngine(); return; }
  if (engine && detectorKey(config) !== engineKey) {
    // New detector settings need a fresh engine; the microphone keeps running.
    engine = null; startEngine();
  }
}

let input = '';
process.stdin.setEncoding('utf8');
process.stdin.on('data', chunk => {
  input += chunk;
  let newline;
  while ((newline = input.indexOf('\n')) >= 0) {
    const line = input.slice(0, newline).trim(); input = input.slice(newline + 1);
    if (!line) continue;
    try {
      const message = JSON.parse(line);
      if (message && message.type === 'config' && message.config && typeof message.config === 'object') applyConfig(message.config);
    } catch (error) { log(`bad message from the pet: ${error.message}`, 'warn'); }
  }
});
process.stdin.on('end', () => shutdown(0));
process.stdin.on('error', () => shutdown(0));

function shutdown(code) {
  if (stopping) return;
  stopping = true;
  if (retry) clearTimeout(retry);
  try { microphone && microphone.kill(); } catch { /* already gone */ }
  status('stopped');
  setTimeout(() => process.exit(code), 50);
}
process.on('SIGTERM', () => shutdown(0));
process.on('uncaughtException', error => { log(`uncaught: ${error && error.stack || error}`, 'error'); shutdown(1); });
