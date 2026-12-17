"""
Token-based, boundary-aware chunking.
File: src/pipeline/chunking.py

Strategy (validated in the experiments, productionised here):
  * Split the enhanced Markdown into atomic units: headings, prose paragraphs,
    tables, formula blocks and image blocks (IMAGE_START..IMAGE_END).
  * Greedily pack units up to ``CHUNK_MAX_TOKENS``.
  * NEVER split a table, a formula block or an image block.
  * Carry ``CHUNK_OVERLAP_TOKENS`` of the previous chunk's prose as overlap.
  * Each chunk records: document id, section heading, chunk type, token count,
    image-number references and a content hash.

Tokens are counted with the SAME tokenizer the embedding model uses
(``BAAI/bge-m3`` / XLM-RoBERTa) so chunk sizes and overlap are exact.  If the
tokenizer cannot be loaded, tiktoken is used as a proxy, then a word/char
heuristic as the last resort.
"""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .config import ChunkConfig

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_IMAGE_START_RE = re.compile(r'<!--\s*IMAGE_START.*?image_number="(\d+)"')


class TokenCounter:
    """Counts tokens with the embedding model's own tokenizer when available.

    Preference order:
      1. HuggingFace tokenizer (``BAAI/bge-m3``) -> exact model token counts.
      2. tiktoken (``cl100k_base``) -> close proxy.
      3. word/char heuristic -> last-resort fallback (never crashes).
    """

    def __init__(self, name: str = "BAAI/bge-m3", revision: str = ""):
        self._hf = None
        self._enc = None
        # Prefer a HuggingFace tokenizer for model-aligned counts.
        if name and ("/" in name or name.startswith("BAAI")):
            try:
                from transformers import AutoTokenizer  # type: ignore

                self._hf = AutoTokenizer.from_pretrained(
                    name, revision=revision or None, trust_remote_code=False
                )
                # We only *count* tokens here; raise the advertised limit so the
                # tokenizer does not print a harmless "sequence too long"
                # warning when measuring a very large block before splitting it.
                try:
                    self._hf.model_max_length = 10**9
                except Exception:
                    pass
            except Exception:
                self._hf = None
        if self._hf is None:
            try:
                import tiktoken  # type: ignore

                self._enc = tiktoken.get_encoding(
                    "cl100k_base" if "/" in name else name
                )
            except Exception:
                self._enc = None

    @property
    def backend(self) -> str:
        if self._hf is not None:
            return "hf"
        if self._enc is not None:
            return "tiktoken"
        return "heuristic"

    def encode(self, text: str) -> list[int]:
        if self._hf is not None:
            return self._hf.encode(text, add_special_tokens=False)
        if self._enc is not None:
            return self._enc.encode(text, disallowed_special=())
        return []

    def decode(self, ids: list[int]) -> str:
        if self._hf is not None:
            return self._hf.decode(ids, skip_special_tokens=True)
        if self._enc is not None:
            return self._enc.decode(ids)
        return ""

    def count(self, text: str) -> int:
        if not text:
            return 0
        if self._hf is not None or self._enc is not None:
            try:
                return len(self.encode(text))
            except Exception:
                pass
        # heuristic fallback: ~4 chars/token, at least 1 per word
        return max(len(text.split()), math.ceil(len(text) / 4))

    def tail(self, text: str, n_tokens: int) -> str:
        """Returns the last ``n_tokens`` tokens decoded back to text."""
        if not text or n_tokens <= 0:
            return ""
        if self._hf is not None or self._enc is not None:
            try:
                ids = self.encode(text)
                if len(ids) <= n_tokens:
                    return text
                return self.decode(ids[-n_tokens:]).strip()
            except Exception:
                pass
        words = text.split()
        return " ".join(words[-n_tokens:]) if len(words) > n_tokens else text


@dataclass
class Unit:
    kind: str          # heading | prose | table | formula | image
    text: str
    heading: str = ""
    image_numbers: List[int] = field(default_factory=list)


@dataclass
class Chunk:
    chunk_index: int
    section_heading: str
    chunk_type: str
    token_count: int
    char_count: int
    chunk_text: str
    image_numbers: List[int]
    content_sha256: str


class Chunker:
    def __init__(self, cfg: ChunkConfig, counter: Optional[TokenCounter] = None):
        self.cfg = cfg
        self.counter = counter or TokenCounter(cfg.tokenizer_name, cfg.tokenizer_revision)

    # ------------------------------------------------------------------ #
    # Markdown -> atomic units
    # ------------------------------------------------------------------ #
    def _to_units(self, markdown: str) -> List[Unit]:
        lines = markdown.splitlines()
        units: List[Unit] = []
        cur_heading = ""
        i, n = 0, len(lines)
        buf: List[str] = []

        def flush_prose():
            nonlocal buf
            text = "\n".join(buf).strip()
            if text:
                units.append(Unit("prose", text, cur_heading))
            buf = []

        while i < n:
            line = lines[i]
            stripped = line.strip()

            # image block (atomic)
            if stripped.startswith("<!-- IMAGE_START"):
                flush_prose()
                start = i
                imgnums = []
                while i < n and not lines[i].strip().startswith("<!-- IMAGE_END"):
                    m = _IMAGE_START_RE.search(lines[i])
                    if m:
                        imgnums.append(int(m.group(1)))
                    i += 1
                i += 1  # include IMAGE_END
                units.append(Unit("image", "\n".join(lines[start:i]).strip(), cur_heading, imgnums))
                continue

            # heading
            hm = _HEADING_RE.match(stripped)
            if hm:
                flush_prose()
                cur_heading = hm.group(2).strip()
                units.append(Unit("heading", stripped, cur_heading))
                i += 1
                continue

            # table block
            if stripped.startswith("|"):
                flush_prose()
                start = i
                while i < n and lines[i].strip().startswith("|"):
                    i += 1
                units.append(Unit("table", "\n".join(lines[start:i]).strip(), cur_heading))
                continue

            # formula block ($$ ... $$)
            if "$$" in stripped and stripped.count("$$") % 2 == 1:
                flush_prose()
                start = i
                while i < n:
                    i += 1
                    if lines[i - 1].count("$$") % 2 == 1 and i - 1 > start:
                        break
                units.append(Unit("formula", "\n".join(lines[start:i]).strip(), cur_heading))
                continue
            if "$$" in stripped:
                flush_prose()
                units.append(Unit("formula", stripped, cur_heading))
                i += 1
                continue

            # blank line = paragraph boundary
            if not stripped:
                flush_prose()
                i += 1
                continue

            buf.append(line)
            i += 1

        flush_prose()
        return units

    # ------------------------------------------------------------------ #
    # Oversized tables -> header-repeating parts
    # ------------------------------------------------------------------ #
    def _split_oversized_tables(self, units: List[Unit]) -> List[Unit]:
        """Splits only tables that exceed the token budget.

        A table is never broken blindly: every part repeats the header and
        separator, so each part is still a valid Markdown table.  Formulas and
        image blocks stay atomic.
        """
        out: List[Unit] = []
        for u in units:
            if u.kind == "table" and self.counter.count(u.text) > self.cfg.max_tokens:
                out.extend(self._split_table(u))
            else:
                out.append(u)
        return out

    # ------------------------------------------------------------------ #
    # Oversized prose -> sentence/line parts
    # ------------------------------------------------------------------ #
    def _split_oversized_units(self, units: List[Unit]) -> List[Unit]:
        """Hard-splits any prose unit bigger than the token budget.

        Tables are already handled; formulas and image blocks stay atomic.
        This guarantees no chunk can exceed the embedding window (e.g. very
        long PDF-enclosed paragraphs or pasted blocks without blank lines).
        """
        out: List[Unit] = []
        for u in units:
            if u.kind == "prose" and self.counter.count(u.text) > self.cfg.max_tokens:
                out.extend(self._split_prose(u))
            else:
                out.append(u)
        return out

    def _prose_pieces(self, text: str) -> List[str]:
        """Line-sized pieces; an over-long single line is split at sentences."""
        pieces: List[str] = []
        for line in text.splitlines():
            if self.counter.count(line) <= self.cfg.max_tokens:
                pieces.append(line)
                continue
            buf = ""
            for sentence in re.split(r"(?<=[.!?;:])\s+", line):
                candidate = f"{buf} {sentence}".strip() if buf else sentence
                if buf and self.counter.count(candidate) > self.cfg.max_tokens:
                    pieces.append(buf)
                    buf = sentence
                else:
                    buf = candidate
            if buf:
                pieces.append(buf)
        return [p for p in pieces if p.strip()]

    def _split_prose(self, u: Unit) -> List[Unit]:
        pieces = self._prose_pieces(u.text)
        parts: List[str] = []
        cur: List[str] = []
        cur_tokens = 0
        for piece in pieces:
            tok = self.counter.count(piece)
            if cur and cur_tokens + tok > self.cfg.max_tokens:
                parts.append("\n".join(cur))
                cur, cur_tokens = [], 0
            cur.append(piece)
            cur_tokens += tok
        if cur:
            parts.append("\n".join(cur))
        if len(parts) <= 1:
            return [u]
        n = len(parts)
        return [
            Unit("prose", p, f"{u.heading} (part {i}/{n})", list(u.image_numbers))
            for i, p in enumerate(parts, start=1)
        ]

    # ------------------------------------------------------------------ #
    # Final hard cap: nothing may exceed the embedding window
    # ------------------------------------------------------------------ #
    def _split_long_line(self, text: str, token_limit: int) -> List[str]:
        """Splits one very long line into word groups under ``token_limit``."""
        pieces: List[str] = []
        buf = ""
        for word in text.split():
            candidate = f"{buf} {word}".strip() if buf else word
            if buf and self.counter.count(candidate) > token_limit:
                pieces.append(buf)
                buf = word
            else:
                buf = candidate
        if buf:
            pieces.append(buf)
        return pieces or [text]

    def _enforce_token_cap(self, units: List[Unit]) -> List[Unit]:
        """Last-resort guard: no unit may exceed ``CHUNK_MAX_TOKENS``.

        Tables/formulas/images are usually already handled; this protects
        against a single unbreakable element (e.g. one enormous table row).
        """
        out: List[Unit] = []
        for u in units:
            if u.kind in ("formula", "image") or self.counter.count(u.text) <= self.cfg.max_tokens:
                out.append(u)
                continue
            out.extend(self._hard_split_unit(u))
        return out

    def _hard_split_unit(self, u: Unit) -> List[Unit]:
        # 1) split by line/sentence, then pack; 2) word-split anything left over.
        packed: List[str] = []
        cur: List[str] = []
        cur_tokens = 0
        for piece in self._prose_pieces(u.text):
            tok = self.counter.count(piece)
            if cur and cur_tokens + tok > self.cfg.max_tokens:
                packed.append("\n".join(cur))
                cur, cur_tokens = [], 0
            cur.append(piece)
            cur_tokens += tok
        if cur:
            packed.append("\n".join(cur))

        final: List[str] = []
        for part in packed:
            if self.counter.count(part) <= self.cfg.max_tokens:
                final.append(part)
            else:
                final.extend(self._split_long_line(part, self.cfg.max_tokens))
        if len(final) <= 1:
            return [u]
        n = len(final)
        return [
            Unit(u.kind, p, f"{u.heading} (part {i}/{n})", list(u.image_numbers))
            for i, p in enumerate(final, start=1)
        ]

    def _split_table(self, u: Unit) -> List[Unit]:
        lines = [ln for ln in u.text.splitlines()]
        if len(lines) < 3:
            return [u]
        header, sep, rows = lines[0], lines[1], lines[2:]
        if not re.match(r"^\s*\|?[\s:\-|]+\|?\s*$", sep):
            return [u]  # not a standard Markdown table; keep it intact

        base = header + "\n" + sep
        base_tokens = self.counter.count(base)
        parts: List[List[str]] = []
        cur: List[str] = []
        cur_tokens = base_tokens

        def flush():
            nonlocal cur, cur_tokens
            if cur:
                parts.append(cur)
                cur = []
                cur_tokens = base_tokens

        for row in rows:
            row_tokens = self.counter.count(row)
            if cur and cur_tokens + row_tokens > self.cfg.max_tokens:
                flush()
            cur.append(row)
            cur_tokens += row_tokens
        flush()

        if len(parts) <= 1:
            return [u]
        n = len(parts)
        return [
            Unit(
                "table",
                base + "\n" + "\n".join(part),
                f"{u.heading} (table part {i}/{n})",
            )
            for i, part in enumerate(parts, start=1)
        ]

    # ------------------------------------------------------------------ #
    # Units -> chunks
    # ------------------------------------------------------------------ #
    def chunk(self, doc_uid: str, markdown: str) -> List[Chunk]:
        units = [u for u in self._to_units(markdown) if u.text.strip()]
        units = self._split_oversized_tables(units)
        units = self._split_oversized_units(units)
        units = self._enforce_token_cap(units)
        chunks: List[Chunk] = []

        cur: List[Unit] = []
        cur_tokens = 0
        pending_heading = ""
        overlap_text = ""

        def make_type(us: List[Unit]) -> str:
            kinds = {u.kind for u in us if u.kind not in ("heading",)}
            if not kinds:
                return "prose"
            if kinds == {"table"}:
                return "table"
            if kinds == {"formula"}:
                return "formula"
            if len(kinds) == 1:
                return "prose"
            return "mixed"

        def heading_of(us: List[Unit]) -> str:
            h = ""
            for u in us:
                if u.heading:
                    h = u.heading
            return h or pending_heading or "Preamble"

        def flush():
            nonlocal cur, cur_tokens, overlap_text
            if not cur:
                return
            body = "\n\n".join(u.text for u in cur).strip()
            text = ((overlap_text + "\n\n") if overlap_text else "") + body
            text = text.strip()
            if not text:
                cur, cur_tokens = [], 0
                return
            imgs = sorted({x for u in cur for x in u.image_numbers})
            chunks.append(
                Chunk(
                    chunk_index=len(chunks) + 1,
                    section_heading=heading_of(cur),
                    chunk_type=make_type(cur),
                    token_count=self.counter.count(text),
                    char_count=len(text),
                    chunk_text=text,
                    image_numbers=imgs,
                    content_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
                )
            )
            # build overlap tail from this chunk's prose only
            prose = "\n\n".join(u.text for u in cur if u.kind in ("prose",))
            overlap_text = self._tail_tokens(prose, self.cfg.overlap_tokens)
            cur, cur_tokens = [], 0

        for u in units:
            if u.kind == "heading":
                pending_heading = u.heading
            tok = self.counter.count(u.text)
            atomic = u.kind in ("table", "formula", "image")

            if cur and cur_tokens + tok > self.cfg.max_tokens:
                flush()

            # oversized atomic unit -> own chunk
            if atomic and tok > self.cfg.max_tokens:
                if cur:
                    flush()
                cur = [u]
                cur_tokens = tok
                flush()
                continue

            cur.append(u)
            cur_tokens += tok

        flush()

        # drop tiny trailing prose chunks (but keep tables/formulas/images)
        cleaned: List[Chunk] = []
        for c in chunks:
            if c.chunk_type == "prose" and c.token_count < self.cfg.min_tokens and cleaned:
                continue
            cleaned.append(c)
        # renumber
        for idx, c in enumerate(cleaned, start=1):
            c.chunk_index = idx
        return cleaned

    def _tail_tokens(self, text: str, n: int) -> str:
        """Token-exact overlap tail (uses the embedding model tokenizer)."""
        return self.counter.tail(text, n)


def chunk_to_row(doc, chunk: Chunk) -> Dict[str, Any]:
    import json
    return {
        "chunk_id": f"{doc.doc_uid}_chunk_{chunk.chunk_index:04d}",
        "doc_uid": doc.doc_uid,
        "circular_id": doc.circular_id,
        "lifecycle_status": doc.lifecycle_status,
        "year": doc.year,
        "chunk_index": chunk.chunk_index,
        "section_heading": chunk.section_heading,
        "chunk_type": chunk.chunk_type,
        "token_count": chunk.token_count,
        "char_count": chunk.char_count,
        "chunk_text": chunk.chunk_text,
        "metadata": json.dumps(
            {
                "section_heading": chunk.section_heading,
                "chunk_type": chunk.chunk_type,
                "token_count": chunk.token_count,
            }
        ),
        "image_numbers": json.dumps(chunk.image_numbers),
        "content_sha256": chunk.content_sha256,
    }