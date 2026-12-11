# RDX AI MedNotes

**Self-hosted medical speech-to-text and radiology dictation using [Google MedASR](https://huggingface.co/google/medasr).** Record from a browser, transcribe on your own server, and edit and save notes for later. Designed for people exploring local medical dictation workflows, including radiologists, doctors and medical trainees.

RDX AI MedNotes is a browser-based medical transcription and note-taking project. Run the model on a Mac or Windows server and use a microphone on that computer or another device on your local network. Audio is sent to your server for transcription; model access and downloads require Hugging Face. The application is independent of Google and uses MedASR under its separate model terms.

## Features

- **Medical and radiology dictation:** Start and stop microphone recording to generate editable text from spoken medical notes. The app formats MedASR punctuation and section markers.
- **Self-hosted speech recognition:** Run inference on Apple GPU (MPS), NVIDIA GPU (CUDA), or CPU. The model runs in full precision.
- **Browser-based notes:** Save notes with an ID and timestamps; insert new dictation at the cursor. The editor supports bold, italic, underline, headings, lists, tables, links and code blocks, and pasting from ChatGPT, Claude or other AI tools (rich text or markdown) keeps its structure; and formatting is saved with the note and shown the same on every device and in shared notes.
- **Multiple users:** An administrator creates accounts. Optional, admin-enabled sharing lets signed-in users browse and read one another's saved notes.
- **Push-to-talk:** Hold Shift + Z in the browser, or use the downloadable Mac/Windows helper to dictate while another app is in front.

This project is a prototype for trying self-hosted clinical and radiology speech-to-text workflows. It does not provide a DICOM viewer or a PACS integration. It does not create a final report automatically. Review every transcription and edit it as needed.

> **Before deployment:** This is a basic self-hosted application, not a production-hardened medical system. The first visitor can create the administrator account, the default server listens on all network interfaces, and the SQLite database is not encrypted. Limit network access and secure the host and backups. Review transcriptions before any clinical use. Read [Security and privacy](#security-and-privacy) before using sensitive information.

## Requirements

- A supported Mac with Apple Silicon, or Windows PC, with Python 3.11 and internet access for initial setup and model download.
- An NVIDIA GPU and compatible driver for CUDA, or use CPU. Intel Macs are not currently supported by the provided MedASR/PyTorch installation: current Transformers versions require newer PyTorch releases than the official Intel macOS builds provide.
- A Hugging Face account with access to [google/medasr](https://huggingface.co/google/medasr). Accept the model's terms on that page and create a Hugging Face read token. The model has its own terms and is downloaded separately; model files are not included here.
- Sufficient disk space for the Python dependencies and model. Microphone access must be allowed in each client browser.

## Get started

Download or clone this repository, open a terminal in the extracted project folder, and run the steps for your operating system. Do not copy a virtual environment from another machine.

### macOS (Apple Silicon)

Install Python 3.11 so `python3.11` is available, then:

```bash
./install.sh
.venv/bin/hf auth login
./start.sh --device mps
```

Paste your Hugging Face read token into the login prompt. CPU mode is available with `./start.sh --device cpu`. Use `./start.sh --device auto` for automatic device selection.

### Windows

Install 64-bit Python 3.11 and the Python launcher (`py`), then open **Command Prompt** in the project folder. Choose one installer:

```bat
install-windows-nvidia.bat
```

Or, for CPU:

```bat
install-windows-cpu.bat
```

Then sign in and start the server:

```bat
.venv\Scripts\hf.exe auth login
start-windows.bat --device cuda
```

For CPU, use `start-windows.bat --device cpu`. The NVIDIA installer selects a PyTorch CUDA 12.8 build. A compatible driver and GPU are required; if you need another build, consult the [PyTorch installation selector](https://pytorch.org/get-started/locally/) and install it in this project's `.venv`. To check detection:

```bat
.venv\Scripts\python.exe -c "import torch; print('CUDA available:', torch.cuda.is_available()); print('CUDA build:', torch.version.cuda)"
```

`start-windows.bat --device auto` selects an available device. The generic `install-windows.bat` installs dependencies without selecting an NVIDIA build.

### Create an admin and start dictating

1. On the server computer, open **https://127.0.0.1:8765**. The model may take time to download and load on first use.
2. The first visitor creates the admin username and password. Do this on a trusted network before allowing other devices to connect.
3. Allow microphone access in the browser. Start and stop dictation, edit the resulting note, and click **Save note**. Changes are not saved automatically.
4. Under **Manage users and sharing**, the admin can create individual accounts. Password reset and account deletion are not currently provided in the interface.

The server accepts `--device mps`, `--device cuda`, `--device cpu`, or `--device auto`. The default is `mps`; auto prefers CUDA, then MPS, then CPU. An explicitly requested GPU reports an error if unavailable. The browser shows the selected device. Run `./start.sh --help` or `start-windows.bat --help` for server options.

## Access from another device

The server listens on `0.0.0.0:8765` by default. On a trusted LAN, open `https://SERVER-LAN-IP:8765` from a client device. The server must remain running and reachable, and its firewall must allow the connection. Recordings use the client device's microphone and are sent to the server for inference. One transcription runs at a time; a busy server may require retrying.

To restrict access to the server machine, run `./start.sh --host 127.0.0.1` on Mac or `start-windows.bat --host 127.0.0.1` on Windows.

### HTTPS and browser microphone access

On first launch, the server creates a self-signed `local-cert.pem` and `local-key.pem`. Browsers warn about an untrusted certificate, and microphone access may require the client device to trust the certificate. Transfer **only `local-cert.pem`** to trusted devices and install/trust it using their operating system's certificate settings; never share the private key. Confirm you obtained the certificate from the intended server. Some systems require additional trust settings, and browser behavior varies. An organization-managed certificate may be preferable.

If the server's IP address changes, stop the server, regenerate the certificate and key, restart, and re-establish trust on client devices. Windows uses the Python `cryptography` package to generate a certificate if OpenSSL is unavailable. Certificates are local to each installation and must not be committed.

## Notes and sharing

Each saved note receives a five-character ID and creation and update timestamps. By default, users can only access their own notes. The admin can enable **sharing across all users** in **Manage users and sharing**. While enabled, every signed-in user can browse and read every other user's saved notes by ID or by username; shared notes open read-only, and only their owners can edit or delete them. Disabling sharing blocks future shared-note requests but cannot undo text already viewed or copied.

## Push-to-talk

- With the page focused, hold **Shift + Z** to record and release either key to transcribe.
- For a shortcut while another app is in front, open **Global shortcut** in the note, download the desktop helper to that client device, extract it and run its Mac or Windows launcher. The helper requires Python 3, tkinter and internet access to install its small dependencies on first launch.
- Click **Pair desktop helper**, paste the private code into the helper, and keep the paired browser tab and helper open. The helper checks the server certificate fingerprint from the pairing code. Do not share pairing codes.
- The desktop helper may need microphone and keyboard-monitoring permissions. Shift + Z may also type an uppercase Z in the other app. If sending fails, the helper retains the recording in memory for retry; closing it discards that recording. Users must save the note after transcription.

The helper is a Python utility, not a packaged installer. It must be run on each device using the global shortcut. Its downloaded README includes a prompt for a coding assistant to help with setup.

## API and browser extension

The server includes a token-authenticated HTTP API, and a Chromium browser extension that uses it to dictate into any text field on any website.

### Enable the API and create a token

The API is on by default. The admin can turn it off under **Manage users and sharing → Enable the API and browser extension**; while off, every token request is refused. The browser extension creates its own token when you sign in. For scripts and other tools, each user can create tokens in the sidebar under **API & browser extension**: choose **Create token** and copy it immediately, because only a hash is stored and it is shown once. Tokens can be revoked at any time, and each user can hold up to 10. A token gives the same access as that user's account for the endpoints below, so treat it like a password.

### Install the extension

1. In MedNotes, open **API & browser extension** and click **Download browser extension**, then unzip it.
2. In Chrome, Edge or Brave open `chrome://extensions` (or `edge://extensions`), enable **Developer mode**, click **Load unpacked**, and choose the unzipped folder. Chrome 116 or newer is required. Firefox and Safari are not supported.
3. Open the extension's **Settings**. Enter the **server URL** (for example `https://192.168.1.20:8765`, or `https://127.0.0.1:8765` on the server computer), then your MedNotes **username and password** and click **Sign in**. The browser asks to allow the extension to contact that one server, and the extension receives its own API token automatically. Your password is sent to your server once and is never stored. **Sign out** revokes the token on the server. If you prefer, expand **Use an API token instead** and paste a token you created in the web app.
4. Click **Allow microphone** once.
5. Click into any text field, then **left-click the toolbar icon** (or press **Alt+Shift+D**, Option+Shift+D on Mac) to start, speak, and left-click again to stop. The text is typed into the field and is also added to your saved transcript. A small toast on the page shows what was heard for a few seconds (click it to dismiss), with a subtle note saying whether it went into a field; it stays longer for longer text. Password fields are never filled. Change the shortcut at `chrome://extensions/shortcuts`. Hovering over the toolbar icon shows what a click does and the current shortcut.
6. **Right-click the toolbar icon** for a menu: **Transcripts and controls** opens a side panel, **Extension enabled** turns the extension on or off, and **Settings** reopens the settings page.

When the extension is off it does nothing and the badge shows OFF. The server URL is configurable, so each computer can point at the server's own LAN address. The server only accepts `localhost` or an IPv4 address and its own port, as with the web app. Because the server uses a self-signed certificate, the browser must trust it: open the server URL in a normal tab once and accept the certificate, or install `local-cert.pem` as described above. The extension only asks for access to the pages you start dictation on (`activeTab`) and to the single server you configure. The token is stored in this browser's local extension storage and is not synced.

Pages the browser does not allow extensions to script (such as `chrome://` pages and the Chrome Web Store) and canvas-based editors like Google Docs cannot receive typed text. The dictation is still saved to your transcript, and you can copy it from there.

### The transcript

Every dictation, whether or not it could be typed into a page, is added to one editable transcript, each on its own line. It is kept in this browser's local extension storage across tabs, restarts and sessions until you discard it. Open it from the right-click menu (**Transcripts and controls**). In the panel you can edit the text directly, **Copy all** (the whole text goes to the clipboard), or **Discard all** (click twice to confirm). A dictation that finishes while you are editing is added without overwriting your changes. The transcript is stored unencrypted on this computer and is not sent to the server or synced; discard it when it contains patient information you no longer need.

### HTTP API

All endpoints are under `/api/v1`, use `Authorization: Bearer <token>`, return JSON, and allow cross-origin requests with CORS. Use `-k` with curl, or trust the certificate.

| Method and path | Purpose |
| --- | --- |
| `POST /api/v1/login` | No token needed. JSON body `username` and `password` (and optional `name`); returns a new token. Refused when the request carries a web page's `Origin`, so only extensions and non-browser clients can use it. |
| `POST /api/v1/logout` | Revokes the token used for the request. |
| `GET /api/v1/status` | Check the token; returns the user name and the model state. |
| `POST /api/v1/transcribe` | Send a WAV (or other `soundfile`-readable) recording as the request body; returns `{"text": "..."}`. Responds `503` if the model is not ready or is busy. |
| `GET /api/v1/notes` | List your notes. |
| `GET /api/v1/notes/<id>` | Read one of your notes (plain text and sanitized HTML). |
| `POST /api/v1/notes` | Create a note, or update one by passing `id`. JSON body: `title` and either `content_html` or `content`. |

```bash
curl -k -H "Authorization: Bearer $TOKEN" https://SERVER-IP:8765/api/v1/status
curl -k -H "Authorization: Bearer $TOKEN" -H "Content-Type: audio/wav" --data-binary @dictation.wav https://SERVER-IP:8765/api/v1/transcribe
```

## Security and privacy

- Sign-in attempts are throttled: after 10 failed attempts from one address in 5 minutes, further attempts from that address (web app and API) are refused for a few minutes. Users sharing one address can lock each other out briefly.
- API tokens grant access to a user's notes and to transcription. Create them only for devices you trust, revoke any that are lost, and disable the API if you do not need it.
- Treat this as a trusted-network prototype, not an internet-facing service. There is no built-in password reset or account deletion UI.
- The database `medasr.sqlite3` contains note text and password hashes and uses SQLite WAL. It is **not encrypted**. Protect the server account, disks and backups. Stop the server before copying the database, or use a SQLite-aware backup method that accounts for the WAL.
- The server creates a self-signed TLS certificate, and the first visitor can create the administrator account. Restrict access during setup. Grant access only to trusted users and devices.
- Sharing, when enabled, exposes all users' saved notes to every signed-in account. This is not per-note or per-user permission control.
- Session cookies expire after 12 hours or a server restart. Never commit your database, keys, certificate, environment, tokens or model files.

## Frequently asked questions

### Is this a medical dictation and radiology speech-to-text tool?

Yes. It uses Google MedASR to transcribe microphone recordings into editable notes. It can be explored for radiology reporting and other medical dictation workflows; accuracy varies with the speaker, recording and terminology.

### Can I run medical speech recognition locally?

The model runs on the server computer you set up, and clients on your local network send recordings to that server. Initial installation, Hugging Face authentication and downloading the model require internet access. Do not assume an existing installation is offline without checking its local configuration.

### Is dictation real-time?

Recording uses a start/stop workflow: the app transcribes after recording stops. The optional desktop helper provides push-to-talk, but does not stream live transcription.

### Can multiple doctors use one server?

An administrator can create separate user accounts. Sharing is disabled by default; when enabled, all signed-in users can read each other's saved notes. Only one transcription runs at a time.

### Does this include Google MedASR or allow unrestricted use of the model?

The model weights are not bundled. Each deployer must obtain access through Hugging Face and follow the model's separate terms. The application's own license is a separate matter.

## Model and code terms

Google MedASR is a separate gated model governed by its own terms. Review and accept those terms before downloading or using it. This repository does not include the model weights. No license for the application code has been specified yet; making a repository public does not by itself grant an open-source license.
