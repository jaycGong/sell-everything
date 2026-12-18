"""SimHash — fast near-duplicate detection for pain signals.

A 64-bit fingerprint where similar texts produce similar hashes.
Two texts are considered duplicates if their Hamming distance <= 3.
"""
from __future__ import annotations

import hashlib
import re

_TOKEN_RE = re.compile(r"[a-zA-Z0-9_]+|[\u4e00-\u9fff]")


def _tokenize(text: str) -> list[str]:
    """Tokenize: english words + individual CJK characters + bigrams."""
    tokens = _TOKEN_RE.findall(text.lower())
    # Add CJK bigrams for better Chinese dedup
    cjk = [t for t in tokens if len(t) == 1 and "\u4e00" <= t <= "\u9fff"]
    bigrams = [cjk[i] + cjk[i + 1] for i in range(len(cjk) - 1)]
    return tokens + bigrams


def _stable_hash(token: str) -> int:
    return int(hashlib.md5(token.encode()).hexdigest(), 16)


def simhash(text: str, bits: int = 64) -> str:
    """Compute a 64-bit simhash fingerprint as a hex string."""
    tokens = _tokenize(text)
    if not tokens:
        return "0" * (bits // 4)

    v = [0] * bits
    for token in tokens:
        h = _stable_hash(token)
        for i in range(bits):
            bit = (h >> i) & 1
            v[i] += 1 if bit else -1

    fingerprint = 0
    for i in range(bits):
        if v[i] > 0:
            fingerprint |= (1 << i)
    return f"{fingerprint:0{bits // 4}x}"


def hamming_distance(h1: str, h2: str) -> int:
    """Hamming distance between two hex simhash strings."""
    n1 = int(h1, 16)
    n2 = int(h2, 16)
    return bin(n1 ^ n2).count("1")


def is_duplicate(h1: str, h2: str, threshold: int = 3) -> bool:
    return hamming_distance(h1, h2) <= threshold
