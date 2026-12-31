#!/usr/bin/env bash
set -eu

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
cd "$SCRIPT_DIR"

PYTHON=""
for candidate in ".venv/bin/python" ".venv-2/bin/python" "venv/bin/python"; do
    if [ -x "$candidate" ]; then
        PYTHON="$candidate"
        break
    fi
done

if [ -z "$PYTHON" ]; then
    if command -v python3 >/dev/null 2>&1; then
        PYTHON="$(command -v python3)"
    elif command -v python >/dev/null 2>&1; then
        PYTHON="$(command -v python)"
    else
        echo "Python 3.11+ was not found. Install Python and run: python3 -m venv .venv" >&2
        exit 1
    fi
fi

if ! "$PYTHON" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; then
    echo "Python 3.11 or newer is required. Selected interpreter: $PYTHON" >&2
    exit 1
fi

if ! "$PYTHON" -c 'import customtkinter, PIL, numpy, google.genai' >/dev/null 2>&1; then
    echo "Project dependencies are missing. Install them with: $PYTHON -m pip install -r requirements.txt" >&2
    exit 1
fi

for program in ffmpeg ffprobe; do
    if ! command -v "$program" >/dev/null 2>&1; then
        echo "$program was not found. Install FFmpeg and add it to PATH, then try again." >&2
        exit 1
    fi
done

exec "$PYTHON" "$SCRIPT_DIR/src/main.py" "$@"