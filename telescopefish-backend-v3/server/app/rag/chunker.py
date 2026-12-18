from __future__ import annotations

import re

CHUNKER_VERSION = "c-800-100-v1"
TOKENIZER_VERSION = "tok-ko23-v1"
MAX_CHARS = 800
OVERLAP = 100
_HANGUL_RUN = re.compile(r"[가-힣]+")


def chunk_text(text: str, max_chars: int = MAX_CHARS, overlap: int = OVERLAP) -> list[dict]:
    if not isinstance(text, str) or not text.strip():
        return []
    if len(text) <= max_chars:
        return [{"content": text, "start_offset": 0, "end_offset": len(text)}]
    overlap = max(0, min(overlap, max_chars - 1))
    chunks: list[dict] = []
    start = 0
    length = len(text)
    while start < length:
        end = min(start + max_chars, length)
        if end < length:
            minimum = start + max(1, max_chars // 2)
            best = -1
            for separator in ("\n\n", "\n", ". ", "? ", "! ", " "):
                index = text.rfind(separator, minimum, end)
                if index != -1:
                    best = index + len(separator)
                    break
            if minimum < best <= end:
                end = best
        piece = text[start:end]
        if piece.strip():
            chunks.append({"content": piece, "start_offset": start, "end_offset": end})
        if end >= length:
            break
        next_start = max(start + 1, end - overlap)
        start = next_start
    return chunks


def tokenize(text: str) -> list[str]:
    if not isinstance(text, str) or not text.strip():
        return []
    tokens: list[str] = []
    for word in text.split():
        stripped = word.strip()
        if not stripped:
            continue
        tokens.append(stripped.lower())
        for run in _HANGUL_RUN.findall(stripped):
            for size in (2, 3):
                if len(run) >= size:
                    for index in range(len(run) - size + 1):
                        tokens.append(run[index:index + size])
    return tokens
