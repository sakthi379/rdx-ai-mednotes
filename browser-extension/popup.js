const $ = id => document.getElementById(id);
const DEFAULTS = { enabled: true, serverUrl: '', token: '', username: '' };
let current = { phase: 'idle' }, config = { ...DEFAULTS };

function render() {
  $('enabled').checked = config.enabled;
  $('server').textContent = config.serverUrl && config.token ? (config.username ? config.username + ' · ' : '') + config.serverUrl : 'Not signed in yet.';
  const button = $('toggle');
  button.classList.toggle('rec', current.phase === 'recording');
  button.classList.toggle('primary', current.phase !== 'recording');
  button.textContent = current.phase === 'recording' ? '■  Stop & transcribe' : current.phase === 'transcribing' ? 'Transcribing…' : '●  Start dictation';
  button.disabled = !config.enabled || current.phase === 'transcribing';
  const status = $('status');
  status.textContent = !config.enabled ? 'The extension is off.' : current.message || (config.serverUrl && config.token ? 'Click into a text field on a page, then start dictation.' : 'Open Settings to enter your server URL and sign in.');
  status.className = current.error ? 'error' : '';
}

async function load() {
  config = { ...DEFAULTS, ...(await chrome.storage.local.get(DEFAULTS)) };
  current = { phase: 'idle', ...(await chrome.storage.session.get(['phase', 'message', 'error'])) };
  const key = (await chrome.commands.getAll()).find(c => c.name === 'toggle-dictation')?.shortcut;
  $('shortcut').textContent = key ? 'Shortcut: ' + key + ' starts and stops dictation. Change it at chrome://extensions/shortcuts.' : 'No keyboard shortcut is set. Assign one at chrome://extensions/shortcuts.';
  render();
}

$('enabled').onchange = async () => { await chrome.storage.local.set({ enabled: $('enabled').checked }); };
$('toggle').onclick = async () => {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  chrome.runtime.sendMessage({ type: 'toggle', tabId: tab ? tab.id : null });
  window.close();
};
$('settings').onclick = event => { event.preventDefault(); chrome.runtime.openOptionsPage(); window.close(); };

chrome.storage.onChanged.addListener(async () => { await load(); });
load();
