"""Optional read-only metadata for a previously verified public REST snapshot."""

import os
import re

from .contracts import _text
from .jev import encode, exchange

QUERY = """
query ThreadState($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    id nameWithOwner visibility
    pullRequest(number: $number) {
      id number headRefOid
      reviewThreads(first: 100) {
        totalCount pageInfo { hasNextPage }
        nodes {
          isResolved isOutdated
          comments(first: 100) {
            totalCount pageInfo { hasNextPage }
            nodes { id url }
          }
        }
      }
    }
  }
}
"""


def unknown():
    return {"isResolved": "unknown", "isOutdated": "unknown"}


def complete(connection):
    nodes = connection["nodes"]
    count = connection["totalCount"]
    if (
        type(nodes) is not list
        or type(count) is not int
        or len(nodes) != count
        or connection["pageInfo"]["hasNextPage"] is not False
    ):
        raise ValueError
    return nodes


def lookup(info, pull, number, finding, replies):
    try:
        token = os.getenv("AGENT_EVAL_GITHUB_READ_TOKEN", "")
        if not re.fullmatch("[A-Za-z0-9_]+", token):
            return unknown()
        owner, name = info["full_name"].split("/")
        variables = {"owner": owner, "name": name, "number": int(number)}
        result = exchange(
            "api.github.com",
            "POST",
            "/graphql",
            encode({"query": QUERY, "variables": variables}),
            {
                "User-Agent": "agent-eval",
                "Content-Type": "application/json",
                "Authorization": "Bearer " + token,
            },
        )
        if "errors" in result:
            return unknown()
        repo = result["data"]["repository"]
        pr = repo["pullRequest"]
        if (
            repo["visibility"] != "PUBLIC"
            or repo["nameWithOwner"] != info["full_name"]
            or repo["id"] != _text(info["node_id"])
            or pr["id"] != _text(pull["node_id"])
            or type(pr["number"]) is not int
            or pr["number"] != int(number)
            or pr["headRefOid"] != pull["head"]["sha"]
        ):
            return unknown()
        matched = []
        for thread in complete(pr["reviewThreads"]):
            comments = complete(thread["comments"])
            if not comments:
                return unknown()
            root = comments[0]
            if (
                root["id"] == _text(finding["node_id"])
                or root["url"] == finding["html_url"]
            ):
                if (
                    root["id"] != finding["node_id"]
                    or root["url"] != finding["html_url"]
                    or len(comments) != len(replies) + 1
                    or sorted(c["url"] for c in comments[1:])
                    != sorted(r["url"] for r in replies)
                ):
                    return unknown()
                matched.append(thread)
        (thread,) = matched
        state = {key: thread[key] for key in unknown()}
        if all(type(value) is bool for value in state.values()):
            return state
    except Exception:  # noqa: BLE001, S110 - discard private response and transport errors
        pass
    return unknown()
