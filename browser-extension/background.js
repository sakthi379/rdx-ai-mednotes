// Service worker: owns the dictation state machine.
//   idle -> recording -> transcribing -> idle
// Recording and uploading happen in the offscreen document; this worker coordinates, inserts the text
// into the page the user was in, and falls back to the clipboard when it cannot.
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
    reasons: ['USER_MEDIA', 'CLIPBOARD'],
    justification: 'Record dictation from the microphone and copy transcribed text to the clipboard.'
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

// Fallback when the offscreen document cannot reach the clipboard: copy from the page the user is in.
async function pageCopyText(text) {
  try { await navigator.clipboard.writeText(text); return true; } catch (error) { /* fall through */ }
  const box = document.createElement('textarea');
  box.value = text;
  box.style.cssText = 'position:fixed;opacity:0;left:-9999px';
  document.body.appendChild(box);
  box.select();
  const ok = document.execCommand('copy');
  box.remove();
  return ok;
}

function pageToast(message, kind) {
  const ID = '__mednotes_toast';
  document.getElementById(ID)?.remove();
  if (!message) return;
  const host = document.createElement('div');
  host.id = ID;
  host.style.cssText = 'all:initial;position:fixed;z-index:2147483647;right:16px;bottom:16px;';
  const root = host.attachShadow({ mode: 'closed' });
  const colors = { rec: '#d63c3c', busy: '#2563eb', ok: '#15803d', err: '#b45309' };
  const pill = document.createElement('div');
  pill.setAttribute('role', 'status');
  pill.textContent = message;
  pill.style.cssText = 'font:600 13px/1.4 -apple-system,BlinkMacSystemFont,Segoe UI,sans-serif;color:#fff;padding:9px 14px;border-radius:999px;box-shadow:0 6px 24px rgba(0,0,0,.3);max-width:340px;background:' + (colors[kind] || '#334155');
  root.appendChild(pill);
  document.documentElement.appendChild(host);
  if (kind === 'ok' || kind === 'err') setTimeout(() => host.remove(), kind === 'err' ? 6000 : 3000);
}

async function toast(state, message, kind) {
  if (state.tabId == null) return;
  try { await chrome.scripting.executeScript({ target: { tabId: state.tabId, frameIds: [0] }, func: pageToast, args: [message, kind] }); } catch (error) { /* page not scriptable */ }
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
  const idle = await setState({ phase: 'idle', message: 'Inserted: ' + reply.text.slice(0, 80), error: false });
  let inserted = false;
  if (state.tabId != null && state.frameId != null) {
    try {
      const [result] = await chrome.scripting.executeScript({ target: { tabId: state.tabId, frameIds: [state.frameId] }, func: pageInsertText, args: [reply.text] });
      inserted = !!(result && result.result);
    } catch (error) { /* tab navigated or closed */ }
  }
  if (inserted) return toast(idle, '✓ Dictation added', 'ok');
  let copied = await offscreen({ type: 'copy', text: reply.text });
  if (!(copied && copied.ok) && state.tabId != null) {
    try {
      const [result] = await chrome.scripting.executeScript({ target: { tabId: state.tabId, frameIds: [0] }, func: pageCopyText, args: [reply.text] });
      copied = { ok: !!(result && result.result) };
    } catch (error) { /* tab navigated or closed */ }
  }
  const note = copied && copied.ok ? 'No text field was focused, so the dictation was copied to your clipboard.' : 'Could not insert the text: ' + reply.text.slice(0, 120);
  await setState({ message: note });
  await toast(idle, note, 'err');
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

// ---- wiring --------------------------------------------------------------------------------------
chrome.commands.onCommand.addListener((command, tab) => { if (command === 'toggle-dictation') toggle(tab).catch(error => fail(String(error.message || error), tab?.id)); });

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (message.target === 'offscreen') return;
  (async () => {
    if (message.type === 'toggle') await toggle(message.tabId != null ? await chrome.tabs.get(message.tabId) : undefined);
    else if (message.type === 'rec-limit') await stopDictation();
    sendResponse({ ok: true });
  })().catch(error => { fail(String(error.message || error), message.tabId); sendResponse({ ok: false }); });
  return true;
});

chrome.storage.onChanged.addListener(async (changes, area) => {
  if (area !== 'local') return;
  if (changes.enabled && changes.enabled.newValue === false) await cancel('Extension turned off.');
  else await updateBadge(await getState());
});

chrome.runtime.onInstalled.addListener(async () => { await chrome.storage.session.set(IDLE); await updateBadge(IDLE); });
chrome.runtime.onStartup.addListener(async () => { await chrome.storage.session.set(IDLE); await updateBadge(IDLE); });
