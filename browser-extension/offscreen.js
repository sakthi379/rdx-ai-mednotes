// Offscreen document: records the microphone, uploads the audio to the server and copies text to the
// clipboard. A service worker cannot do any of this itself.
const MAX_SECONDS = 300;
let stream = null, context = null, chunks = [], samples = 0, limitTimer = null;

function cleanup() {
  clearTimeout(limitTimer);
  if (stream) stream.getTracks().forEach(track => track.stop());
  if (context && context.state !== 'closed') context.close().catch(() => {});
  stream = context = null;
  chunks = [];
  samples = 0;
}

async function startRecording() {
  cleanup();
  stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  // 16 kHz mono is what the model uses, and keeps uploads small.
  context = new AudioContext({ sampleRate: 16000 });
  await context.resume();
  await context.audioWorklet.addModule('recorder-worklet.js');
  const source = context.createMediaStreamSource(stream);
  const node = new AudioWorkletNode(context, 'recorder');
  node.port.onmessage = event => { chunks.push(event.data); samples += event.data.length; };
  const silent = context.createGain();
  silent.gain.value = 0;
  source.connect(node);
  node.connect(silent);
  silent.connect(context.destination);
  limitTimer = setTimeout(() => chrome.runtime.sendMessage({ type: 'rec-limit' }), MAX_SECONDS * 1000);
}

function wavBlob(parts, length, rate) {
  const buffer = new ArrayBuffer(44 + length * 2), view = new DataView(buffer);
  const write = (offset, text) => { for (let i = 0; i < text.length; i++) view.setUint8(offset + i, text.charCodeAt(i)); };
  write(0, 'RIFF'); view.setUint32(4, 36 + length * 2, true); write(8, 'WAVE'); write(12, 'fmt ');
  view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
  view.setUint32(24, rate, true); view.setUint32(28, rate * 2, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true);
  write(36, 'data'); view.setUint32(40, length * 2, true);
  let position = 44;
  for (const part of parts) {
    for (let i = 0; i < part.length; i++, position += 2) {
      const x = Math.max(-1, Math.min(1, part[i]));
      view.setInt16(position, x < 0 ? x * 32768 : x * 32767, true);
    }
  }
  return new Blob([buffer], { type: 'audio/wav' });
}

async function stopAndTranscribe({ url, token }) {
  if (!context) throw Object.assign(new Error('Not recording.'), { code: 'not-recording' });
  const rate = context.sampleRate, parts = chunks, length = samples;
  cleanup();
  if (length < rate * 0.2) throw Object.assign(new Error('No audio was recorded. Check your microphone and try again.'), { code: 'no-audio' });
  let response;
  try {
    response = await fetch(url, { method: 'POST', headers: { Authorization: 'Bearer ' + token, 'Content-Type': 'audio/wav' }, body: wavBlob(parts, length, rate) });
  } catch (error) {
    throw Object.assign(new Error('Could not reach the server.'), { code: 'network' });
  }
  let body = {};
  try { body = await response.json(); } catch (error) { /* non-JSON error page */ }
  if (!response.ok) throw Object.assign(new Error(body.error || 'The server returned an error (' + response.status + ').'), { code: 'http', status: response.status });
  return { text: (body.text || '').trim() };
}

function copyText(text) {
  const box = document.createElement('textarea');
  box.value = text;
  document.body.appendChild(box);
  box.select();
  const ok = document.execCommand('copy');
  box.remove();
  return ok;
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (message.target !== 'offscreen') return;
  (async () => {
    try {
      if (message.type === 'rec-start') { await startRecording(); sendResponse({ ok: true }); }
      else if (message.type === 'rec-stop') sendResponse({ ok: true, ...(await stopAndTranscribe(message)) });
      else if (message.type === 'rec-cancel') { cleanup(); sendResponse({ ok: true }); }
      else if (message.type === 'copy') sendResponse({ ok: copyText(message.text) });
    } catch (error) {
      cleanup();
      sendResponse({ ok: false, error: error.message, name: error.name, code: error.code, status: error.status });
    }
  })();
  return true;
});
