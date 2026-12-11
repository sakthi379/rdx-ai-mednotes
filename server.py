#!/usr/bin/env python3
"""Local MedASR dictation server with private SQLite notes."""
import argparse
import datetime
import hashlib
import hmac
import html
import io
import ipaddress
import json
import os
import re
import secrets
import socket
import sqlite3
import ssl
import string
import subprocess
import threading
import time
import zipfile
from html.parser import HTMLParser
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from devices import resolve_device

ROOT = Path(__file__).resolve().parent
DB = ROOT / 'medasr.sqlite3'
MAX_AUDIO = 64 * 1024 * 1024
MAX_JSON = 2 * 1024 * 1024
state = {'status': 'loading', 'message': 'Loading MedASR on Apple GPU…'}
recognizer = None
inference_lock = threading.Lock()
sessions = {}
session_lock = threading.Lock()
pairings = {}
pairing_lock = threading.Lock()
login_failures = {}
login_lock = threading.Lock()
LOGIN_WINDOW, LOGIN_MAX_FAILURES = 300, 10


def login_throttled(client):
    """True when this client address has failed to sign in too many times recently."""
    now = time.time()
    with login_lock:
        recent = [t for t in login_failures.get(client, []) if now - t < LOGIN_WINDOW]
        login_failures[client] = recent
        return len(recent) >= LOGIN_MAX_FAILURES


def login_failed(client):
    with login_lock:
        login_failures.setdefault(client, []).append(time.time())


def new_api_token(db, user_id, name):
    """Create an API token for a user. Must run inside a BEGIN IMMEDIATE transaction."""
    if db.execute('SELECT COUNT(*) FROM api_tokens WHERE user_id=?', (user_id,)).fetchone()[0] >= 10:
        raise ValueError('You have 10 API tokens already. Revoke one in the MedNotes web app first.')
    token = 'mna_' + secrets.token_urlsafe(32)
    token_id = db.execute('INSERT INTO api_tokens (user_id,name,token_hash) VALUES (?,?,?)', (user_id, name, hashlib.sha256(token.encode()).hexdigest())).lastrowid
    return token_id, token


def recognize_audio(audio_bytes):
    if state['status'] != 'ready':
        raise RuntimeError('The model is not ready yet.')
    if not inference_lock.acquire(blocking=False):
        raise RuntimeError('Another transcription is in progress; try again.')
    try:
        import librosa
        import soundfile as sf
        data, rate = sf.read(io.BytesIO(audio_bytes), dtype='float32', always_2d=True)
        if not len(data) or rate < 8000 or rate > 192000:
            raise ValueError('Invalid audio recording.')
        audio = data.mean(axis=1)
        if rate != 16000:
            audio = librosa.resample(audio, orig_sr=rate, target_sr=16000)
        result = recognizer({'array': audio, 'sampling_rate': 16000}, chunk_length_s=20, stride_length_s=2)
        return format_transcript(result['text'])
    finally:
        inference_lock.release()


def format_transcript(text):
    """Render MedASR's spoken punctuation and section markers as report text."""
    text = re.sub(r'</?s>|<\|endoftext\|>', '', text, flags=re.IGNORECASE)
    tokens = {'period': '.', 'comma': ',', 'colon': ':', 'semicolon': ';',
              'question mark': '?', 'exclamation mark': '!',
              'new paragraph': '\n\n', 'new line': '\n'}
    text = re.sub(r'\{([^{}]+)\}', lambda m: tokens.get(m.group(1).strip().lower(), m.group(0)), text)
    text = re.sub(r'\s*\[([A-Za-z][A-Za-z /-]{0,60})\]\s*', lambda m: '\n\n' + m.group(1).strip().upper() + ': ', text)
    text = re.sub(r'[ \t]+([.,:;?!])', r'\1', text)
    text = re.sub(r':\s*:', ':', text)
    text = re.sub(r'([^\s\n])\n', r'\1\n', text)
    text = re.sub(r'[ \t]*\n[ \t]*', '\n', text)
    text = re.sub(r'\n{3,}', '\n\n', text)
    return text.strip()


RICH_TAGS = {'b', 'strong', 'i', 'em', 'u', 's', 'strike', 'del', 'br', 'p', 'div', 'ul', 'ol', 'li',
             'h1', 'h2', 'h3', 'blockquote', 'hr', 'a', 'pre', 'code',
             'table', 'thead', 'tbody', 'tfoot', 'tr', 'th', 'td'}
RICH_ALIASES = {'strong': 'b', 'em': 'i', 'strike': 's', 'del': 's'}
RICH_BLOCKS = {'p', 'div', 'ul', 'ol', 'li', 'h1', 'h2', 'h3', 'blockquote', 'hr', 'pre', 'table', 'tr'}
RICH_CELLS = {'th', 'td'}


def safe_href(value):
    value = (value or '').strip()
    if re.search(r'[\x00-\x20\x7f]', value) or len(value) > 2000:
        return None
    return value if re.match(r'(?i)(https?://|mailto:)\S+$', value) else None
RICH_DROP = {'script', 'style', 'template', 'noscript', 'iframe', 'object', 'embed', 'head', 'title', 'textarea'}


class RichSanitizer(HTMLParser):
    """Whitelist sanitizer for note formatting: keeps a few tags, strips every attribute."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.plain, self.stack, self.skip = [], [], [], 0

    def newline(self):
        if self.plain and not ''.join(self.plain[-2:]).endswith('\n'):
            self.plain.append('\n')

    def handle_starttag(self, tag, attrs):
        if tag in RICH_DROP:
            self.skip += 1
            return
        if self.skip or tag not in RICH_TAGS:
            return
        tag = RICH_ALIASES.get(tag, tag)
        if tag == 'a':
            href = safe_href(dict(attrs).get('href'))
            if not href:
                return  # keep the link text, drop the link
            self.out.append(f'<a href="{html.escape(href, quote=True)}">')
            self.stack.append('a')
            return
        if tag in RICH_CELLS and self.plain and not self.plain[-1].endswith('\n'):
            self.plain.append('\t')
        if tag in ('br', 'hr'):
            self.out.append(f'<{tag}>')
            self.plain.append('\n')
            return
        if tag in RICH_BLOCKS:
            self.newline()
        self.out.append(f'<{tag}>')
        self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        if tag in ('br', 'hr'):
            self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag in RICH_DROP:
            self.skip = max(0, self.skip - 1)
            return
        if self.skip or tag not in RICH_TAGS:
            return
        tag = RICH_ALIASES.get(tag, tag)
        if tag not in self.stack:
            return
        while self.stack:
            top = self.stack.pop()
            self.out.append(f'</{top}>')
            if top in RICH_BLOCKS:
                self.newline()
            if top == tag:
                break

    def handle_data(self, data):
        if self.skip:
            return
        self.out.append(html.escape(data, quote=False))
        self.plain.append(data)

    def result(self):
        while self.stack:
            self.out.append(f'</{self.stack.pop()}>')
        return ''.join(self.out), ''.join(self.plain).replace('\xa0', ' ').strip('\n')


def sanitize_rich(markup):
    parser = RichSanitizer()
    parser.feed(markup)
    parser.close()
    return parser.result()


def save_note(user, data):
    """Create or update a note for `user`; shared by the web UI and the token API."""
    title, content, note_id = data.get('title'), data.get('content'), data.get('id')
    content_html = data.get('content_html')
    if content_html is not None:
        if not isinstance(content_html, str) or len(content_html) > 1000000:
            raise ValueError('Invalid note title or text.')
        # Never trust client markup: re-sanitize, and derive the plain text from it.
        content_html, content = sanitize_rich(content_html)
    if not isinstance(title, str) or len(title.strip()) > 200 or not isinstance(content, str) or len(content) > 1000000:
        raise ValueError('Invalid note title or text.')
    title = title.strip() or 'Untitled note'
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if note_id is None:
            note_id = db.execute('INSERT INTO notes (user_id,title,content,content_html,public_id) VALUES (?,?,?,?,?)', (user['id'], title, content, content_html, new_note_id(db))).lastrowid
        elif type(note_id) is int:
            result = db.execute('UPDATE notes SET title=?,content=?,content_html=?,updated_at=CURRENT_TIMESTAMP WHERE id=? AND user_id=?', (title, content, content_html, note_id, user['id']))
            if not result.rowcount:
                return None
        else:
            raise ValueError('Invalid note ID.')
        return dict(db.execute('SELECT id, public_id, title, created_at, updated_at FROM notes WHERE id=? AND user_id=?', (note_id, user['id'])).fetchone())


def connect():
    db = sqlite3.connect(DB, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    db.execute('PRAGMA busy_timeout=15000')
    return db


def init_db():
    # Create with owner-only permissions from the outset; WAL files inherit these permissions.
    fd = os.open(DB, os.O_CREAT | os.O_RDWR, 0o600)
    os.close(fd)
    with connect() as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.executescript('''
          CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY, username TEXT NOT NULL COLLATE NOCASE UNIQUE,
            password_hash TEXT NOT NULL, is_admin INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
          );
          CREATE TABLE IF NOT EXISTS notes (
            id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            title TEXT NOT NULL, content TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
          );
          CREATE INDEX IF NOT EXISTS notes_user_updated ON notes(user_id, updated_at DESC);
          CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
          INSERT OR IGNORE INTO app_settings (key, value) VALUES ('note_sharing', '0');
          INSERT OR IGNORE INTO app_settings (key, value) VALUES ('api_enabled', '1');
          CREATE TABLE IF NOT EXISTS api_tokens (
            id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            name TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, last_used_at TEXT
          );
        ''')
        # Serialize migration and ID assignment across simultaneous starts.
        db.execute('BEGIN IMMEDIATE')
        if 'public_id' not in {row['name'] for row in db.execute('PRAGMA table_info(notes)')}:
            db.execute('ALTER TABLE notes ADD COLUMN public_id TEXT')
        if 'content_html' not in {row['name'] for row in db.execute('PRAGMA table_info(notes)')}:
            # NULL for notes saved before rich text existed; those render as plain text.
            db.execute('ALTER TABLE notes ADD COLUMN content_html TEXT')
        db.execute('CREATE UNIQUE INDEX IF NOT EXISTS notes_public_id ON notes(public_id)')
        for row in db.execute('SELECT id FROM notes WHERE public_id IS NULL').fetchall():
            db.execute('UPDATE notes SET public_id=? WHERE id=?', (new_note_id(db), row['id']))


def new_note_id(db):
    alphabet = string.ascii_uppercase + string.digits
    for _ in range(100):
        candidate = ''.join(secrets.choice(alphabet) for _ in range(5))
        if not db.execute('SELECT 1 FROM notes WHERE public_id=?', (candidate,)).fetchone():
            return candidate
    raise RuntimeError('Could not allocate a unique note ID.')


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.scrypt(password.encode('utf-8'), salt=bytes.fromhex(salt), n=16384, r=8, p=1).hex()
    return salt + '$' + digest


def check_password(password, stored):
    return hmac.compare_digest(password_hash(password, stored.split('$')[0]), stored)


def load_model(device):
    global recognizer
    try:
        import torch
        requested_device = device
        device = resolve_device(device, torch)
        state.update(message=f'Loading MedASR on {device.upper()}…')
        print(f'Loading MedASR on {device.upper()} (requested: {requested_device}).', flush=True)
        from transformers import pipeline
        recognizer = pipeline('automatic-speech-recognition', model='google/medasr', device=device)
        state.update(status='ready', message=f'Ready · {device.upper()}')
    except Exception as exc:
        state.update(status='error', message=str(exc))
        print(f'Model loading failed: {exc}', flush=True)


class Handler(BaseHTTPRequestHandler):
    cors = False  # set for /api/v1 requests, which use bearer tokens rather than cookies

    def send_data(self, code, data, content_type, cookie=None, disposition=None):
        self.send_response(code)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        if self.cors:
            self.send_header('Access-Control-Allow-Origin', '*')
        if cookie is not None:
            self.send_header('Set-Cookie', cookie)
        if disposition is not None:
            self.send_header('Content-Disposition', disposition)
        self.end_headers()
        self.wfile.write(data)

    def json(self, code, obj, cookie=None):
        self.send_data(code, json.dumps(obj).encode(), 'application/json; charset=utf-8', cookie)

    def valid_host(self):
        host = self.headers.get('Host', '')
        try:
            parsed = urlsplit('https://' + host)
            if parsed.port != self.server.server_port or parsed.username or parsed.password:
                return False
            if parsed.hostname == 'localhost':
                return True
            return ipaddress.ip_address(parsed.hostname).version == 4
        except (ValueError, TypeError):
            return False

    def valid_origin(self):
        return self.valid_host() and self.headers.get('Origin', '') == 'https://' + self.headers.get('Host', '')

    def user(self):
        try:
            cookies = SimpleCookie(self.headers.get('Cookie', ''))
            token = cookies['medasr_session'].value
        except (KeyError, ValueError):
            return None
        with session_lock:
            session = sessions.get(token)
            if not session or session[1] < time.time():
                sessions.pop(token, None)
                return None
            user_id = session[0]
        with connect() as db:
            user = db.execute('SELECT id, username, is_admin FROM users WHERE id=?', (user_id,)).fetchone()
        return dict(user) if user else None

    def read_body(self, limit):
        try:
            size = int(self.headers.get('Content-Length', '0'))
        except ValueError:
            raise ValueError('Invalid request size.')
        if size <= 0 or size > limit:
            raise ValueError('Request is empty or too large.')
        return self.rfile.read(size)

    def read_json(self):
        try:
            value = json.loads(self.read_body(MAX_JSON))
        except (ValueError, UnicodeDecodeError):
            raise ValueError('Invalid or oversized request.')
        if not isinstance(value, dict):
            raise ValueError('Invalid request.')
        return value

    def credentials(self, data):
        username, password = data.get('username'), data.get('password')
        if not isinstance(username, str) or not 1 <= len(username.strip()) <= 64:
            raise ValueError('Username must contain 1–64 characters.')
        if not isinstance(password, str) or not 8 <= len(password) <= 256:
            raise ValueError('Password must contain 8–256 characters.')
        return username.strip(), password

    def do_GET(self):
        if not self.valid_host():
            return self.json(403, {'error': 'Invalid host.'})
        if self.path == '/':
            return self.send_data(200, (ROOT / 'web' / 'index.html').read_bytes(), 'text/html; charset=utf-8')
        if self.path.startswith('/api/v1/'):
            return self.api_v1('GET')
        if self.path == '/api/session':
            with connect() as db:
                setup = db.execute('SELECT 1 FROM users LIMIT 1').fetchone() is None
                sharing = db.execute("SELECT value FROM app_settings WHERE key='note_sharing'").fetchone()[0] == '1'
                api = db.execute("SELECT value FROM app_settings WHERE key='api_enabled'").fetchone()[0] == '1'
            return self.json(200, {'setup_required': setup, 'user': self.user(), 'sharing_enabled': sharing, 'api_enabled': api})
        user = self.user()
        if not user:
            return self.json(401, {'error': 'Please sign in.'})
        if self.path == '/api/helper/download':
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
                for name in ('helper.py', 'requirements.txt', 'Start-Mac.command', 'Start-Windows.bat', 'README.txt'):
                    archive.write(ROOT / 'desktop-helper' / name, 'RDX-AI-MedNotes-Helper/' + name)
            return self.send_data(200, buffer.getvalue(), 'application/zip', disposition='attachment; filename="RDX-AI-MedNotes-Helper.zip"')
        if self.path == '/api/extension/download':
            buffer = io.BytesIO()
            base = ROOT / 'browser-extension'
            with zipfile.ZipFile(buffer, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
                for path in sorted(base.rglob('*')):
                    if path.is_file() and not any(part.startswith('.') for part in path.relative_to(base).parts):
                        archive.write(path, 'RDX-AI-MedNotes-Extension/' + path.relative_to(base).as_posix())
            return self.send_data(200, buffer.getvalue(), 'application/zip', disposition='attachment; filename="RDX-AI-MedNotes-Extension.zip"')
        if self.path == '/api/tokens':
            with connect() as db:
                tokens = [dict(row) for row in db.execute('SELECT id, name, created_at, last_used_at FROM api_tokens WHERE user_id=? ORDER BY id DESC', (user['id'],))]
            return self.json(200, {'tokens': tokens})
        if self.path == '/api/status':
            return self.json(200, state.copy())
        if self.path == '/api/notes':
            with connect() as db:
                notes = [dict(row) for row in db.execute('SELECT id, public_id, title, created_at, updated_at FROM notes WHERE user_id=? ORDER BY updated_at DESC, id DESC', (user['id'],))]
            return self.json(200, {'notes': notes})
        if self.path.startswith('/api/notes/'):
            try:
                note_id = int(self.path.removeprefix('/api/notes/'))
            except ValueError:
                return self.json(404, {'error': 'Note not found.'})
            with connect() as db:
                note = db.execute('SELECT id, public_id, title, content, content_html, created_at, updated_at FROM notes WHERE id=? AND user_id=?', (note_id, user['id'])).fetchone()
            return self.json(200, dict(note)) if note else self.json(404, {'error': 'Note not found.'})
        if self.path == '/api/users' and user['is_admin']:
            with connect() as db:
                users = [dict(row) for row in db.execute('SELECT id, username, is_admin, created_at FROM users ORDER BY id')]
            return self.json(200, {'users': users})
        return self.json(404, {'error': 'Not found.'})

    def do_OPTIONS(self):
        # CORS preflight for the token API only; the cookie-based web app is same-origin.
        if not self.valid_host() or not self.path.startswith('/api/v1/'):
            return self.json(403, {'error': 'Invalid request.'})
        self.send_response(204)
        for name, value in (('Access-Control-Allow-Origin', '*'), ('Access-Control-Allow-Methods', 'GET, POST, OPTIONS'),
                            ('Access-Control-Allow-Headers', 'Authorization, Content-Type'), ('Access-Control-Allow-Private-Network', 'true'),
                            ('Access-Control-Max-Age', '600'), ('Content-Length', '0')):
            self.send_header(name, value)
        self.end_headers()

    def do_POST(self):
        if self.path.startswith('/api/v1/'):
            if not self.valid_host():
                return self.json(403, {'error': 'Invalid host.'})
            try:
                return self.api_v1('POST')
            except ValueError as exc:
                self.cors = True
                return self.json(400, {'error': str(exc)})
            except Exception as exc:
                print(f'API request failed: {exc}', flush=True)
                self.cors = True
                return self.json(500, {'error': 'The request failed. Check the server Terminal for details.'})
        if self.path == '/api/helper/transcribe':
            if not self.valid_host() or self.headers.get('Origin'):
                return self.json(403, {'error': 'Invalid helper request.'})
            try:
                return self.helper_transcribe()
            except Exception as exc:
                return self.json(400, {'error': str(exc)})
        if not self.valid_origin():
            return self.json(403, {'error': 'Request must come from the local application.'})
        try:
            self.post()
        except ValueError as exc:
            self.json(400, {'error': str(exc)})
        except sqlite3.IntegrityError:
            self.json(409, {'error': 'That username is already in use.'})
        except Exception as exc:
            print(f'Request failed: {exc}', flush=True)
            self.json(500, {'error': 'The request failed. Check Terminal for details.'})

    def post(self):
        if self.path in ('/api/setup', '/api/login'):
            data = self.read_json()
            username, password = self.credentials(data)
            with connect() as db:
                if self.path == '/api/setup':
                    db.execute('BEGIN IMMEDIATE')
                    if db.execute('SELECT 1 FROM users LIMIT 1').fetchone():
                        return self.json(403, {'error': 'Admin account already exists.'})
                    cursor = db.execute('INSERT INTO users (username,password_hash,is_admin) VALUES (?,?,1)', (username, password_hash(password)))
                    user_id = cursor.lastrowid
                else:
                    if login_throttled(self.client_address[0]):
                        return self.json(429, {'error': 'Too many failed sign-in attempts. Wait a few minutes and try again.'})
                    user = db.execute('SELECT * FROM users WHERE username=?', (username,)).fetchone()
                    if not user or not check_password(password, user['password_hash']):
                        login_failed(self.client_address[0])
                        return self.json(401, {'error': 'Incorrect username or password.'})
                    user_id = user['id']
            token = secrets.token_urlsafe(32)
            with session_lock:
                sessions[token] = (user_id, time.time() + 12 * 3600)
            return self.json(200, {'ok': True}, f'medasr_session={token}; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=43200')
        user = self.user()
        if not user:
            return self.json(401, {'error': 'Please sign in.'})
        if self.path == '/api/logout':
            cookies = SimpleCookie(self.headers.get('Cookie', ''))
            with session_lock:
                sessions.pop(cookies['medasr_session'].value, None)
            with pairing_lock:
                for key in [k for k, p in pairings.items() if p['session'] == cookies['medasr_session'].value]:
                    del pairings[key]
            return self.json(200, {'ok': True}, 'medasr_session=; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=0')
        if self.path == '/api/tokens/create':
            name = self.read_json().get('name')
            name = 'Browser extension' if name is None else name
            if not isinstance(name, str) or not 1 <= len(name.strip()) <= 64:
                raise ValueError('Token name must contain 1–64 characters.')
            with connect() as db:
                db.execute('BEGIN IMMEDIATE')
                token_id, token = new_api_token(db, user['id'], name.strip())
            return self.json(200, {'id': token_id, 'name': name.strip(), 'token': token})
        if self.path == '/api/tokens/revoke':
            token_id = self.read_json().get('id')
            if type(token_id) is not int:
                raise ValueError('Invalid token ID.')
            with connect() as db:
                deleted = db.execute('DELETE FROM api_tokens WHERE id=? AND user_id=?', (token_id, user['id'])).rowcount
            return self.json(200, {'ok': True}) if deleted else self.json(404, {'error': 'Token not found.'})
        if self.path == '/api/admin/api':
            if not user['is_admin']:
                return self.json(403, {'error': 'Admin access required.'})
            enabled = self.read_json().get('enabled')
            if type(enabled) is not bool:
                raise ValueError('Invalid setting.')
            with connect() as db:
                db.execute("UPDATE app_settings SET value=? WHERE key='api_enabled'", ('1' if enabled else '0',))
            return self.json(200, {'api_enabled': enabled})
        if self.path == '/api/pair':
            cookies = SimpleCookie(self.headers.get('Cookie', ''))
            session_token = cookies['medasr_session'].value
            helper_token = secrets.token_urlsafe(32)
            receiver_token = secrets.token_urlsafe(32)
            with pairing_lock:
                for key in [k for k, p in pairings.items() if p['expires'] < time.time()]:
                    del pairings[key]
                pairings[helper_token] = {'receiver': receiver_token, 'user': user['id'], 'session': session_token, 'expires': time.time() + 1800, 'items': []}
            pem = (ROOT / 'local-cert.pem').read_text()
            fingerprint = hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest()
            return self.json(200, {'helper_token': helper_token, 'receiver_token': receiver_token, 'fingerprint': fingerprint})
        if self.path in ('/api/pair/poll', '/api/pair/close'):
            data = self.read_json()
            receiver = data.get('receiver_token')
            cookies = SimpleCookie(self.headers.get('Cookie', ''))
            session_token = cookies['medasr_session'].value
            with pairing_lock:
                key = next((k for k, p in pairings.items() if p['receiver'] == receiver and p['session'] == session_token and p['user'] == user['id'] and p['expires'] > time.time()), None)
                if not key:
                    return self.json(404, {'error': 'Pairing expired. Connect the helper again.'})
                if self.path.endswith('/close'):
                    del pairings[key]
                    return self.json(200, {'ok': True})
                pairing = pairings[key]
                pairing['expires'] = time.time() + 1800
                acknowledged = data.get('ack')
                if acknowledged:
                    pairing['items'] = [item for item in pairing['items'] if item['id'] != acknowledged]
                return self.json(200, {'items': list(pairing['items'])})
        if self.path == '/api/users':
            if not user['is_admin']:
                return self.json(403, {'error': 'Admin access required.'})
            username, password = self.credentials(self.read_json())
            with connect() as db:
                db.execute('INSERT INTO users (username,password_hash) VALUES (?,?)', (username, password_hash(password)))
            return self.json(201, {'ok': True})
        if self.path == '/api/admin/sharing':
            if not user['is_admin']:
                return self.json(403, {'error': 'Admin access required.'})
            enabled = self.read_json().get('enabled')
            if type(enabled) is not bool:
                raise ValueError('Invalid sharing setting.')
            with connect() as db:
                db.execute("UPDATE app_settings SET value=? WHERE key='note_sharing'", ('1' if enabled else '0',))
            return self.json(200, {'sharing_enabled': enabled})
        if self.path in ('/api/shared/users', '/api/shared/list', '/api/shared/note'):
            data = self.read_json()
            with connect() as db:
                # Check the setting for every request, including direct API calls.
                db.execute('BEGIN')
                setting = db.execute("SELECT value FROM app_settings WHERE key='note_sharing'").fetchone()
                if not setting or setting[0] != '1':
                    return self.json(403, {'error': 'Note sharing is disabled by the administrator.'})
                if self.path == '/api/shared/users':
                    order = data.get('order', 'asc')
                    if order not in ('asc', 'desc'):
                        raise ValueError('Invalid sort order.')
                    sql = 'SELECT id, username FROM users WHERE id != ? ORDER BY username COLLATE NOCASE ' + ('ASC' if order == 'asc' else 'DESC')
                    return self.json(200, {'users': [dict(row) for row in db.execute(sql, (user['id'],))]})
                if self.path == '/api/shared/list':
                    owner = data.get('user_id')
                    if type(owner) is not int or owner == user['id']:
                        raise ValueError('Invalid user.')
                    rows = db.execute('SELECT public_id, title, created_at, updated_at FROM notes WHERE user_id=? ORDER BY updated_at DESC, id DESC', (owner,)).fetchall()
                    return self.json(200, {'notes': [dict(row) for row in rows]})
                public_id = data.get('public_id')
                if not isinstance(public_id, str) or not re.fullmatch(r'[A-Z0-9]{5}', public_id.strip().upper()):
                    raise ValueError('Enter a five-character note ID.')
                note = db.execute('SELECT n.public_id, n.title, n.content, n.content_html, n.created_at, n.updated_at, u.username FROM notes n JOIN users u ON u.id=n.user_id WHERE n.public_id=? AND n.user_id != ?', (public_id.strip().upper(), user['id'])).fetchone()
                return self.json(200, dict(note)) if note else self.json(404, {'error': 'Note not found.'})
        if self.path == '/api/notes/save':
            note = save_note(user, self.read_json())
            return self.json(200, note) if note else self.json(404, {'error': 'Note not found.'})
        if self.path == '/api/notes/delete':
            note_id = self.read_json().get('id')
            if type(note_id) is not int:
                raise ValueError('Invalid note ID.')
            with connect() as db:
                deleted = db.execute('DELETE FROM notes WHERE id=? AND user_id=?', (note_id, user['id'])).rowcount
            return self.json(200, {'ok': True}) if deleted else self.json(404, {'error': 'Note not found.'})
        if self.path == '/api/transcribe':
            audio_bytes = self.read_body(MAX_AUDIO)
            try:
                return self.json(200, {'text': recognize_audio(audio_bytes)})
            except RuntimeError as exc:
                return self.json(503, {'error': str(exc)})
        return self.json(404, {'error': 'Not found.'})

    def bearer_user(self):
        auth = self.headers.get('Authorization', '')
        if not auth.startswith('Bearer '):
            return None
        digest = hashlib.sha256(auth[7:].strip().encode()).hexdigest()
        with connect() as db:
            row = db.execute('SELECT t.id AS token_id, u.id, u.username, u.is_admin FROM api_tokens t JOIN users u ON u.id=t.user_id WHERE t.token_hash=?', (digest,)).fetchone()
            if not row:
                return None
            db.execute("UPDATE api_tokens SET last_used_at=CURRENT_TIMESTAMP WHERE id=? AND (last_used_at IS NULL OR last_used_at < datetime('now','-60 seconds'))", (row['token_id'],))
        return {'id': row['id'], 'username': row['username'], 'is_admin': row['is_admin']}

    def api_login(self):
        """Exchange a username and password for an API token (used by the browser extension)."""
        # Browsers always label cross-site requests with the page's Origin, so a website cannot use this
        # endpoint to guess passwords. Extensions and non-browser clients are allowed.
        origin = self.headers.get('Origin', '')
        if origin and not origin.startswith(('chrome-extension://', 'moz-extension://', 'safari-web-extension://')):
            return self.json(403, {'error': 'Sign-in from a web page is not allowed.'})
        client = self.client_address[0]
        if login_throttled(client):
            return self.json(429, {'error': 'Too many failed sign-in attempts. Wait a few minutes and try again.'})
        data = self.read_json()
        username, password = self.credentials(data)
        name = data.get('name', 'Browser extension')
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 64:
            raise ValueError('Token name must contain 1–64 characters.')
        with connect() as db:
            db.execute('BEGIN IMMEDIATE')
            user = db.execute('SELECT * FROM users WHERE username=?', (username,)).fetchone()
            if not user or not check_password(password, user['password_hash']):
                login_failed(client)
                return self.json(401, {'error': 'Incorrect username or password.'})
            token_id, token = new_api_token(db, user['id'], name.strip())
        return self.json(200, {'token': token, 'id': token_id, 'username': user['username']})

    def api_v1(self, method):
        """Token-authenticated JSON API for other clients, such as the browser extension."""
        self.cors = True
        with connect() as db:
            enabled = db.execute("SELECT value FROM app_settings WHERE key='api_enabled'").fetchone()[0] == '1'
        if not enabled:
            return self.json(503, {'error': 'The API is disabled by the administrator.'})
        route = self.path.split('?', 1)[0].removeprefix('/api/v1').rstrip('/')
        if method == 'POST' and route == '/login':
            return self.api_login()
        user = self.bearer_user()
        if not user:
            return self.json(401, {'error': 'Invalid or missing API token.'})
        if method == 'GET':
            if route == '/status':
                return self.json(200, {'ok': True, 'api_version': 1, 'user': user['username'], 'model': state.copy()})
            if route == '/notes':
                with connect() as db:
                    notes = [dict(row) for row in db.execute('SELECT id, public_id, title, created_at, updated_at FROM notes WHERE user_id=? ORDER BY updated_at DESC, id DESC', (user['id'],))]
                return self.json(200, {'notes': notes})
            match = re.fullmatch(r'/notes/(\d+)', route)
            if match:
                with connect() as db:
                    note = db.execute('SELECT id, public_id, title, content, content_html, created_at, updated_at FROM notes WHERE id=? AND user_id=?', (int(match.group(1)), user['id'])).fetchone()
                return self.json(200, dict(note)) if note else self.json(404, {'error': 'Note not found.'})
        elif method == 'POST':
            if route == '/logout':
                token = self.headers.get('Authorization', '')[7:].strip()
                with connect() as db:
                    db.execute('DELETE FROM api_tokens WHERE token_hash=?', (hashlib.sha256(token.encode()).hexdigest(),))
                return self.json(200, {'ok': True})
            if route == '/transcribe':
                audio_bytes = self.read_body(MAX_AUDIO)
                try:
                    return self.json(200, {'text': recognize_audio(audio_bytes)})
                except RuntimeError as exc:
                    return self.json(503, {'error': str(exc)})
            if route == '/notes':
                note = save_note(user, self.read_json())
                return self.json(200, note) if note else self.json(404, {'error': 'Note not found.'})
        return self.json(404, {'error': 'Not found.'})

    def helper_transcribe(self):
        auth = self.headers.get('Authorization', '')
        token = auth.removeprefix('Bearer ') if auth.startswith('Bearer ') else ''
        with pairing_lock:
            pairing = pairings.get(token)
            if not pairing or pairing['expires'] <= time.time():
                return self.json(401, {'error': 'Pairing expired. Connect again.'})
            with session_lock:
                session = sessions.get(pairing['session'])
                if not session or session[1] <= time.time():
                    return self.json(401, {'error': 'Browser session expired. Connect again.'})
            if len(pairing['items']) >= 20:
                return self.json(429, {'error': 'Open the paired note to receive pending dictations.'})
        result = recognize_audio(self.read_body(MAX_AUDIO))
        with pairing_lock:
            if pairings.get(token) is not pairing or pairing['expires'] <= time.time():
                return self.json(409, {'error': 'Pairing closed while transcribing.'})
            pairing['items'].append({'id': secrets.token_urlsafe(12), 'text': result})
        return self.json(200, {'ok': True})


def ensure_certificate():
    cert, key = ROOT / 'local-cert.pem', ROOT / 'local-key.pem'
    if cert.exists() and key.exists():
        return cert, key
    addresses = {'127.0.0.1'}
    try:
        for entry in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            addresses.add(entry[4][0])
    except OSError:
        pass
    for interface in ('en0', 'en1', 'en2'):
        try:
            ip = subprocess.run(['ipconfig', 'getifaddr', interface], capture_output=True, text=True, timeout=2).stdout.strip()
            if ipaddress.ip_address(ip).version == 4:
                addresses.add(ip)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
    san = 'DNS:localhost,' + ','.join('IP:' + ip for ip in sorted(addresses))
    old_umask = os.umask(0o077)
    try:
        try:
            subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-sha256', '-nodes', '-keyout', str(key), '-out', str(cert), '-days', '365', '-subj', '/CN=MedASR local server', '-addext', 'subjectAltName=' + san], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (FileNotFoundError, subprocess.CalledProcessError):
            # Windows commonly has no openssl executable; use the Python package.
            from cryptography import x509
            from cryptography.hazmat.primitives import hashes, serialization
            from cryptography.hazmat.primitives.asymmetric import rsa
            from cryptography.x509.oid import NameOID
            private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'MedASR local server')])
            now = datetime.datetime.now(datetime.timezone.utc)
            cert_obj = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                .public_key(private_key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - datetime.timedelta(minutes=5))
                .not_valid_after(now + datetime.timedelta(days=365))
                .add_extension(x509.SubjectAlternativeName([x509.DNSName('localhost')] + [x509.IPAddress(ipaddress.ip_address(ip)) for ip in sorted(addresses)]), critical=False)
                .sign(private_key, hashes.SHA256()))
            key.write_bytes(private_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
            cert.write_bytes(cert_obj.public_bytes(serialization.Encoding.PEM))
    finally:
        os.umask(old_umask)
    return cert, key


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--host', default='0.0.0.0')
    parser.add_argument('--device', choices=['mps', 'cuda', 'cpu', 'auto'], default='mps', help='Inference device (default: mps; auto prefers CUDA, then MPS, then CPU)')
    args = parser.parse_args()
    init_db()
    cert, key = ensure_certificate()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert, key)
    server.socket = tls.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=load_model, args=(args.device,), daemon=True).start()
    print(f'Open https://127.0.0.1:{server.server_port} on this Mac, or https://YOUR-MAC-IP:{server.server_port} on your network. Press Ctrl+C to stop.', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nStopping server.')
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
