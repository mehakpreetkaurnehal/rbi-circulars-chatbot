"""
Text cleaning / normalisation (meaning-preserving only).
File: src/pipeline/cleaning.py

This is a conservative pass: it fixes whitespace and encoding artefacts but
never removes or rewrites regulatory wording, headings, tables or formulas.
"""

from __future__ import annotations

import re

_ZERO_WIDTH = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff]")


def clean_text(markdown: str) -> str:
    if not markdown:
        return ""
    text = markdown.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("&nbsp;", " ").replace("\xa0", " ")
    text = _ZERO_WIDTH.sub("", text)
    # strip trailing spaces per line
    lines = [ln.rstrip() for ln in text.split("\n")]
    text = "\n".join(lines)
    # collapse 3+ blank lines to a single blank separator
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip() + "\n"