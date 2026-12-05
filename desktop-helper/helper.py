#!/usr/bin/env python3
"""Push-to-talk helper for a paired MedASR browser tab."""
import hashlib
import hmac
import http.client
import io
import json
import queue
import ssl
import threading
import tkinter as tk
import wave
from tkinter import ttk
from urllib.parse import urlsplit

try:
    import sounddevice as sd
    from pynput import keyboard
except ImportError as exc:
    raise SystemExit(f'Missing package: {exc}. Install the helper requirements first.')

messages = queue.Queue()
config = None
listener = None
shift_down = False
pressed = False
active = False
stop_signal = None
pending = None
state_lock = threading.Lock()


def tell(message):
    messages.put(message)


def post_audio(settings, audio):
    parsed = urlsplit(settings['url'])
    if parsed.scheme != 'https' or not parsed.hostname or not parsed.port or parsed.path not in ('', '/') or parsed.query or parsed.fragment or parsed.username:
        raise ValueError('Invalid server URL in pairing code.')
    expected = settings['fingerprint'].lower().replace(':', '')
    if len(expected) != 64 or any(c not in '0123456789abcdef' for c in expected):
        raise ValueError('Invalid certificate fingerprint.')
    # Self-signed certificate is accepted only after its exact fingerprint matches.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    conn = http.client.HTTPSConnection(parsed.hostname, parsed.port, context=context, timeout=120)
    try:
        conn.connect()
        actual = hashlib.sha256(conn.sock.getpeercert(binary_form=True)).hexdigest()
        if not hmac.compare_digest(actual, expected):
            raise ValueError('Server certificate does not match the pairing code. Do not send audio.')
        conn.request('POST', '/api/helper/transcribe', body=audio, headers={'Authorization': 'Bearer ' + settings['token'], 'Content-Type': 'audio/wav'})
        response = conn.getresponse()
        payload = json.loads(response.read())
        if response.status != 200:
            raise RuntimeError(payload.get('error', 'Transcription failed.'))
    finally:
        conn.close()


def send_pending():
    global pending, active
    with state_lock:
        audio = pending
        settings = config
        if active or audio is None or settings is None:
            return
        active = True
    tell('Sending recording for transcription…')
    try:
        post_audio(settings, audio)
        with state_lock:
            pending = None
        tell('Sent. The text will appear in the paired browser tab.')
    except Exception as exc:
        tell(f'Send failed: {exc}  Recording retained. Click Retry.')
    finally:
        with state_lock:
            active = False


def record_audio(stop, settings):
    global active, pending
    pieces = []
    try:
        info = sd.query_devices(kind='input')
        rate = int(info['default_samplerate'])
        def capture(indata, frames, timing, status):
            pieces.append(bytes(indata))
        with sd.RawInputStream(samplerate=rate, channels=1, dtype='int16', callback=capture):
            tell('Recording… release Shift or Z to transcribe.')
            stop.wait(300)
        if not pieces:
            tell('No audio captured. Check microphone permission.')
            return
        buf = io.BytesIO()
        with wave.open(buf, 'wb') as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(rate)
            out.writeframes(b''.join(pieces))
        with state_lock:
            pending = buf.getvalue()
        tell('Recording captured; sending…')
    except Exception as exc:
        tell(f'Microphone error: {exc}')
    finally:
        with state_lock:
            active = False
    if pending is not None:
        send_pending()


def on_press(key):
    global shift_down, pressed, active, stop_signal
    if key in (keyboard.Key.shift, keyboard.Key.shift_l, keyboard.Key.shift_r):
        shift_down = True
        return
    if (getattr(key, 'char', None) or '').lower() != 'z' or not shift_down or pressed:
        return
    pressed = True
    with state_lock:
        if config is None or active:
            return
        if pending is not None:
            tell('A recording is waiting. Retry or discard it before recording again.')
            return
        active = True
        stop_signal = threading.Event()
        signal, settings = stop_signal, config
    threading.Thread(target=record_audio, args=(signal, settings), daemon=True).start()


def on_release(key):
    global shift_down, pressed
    if key in (keyboard.Key.shift, keyboard.Key.shift_l, keyboard.Key.shift_r):
        shift_down = False
        if stop_signal:
            stop_signal.set()
    if (getattr(key, 'char', None) or '').lower() == 'z':
        pressed = False
        if stop_signal:
            stop_signal.set()


def connect():
    global config, listener
    try:
        settings = json.loads(code.get('1.0', 'end').strip())
        if not all(isinstance(settings.get(x), str) and settings[x] for x in ('url', 'token', 'fingerprint')):
            raise ValueError('The pairing code is incomplete.')
        with state_lock:
            if active or pending is not None:
                raise ValueError('Finish or discard the previous recording first.')
            config = settings
        if listener is None:
            listener = keyboard.Listener(on_press=on_press, on_release=on_release)
            listener.start()
        code.delete('1.0', 'end')
        tell('Paired. Hold Shift + Z, speak, then release. Keep the paired browser tab open.')
    except Exception as exc:
        tell(f'Unable to pair: {exc}')


def discard():
    global pending
    with state_lock:
        if active:
            tell('Wait for the current operation to finish.')
            return
        pending = None
    tell('Pending recording discarded.')


def update_status():
    try:
        while True:
            status.set(messages.get_nowait())
    except queue.Empty:
        pass
    root.after(200, update_status)


root = tk.Tk()
root.title('RDX AI MedNotes helper')
root.geometry('560x320')
frame = ttk.Frame(root, padding=18)
frame.pack(fill='both', expand=True)
ttk.Label(frame, text='RDX AI MedNotes push-to-talk', font=('', 16, 'bold')).pack(anchor='w')
ttk.Label(frame, text='Paste the pairing code from your open MedASR note:').pack(anchor='w', pady=(12, 4))
code = tk.Text(frame, height=4, wrap='word')
code.pack(fill='x')
buttons = ttk.Frame(frame)
buttons.pack(anchor='w', pady=12)
ttk.Button(buttons, text='Connect', command=connect).pack(side='left', padx=(0, 6))
ttk.Button(buttons, text='Retry recording', command=lambda: threading.Thread(target=send_pending, daemon=True).start()).pack(side='left', padx=(0, 6))
ttk.Button(buttons, text='Discard recording', command=discard).pack(side='left')
status = tk.StringVar(value='Waiting for a pairing code.')
ttk.Label(frame, textvariable=status, wraplength=515).pack(anchor='w', pady=(3, 0))
root.after(200, update_status)
root.mainloop()
