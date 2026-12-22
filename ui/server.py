"""
HTTP server for the RBI Circulars Chat UI.
File: ui/server.py

Uses only the Python standard library (plus the project's existing
dependencies) so no extra packages need to be installed.

Endpoints
---------
GET    /                          Chat UI (static single-page app)
GET    /static/<file>             Static CSS/JS assets
GET    /api/health                Service + DB + model readiness
GET    /api/models                Available Gemini and local (Ollama) models
GET    /api/conversations         Conversation list for the sidebar
GET    /api/conversations/<id>    One conversation with all messages
DELETE /api/conversations/<id>    Delete a conversation
POST   /api/chat                  Ask a question (retrieval + answer + DB save)
POST   /api/import-existing       Import existing answer_generation JSONL files
"""

from __future__ import annotations

import json
import logging
import mimetypes
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import unquote, urlparse

from src.pipeline import db

from . import store
from .answer_service import AnswerService, AnswerServiceError
from .config import (
    ANSWER_GENERATION_DIR,
    UI_HOST,
    UI_PORT,
    UI_STATIC_DIR,
)

log = logging.getLogger("ui.server")

SERVICE = AnswerService()


def _client_safe(value: Any) -> Any:
    """Recursively converts values for JSON output."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(k): _client_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_client_safe(v) for v in value]
    return str(value)


class ChatRequestHandler(BaseHTTPRequestHandler):
    server_version = "RBIChatUI/1.0"

    # ------------------------------------------------------------------ #
    # Response helpers
    # ------------------------------------------------------------------ #
    def _send_json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(_client_safe(payload), ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionAbortedError):
            pass

    def _send_file(self, path: Path) -> None:
        if not path.is_file():
            self._send_json({"error": "Not found"}, status=404)
            return
        data = path.read_bytes()
        ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        if path.suffix == ".js":
            ctype = "application/javascript"
        if path.suffix == ".css":
            ctype = "text/css"
        if path.suffix == ".html":
            ctype = "text/html"
        self.send_response(200)
        self.send_header("Content-Type", f"{ctype}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionAbortedError):
            pass

    def _read_json_body(self) -> Dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            return {}
        if length > 2_000_000:
            raise ValueError("Request body too large")
        raw = self.rfile.read(length)
        if not raw:
            return {}
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Invalid JSON body: {exc}") from exc
        if not isinstance(obj, dict):
            raise ValueError("JSON body must be an object")
        return obj

    # ------------------------------------------------------------------ #
    # HTTP verbs
    # ------------------------------------------------------------------ #
    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        try:
            if path in ("/", "/index.html"):
                self._send_file(UI_STATIC_DIR / "index.html")
                return
            if path.startswith("/static/"):
                rel = path[len("/static/") :]
                target = (UI_STATIC_DIR / rel).resolve()
                static_root = UI_STATIC_DIR.resolve()
                if static_root not in target.parents and target != static_root:
                    self._send_json({"error": "Invalid path"}, status=400)
                    return
                self._send_file(target)
                return
            if path == "/api/health":
                self._api_health()
                return
            if path == "/api/models":
                self._api_models()
                return
            if path == "/api/conversations":
                convs = store.list_conversations()
                self._send_json({"conversations": convs})
                return
            if path.startswith("/api/conversations/"):
                conversation_id = path[len("/api/conversations/") :].strip("/")
                if not conversation_id:
                    self._send_json({"error": "Missing conversation id"}, status=400)
                    return
                conversation = store.get_conversation(conversation_id)
                if not conversation:
                    self._send_json({"error": "Conversation not found"}, status=404)
                    return
                messages = store.get_messages(conversation_id)
                self._send_json(
                    {"conversation": conversation, "messages": messages}
                )
                return
            self._send_json({"error": "Not found"}, status=404)
        except Exception as exc:  # noqa: BLE001
            log.exception("GET %s failed", path)
            self._send_json(
                {"error": f"{type(exc).__name__}: {exc}"}, status=500
            )

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        try:
            body = self._read_json_body()
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=400)
            return

        try:
            if path == "/api/chat":
                self._api_chat(body)
                return
            if path == "/api/import-existing":
                stats = store.import_existing_answers()
                self._send_json({"ok": True, "stats": stats})
                return
            if path == "/api/conversations":
                question = str(body.get("question") or "").strip()
                conversation = store.create_conversation(
                    title=str(body.get("title") or question or "New chat")
                )
                self._send_json({"conversation": conversation}, status=201)
                return
            self._send_json({"error": "Not found"}, status=404)
        except Exception as exc:  # noqa: BLE001
            log.exception("POST %s failed", path)
            self._send_json(
                {"error": f"{type(exc).__name__}: {exc}"}, status=500
            )

    def do_DELETE(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        try:
            if path.startswith("/api/conversations/"):
                conversation_id = path[len("/api/conversations/") :].strip("/")
                if not conversation_id:
                    self._send_json({"error": "Missing conversation id"}, status=400)
                    return
                deleted = store.delete_conversation(conversation_id)
                self._send_json({"ok": deleted})
                return
            self._send_json({"error": "Not found"}, status=404)
        except Exception as exc:  # noqa: BLE001
            log.exception("DELETE %s failed", path)
            self._send_json(
                {"error": f"{type(exc).__name__}: {exc}"}, status=500
            )

    # ------------------------------------------------------------------ #
    # API handlers
    # ------------------------------------------------------------------ #
    def _db_health(self) -> Dict[str, Any]:
        try:
            count = store.count_conversations()
            return {"db_ok": True, "conversations": count, "db_error": None}
        except Exception as exc:  # noqa: BLE001
            return {
                "db_ok": False,
                "conversations": None,
                "db_error": f"{type(exc).__name__}: {exc}",
            }

    def _api_health(self) -> None:
        db_info = self._db_health()
        models_info = SERVICE.list_models()
        answer_files = (
            sorted(p.name for p in ANSWER_GENERATION_DIR.glob("*_answers.jsonl"))
            if ANSWER_GENERATION_DIR.is_dir()
            else []
        )
        self._send_json(
            {
                "ok": bool(db_info["db_ok"]),
                "service": "rbi-circulars-chat-ui",
                **db_info,
                **SERVICE.status(),
                "gemini_available": models_info["gemini_available"],
                "local_available": models_info["local_available"],
                "ollama_error": models_info["ollama_error"],
                "answer_generation_files": answer_files,
            }
        )

    def _api_models(self) -> None:
        self._send_json(SERVICE.list_models())

    def _api_chat(self, body: Dict[str, Any]) -> None:
        question = str(body.get("question") or "").strip()
        if not question:
            self._send_json({"error": "Question is empty."}, status=400)
            return

        provider = str(body.get("provider") or "gemini").strip().lower()
        model = str(body.get("model") or "").strip()
        conversation_id = body.get("conversation_id")
        conversation_id = str(conversation_id).strip() if conversation_id else None

        try:
            payload = SERVICE.answer(
                question=question,
                provider=provider,
                model=model,
            )
        except AnswerServiceError as exc:
            status_label = "blocked" if exc.category == "blocked" else "error"
            payload = {
                "answer_status": status_label,
                "generation_status": "blocked" if status_label == "blocked" else "failed",
                "answer": str(exc),
                "citations": [],
                "citation_validation": {},
                "provider": exc.provider or provider,
                "model": exc.model or model,
                "evidence": [],
                "retrieval_meta": {},
                "generation_meta": {
                    "provider": exc.provider or provider,
                    "model": exc.model or model,
                    "error_category": exc.category,
                },
                "timings": {},
                "latency_ms": None,
                "error": str(exc),
            }
        except Exception as exc:  # noqa: BLE001
            log.exception("Unexpected chat error")
            payload = {
                "answer_status": "error",
                "generation_status": "failed",
                "answer": f"Unexpected server error: {type(exc).__name__}: {exc}",
                "citations": [],
                "citation_validation": {},
                "provider": provider,
                "model": model,
                "evidence": [],
                "retrieval_meta": {},
                "generation_meta": {"provider": provider, "model": model},
                "timings": {},
                "latency_ms": None,
                "error": f"{type(exc).__name__}: {exc}",
            }

        saved = True
        warning: Optional[str] = None
        try:
            conversation, messages = store.save_exchange(
                conversation_id=conversation_id,
                question=question,
                provider=payload.get("provider") or provider,
                model=payload.get("model") or model,
                answer_payload=payload,
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("Failed to save chat exchange")
            saved = False
            warning = (
                "The answer was generated but could not be saved to the database: "
                f"{type(exc).__name__}: {exc}"
            )
            conversation = {
                "conversation_id": conversation_id,
                "title": question[:80],
            }
            messages = [
                {
                    "role": "user",
                    "content": question,
                    "created_at": None,
                    "provider": provider,
                    "model": model,
                },
                {
                    "role": "assistant",
                    "content": payload.get("answer") or payload.get("error") or "",
                    "provider": payload.get("provider") or provider,
                    "model": payload.get("model") or model,
                    "answer_status": payload.get("answer_status"),
                    "generation_status": payload.get("generation_status"),
                    "citations": payload.get("citations") or [],
                    "evidence": payload.get("evidence") or [],
                    "retrieval_meta": payload.get("retrieval_meta") or {},
                    "generation_meta": payload.get("generation_meta") or {},
                    "error": payload.get("error"),
                    "latency_ms": payload.get("latency_ms"),
                    "created_at": None,
                },
            ]

        self._send_json(
            {
                "ok": saved,
                "saved": saved,
                "warning": warning,
                "conversation": conversation,
                "messages": messages,
                "answer": payload,
            }
        )

    # ------------------------------------------------------------------ #
    # Logging
    # ------------------------------------------------------------------ #
    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        log.info("%s - %s", self.address_string(), fmt % args)


class ChatHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main(host: str = UI_HOST, port: int = UI_PORT) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    # Keep third-party model logs quiet.
    for name in (
        "pipeline.embeddings",
        "retrieval.reranker",
        "retrieval",
        "httpx",
        "urllib3",
        "sentence_transformers",
        "transformers",
    ):
        logging.getLogger(name).setLevel(logging.WARNING)

    print("RBI Circulars Chat UI starting...")
    try:
        store.ensure_ui_schema()
        print("Database chat tables are ready.")
    except Exception as exc:  # noqa: BLE001
        print(
            "WARNING: database is not reachable yet "
            f"({type(exc).__name__}: {exc}). Start PostgreSQL and retry."
        )

    try:
        stats = store.import_existing_answers()
        if stats.get("conversations_imported"):
            print(
                f"Imported {stats['conversations_imported']} existing answer(s) "
                "from data/processed/answer_generation into the database."
            )
        if stats.get("errors"):
            for err in stats["errors"][:5]:
                print(f"  import warning: {err}")
    except Exception as exc:  # noqa: BLE001
        print(f"WARNING: could not import existing answers: {type(exc).__name__}: {exc}")

    # Warm local retrieval models in the background (cold start ~40-60 s).
    warm_thread = threading.Thread(
        target=SERVICE.warm_up, name="retrieval-warmup", daemon=True
    )
    warm_thread.start()

    models_info = SERVICE.list_models()
    print(f"Gemini keys      : {models_info['gemini_key_count']} configured")
    print(
        "Local (Ollama)   : "
        + (
            "available"
            if models_info["local_available"]
            else f"not available ({models_info.get('ollama_error') or 'no models'})"
        )
    )
    print(f"Recommended local: {models_info['recommended_local']}")
    print(f"Open in browser  : http://{host}:{port}")
    print("Press Ctrl+C to stop.")

    httpd = ChatHTTPServer((host, port), ChatRequestHandler)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping UI server...")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
