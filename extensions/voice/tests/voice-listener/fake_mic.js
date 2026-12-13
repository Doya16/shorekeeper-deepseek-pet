'use strict';
// Test stand-in for mic-capture.exe --stream: 16 kHz mono silence, 100 ms at a time, until killed.
// Odd-sized chunks on purpose: a sample may be split between two reads.
const chunks = [Buffer.alloc(3201), Buffer.alloc(3199)];
let i = 0;
setInterval(() => { try { process.stdout.write(chunks[i++ % 2]); } catch { process.exit(0); } }, 100);
process.stdout.on('error', () => process.exit(0));
