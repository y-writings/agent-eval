"""Keep the model's evidence separate from human judgments."""

from collections import Counter
from dataclasses import dataclass

from .jev import NANO_USD, ask, request

SCOPE, DUP, FIX = AXES = ("scope", "duplicate", "fixed_after_change")
UNKNOWN = "unknown"
RULES = {
    SCOPE: ("Does the task specification cover the reported behavior?", "in", "out"),
    DUP: (
        "Does this earlier report identify the same underlying defect at the same affected site?",
        "yes",
        "no",
    ),
    FIX: ("Does this exact change eliminate the reported failure?", "yes", "no"),
}


@dataclass(frozen=True)
class Evidence:
    spec: str | None
    complete: bool
    diff: str | None


def plan(review, evidence):
    states = {
        SCOPE: [{"task": evidence.spec}] if evidence.spec else [],
        DUP: [{"earlier": item} for item in review.previous],
        FIX: [{"change": evidence.diff}] if evidence.diff else [],
    }
    return {
        axis: [
            request({"finding": review.finding, **state}, question)
            for state in items
            for question in (
                "Is there sufficient concrete evidence to answer this question: "
                + RULES[axis][0],
                RULES[axis][0],
            )
        ]
        for axis, items in states.items()
    }


def decide(axis, probabilities, complete):
    _, positive, negative = RULES[axis]
    if any(p >= 0.8 for p in probabilities):
        return positive, "any >= 0.8"
    if axis == DUP and not complete:
        return UNKNOWN, "incomplete history"
    if not probabilities:
        return (
            (negative, "no prior reports")
            if axis == DUP
            else (UNKNOWN, "missing evidence")
        )
    if all(p <= 0.2 for p in probabilities):
        return negative, "all <= 0.2"
    return UNKNOWN, "abstain: uncertain"


def estimate(plans):
    by_axis = {}
    for axis in AXES:
        unique = {body for row in plans for body in row[axis]}
        count = sum(reserve(body) for body in unique)
        by_axis[axis] = {
            "requests": len(unique),
            "estimated_input_tokens": count,
            "estimated_nano_usd": count * NANO_USD,
        }
    tokens = sum(item["estimated_input_tokens"] for item in by_axis.values())
    return {
        "estimates_by_axis": by_axis,
        "requests": sum(item["requests"] for item in by_axis.values()),
        "estimated_input_tokens": tokens,
        "estimated_nano_usd": tokens * NANO_USD,
    }


def reserve(body):
    return 2 * len(body) + 512


def evaluate(records, plans, send=None, *, cap=0):
    cache = {}
    rows = []
    spent = outputs = 0
    for (example, evidence), queries in zip(records, plans, strict=True):
        row = {"source_url": example.source_url}
        for axis, bodies in queries.items():
            probabilities = []
            charged = 0
            for body in bodies:
                if body not in cache:
                    if send is None:
                        cache[body] = 0.9
                    else:
                        if spent + reserve(body) > cap:
                            raise ValueError("budget exhausted")
                        p, inputs, out = ask(body, send)
                        spent += inputs
                        outputs += out
                        charged += inputs
                        if spent > cap:
                            raise ValueError("budget exceeded")
                        cache[body] = p
                probabilities.append(cache[body])
            pairs = list(zip(probabilities[::2], probabilities[1::2], strict=True))
            label, rule = decide(
                axis,
                [p if enough >= 0.8 else 0.5 for enough, p in pairs],
                evidence.complete,
            )
            if label == UNKNOWN and any(enough < 0.8 for enough, _ in pairs):
                rule = "abstain: insufficient evidence"

            row[axis] = {
                "candidate": label,
                "rule": rule,
                "probabilities": [{"sufficient": q, "yes": p} for q, p in pairs],
                "actual": getattr(example.actual, axis),
                "input_tokens": charged,
            }
        rows.append(row)
    return {
        "rows": rows,
        "metrics": {a: summarize(rows, a) for a in AXES},
        "usage": None
        if send is None
        else {
            "input_tokens": spent,
            "output_tokens": outputs,
            "standard_nano_usd": spent * NANO_USD,
        },
    }


def summarize(rows, axis):
    matrix = Counter()
    errors = []
    cost = known = hits = 0
    danger = []
    for row in rows:
        item = row[axis]
        actual, predicted = item["actual"], item["candidate"]
        matrix[f"{actual}->{predicted}"] += 1
        cost += item["input_tokens"] * NANO_USD
        if actual == UNKNOWN:
            continue
        known += 1
        if actual == predicted:
            hits += 1
        else:
            errors.append(row["source_url"])
            if predicted == {SCOPE: "out", DUP: "yes", FIX: "yes"}[axis]:
                danger.append(row["source_url"])
    return {
        "total": len(rows),
        "known": known,
        "correct": hits,
        "agreement": hits / known if known else None,
        "confusion": dict(matrix),
        "mismatches": errors,
        "dangerous": danger,
        "dangerous_count": len(danger),
        "standard_nano_usd": cost,
    }
