'use strict';
// Test stand-in for engine.openEngine: every 0.5 s of audio becomes one "phrase" with the next text from
// PET_VOICE_STUB_TEXTS (a JSON list), so listen.js can be driven end to end without a model.
exports.openEngine = () => {
  const texts = JSON.parse(process.env.PET_VOICE_STUB_TEXTS || '[]');
  const total = texts.length;
  let received = 0, made = 0;
  const ready = [];
  return {
    version: 'stub', runtime: 'stub',
    vad: {acceptWaveform(samples) {
      received += samples.length;
      while (received >= 8000 && made < total) { received -= 8000; made++; ready.push(new Float32Array(4000)); }
    }},
    popSegment() { return ready.shift() || null; },
    recognize() { return {text: texts.shift() || ''}; },
  };
};
