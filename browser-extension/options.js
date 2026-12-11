const $ = id => document.getElementById(id);
const DEFAULT_PORT = '8765';

function say(id, text, kind) { const el = $(id); el.textContent = text; el.className = kind || ''; }

// Accepts "192.168.1.20", "192.168.1.20:8765", "https://host:8765/" and returns a clean origin.
function normalizeUrl(raw) {
  let value = raw.trim();
  if (!value) throw new Error('Enter your server URL.');
  if (!/^[a-z][a-z0-9+.-]*:\/\//i.test(value)) value = 'https://' + value;
  const url = new URL(value);
  if (url.protocol !== 'https:' && url.protocol !== 'http:') throw new Error('The URL must start with https:// (or http://).');
  if (!url.port) url.port = DEFAULT_PORT;
  return url.origin;
}

function networkMessage(origin) {
  return 'Could not reach ' + origin + '. Check the address, that the server is running and reachable from this computer, and that this browser trusts its certificate (see the note below).';
}

// Asking for access to the server must happen directly in a click handler.
async function allowServer(origin) {
  const granted = await chrome.permissions.request({ origins: [origin + '/*'] });
  if (!granted) throw new Error('Access to ' + origin + ' was not allowed, so the extension cannot reach your server.');
}

async function api(origin, path, { token, body } = {}) {
  let response;
  try {
    response = await fetch(origin + path, {
      method: body ? 'POST' : 'GET',
      headers: { ...(token ? { Authorization: 'Bearer ' + token } : {}), ...(body ? { 'Content-Type': 'application/json' } : {}) },
      body: body ? JSON.stringify(body) : undefined
    });
  } catch (error) { throw new Error(networkMessage(origin)); }
  let data = {};
  try { data = await response.json(); } catch (error) { /* not JSON */ }
  if (!response.ok) { const error = new Error(data.error || 'The server returned status ' + response.status + '.'); error.status = response.status; throw error; }
  return data;
}

async function checkConnection(origin, token) {
  let data;
  try { data = await api(origin, '/api/v1/status', { token }); }
  catch (error) {
    if (error.status === 401) throw new Error('The server rejected this token. Sign in again.');
    throw error;
  }
  const model = data.model || {};
  return 'Connected as ' + data.user + '. Model: ' + (model.message || model.status || 'unknown') + (model.status === 'ready' ? '' : ' (not ready yet)');
}

function showAccount({ token, username }) {
  const signedIn = !!token;
  $('signedOut').hidden = signedIn;
  $('signedIn').hidden = !signedIn;
  $('who').textContent = signedIn ? (username ? 'Signed in as ' + username : 'Connected with an API token') : '';
}

async function load() {
  const { serverUrl = '', token = '', username = '' } = await chrome.storage.local.get({ serverUrl: '', token: '', username: '' });
  $('serverUrl').value = serverUrl;
  showAccount({ token, username });
  const key = (await chrome.commands.getAll()).find(c => c.name === 'toggle-dictation')?.shortcut;
  $('shortcut').textContent = key || 'unassigned shortcut';
}

$('loginForm').onsubmit = async event => {
  event.preventDefault();
  say('result', '');
  let origin;
  try { origin = normalizeUrl($('serverUrl').value); } catch (error) { return say('result', error.message, 'error'); }
  const username = $('username').value.trim(), password = $('password').value;
  if (!username || !password) return say('result', 'Enter your MedNotes username and password.', 'error');
  $('signIn').disabled = true;
  try {
    await allowServer(origin);
    say('result', 'Signing in…');
    const data = await api(origin, '/api/v1/login', { body: { username, password, name: 'Browser extension' } });
    await chrome.storage.local.set({ serverUrl: origin, token: data.token, username: data.username });
    $('serverUrl').value = origin;
    $('password').value = '';
    showAccount({ token: data.token, username: data.username });
    try { say('result', await checkConnection(origin, data.token), 'ok'); } catch (error) { say('result', 'Signed in, but: ' + error.message, 'error'); }
  } catch (error) { say('result', error.message, 'error'); }
  finally { $('signIn').disabled = false; }
};

$('saveToken').onclick = async () => {
  say('result', '');
  try {
    const origin = normalizeUrl($('serverUrl').value), token = $('token').value.trim();
    if (!token) throw new Error('Paste an API token from the MedNotes web app.');
    await allowServer(origin);
    await chrome.storage.local.set({ serverUrl: origin, token, username: '' });
    $('serverUrl').value = origin;
    $('token').value = '';
    showAccount({ token, username: '' });
    try { say('result', 'Saved. ' + await checkConnection(origin, token), 'ok'); } catch (error) { say('result', 'Saved, but: ' + error.message, 'error'); }
  } catch (error) { say('result', error.message, 'error'); }
};

$('test').onclick = async () => {
  say('result', 'Testing…');
  try {
    const { serverUrl, token } = await chrome.storage.local.get({ serverUrl: '', token: '' });
    say('result', await checkConnection(serverUrl, token), 'ok');
  } catch (error) { say('result', error.message, 'error'); }
};

$('signOut').onclick = async () => {
  const { serverUrl, token } = await chrome.storage.local.get({ serverUrl: '', token: '' });
  // Revoke the token on the server so a signed-out browser leaves no working credential behind.
  try { await api(serverUrl, '/api/v1/logout', { token, body: {} }); } catch (error) { /* server unreachable: still sign out locally */ }
  await chrome.storage.local.set({ token: '', username: '' });
  showAccount({ token: '' });
  say('result', 'Signed out.', 'ok');
};

$('showToken').onclick = () => {
  const show = $('token').type === 'password';
  $('token').type = show ? 'text' : 'password';
  $('showToken').textContent = show ? 'Hide token' : 'Show token';
  $('showToken').setAttribute('aria-pressed', show);
};

$('mic').onclick = async () => {
  say('micResult', 'Waiting for permission…');
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    stream.getTracks().forEach(track => track.stop());
    say('micResult', 'Microphone access granted.', 'ok');
  } catch (error) {
    say('micResult', error.name === 'NotAllowedError' ? 'Microphone access was blocked. Allow it for this extension in your browser’s site settings, then try again.' : 'Could not use the microphone: ' + error.message, 'error');
  }
};

load();
