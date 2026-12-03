"""URL normalization for exact dedup, and SimHash for near-duplicate hints.

SimHash only flags similar text for review. It never merges sources.
"""

import hashlib
import posixpath
import re
from urllib.parse import urlsplit

DEFAULT_PORTS = {"http": 80, "https": 443}
UNRESERVED = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"
ESCAPE = re.compile(r"%([0-9A-Fa-f]{2})")


def _escapes(text: str) -> str:
    def fix(match: re.Match) -> str:
        char = chr(int(match[1], 16))
        return char if char in UNRESERVED else f"%{match[1].upper()}"

    return ESCAPE.sub(fix, text)


def normalize_url(raw: str) -> str:
    """Return the canonical form used as the unique source key."""
    parts = urlsplit(raw.strip())
    scheme = parts.scheme.lower()
    if scheme not in DEFAULT_PORTS or not parts.hostname:
        raise ValueError("only absolute http and https URLs are supported")
    host = parts.hostname.rstrip(".").lower().encode("idna").decode("ascii")
    if not host:
        raise ValueError("URL has no host")
    port = parts.port
    netloc = host if port in (None, DEFAULT_PORTS[scheme]) else f"{host}:{port}"
    path = _escapes(parts.path) or "/"
    trailing = path.endswith("/") and path != "/"
    path = posixpath.normpath(path)
    if trailing:
        path += "/"
    query = "&".join(sorted(_escapes(part) for part in parts.query.split("&") if part))
    return f"{scheme}://{netloc}{path}" + (f"?{query}" if query else "")


def simhash(text: str, shingle: int = 3) -> int:
    """64-bit SimHash over word shingles; 0 for empty text."""
    words = re.findall(r"\w+", text.casefold())
    if not words:
        return 0
    grams = {" ".join(words[i : i + shingle]) for i in range(max(1, len(words) - shingle + 1))}
    weights = [0] * 64
    for gram in grams:
        value = int.from_bytes(hashlib.blake2b(gram.encode(), digest_size=8).digest())
        for bit in range(64):
            weights[bit] += 1 if value >> bit & 1 else -1
    return sum(1 << bit for bit in range(64) if weights[bit] > 0)


def hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()
