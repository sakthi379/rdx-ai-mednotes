#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  python3.11 -m venv .venv
fi
.venv/bin/python -m pip install -r requirements.txt
echo 'Installed. Accept model terms at https://huggingface.co/google/medasr, then run .venv/bin/hf auth login'
