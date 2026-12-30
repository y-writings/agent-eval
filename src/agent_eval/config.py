"""Precondition for a future client. Offline evaluation never needs credentials."""

import os


def require_api_key() -> str:
    key = os.environ.get("TYPESAFE_API_KEY", "")
    if (
        not key
        or not key.isascii()
        or not key.isprintable()
        or any(c.isspace() for c in key)
    ):
        raise RuntimeError("missing or invalid API key")
    return key
