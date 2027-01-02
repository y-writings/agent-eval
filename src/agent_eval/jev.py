"""One binary judgment per request. No redirects, proxy credentials or retries."""

import json
from hashlib import sha256
from http.client import HTTPSConnection
from pathlib import Path

from .contracts import _fields, _unique

MODEL = "jev-1.16.0"
NANO_USD = 42  # standard price per input token


def encode(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, allow_nan=False
    ).encode()


def request(state, question):
    return encode(
        {
            "model": MODEL,
            "state": encode(state).decode(),
            "questions": {"check": {"type": "noul", "instructions": question}},
        }
    )


class HTTPStatusError(ValueError):
    def __init__(self, status):
        self.status = status


def attempt_path(body):
    return Path.home() / ".agent-eval" / "sent" / sha256(body).hexdigest()


def once(body, *, key):
    marker = attempt_path(body)
    marker.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    marker.touch(exist_ok=False, mode=0o600)
    return post(body, key)


def exchange(host, method, path, body=None, headers=None):
    connection = HTTPSConnection(host, timeout=15)
    try:
        connection.request(method, path, body, headers or {})
        response = connection.getresponse()
        if response.status != 200:
            raise HTTPStatusError(response.status)
        if response.headers.get_content_type() != "application/json":
            raise ValueError
        size = 4_000_000
        raw = response.read(size + 1)
        if len(raw) > size or (response.length is not None and response.length != 0):
            raise ValueError
        return json.loads(raw.decode(), object_pairs_hook=_unique)
    finally:
        connection.close()


def post(body, key):
    return exchange(
        "api.typesafe.ai",
        "POST",
        "/v1/systemone",
        body,
        {
            "Authorization": "Bearer " + key,
            "Content-Type": "application/json",
        },
    )


def ask(body, send):
    try:
        model, answers, usage = _fields(send(body), "model", "answers", "usage")
        (answer,) = _fields(answers, "check")
        kind, p = _fields(answer, "type", "noul")
        inputs, outputs = _fields(usage, "input_tokens", "output_tokens")
        if (
            model == MODEL
            and kind == "noul"
            and type(p) in (int, float)
            and 0 <= p <= 1
            and type(inputs) is int
            and 0 < inputs <= 10**7
            and type(outputs) is int
            and 0 <= outputs <= 10**7
        ):
            return p, inputs, outputs
    except Exception:  # noqa: BLE001, S110 - suppress sensitive transport diagnostics
        pass
    raise RuntimeError("Jev request failed or invalid response")
