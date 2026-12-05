#!/usr/bin/env python3
"""Transcribe a recording or microphone dictation with Google's MedASR model."""
import argparse
import sys
from pathlib import Path
from devices import resolve_device


def main():
    parser = argparse.ArgumentParser(description="Transcribe audio locally with MedASR")
    parser.add_argument("audio", nargs="?", help="Path to an audio file")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--sample", action="store_true", help="Use Google's sample recording")
    source.add_argument("--mic", action="store_true", help="Record from the default microphone")
    parser.add_argument("--device", choices=("cpu", "mps", "cuda", "auto"), default="mps", help="Inference device (default: mps)")
    args = parser.parse_args()
    if sum((bool(args.audio), args.sample, args.mic)) != 1:
        parser.error("Provide an audio file, --sample, or --mic")
    if args.audio and not Path(args.audio).is_file():
        parser.error(f"Audio file not found: {args.audio}")

    try:
        import librosa
        import torch
        from huggingface_hub import hf_hub_download
        from transformers import pipeline
    except ImportError as exc:
        sys.exit(f"Missing dependency: {exc}. Run ./install.sh first.")

    try:
        device = resolve_device(args.device, torch)
        print("Loading MedASR on " + device + " (first run downloads the model)...", file=sys.stderr)
        recognizer = pipeline("automatic-speech-recognition", model="google/medasr", device=device)
        if args.mic:
            import numpy as np
            import sounddevice as sd

            device_info = sd.query_devices(kind="input")
            sample_rate = int(device_info["default_samplerate"])
            chunks = []
            print(f"Microphone: {device_info['name']}", file=sys.stderr)
            input("Press Enter to start recording...")

            def capture(indata, frames, time, status):
                if status:
                    print(f"Microphone: {status}", file=sys.stderr)
                chunks.append(indata[:, 0].copy())

            with sd.InputStream(samplerate=sample_rate, channels=1, dtype="float32", callback=capture):
                input("Recording... Press Enter to stop and transcribe.\n")
            if not chunks:
                sys.exit("No audio was recorded. Check your microphone and macOS microphone permissions.")
            audio = np.concatenate(chunks)
            if sample_rate != 16000:
                audio = librosa.resample(audio, orig_sr=sample_rate, target_sr=16000)
        else:
            audio_path = hf_hub_download("google/medasr", "test_audio.wav") if args.sample else args.audio
            audio, _ = librosa.load(audio_path, sr=16000, mono=True)
        print("Transcribing...", file=sys.stderr)
        result = recognizer({"array": audio, "sampling_rate": 16000}, chunk_length_s=20, stride_length_s=2)
        print(result["text"])
    except Exception as exc:
        sys.exit(f"Could not run MedASR: {exc}\nIf model access is denied, accept the terms at https://huggingface.co/google/medasr and run: .venv/bin/hf auth login\nFor microphone issues, check macOS microphone permissions for Terminal.")


if __name__ == "__main__":
    main()
