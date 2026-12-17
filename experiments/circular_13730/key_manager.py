"""
========================================================================================
SMART API KEY & PROVIDER ROTATION MANAGER
File: experiments/circular_13730/key_manager.py
========================================================================================
PURPOSE:
Provides resilient key rotation across multiple GEMINI_KEYS (Tier 1) with automatic
failover to OpenRouter API_KEYS (Tier 2). Handles quota/rate limits cleanly without
ever logging raw API keys or burning healthy keys on HTTP 400 client payload errors.
"""

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple, TypeVar

try:
    from .config import get_gemini_keys, get_openrouter_keys
except ImportError:
    from config import get_gemini_keys, get_openrouter_keys

T = TypeVar("T")


@dataclass
class KeySlot:
    """Tracks health, cooldowns, and usage of a single API key without exposing secrets."""

    provider: str
    index: int
    secret: str
    cooldown_until: float = 0.0
    exhausted: bool = False
    requests_ok: int = 0
    errors_count: int = 0

    @property
    def label(self) -> str:
        return f"{self.provider}_key_{self.index}"

    def is_available(self, now: float) -> bool:
        return (not self.exhausted) and (now >= self.cooldown_until)


def classify_api_error(exc: Exception) -> str:
    """Categorizes API exceptions into rotation vs non-rotation failure modes."""
    msg = str(exc).lower()
    # Check invalid/expired key patterns BEFORE generic HTTP 400 (Gemini uses 400 INVALID_ARGUMENT for bad/expired keys)
    if any(
        code in msg
        for code in (
            "api_key_invalid",
            "api key not valid",
            "api key expired",
            "api_key_expired",
            "invalid_api_key",
            "401",
            "403",
            "unauthorized",
            "permission",
        )
    ):
        return "INVALID_KEY"
    if any(code in msg for code in ("402", "insufficient credits", "daily limit", "exhausted")):
        return "QUOTA_EXHAUSTED"
    if any(code in msg for code in ("429", "resource_exhausted", "rate limit", "too many requests")):
        return "RATE_LIMIT"
    if any(code in msg for code in ("500", "502", "503", "504", "timeout", "connection")):
        return "TRANSIENT"
    if any(code in msg for code in ("400", "bad request", "invalid argument")):
        return "BAD_REQUEST"
    return "OTHER"


class KeyRotationManager:
    """Thread-safe multi-key and multi-provider rotation coordinator."""

    def __init__(self, logger: logging.Logger):
        self.logger = logger
        self._lock = threading.Lock()
        self.pools: Dict[str, List[KeySlot]] = {
            "gemini": [KeySlot("gemini", i + 1, k) for i, k in enumerate(get_gemini_keys())],
            "openrouter": [KeySlot("openrouter", i + 1, k) for i, k in enumerate(get_openrouter_keys())],
        }
        self._cursors: Dict[str, int] = {"gemini": 0, "openrouter": 0}
        self.rotations_triggered: int = 0

        self.logger.info(
            "Initialized KeyRotationManager: gemini=%d keys, openrouter=%d keys",
            len(self.pools["gemini"]),
            len(self.pools["openrouter"]),
        )

    def _next_slot(self, provider: str) -> Optional[KeySlot]:
        with self._lock:
            pool = self.pools.get(provider, [])
            if not pool:
                return None
            now = time.time()
            n = len(pool)
            start = self._cursors[provider]
            for offset in range(n):
                idx = (start + offset) % n
                slot = pool[idx]
                if slot.is_available(now):
                    self._cursors[provider] = (idx + 1) % n
                    return slot
            return None

    def _mark_failure(self, slot: KeySlot, kind: str) -> None:
        with self._lock:
            slot.errors_count += 1
            if kind in ("INVALID_KEY", "QUOTA_EXHAUSTED"):
                slot.exhausted = True
                self.logger.warning("Marked %s as EXHAUSTED (%s). Rotating...", slot.label, kind)
            elif kind == "RATE_LIMIT":
                slot.cooldown_until = time.time() + 30.0
                self.logger.warning("Rate-limited on %s; 30s cooldown applied. Rotating...", slot.label)
            elif kind == "TRANSIENT":
                slot.cooldown_until = time.time() + 5.0
                self.logger.warning("Transient error on %s; 5s cooldown applied. Rotating...", slot.label)
            self.rotations_triggered += 1

    def execute_with_rotation(
        self,
        gemini_fn: Callable[[str], T],
        openrouter_fn: Optional[Callable[[str], T]] = None,
    ) -> Tuple[T, str]:
        """
        Attempts Gemini keys round-robin first, failing over to OpenRouter keys if needed.
        Returns (result, masked_key_label).
        """
        last_error: Optional[Exception] = None

        providers = [("gemini", gemini_fn)]
        if openrouter_fn is not None:
            providers.append(("openrouter", openrouter_fn))

        for provider, fn in providers:
            pool = self.pools.get(provider, [])
            if not pool:
                continue

            # Try up to len(pool) distinct keys in this provider pool
            for _ in range(len(pool)):
                slot = self._next_slot(provider)
                if slot is None:
                    break
                try:
                    res = fn(slot.secret)
                    with self._lock:
                        slot.requests_ok += 1
                    return res, slot.label
                except Exception as exc:
                    last_error = exc
                    kind = classify_api_error(exc)
                    if kind == "BAD_REQUEST":
                        self.logger.error("Non-rotatable HTTP 400 error on %s: %s", slot.label, exc)
                        raise
                    self._mark_failure(slot, kind)

        raise RuntimeError(f"All API key pools failed or exhausted. Last error: {last_error}")

    def telemetry_summary(self) -> Dict[str, object]:
        """Returns safe, secret-free key rotation telemetry for reporting."""
        summary: Dict[str, object] = {"rotations_triggered": self.rotations_triggered, "keys": {}}
        for provider, pool in self.pools.items():
            for slot in pool:
                if slot.requests_ok > 0 or slot.errors_count > 0 or slot.exhausted:
                    summary["keys"][slot.label] = {
                        "requests_ok": slot.requests_ok,
                        "errors_count": slot.errors_count,
                        "exhausted": slot.exhausted,
                    }
        return summary
