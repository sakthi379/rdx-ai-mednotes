const $ = id => document.getElementById(id);
const DEFAULTS = { enabled: true, serverUrl: '', token: '', username: '' };
const box = $('transcript');
let config = { ...DEFAULTS }, current = { phase: 'idle' };
let base = '';          // the transcript text as last stored; lets the worker merge dictations that arrive while we edit
let dirty = false, version = 0, saveTimer = null, armTimer = null;

function render() {
  $('enabled').checked = config.enabled;
  $('server').textContent = config.serverUrl && config.token ? (config.username ? config.username + ' · ' : '') + config.serverUrl : 'Not signed in yet.';
  const button = $('toggle');
  button.classList.toggle('rec', current.phase === 'recording');
  button.classList.toggle('primary', current.phase !== 'recording');
  button.textContent = current.phase === 'recording' ? '■  Stop & transcribe' : current.phase === 'transcribing' ? 'Transcribing…' : '●  Start dictation';
  button.disabled = !config.enabled || current.phase === 'transcribing';
  const status = $('status');
  status.textContent = !config.enabled ? 'The extension is off.' : current.message || (config.serverUrl && config.token ? 'Left-click the toolbar icon, or use the button above.' : 'Open Settings to enter your server URL and sign in.');
  status.className = current.error ? 'error' : '';
  updateCount();
}

function updateCount() {
  const lines = box.value.split('\n').filter(line => line.trim()).length;
  $('count').textContent = lines ? lines + (lines === 1 ? ' line' : ' lines') : '';
  $('copyAll').disabled = $('discardAll').disabled = !box.value.trim();
}

// Replace the text while keeping the caret where it was, and follow new dictations if the user is not typing.
function setText(value) {
  const focused = document.activeElement === box;
  const { selectionStart, selectionEnd } = box;
  const atEnd = box.scrollTop + box.clientHeight >= box.scrollHeight - 4;
  box.value = value;
  if (focused) box.setSelectionRange(Math.min(selectionStart, value.length), Math.min(selectionEnd, value.length));
  else if (atEnd) box.scrollTop = box.scrollHeight;
  updateCount();
}

async function load() {
  config = { ...DEFAULTS, ...(await chrome.storage.local.get(DEFAULTS)) };
  current = { phase: 'idle', ...(await chrome.storage.session.get(['phase', 'message', 'error'])) };
  const key = (await chrome.commands.getAll()).find(c => c.name === 'toggle-dictation')?.shortcut;
  $('shortcut').textContent = key ? 'Shortcut: ' + key + ' (change at chrome://extensions/shortcuts)' : 'No shortcut set: assign one at chrome://extensions/shortcuts';
  render();
}

async function loadTranscript() {
  base = (await chrome.storage.local.get({ transcript: '' })).transcript;
  setText(base);
  box.scrollTop = box.scrollHeight;
}

// Typing is saved shortly after you pause; the worker returns the merged text if a dictation arrived meanwhile.
function scheduleSave() {
  dirty = true; version++;
  updateCount();
  clearTimeout(saveTimer);
  saveTimer = setTimeout(flush, 400);
}
async function flush() {
  clearTimeout(saveTimer);
  if (!dirty) return;
  const sent = version, value = box.value;
  const reply = await chrome.runtime.sendMessage({ type: 'transcript-edit', value, base });
  if (!reply || !reply.ok) return;
  base = reply.value;
  if (version === sent) { dirty = false; if (box.value !== reply.value) setText(reply.value); }
}
box.addEventListener('input', scheduleSave);
box.addEventListener('blur', flush);
window.addEventListener('pagehide', flush);

chrome.storage.onChanged.addListener((changes, area) => {
  if (area === 'local' && changes.transcript) {
    const next = changes.transcript.newValue || '';
    if (next === base) return;
    if (!dirty || !next.startsWith(base)) { dirty = false; base = next; setText(next); }
    else { box.value += next.slice(base.length); base = next; updateCount(); }   // keep unsaved typing, add the new dictation
  }
  if (area === 'local' || area === 'session') load();
});

$('enabled').onchange = () => chrome.storage.local.set({ enabled: $('enabled').checked });
$('toggle').onclick = async () => {
  const win = await chrome.windows.getCurrent();
  const [tab] = await chrome.tabs.query({ active: true, windowId: win.id });
  chrome.runtime.sendMessage({ type: 'toggle', tabId: tab ? tab.id : null });
};
$('settings').onclick = event => { event.preventDefault(); chrome.runtime.openOptionsPage(); };

$('copyAll').onclick = async () => {
  await flush();
  try { await navigator.clipboard.writeText(box.value); flash('Copied the whole transcript.'); }
  catch (error) { box.focus(); box.select(); flash('Press Ctrl/Cmd+C to copy the selected text.', true); }
};

// Two clicks to discard, so one accidental click cannot erase the transcript.
$('discardAll').onclick = async () => {
  const button = $('discardAll');
  if (!button.classList.contains('armed')) {
    button.classList.add('armed'); button.textContent = 'Click again to discard';
    armTimer = setTimeout(disarm, 4000);
    return;
  }
  disarm();
  clearTimeout(saveTimer); dirty = false;
  await chrome.runtime.sendMessage({ type: 'transcript-clear' });
  base = ''; setText('');
  flash('Transcript discarded.');
};
function disarm() { clearTimeout(armTimer); $('discardAll').classList.remove('armed'); $('discardAll').textContent = 'Discard all'; }

let flashTimer = null;
function flash(text, error) {
  const status = $('status'); status.textContent = text; status.className = error ? 'error' : '';
  clearTimeout(flashTimer); flashTimer = setTimeout(render, 3000);
}

load();
loadTranscript();
