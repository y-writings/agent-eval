"""Offline by default. Only collect and live can use the network."""

import argparse
import hashlib
import json
import sys
from functools import partial
from pathlib import Path

from . import jev
from .collect import SOURCE, collect, safe
from .config import require_api_key, selected_reference
from .contracts import _decode, _fields, _unique
from .evaluate import AXES, Evidence, estimate, evaluate, plan


def digest(data):
    return hashlib.sha256(data).hexdigest()


def parse(row):
    source, review, actual, evidence, replies, resolution = _fields(
        row, "source_url", "review", "actual", "evidence", "replies", "resolution"
    )
    flags = tuple(_fields(resolution, "isResolved", "isOutdated"))
    if flags != ("unknown", "unknown") and not all(
        type(flag) is bool for flag in flags
    ):
        raise ValueError
    spec, complete, diff = _fields(evidence, "spec", "complete", "diff")
    if (
        type(complete) is not bool
        or type(replies) is not list
        or not SOURCE.fullmatch(source)
    ):
        raise ValueError

    # Offline structural checks only. Live independently re-fetches the entire snapshot.
    example = _decode(
        json.dumps({"source_url": source, "review": review, "actual": actual})
    )
    safe(example.review.finding)
    for prior in example.review.previous:
        safe(prior)
    if spec is not None:
        safe(spec)
    if diff is not None and (
        example.review.review_head == example.actual.decision_head
        or not safe(diff).startswith("--- review\n+++ decision\n@@ ")
    ):
        raise ValueError
    return example, Evidence(spec, complete, diff)


def verify(row):
    snapshot = collect(row["source_url"])
    # Historical thread metadata never enters a request. No authenticated
    # GitHub access during live verification, even for enriched records.
    snapshot["resolution"] = row["resolution"]
    for key in AXES:
        snapshot["actual"][key] = row["actual"][key]
    if jev.encode(row) != jev.encode(snapshot):
        raise ValueError


def once(body, *, key):
    directory = Path.home() / ".agent-eval" / "sent"
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    (directory / digest(body)).touch(exist_ok=False, mode=0o600)
    return jev.post(body, key)


def run(args):
    if args.mode == "collect":
        row = collect(args.source, thread_state=args.thread_state)
        parse(row)
        signature = digest(jev.encode(row))
        if args.confirm_public != signature:
            return {"snapshot_sha256": signature}
        return row
    data = Path(args.file).read_bytes()
    rows = [
        json.loads(line, object_pairs_hook=_unique)
        for line in data.decode().splitlines()
    ]
    if not rows or len({r["source_url"] for r in rows}) != len(rows):
        raise ValueError
    records = [parse(row) for row in rows]
    plans = [plan(example.review, evidence) for example, evidence in records]
    summary = dict(
        mode=args.mode,
        model=jev.MODEL,
        sha256=digest(data),
        shape=[{k: len(v) for k, v in p.items()} for p in plans],
        **estimate(plans),
    )
    if args.mode == "dry-run":
        return summary
    if args.audited_sha256 != digest(data):
        raise ValueError
    send = None
    cap = 0
    if args.mode == "live":
        print(json.dumps(summary), file=sys.stderr, flush=True)
        cap = args.max_input_tokens
        if (
            cap <= 0
            or summary["estimated_input_tokens"] > cap
            or summary["estimated_nano_usd"] > args.max_nano_usd
        ):
            raise ValueError
        cap = min(cap, args.max_nano_usd // jev.NANO_USD)
        reference = selected_reference(args.resolve_key_ref)
        if reference is None:
            key = require_api_key()
        for row in rows:
            verify(row)
        if reference is not None:
            key = require_api_key(reference)
        send = partial(once, key=key)
    return summary | evaluate(records, plans, send, cap=cap)


def main(argv=None):
    parser = argparse.ArgumentParser()
    modes = parser.add_subparsers(dest="mode", required=True)
    collector = modes.add_parser("collect")
    collector.add_argument("source")
    collector.add_argument("--thread-state", action="store_true")
    collector.add_argument("--confirm-public")
    for mode in ("dry-run", "mock", "live"):
        sub = modes.add_parser(mode)
        sub.add_argument("file")
        if mode != "dry-run":
            sub.add_argument("--audited-sha256", required=True)
        if mode == "live":
            sub.add_argument("--resolve-key-ref", action="store_true")
            sub.add_argument("--max-input-tokens", type=int, required=True)
            sub.add_argument("--max-nano-usd", type=int, required=True)
    args = parser.parse_args(argv)
    try:
        print(json.dumps(run(args), ensure_ascii=False))
    except Exception:  # noqa: BLE001 - redact all transport diagnostics
        print(
            "処理を中止しました。入力・公開証拠・上限・送信履歴を確認してください。",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
