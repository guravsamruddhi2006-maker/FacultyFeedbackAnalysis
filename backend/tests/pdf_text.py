"""Decode text drawn into reportlab PDF content streams for assertions."""

from __future__ import annotations

import base64
import re
import zlib


def extract_pdf_text(content: bytes) -> str:
    """Return the decoded content-stream text from an uncompressed-text PDF.

    Reportlab writes page content as ASCII85 + Flate streams by default. The
    generated reports do not subset text into embedded fonts, so the visible
    strings remain present after decompression.
    """

    decoded_parts: list[bytes] = []
    for match in re.finditer(rb"stream\r?\n(.*?)endstream", content, re.S):
        payload = match.group(1).strip()
        candidates = [payload]
        try:
            candidates.append(base64.a85decode(payload, adobe=True))
        except Exception:  # noqa: BLE001 - font streams use other encodings
            pass
        for candidate in candidates:
            try:
                decoded_parts.append(zlib.decompress(candidate))
                break
            except Exception:  # noqa: BLE001
                continue
    return b"\n".join(decoded_parts).decode("latin-1", errors="replace")
