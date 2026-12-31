"""Exercise the workflows' actual jq filters without tokens or GitHub calls."""

import json
import re
import subprocess
import unittest
from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github/workflows"
APPROVE = (WORKFLOWS / "00-comment-approve.yaml").read_text()
REVIEW = (WORKFLOWS / "request-codex-review.yml").read_text()
OWNER = 96107941


class CommentWorkflowTests(unittest.TestCase):
    def test_workflow_boundaries(self):
        for workflow, command, jobs, permissions in (
            (
                APPROVE,
                "approve",
                ["approve", "approve-docs-and-config"],
                "\n  contents: read",
            ),
            (REVIEW, "/codex-review", ["relay"], " {}"),
        ):
            header, body = workflow.split("\njobs:\n")
            triggers = "  issue_comment:\n    types: [created]\n"
            if workflow == APPROVE:
                triggers += "  pull_request:\n    types: [opened, synchronize, reopened, ready_for_review]\n"
            self.assertEqual(
                header.split("\non:\n")[1], triggers + "permissions:" + permissions
            )
            self.assertEqual(re.findall(r"^  ([\w-]+):$", body, re.MULTILINE), jobs)
            guard = body.split("    if: ", 1)[1].split("    runs-on:", 1)[0]
            self.assertEqual(
                guard.splitlines()[1:6],
                [
                    "      github.event_name == 'issue_comment' &&",
                    "      github.event.action == 'created' &&",
                    "      github.event.issue.pull_request &&",
                    "      github.event.issue.state == 'open' &&",
                    f"      github.event.comment.body == '{command}' &&",
                ],
            )
            self.assertIn("github.event.comment.user.type == 'User'", guard)
            self.assertIn("github.event.repository.owner.id == 96107941", guard)
            self.assertIn(
                "github.event.comment.user.id == github.event.repository.owner.id",
                guard,
            )
            self.assertNotIn("y-writings", guard)
            steps = body.split("\n  approve-docs-and-config:")[0].split(
                "      - name: "
            )[1:]
            self.assertEqual(len(steps), 3 if workflow == APPROVE else 2)
            self.assertIn("id: check", steps[0])
            for step in steps[1:]:
                self.assertIn(
                    "        if: steps.check.outputs.matched == 'true'\n", step
                )
        self.assertIn("github.event.comment.user.login == 'cursor[bot]'", REVIEW)
        self.assertIn(
            "    permissions:\n      contents: read\n      pull-requests: read\n",
            APPROVE,
        )

    def test_raw_event_filters(self):
        for workflow, command in ((APPROVE, "approve"), (REVIEW, "/codex-review")):
            self.check_filter(workflow, command)

    def check_filter(self, workflow, command):
        program = workflow.split("jq -r '", 1)[1].split(
            '\' "$GITHUB_EVENT_PATH" >> "$GITHUB_OUTPUT"', 1
        )[0]
        user = {"type": "User", "login": "renamed", "id": OWNER}
        event = {
            "action": "created",
            "repository": {"owner": {"id": OWNER}},
            "issue": {"state": "open", "pull_request": {}},
            "comment": {"body": command, "user": user},
        }

        def check(expected, **changes):
            payload = event | changes
            with self.subTest(command=command, payload=payload):
                result = subprocess.run(
                    ["jq", "-r", program],
                    input=json.dumps(payload),
                    text=True,
                    capture_output=True,
                    check=True,
                )
                self.assertEqual(result.stdout, "matched=true\n" if expected else "")

        check(True)
        check(False, action="edited")
        check(False, issue={"state": "open"})
        check(False, issue={"state": "closed", "pull_request": {}})
        check(False, repository={"owner": {"id": 123}})
        for body in (command.upper(), command + " ", "other"):
            check(False, comment={"body": body, "user": user})
        for author in (
            {"type": "User", "login": "y-writings"},
            *(
                user | {"login": "y-writings", "id": value}
                for value in (123, None, 0, str(OWNER))
            ),
            user | {"type": "Bot"},
            {"type": "User", "login": "cursor[bot]", "id": 123},
        ):
            check(False, comment={"body": command, "user": author})
        check(
            workflow == REVIEW,
            comment={
                "body": command,
                "user": {"type": "Bot", "login": "cursor[bot]"},
            },
        )
