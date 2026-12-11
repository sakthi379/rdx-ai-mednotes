// Service worker: owns the dictation state machine.
//   idle -> recording -> transcribing -> idle
// Recording and uploading happen in the offscreen document; this worker coordinates, inserts the text
// into the page the user was in, and keeps every transcription in one persistent, editable log.
const DEFAULTS = { enabled: true, serverUrl: '', token: '' };
const settings = async () => ({ ...DEFAULTS, ...(await chrome.storage.local.get(DEFAULTS)) });

// ---- state (kept in session storage because the worker can be stopped at any time) -----------------
const IDLE = { phase: 'idle', message: '', error: false, tabId: null, frameId: null };
async function getState() { return { ...IDLE, ...(await chrome.storage.session.get(IDLE)) }; }
async function setState(patch) {
  const next = { ...(await getState()), ...patch };
  await chrome.storage.session.set(next);
  await updateBadge(next);
  return next;
}

async function updateBadge(state) {
  const { enabled } = await settings();
  let text = '', color = '#64748b';
  if (!enabled) text = 'OFF';
  else if (state.phase === 'recording') { text = 'REC'; color = '#d63c3c'; }
  else if (state.phase === 'transcribing') { text = '…'; color = '#2563eb'; }
  else if (state.error) { text = '!'; color = '#b45309'; }
  await chrome.action.setBadgeText({ text });
  await chrome.action.setBadgeBackgroundColor({ color });
  await updateTitle(state, enabled);
}

// The hover text tells the user what a click does, including the current keyboard shortcut.
async function updateTitle(state, enabled) {
  const shortcut = (await chrome.commands.getAll()).find(c => c.name === 'toggle-dictation')?.shortcut;
  const keys = shortcut ? ' (' + shortcut + ')' : '';
  let title;
  if (!enabled) title = 'RDX AI MedNotes Dictation is off\nRight-click to turn it on';
  else if (state.phase === 'recording') title = 'Recording…\nClick' + (shortcut ? ' or press ' + shortcut : '') + ' to stop and transcribe';
  else if (state.phase === 'transcribing') title = 'Transcribing…';
  else title = 'RDX AI MedNotes Dictation\nClick to start/stop' + keys + '\nRight-click for transcripts and settings' + (shortcut ? '' : '\nNo keyboard shortcut set (chrome://extensions/shortcuts)');
  await chrome.action.setTitle({ title });
}

// ---- helpers ------------------------------------------------------------------------------------
function normalizeOrigin(serverUrl) {
  try { return new URL(serverUrl).origin; } catch (error) { return null; }
}

async function ensureOffscreen() {
  const existing = await chrome.runtime.getContexts({ contextTypes: ['OFFSCREEN_DOCUMENT'] });
  if (existing.length) return;
  await chrome.offscreen.createDocument({
    url: 'offscreen.html',
    reasons: ['USER_MEDIA'],
    justification: 'Record dictation from the microphone.'
  });
}
const offscreen = async message => { await ensureOffscreen(); return chrome.runtime.sendMessage({ target: 'offscreen', ...message }); };

// Functions below are serialized into the page by chrome.scripting, so each must be self-contained.
function pageCaptureTarget() {
  let el = document.activeElement;
  while (el && el.shadowRoot && el.shadowRoot.activeElement) el = el.shadowRoot.activeElement;
  const textTypes = ['', 'text', 'search', 'url', 'tel', 'email'];
  const editable = !!el && !el.disabled && !el.readOnly && (el.isContentEditable || el.tagName === 'TEXTAREA' || (el.tagName === 'INPUT' && textTypes.includes((el.getAttribute('type') || '').toLowerCase())));
  window.__mednotesTarget = editable ? el : null;
  return { editable, focused: document.hasFocus(), top: window === window.top };
}

function pageInsertText(text) {
  let el = window.__mednotesTarget;
  if (!el || !el.isConnected) {
    el = document.activeElement;
    while (el && el.shadowRoot && el.shadowRoot.activeElement) el = el.shadowRoot.activeElement;
  }
  if (!el || el.disabled || el.readOnly || !(el.isContentEditable || el.tagName === 'TEXTAREA' || el.tagName === 'INPUT')) return false;
  el.focus();
  const single = el.tagName === 'INPUT';
  if (single) text = text.replace(/\s*\n+\s*/g, ' ');
  // Put a space before the dictation unless it would look wrong, mirroring the web app's behaviour.
  let before = '';
  if (el.isContentEditable) {
    const selection = getSelection();
    if (selection.rangeCount) {
      const range = selection.getRangeAt(0);
      const node = range.startContainer;
      before = node.nodeType === 3 ? node.nodeValue.slice(Math.max(0, range.startOffset - 1), range.startOffset) : '';
    }
  } else {
    before = (el.value || '').slice(Math.max(0, (el.selectionStart || 0) - 1), el.selectionStart || 0);
  }
  if (before && !/\s$/.test(before) && !/^[\s.,:;!?)}\]]/.test(text) && !/[([{\/—-]$/.test(before)) text = ' ' + text;
  if (document.execCommand('insertText', false, text)) return true;
  if (el.isContentEditable) {
    const range = getSelection().getRangeAt(0);
    range.deleteContents();
    range.insertNode(document.createTextNode(text));
    range.collapse(false);
    el.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText', data: text }));
    return true;
  }
  el.setRangeText(text, el.selectionStart, el.selectionEnd, 'end');
  el.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText', data: text }));
  return true;
}

// Two layouts. Status toasts (recording, transcribing, errors) are a headline pill. A "text" toast shows
// what was heard as the main content, with `message` as a small, subtle line underneath. `ms` is how long
// to keep it (0 = until replaced); hovering pauses the countdown and clicking dismisses it.
function pageToast(message, kind, detail, ms) {
  const ID = '__mednotes_toast';
  document.getElementById(ID)?.remove();
  if (!message && !detail) return;
  const host = document.createElement('div');
  host.id = ID;
  host.style.cssText = 'all:initial;position:fixed;z-index:2147483647;right:16px;bottom:16px;';
  const root = host.attachShadow({ mode: 'closed' });
  const colors = { rec: '#d63c3c', busy: '#2563eb', ok: '#15803d', err: '#b45309' };
  const accents = { 'text-ok': '#22c55e', 'text-info': '#60a5fa', 'text-err': '#f59e0b' };
  const card = document.createElement('div');
  card.setAttribute('role', 'status');
  const font = 'font:13px/1.45 -apple-system,BlinkMacSystemFont,Segoe UI,sans-serif;color:#fff;box-shadow:0 6px 24px rgba(0,0,0,.3);max-width:360px;cursor:pointer;';
  if (detail) {
    card.style.cssText = font + 'padding:10px 14px;border-radius:12px;background:#1e293b;border-left:4px solid ' + (accents[kind] || '#60a5fa');
    const body = document.createElement('div');
    body.style.cssText = 'white-space:pre-wrap;overflow-wrap:anywhere;max-height:40vh;overflow:auto';
    body.textContent = detail;
    card.appendChild(body);
    if (message) {
      const note = document.createElement('div');
      note.style.cssText = 'margin-top:5px;font-size:11px;opacity:.7';
      note.textContent = message;
      card.appendChild(note);
    }
  } else {
    card.style.cssText = font + 'font-weight:600;padding:9px 14px;border-radius:999px;background:' + (colors[kind] || '#334155');
    card.textContent = message;
  }
  root.appendChild(card);
  document.documentElement.appendChild(host);
  let timer = null;
  const start = () => { if (ms > 0) timer = setTimeout(() => host.remove(), ms); };
  card.addEventListener('mouseenter', () => clearTimeout(timer));
  card.addEventListener('mouseleave', start);
  card.addEventListener('click', () => { clearTimeout(timer); host.remove(); });
  start();
}

async function toast(state, message, kind, detail, ms) {
  if (state.tabId == null) return;
  const duration = ms ?? (kind === 'ok' ? 3000 : kind === 'err' ? 6000 : 0);
  try { await chrome.scripting.executeScript({ target: { tabId: state.tabId, frameIds: [0] }, func: pageToast, args: [message, kind, detail || '', duration] }); } catch (error) { /* page not scriptable */ }
}

// ---- dictation flow -----------------------------------------------------------------------------
async function fail(message, tabId) {
  const state = await setState({ phase: 'idle', message, error: true });
  await toast({ ...state, tabId: tabId ?? state.tabId }, message, 'err');
}

async function startDictation(tab) {
  const config = await settings();
  if (!config.enabled) return;
  const origin = normalizeOrigin(config.serverUrl);
  if (!origin || !config.token) {
    await fail('Sign in to your server in the extension settings.', tab?.id);
    return chrome.runtime.openOptionsPage();
  }
  if (!(await chrome.permissions.contains({ origins: [origin + '/*'] }))) {
    await fail('Open the extension settings and click Save to allow access to your server.', tab?.id);
    return chrome.runtime.openOptionsPage();
  }
  // Remember which field the user is in, before anything else can move focus.
  let frameId = null;
  if (tab?.id != null) {
    try {
      const results = await chrome.scripting.executeScript({ target: { tabId: tab.id, allFrames: true }, func: pageCaptureTarget });
      const editable = results.filter(r => r.result && r.result.editable);
      const chosen = editable.find(r => r.result.focused) || editable[0];
      if (chosen) frameId = chosen.frameId;
    } catch (error) { /* chrome:// pages and the Web Store cannot be scripted */ }
  }
  const reply = await offscreen({ type: 'rec-start' });
  if (!reply || !reply.ok) {
    if (reply && /NotAllowed|Permission|NotFound/i.test((reply.name || '') + ' ' + (reply.error || ''))) {
      await fail('Microphone access is needed. Click "Allow microphone" in the extension settings.', tab?.id);
      return chrome.runtime.openOptionsPage();
    }
    return fail('Could not start recording: ' + ((reply && reply.error) || 'unknown error'), tab?.id);
  }
  const state = await setState({ phase: 'recording', message: 'Recording…', error: false, tabId: tab?.id ?? null, frameId });
  const key = (await chrome.commands.getAll()).find(c => c.name === 'toggle-dictation')?.shortcut;
  await toast(state, '● Recording… ' + (key ? 'press ' + key + ' to stop' : 'stop from the extension icon'), 'rec');
}

async function stopDictation() {
  let state = await getState();
  if (state.phase !== 'recording') return;
  const config = await settings();
  state = await setState({ phase: 'transcribing', message: 'Transcribing…', error: false });
  await toast(state, 'Transcribing…', 'busy');
  const reply = await offscreen({ type: 'rec-stop', url: new URL('/api/v1/transcribe', config.serverUrl).href, token: config.token });
  if (!reply || !reply.ok) {
    let message = (reply && reply.error) || 'Transcription failed.';
    if (reply && reply.code === 'network') message = 'Could not reach the server. Check the URL in settings and that the server is running.';
    if (reply && reply.status === 401) message = 'Your sign-in is no longer valid. Open the extension settings and sign in again.';
    return fail(message);
  }
  if (!reply.text) {
    const idle = await setState({ phase: 'idle', message: 'No speech was recognized.', error: false });
    return toast(idle, 'No speech was recognized.', 'err');
  }
  // Every dictation goes into the transcript log first, so nothing is lost if the page cannot take it.
  let logged = true;
  try { await appendTranscript(reply.text); } catch (error) { logged = false; }
  let inserted = false;
  if (state.tabId != null && state.frameId != null) {
    try {
      const [result] = await chrome.scripting.executeScript({ target: { tabId: state.tabId, frameIds: [state.frameId] }, func: pageInsertText, args: [reply.text] });
      inserted = !!(result && result.result);
    } catch (error) { /* tab navigated or closed */ }
  }
  const excerpt = reply.text.length > 120 ? reply.text.slice(0, 120) + '…' : reply.text;
  const saved = logged ? 'saved to transcript' : 'transcript full, not saved';
  const note = inserted ? 'Added to the field · ' + saved : 'No text field focused · ' + saved;
  const idle = await setState({ phase: 'idle', message: note + ': “' + excerpt + '”', error: !logged });
  // Show what was heard for every dictation, for long enough to read it. The field note stays subtle.
  const shown = reply.text.length > 600 ? reply.text.slice(0, 600) + '…' : reply.text;
  await toast(idle, note, !logged ? 'text-err' : inserted ? 'text-ok' : 'text-info', shown, Math.min(15000, 4000 + reply.text.length * 30));
}

async function toggle(tab) {
  const config = await settings();
  if (!config.enabled) return;
  const state = await getState();
  if (state.phase === 'recording') return stopDictation();
  if (state.phase === 'idle') return startDictation(tab);
}

async function cancel(message) {
  const state = await getState();
  if (state.phase === 'recording') { try { await offscreen({ type: 'rec-cancel' }); } catch (error) { /* offscreen already gone */ } }
  if (state.phase !== 'idle') await toast(state, '', 'ok');
  await setState({ phase: 'idle', message: message || '', error: false });
}

// ---- transcript log -------------------------------------------------------------------------------
// One editable text; each dictation is its own line. All writes go through this queue so a dictation
// finishing while the side panel is saving an edit cannot overwrite the other.
let transcriptQueue = Promise.resolve();
const serial = job => { const run = transcriptQueue.then(job, job); transcriptQueue = run.catch(() => {}); return run; };
const readTranscript = async () => (await chrome.storage.local.get({ transcript: '' })).transcript;

const appendTranscript = text => serial(async () => {
  const current = await readTranscript();
  const next = (current && !current.endsWith('\n') ? current + '\n' : current) + text;
  await chrome.storage.local.set({ transcript: next });
  return next;
});

// `base` is the text the panel last saw. If dictation was appended since, keep it after the user's edit.
const editTranscript = (value, base) => serial(async () => {
  const current = await readTranscript();
  const next = current !== base && current.startsWith(base) ? value + current.slice(base.length) : value;
  await chrome.storage.local.set({ transcript: next });
  return next;
});

const clearTranscript = () => serial(() => chrome.storage.local.set({ transcript: '' }));

// ---- toolbar icon and right-click menu ----------------------------------------------------------
function createMenus() {
  chrome.contextMenus.removeAll(async () => {
    const { enabled } = await settings();
    chrome.contextMenus.create({ id: 'panel', title: 'Transcripts and controls…', contexts: ['action'] });
    chrome.contextMenus.create({ id: 'enabled', type: 'checkbox', checked: enabled, title: 'Extension enabled', contexts: ['action'] });
    chrome.contextMenus.create({ id: 'settings', title: 'Settings…', contexts: ['action'] });
  });
}

chrome.action.onClicked.addListener(tab => { toggle(tab).catch(error => fail(String(error.message || error), tab?.id)); });

chrome.contextMenus.onClicked.addListener((info, tab) => {
  if (info.menuItemId === 'panel') {
    // Must be called directly from the click so the browser treats it as a user gesture.
    const windowId = tab?.windowId;
    (windowId != null ? chrome.sidePanel.open({ windowId }) : chrome.windows.getLastFocused().then(w => chrome.sidePanel.open({ windowId: w.id }))).catch(() => chrome.runtime.openOptionsPage());
  } else if (info.menuItemId === 'enabled') chrome.storage.local.set({ enabled: !!info.checked });
  else if (info.menuItemId === 'settings') chrome.runtime.openOptionsPage();
});

// ---- wiring --------------------------------------------------------------------------------------
chrome.commands.onCommand.addListener((command, tab) => { if (command === 'toggle-dictation') toggle(tab).catch(error => fail(String(error.message || error), tab?.id)); });

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (message.target === 'offscreen') return;
  (async () => {
    if (message.type === 'toggle') { await toggle(message.tabId != null ? await chrome.tabs.get(message.tabId) : undefined); sendResponse({ ok: true }); }
    else if (message.type === 'rec-limit') { await stopDictation(); sendResponse({ ok: true }); }
    else if (message.type === 'transcript-edit') sendResponse({ ok: true, value: await editTranscript(String(message.value), String(message.base)) });
    else if (message.type === 'transcript-clear') { await clearTranscript(); sendResponse({ ok: true }); }
    else sendResponse({ ok: false });
  })().catch(error => { fail(String(error.message || error), message.tabId); sendResponse({ ok: false }); });
  return true;
});

chrome.storage.onChanged.addListener(async (changes, area) => {
  if (area !== 'local') return;
  if (changes.enabled && changes.enabled.newValue === false) await cancel('Extension turned off.');
  else await updateBadge(await getState());
  if (changes.enabled) chrome.contextMenus.update('enabled', { checked: changes.enabled.newValue !== false }, () => void chrome.runtime.lastError);
});

// Refresh the hover text if the user changes the shortcut (Chrome 130+ reports this).
if (chrome.commands.onChanged) chrome.commands.onChanged.addListener(async () => updateBadge(await getState()));
getState().then(updateBadge);

chrome.runtime.onInstalled.addListener(async () => { await chrome.storage.session.set(IDLE); await updateBadge(IDLE); createMenus(); });
chrome.runtime.onStartup.addListener(async () => { await chrome.storage.session.set(IDLE); await updateBadge(IDLE); createMenus(); });
