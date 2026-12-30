"""Strict JSONL ingestion. No source is trusted by default."""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ReviewInput:
    review_head: str
    finding: str
    previous: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Judgment:
    decision_head: str
    scope: str
    duplicate: str
    fixed_after_change: str


@dataclass(frozen=True, slots=True)
class Example:
    source_url: str
    review: ReviewInput
    actual: Judgment


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON field")
    return result


def _fields(obj, *keys):
    if not isinstance(obj, dict) or obj.keys() != set(keys):
        raise ValueError("invalid fields")
    return (obj[key] for key in keys)


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("expected nonempty text")
    return value


def _head(value):
    if not re.fullmatch("[0-9a-f]{40}", _text(value)):
        raise ValueError("invalid commit SHA")
    return value


def _label(value, first="yes", second="no"):
    if value not in (first, second, "unknown"):
        raise ValueError("invalid judgment")
    return value


def _decode(line: str) -> Example:
    source, review, actual = _fields(
        json.loads(line, object_pairs_hook=_unique), "source_url", "review", "actual"
    )
    if not re.fullmatch(
        r"https://github\.com/[\w.-]+/[\w.-]+/pull/[1-9][0-9]*#discussion_r[1-9][0-9]*",
        _text(source),
        re.ASCII,
    ):
        raise ValueError("expected a GitHub review comment permalink")
    head, finding, previous = _fields(review, "review_head", "finding", "previous")
    if not isinstance(previous, list):
        raise TypeError("expected previous findings")
    decision, scope, duplicate, fixed = _fields(
        actual, "decision_head", "scope", "duplicate", "fixed_after_change"
    )
    return Example(
        source,
        ReviewInput(_head(head), _text(finding), tuple(map(_text, previous))),
        Judgment(
            _head(decision),
            _label(scope, "in", "out"),
            _label(duplicate),
            _label(fixed),
        ),
    )


def parse_line(
    line: str, *, verify_public: Callable[[Example], bool] | None = None
) -> Example:
    """Require independent confirmation of the source and all supplied content."""
    example = _decode(line)
    try:
        confirmed = verify_public is not None and verify_public(example) is True
    except Exception:  # noqa: BLE001 - never propagate verifier diagnostics
        confirmed = False
    if not confirmed:
        raise ValueError("public source unverified")
    return example
