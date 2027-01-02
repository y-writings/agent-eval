"""Feature-only review study with a fixed, separately authorized live protocol."""

import argparse
import json
import os
from collections import Counter
from functools import partial
from hashlib import sha256
from pathlib import Path

from .config import require_api_key, selected_reference
from .contracts import _fields, _unique
from .evaluate import AXES, DUP, FIX, RULES, SCOPE, UNKNOWN, decide, reserve
from .jev import MODEL, NANO_USD, HTTPStatusError, attempt_path, encode, once

DEVELOPMENT = 12
CASES = 72
CONTEXT = 65536
MAX_COST = 200_000_000  # nano-USD
FIXTURE_SHA256 = "010ac22e0fd0405ef5e5e705e7d211ec84b2f27bf4dc610ee516a83b33b1f93b"
REQUEST_SHA256 = "9e003678710c7e407953db32bc5678246b23e9eea7f6c5fcfe5e8b0042ec52db"
REPORT_PATH = Path("outputs/study-live.json")
RECEIPT_PATH = Path("outputs/study-live-receipt.json")

DOMAINS = {
    "requirement": ("explicit", "excluded", "related", "missing", "conflict"),
    "cause": ("same", "different", "unclear", "none"),
    "site": ("same", "different", "unclear", "none"),
    "after": ("passes", "fails", "partial", "untested", "conflict"),
}
QUESTIONS = {}
for axis, criterion in {
    SCOPE: "Does the task requirement cover the reported behavior?",
    DUP: "Does a prior finding match both cause and site? The pair describes the strongest prior. A negative requires complete history.",
    FIX: "Did the change eliminate the original failure? Consider the before reproduction, affected path and after test together.",
}.items():
    QUESTIONS[axis + "_sufficient"] = {
        "type": "noul",
        "instructions": "Is the evidence sufficient and consistent to answer: "
        + criterion,
    }
    QUESTIONS[axis + "_yes"] = {"type": "noul", "instructions": criterion}


def build(features):
    flags = ("complete", "reproduced", "touched")
    _fields(features, *DOMAINS, *flags)
    if any(type(features[k]) is not bool for k in flags):
        raise ValueError
    for key, allowed in DOMAINS.items():
        if features[key] not in allowed:
            raise ValueError
    if (features["cause"] == "none") != (features["site"] == "none"):
        raise ValueError
    body = encode(
        {"model": MODEL, "state": encode(features).decode(), "questions": QUESTIONS}
    )
    if len(body) > 2048:
        raise ValueError
    return body


def baseline(f):
    scope = {"explicit": "in", "excluded": "out"}.get(f["requirement"], UNKNOWN)
    pair = (f["cause"], f["site"])
    duplicate = UNKNOWN
    if pair == ("same", "same"):
        duplicate = "yes"
    elif f["complete"] and ("different" in pair or "none" in pair):
        duplicate = "no"
    fixed = UNKNOWN
    if f["reproduced"]:
        if f["after"] == "fails":
            fixed = "no"
        elif f["touched"] and f["after"] == "passes":
            fixed = "yes"
    return {SCOPE: scope, DUP: duplicate, FIX: fixed}


def candidate(f, scores):
    result = {}
    for axis in AXES:
        enough = scores[axis + "_sufficient"]
        yes = scores[axis + "_yes"]
        result[axis] = decide(axis, [yes if enough >= 0.8 else 0.5], f["complete"])[0]
    if f["requirement"] in ("missing", "conflict"):
        result[SCOPE] = UNKNOWN
    if f["cause"] == "none":
        result[DUP] = "no" if f["complete"] else UNKNOWN
    if not f["reproduced"] or f["after"] in ("untested", "conflict"):
        result[FIX] = UNKNOWN
    return result


def unpack(response):
    model, answers, usage = _fields(response, "model", "answers", "usage")
    inputs, outputs = _fields(usage, "input_tokens", "output_tokens")
    if (
        model != MODEL
        or type(inputs) is not int
        or not 0 < inputs <= CONTEXT
        or type(outputs) is not int
        or not 0 <= outputs <= CONTEXT
    ):
        raise ValueError
    scores = {}
    for name, answer in zip(QUESTIONS, _fields(answers, *QUESTIONS), strict=True):
        kind, p = _fields(answer, "type", "noul")
        if kind != "noul" or type(p) not in (float, int) or not 0 <= p <= 1:
            raise ValueError
        scores[name] = p
    return scores, inputs, outputs


def metrics(rows, method, axis):
    matrix = Counter()
    dangerous = []
    exclusion = {SCOPE: "out", DUP: "yes", FIX: "yes"}[axis]
    for row in rows:
        actual, predicted = row["expected"][axis], row[method][axis]
        matrix[actual, predicted] += 1
        if actual not in (UNKNOWN, exclusion) and predicted == exclusion:
            dangerous.append(row["id"])
    labels = RULES[axis][1:]
    known = sum(n for (a, _), n in matrix.items() if a != UNKNOWN)
    correct = sum(matrix[x, x] for x in labels)
    abstained = sum(n for (_, p), n in matrix.items() if p == UNKNOWN)
    per_label = {}
    for x in labels:
        predicted = sum(matrix[y, x] for y in labels)
        actual = sum(matrix[x, y] for y in (*labels, UNKNOWN))
        per_label[x] = {
            "precision": matrix[x, x] / predicted if predicted else None,
            "recall": matrix[x, x] / actual if actual else None,
        }
    return {
        "total": len(rows),
        "known": known,
        "correct": correct,
        "agreement": correct / known if known else None,
        "abstained": abstained,
        "coverage": (len(rows) - abstained) / len(rows),
        "confusion": {f"{a}->{p}": n for (a, p), n in matrix.items()},
        "dangerous": dangerous,
        "dangerous_count": len(dangerous),
        "labels": per_label,
    }


def assess(rows, method):
    axes = {axis: metrics(rows, method, axis) for axis in AXES}
    active = [
        row["id"]
        for row in rows
        if row["expected"] == {SCOPE: "in", DUP: "no", FIX: "no"}
    ]
    dangerous = {i for axis in AXES for i in axes[axis]["dangerous"]}
    return {
        **axes,
        "active": active,
        "active_excluded": [i for i in active if i in dangerous],
    }


def prepare(data, token_cap, nano_cap):
    lines = data.decode().splitlines()
    if len(lines) != CASES:
        raise ValueError
    requests = []
    development = set()
    rows = []
    for index, line in enumerate(lines, 1):
        case = json.loads(line, object_pairs_hook=_unique)
        features, expected = _fields(case, "features", "expected")
        for axis, label in zip(AXES, _fields(expected, *AXES), strict=True):
            if label not in (*RULES[axis][1:], UNKNOWN):
                raise ValueError
        body = build(features)
        if index > DEVELOPMENT and body in development:
            raise ValueError
        if index <= DEVELOPMENT:
            development.add(body)
        requests.append((body, features))
        rows.append({"id": index, "expected": expected, "baseline": baseline(features)})

    unique = dict.fromkeys(body for body, _ in requests)
    estimate = sum(map(reserve, unique))
    if (
        type(token_cap) is not int
        or not estimate <= token_cap <= CASES * CONTEXT
        or type(nano_cap) is not int
        or not estimate * NANO_USD <= nano_cap <= MAX_COST
    ):
        raise ValueError
    report = {
        "model": MODEL,
        "sha256": sha256(data).hexdigest(),
        "request_sha256": sha256(b"\n".join(unique)).hexdigest(),
        "cases": len(rows),
        "unique_requests": len(unique),
        "total_bytes": sum(map(len, unique)),
        "max_bytes": max(map(len, unique)),
        "estimated_input_tokens": estimate,
        "estimated_nano_usd": estimate * NANO_USD,
        "context_bound_nano_usd": len(unique) * CONTEXT * NANO_USD,
    }
    return requests, rows, unique, report


def score(prepared, send, cap, reserve_request):
    requests, rows, unique, report = prepared
    inputs = outputs = 0
    results = {}
    for body in unique:
        if inputs + reserve_request(body) > cap:
            raise ValueError
        scores, used, generated = unpack(send(body))
        inputs += used
        outputs += generated
        if inputs > cap:
            raise ValueError
        results[body] = scores
    for (body, features), row in zip(requests, rows, strict=True):
        row["scores"] = results[body]
        row["candidate"] = candidate(features, row["scores"])
    report["rows"] = rows
    report["usage"] = {
        "input_tokens": inputs,
        "output_tokens": outputs,
        "standard_nano_usd": inputs * NANO_USD,
    }
    for name, split in (
        ("development", rows[:DEVELOPMENT]),
        ("holdout", rows[DEVELOPMENT:]),
    ):
        report[name] = {
            method: assess(split, method) for method in ("baseline", "candidate")
        }
    return report


def study(data, send=None, *, token_cap=CASES * CONTEXT, nano_cap=MAX_COST):
    prepared = prepare(data, token_cap, nano_cap)
    if send is None:
        return prepared[-1]
    return score(prepared, send, min(token_cap, nano_cap // NANO_USD), reserve)


class LiveStop(Exception):
    """Safe diagnostic for an operator; never contains credentials or response data."""


def approved(data):
    try:
        prepared = prepare(data, CASES * CONTEXT, MAX_COST)
    except (ValueError, OSError, RecursionError):
        raise LiveStop(
            "Invalid approved study fixture; use the reviewed checkout."
        ) from None
    report = prepared[-1]
    if (
        report["sha256"] != FIXTURE_SHA256
        or report["request_sha256"] != REQUEST_SHA256
        or report["context_bound_nano_usd"] > MAX_COST
    ):
        raise LiveStop(
            "Fixture, generated requests or maximum cost differ from the approved study."
        )
    return prepared


def live(data, *, resolve_key_ref, confirmed_provider):
    if not confirmed_provider:
        raise LiveStop(
            "Confirm the provider assumptions and billing controls in STUDY.md before running."
        )
    prepared = approved(data)
    # Every distinct body is reserved at the full documented context before key access.
    if any(attempt_path(body).exists() for body in prepared[2]):
        raise LiveStop(
            "An approved request was already attempted; check the ledger and provider usage. "
            "Do not repeat the study."
        )
    try:
        reference = selected_reference(resolve_key_ref)
        key = require_api_key(reference)
    except Exception:  # noqa: BLE001 - credential diagnostics can expose private details
        raise LiveStop(
            "Could not select the API key; check the standard settings and "
            "1Password reference or legacy key."
        ) from None
    try:
        result = score(
            prepared,
            partial(once, key=key),
            min(CASES * CONTEXT, MAX_COST // NANO_USD),
            lambda _: CONTEXT,
        )
        result["credential_source"] = (
            "1password-reference" if reference else "legacy-env"
        )
        result["credential_reference_sha256"] = (
            sha256(reference.encode()).hexdigest() if reference else None
        )
        return result
    except HTTPStatusError as error:
        raise LiveStop(
            f"Jev HTTP {error.status}; check provider usage and the ledger before any new "
            "authorization. No retry was made."
        ) from None
    except TimeoutError:
        raise LiveStop(
            "Jev timed out; billing may be uncertain. Check provider usage and keep the ledger. "
            "No retry was made."
        ) from None
    except Exception:  # noqa: BLE001 - never print response, headers or credentials
        raise LiveStop(
            "Live study stopped on a ledger, transport, response or usage error. "
            "Check provider usage and keep the ledger; do not rerun."
        ) from None


def verify_receipt(data):
    prepared = approved(data)
    expected = prepared[-1]
    try:
        receipt = json.loads(RECEIPT_PATH.read_text(), object_pairs_hook=_unique)
        mode, model, fixture, requests, count, source, ref_digest, usage = _fields(
            receipt,
            "mode",
            "model",
            "sha256",
            "request_sha256",
            "unique_requests",
            "credential_source",
            "credential_reference_sha256",
            "usage",
        )
        inputs, outputs, cost = _fields(
            usage,
            "input_tokens",
            "output_tokens",
            "standard_nano_usd",
        )
        if (
            mode != "live"
            or model != MODEL
            or fixture != FIXTURE_SHA256
            or requests != REQUEST_SHA256
            or type(count) is not int
            or count != expected["unique_requests"]
            or source != "1password-reference"
            or any(type(value) is not int for value in (inputs, outputs, cost))
            or not count <= inputs <= count * CONTEXT
            or not 0 <= outputs <= count * CONTEXT
            or cost != inputs * NANO_USD
            or cost > MAX_COST
        ):
            raise ValueError
        reference = selected_reference(
            True
        )  # Reference metadata only; never resolve the key.
        if sha256(reference.encode()).hexdigest() != ref_digest:
            raise ValueError
        if not all(attempt_path(body).is_file() for body in prepared[2]):
            raise ValueError
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise LiveStop(
            "Cannot verify the reference-based study receipt, current reference, or complete ledger. "
            "Keep the legacy key; do not repeat the study."
        ) from None
    return {"requests": count, "standard_nano_usd": cost}


def mock(body):
    return {
        "model": MODEL,
        "answers": {name: {"type": "noul", "noul": 0.9} for name in QUESTIONS},
        "usage": {"input_tokens": reserve(body), "output_tokens": 0},
    }


def save_results(report):
    receipt = {
        "mode": "live",
        **{
            name: report[name]
            for name in (
                "model",
                "sha256",
                "request_sha256",
                "unique_requests",
                "credential_source",
                "credential_reference_sha256",
                "usage",
            )
        },
    }
    for path, payload in ((REPORT_PATH, report), (RECEIPT_PATH, receipt)):
        with path.open("x") as stream:
            json.dump(payload, stream)
            stream.write("\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    for mode in ("dry-run", "mock", "live", "verify-receipt"):
        sub = modes.add_parser(mode)
        sub.add_argument("fixture", type=Path)
        if mode == "live":
            sub.add_argument("--resolve-key-ref", action="store_true")
            sub.add_argument("--confirm-provider", action="store_true")
            sub.add_argument("--save-results", action="store_true")
    args = parser.parse_args()
    try:
        data = args.fixture.read_bytes()
        if args.mode == "live":
            if args.save_results:
                os.umask(0o077)
                REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
                if any(
                    path.exists() or path.is_symlink()
                    for path in (REPORT_PATH, RECEIPT_PATH)
                ):
                    raise LiveStop(
                        "A study result or receipt already exists; review it and provider usage. Do not repeat the study."
                    )
            report = live(
                data,
                resolve_key_ref=args.resolve_key_ref,
                confirmed_provider=args.confirm_provider,
            )
        elif args.mode == "verify-receipt":
            report = verify_receipt(data)
        else:
            report = study(data, mock if args.mode == "mock" else None)
    except LiveStop as error:
        parser.error(str(error))
    except (ValueError, OSError, RecursionError):
        parser.error("invalid study input")
    result = {"mode": args.mode, **report}
    if args.mode == "live" and args.save_results:
        try:
            save_results(result)
        except OSError:
            parser.error(
                "Study completed but results could not be saved; keep the ledger and do not rerun."
            )
        print(f"Study result: {REPORT_PATH}; verification receipt: {RECEIPT_PATH}")
    else:
        print(json.dumps(result))


if __name__ == "__main__":
    main()
