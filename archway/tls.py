"""Checking a server's certificate, wherever Archway runs.

Checking is never switched off. What differs is where the trusted roots come
from, and one source can fail where another succeeds:

  1. certifi's bundle, when it is importable (Archipelago ships it).
  2. The system's own store, as Python loads it.
  3. On Windows, the system's root store alone.

The third exists because of a real failure. Python on Windows also trusts the
"intermediate" store, where Windows keeps certificates it has come across. An
expired one in there shadows the valid one a server sends, and the check ends
with "certificate has expired" although the server is fine. (Seen with
archipelago.gg in December 2026: the store still held the ISRG Root X2
cross-certificate that had expired in September 2025.)

Callers try the contexts in order, move on only when the certificate check
itself fails, and report which one worked so that it is tried first next time.
"""
from __future__ import annotations

import ssl
import sys
from typing import Optional

_SERVER_AUTH = "1.3.6.1.5.5.7.3.1"
_all: Optional[list[ssl.SSLContext]] = None
_first = 0


def _windows_roots_only() -> Optional[ssl.SSLContext]:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)            # certificate and host name are both checked
    loaded = 0
    try:
        for certificate, encoding, trust in ssl.enum_certificates("ROOT"):  # type: ignore[attr-defined]
            if encoding != "x509_asn" or not (trust is True or _SERVER_AUTH in trust):
                continue
            try:
                context.load_verify_locations(cadata=certificate)
                loaded += 1
            except ssl.SSLError:
                pass
    except (OSError, AttributeError):
        return None
    return context if loaded else None


def contexts() -> list[ssl.SSLContext]:
    """Ways to check a certificate, the one that worked last first. Never empty."""
    global _all
    if _all is None:
        found: list[ssl.SSLContext] = []
        try:
            import certifi  # type: ignore
            found.append(ssl.create_default_context(cafile=certifi.where()))
        except Exception:
            pass
        found.append(ssl.create_default_context())
        if sys.platform == "win32":
            roots = _windows_roots_only()
            if roots is not None:
                found.append(roots)
        _all = found
    return _all[_first:] + _all[:_first]


def worked(context: ssl.SSLContext) -> None:
    """Remember the context a connection succeeded with."""
    global _first
    if _all and context in _all:
        _first = _all.index(context)
