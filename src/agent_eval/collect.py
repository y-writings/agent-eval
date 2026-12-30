"""Anonymous public REST only. Never follow links returned by a server."""

import base64
import difflib
import re
from datetime import datetime
from urllib.parse import quote

from . import threads
from .contracts import _head, _text
from .jev import exchange

BOT = "chatgpt-codex-connector[bot]"
SOURCE = re.compile(
    r"https://github\.com/([A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+)/pull/([1-9][0-9]*)#discussion_r([1-9][0-9]*)"
)
UNSAFE = re.compile(
    r"(?i)private key|authorization|password|secret|api[_ -]?key|bearer\s|gh[pousr]_|github_pat_|"
    r"(?<![a-z0-9])sk-[a-z0-9_-]{12,}|AKIA|xox[baprs]-|[a-z0-9_+/=-]{40,}|traceback|::debug::|"
    r"^\s*(?:\[?(?:info|warn|debug|error)\b|\d{4}-\d\d-\d\d[T ])|"
    r"[\x00-\x08\x0b-\x1f\x7f]",
    re.MULTILINE,
)


def safe(value):
    if len(_text(value)) > 32000 or UNSAFE.search(value):
        raise ValueError("unsafe content")
    return value


def public(path):
    return exchange("api.github.com", "GET", path, headers={"User-Agent": "agent-eval"})


def location(comment):
    line = comment["original_line"]
    if type(line) is not int or line <= 0:
        raise ValueError
    path = safe(comment["path"])
    if any(part in ("", ".", "..") for part in path.split("/")):
        raise ValueError
    return f"{path}:{line} ({comment['side']})\n{safe(comment['body'])}"


def contents(get, path, sha):
    blob = get(f"/contents/{quote(path)}?ref={sha}")
    if blob["type"] != "file" or blob["path"] != path or blob["encoding"] != "base64":
        raise ValueError
    data = base64.b64decode(blob["content"].replace("\n", ""), validate=True)
    if len(data) != blob["size"]:
        raise ValueError
    return safe(data.decode())


def change(get, path, head, decision):
    if head == decision:
        return None
    comparison = get(f"/compare/{head}...{decision}")
    if (
        comparison["status"] != "ahead"
        or comparison["merge_base_commit"]["sha"] != head
    ):
        return None
    before = contents(get, path, head)
    after = contents(get, path, decision)
    if before == after or not all(v.endswith("\n") for v in (before, after)):
        return None
    return safe(
        "".join(
            difflib.unified_diff(
                before.splitlines(True), after.splitlines(True), "review", "decision"
            )
        )
    )


def reply_record(comment):
    # A literal claim is useful for follow-up, never ground truth.
    claims = {
        "fixed": "fixed",
        "修正しました": "fixed",
        "no fix needed": "unnecessary",
        "修正不要": "unnecessary",
    }
    phrase = comment["body"].strip().casefold().rstrip(".。")
    return {"url": comment["html_url"], "claim": claims.get(phrase, "unknown")}


def collect(source, read=public, *, thread_state=False):
    match = SOURCE.fullmatch(source)
    if not match or match[1].split("/")[1] in (".", ".."):
        raise ValueError
    repo, number, target = match.groups()
    root = "/repos/" + repo

    def get(path):
        return read(root + path)

    info = get("")
    if (
        info["full_name"] != repo
        or info["visibility"] != "public"
        or info["private"] is not False
    ):
        raise ValueError
    pr = "/pulls/" + number
    pull = get(pr)
    decision = _head(pull["head"]["sha"])
    comments = get(pr + "/comments?per_page=100")
    reviews = get(pr + "/reviews?per_page=100")
    if (
        pull["url"] != "https://api.github.com" + root + pr
        or len(comments) >= 100
        or len(reviews) >= 100
        or len(comments) != pull["review_comments"]
    ):
        raise ValueError
    submitted = {r["id"]: datetime.fromisoformat(r["submitted_at"]) for r in reviews}
    commits = {r["id"]: _head(r["commit_id"]) for r in reviews}
    roots = []
    replies = []
    for c in comments:
        if (
            c["pull_request_url"] != pull["url"]
            or c["html_url"]
            != f"https://github.com/{repo}/pull/{number}#discussion_r{int(c['id'])}"
        ):
            raise ValueError
        if "in_reply_to_id" in c:
            if c["in_reply_to_id"] == int(target):
                replies.append(reply_record(c))
            continue
        roots.append((submitted[c["pull_request_review_id"]], c))
    ((when, finding),) = [(t, c) for t, c in roots if c["html_url"] == source]
    if (
        finding["user"]["login"] != BOT
        or finding["user"]["type"] != "Bot"
        or finding["updated_at"] != finding["created_at"]
    ):
        raise ValueError
    head = _head(finding["original_commit_id"])
    if commits[finding["pull_request_review_id"]] != head:
        raise ValueError
    previous = []
    complete = True
    for time, c in sorted(roots, key=lambda pair: pair[0]):
        if c is finding or time > when:
            continue
        if (
            time == when
            or c["updated_at"] != c["created_at"]
            or commits[c["pull_request_review_id"]] != c["original_commit_id"]
        ):
            complete = False
            continue
        previous.append(location(c))
    try:
        spec = contents(get, "TASK.md", head)
    except Exception:  # noqa: BLE001 - redact all transport diagnostics
        spec = None
    try:
        diff = change(get, finding["path"], head, decision)
    except Exception:  # noqa: BLE001 - redact all transport diagnostics
        diff = None
    return {
        "source_url": source,
        "review": {
            "review_head": head,
            "finding": location(finding),
            "previous": previous,
        },
        "evidence": {"spec": spec, "complete": complete, "diff": diff},
        "actual": {
            "decision_head": decision,
            "scope": "unknown",
            "duplicate": "unknown",
            "fixed_after_change": "unknown",
        },
        "replies": replies,
        "resolution": threads.lookup(info, pull, number, finding, replies)
        if thread_state
        else threads.unknown(),
    }
