"""
RBI Circulars Chat UI launcher.
File: run_ui.py  (project root)

Usage:
    .\\venv\\Scripts\\python.exe run_ui.py
    .\\venv\\Scripts\\python.exe run_ui.py --port 8000
    .\\venv\\Scripts\\python.exe run_ui.py --host 0.0.0.0 --port 8000

Prerequisites:
  * PostgreSQL/pgvector running and configured in .env
  * retrieval/answer dependencies installed in the venv
  * optional local models: Ollama running (e.g. qwen2.5:7b)
  * optional Gemini: GEMINI_KEYS in .env

No existing file is modified. The UI adds only chat_conversations and
chat_messages tables in PostgreSQL.
"""

from __future__ import annotations

import argparse
import sys

from ui.config import UI_HOST, UI_PORT
from ui.server import main as run_server


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="RBI Circulars Chat UI (ChatGPT-style)")
    parser.add_argument("--host", default=UI_HOST, help=f"Bind host (default: {UI_HOST})")
    parser.add_argument(
        "--port", type=int, default=UI_PORT, help=f"Bind port (default: {UI_PORT})"
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    return run_server(host=args.host, port=args.port)


if __name__ == "__main__":
    sys.exit(main())
