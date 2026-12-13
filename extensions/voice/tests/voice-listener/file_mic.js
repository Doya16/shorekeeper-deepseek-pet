'use strict';
// Test stand-in for mic-capture.exe --stream that "hears" a recording: PET_VOICE_MIC_FILE (16 kHz mono s16le PCM),
// a little faster than real time, then silence until killed. No microphone is opened.
const {readFileSync} = require('node:fs');
const pcm = Buffer.concat([Buffer.alloc(16000), readFileSync(process.env.PET_VOICE_MIC_FILE), Buffer.alloc(32000)]);
let at = 0;
setInterval(() => {
  const chunk = at < pcm.length ? pcm.subarray(at, at + 3200) : Buffer.alloc(3200);
  at += 3200;
  try { process.stdout.write(chunk); } catch { process.exit(0); }
}, 50);
process.stdout.on('error', () => process.exit(0));
