"""Child process for mcp_tools: PDF text from stdin as JSON on stdout.

A hostile PDF can loop or balloon in memory, so it is parsed outside the
server, under CPU and memory limits, as the NAS user. The parent enforces the
wall clock. Imports nothing from the app.
"""
from __future__ import annotations

import json
import sys

# An offset is page * PAGE_STRIDE + characters already read of that page.
PAGE_STRIDE = 10_000_000
_MEMORY_BYTES = 1024 * 1024 * 1024


def extract(stream, offset: int, max_chars: int, max_pages: int) -> dict[str, object]:
    from pypdf import PdfReader

    reader = PdfReader(stream)
    if reader.is_encrypted and not reader.decrypt(""):
        return {"error": "That PDF is password protected"}
    total = len(reader.pages)
    page, skip = divmod(offset, PAGE_STRIDE)
    last = page + max_pages
    parts: list[str] = []
    room = max_chars
    empty = True
    while page < total and page < last and room > 0:
        text = reader.pages[page].extract_text() or ""
        piece = text[skip:skip + room]
        parts.append(f"[Page {page + 1} of {total}]\n{piece}")
        empty = empty and not piece.strip()
        room -= len(piece)
        if skip + len(piece) < len(text):
            skip += len(piece)
            break
        page, skip = page + 1, 0
    if parts and empty:
        parts.append("(No text on these pages. This may be a scanned PDF, which can't be read here.)")
    return {"text": "\n\n".join(parts), "next": page * PAGE_STRIDE + skip if page < total else None}


def main() -> None:
    import resource

    for limit, value in ((resource.RLIMIT_AS, _MEMORY_BYTES), (resource.RLIMIT_CPU, int(sys.argv[4]))):
        try:
            resource.setrlimit(limit, (value, value))
        except (ValueError, OSError):
            pass  # macOS (development) refuses some limits
    try:
        out = extract(sys.stdin.buffer, int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]))
    except Exception:  # pypdf raises many types on a damaged file
        out = {"error": "Couldn't read that PDF"}
    sys.stdout.write(json.dumps(out))


if __name__ == "__main__":
    main()
