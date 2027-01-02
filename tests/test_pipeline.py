import base64
import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from agent_eval import __main__ as cli
from agent_eval import jev
from agent_eval.collect import BOT, collect
from agent_eval.evaluate import DUP, FIX, SCOPE, decide, evaluate, plan

FILE = Path(__file__).with_name("synthetic.jsonl")


def answer(p=0.9):
    return {
        "model": jev.MODEL,
        "answers": {"check": {"type": "noul", "noul": p}},
        "usage": {"input_tokens": 10, "output_tokens": 1},
    }


def github():
    repo = "/repos/example/synthetic"
    pr = repo + "/pulls/1"
    url = "https://api.github.com" + pr

    def comment(i, body):
        return {
            "id": i,
            "pull_request_url": url,
            "html_url": f"https://github.com/example/synthetic/pull/1#discussion_r{i}",
            "pull_request_review_id": i,
            "original_commit_id": "a" * 40,
            "user": {"login": BOT, "type": "Bot"},
            "updated_at": "now",
            "created_at": "now",
            "body": body,
            "path": "index.py",
            "side": "RIGHT",
            "original_line": 2,
        }

    def file(path, data):
        return {
            "type": "file",
            "path": path,
            "size": len(data),
            "encoding": "base64",
            "content": base64.b64encode(data).decode(),
        }

    return {
        repo: {
            "private": False,
            "visibility": "public",
            "full_name": "example/synthetic",
        },
        pr: {
            "head": {"sha": "b" * 40},
            "review_comments": 4,
            "url": url,
            "merged": True,
        },
        pr + "/comments?per_page=100": [
            comment(122, "Negative offsets wrap"),
            comment(123, "Reject negative offsets"),
            comment(124, "future"),
            dict(comment(125, "resolved"), in_reply_to_id=123),
        ],
        pr + "/reviews?per_page=100": [
            {
                "id": i,
                "commit_id": "a" * 40,
                "submitted_at": f"2025-01-0{i - 120}T10:00:00Z",
            }
            for i in range(122, 126)
        ],
        repo + "/contents/TASK.md?ref=" + "a" * 40: file(
            "TASK.md", b"Validate offsets"
        ),
        repo + "/compare/" + "a" * 40 + "..." + "b" * 40: {
            "status": "ahead",
            "merge_base_commit": {"sha": "a" * 40},
        },
        repo + "/contents/index.py?ref=" + "a" * 40: file("index.py", b"# lookup\n"),
        repo + "/contents/index.py?ref=" + "b" * 40: file("index.py", b"# read\n"),
    }


class Pipeline(unittest.TestCase):
    def setUp(self):
        self.row = json.loads(FILE.read_text())
        self.source = self.row["source_url"]
        self.record = cli.parse(self.row)
        self.queries = plan(self.record[0].review, self.record[1])

    def invoke(self, *args, code=0):
        output = io.StringIO()
        errors = io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            self.assertEqual(cli.main(list(map(str, args))), code)
        self.assertNotIn("sensitive", errors.getvalue() + output.getvalue())
        return json.loads(output.getvalue()) if not code else None

    def test_offline(self):
        with (
            patch.object(jev, "exchange") as network,
            patch.object(cli, "require_api_key") as key,
            patch.object(cli, "selected_reference") as select,
        ):
            estimate = self.invoke("dry-run", FILE)
            self.assertEqual(estimate["requests"], 6)
            self.assertNotIn("rows", estimate)
            report = self.invoke("mock", FILE, "--audited-sha256", estimate["sha256"])
            self.assertIsNone(report["usage"])
            self.assertEqual(report["metrics"][FIX]["dangerous"], [self.source])
            network.assert_not_called()
            key.assert_not_called()
            select.assert_not_called()

    def test_isolation(self):
        for axis, bodies in self.queries.items():
            for body in bodies:
                state = json.loads(json.loads(body)["state"])
                self.assertEqual(
                    set(state),
                    {"finding", {SCOPE: "task", DUP: "earlier", FIX: "change"}[axis]},
                )
        self.assertEqual(decide(DUP, [0.1], True)[0], "no")
        self.assertEqual(decide(DUP, [0.1], False)[0], "unknown")
        self.assertEqual(decide(DUP, [0.1, 0.9], True)[0], "yes")
        self.assertEqual(decide(FIX, [], True)[0], "unknown")
        self.assertEqual(decide(SCOPE, [0.5], True)[0], "unknown")

    def test_collection(self):
        db = github()
        with patch.object(jev, "HTTPSConnection") as https:
            response = https.return_value.getresponse.return_value
            response.status = 200
            response.length = 0
            response.headers.get_content_type.return_value = "application/json"
            response.read.side_effect = lambda n: jev.encode(
                db[https.return_value.request.call_args.args[1]]
            )
            signature = self.invoke("collect", self.source)["snapshot_sha256"]
            row = self.invoke("collect", self.source, "--confirm-public", signature)
            for call in https.return_value.request.call_args_list:
                self.assertEqual(call.args[0], "GET")
                self.assertNotIn("Authorization", call.args[3])
            self.assertEqual(row["review"], self.row["review"])
            self.assertEqual(row["evidence"], self.row["evidence"])
            self.assertEqual(row["actual"][FIX], "unknown")
            self.assertNotIn("resolved", str(row))
            self.assertEqual(len(row["replies"]), 1)
            response.status = 302
            self.invoke("collect", self.source, code=1)

    def test_treatment_is_not_a_label(self):
        db = github()
        _, _, comments, reviews, *_ = db.values()
        comments[-1]["body"] = "修正不要"
        row = collect(self.source, db.__getitem__)
        self.assertEqual(row["replies"][0]["claim"], "unnecessary")
        self.assertEqual(row["actual"][FIX], "unknown")
        reviews[1]["commit_id"] = "b" * 40
        with self.assertRaises(ValueError):
            collect(self.source, db.__getitem__)

    def test_key_pattern_preserves_ordinary_words(self):
        db = github()
        _, _, comments, *_ = db.values()
        finding = comments[1]
        finding["body"] = "Use the task-specific limit for disk-backed storage."
        row = collect(self.source, db.__getitem__)
        self.assertIn(finding["body"], row["review"]["finding"])
        finding["body"] = "token: sk-" + "x" * 24
        with self.assertRaisesRegex(ValueError, "unsafe content"):
            collect(self.source, db.__getitem__)

    def test_refusal(self):
        db = github()
        read = Mock(side_effect=db.__getitem__)
        with self.assertRaises(ValueError):
            collect(self.source.replace(".com", ".com.fake"), read)
        read.assert_not_called()
        info, pr, comments, *_ = db.values()
        info["visibility"] = "private"
        with self.assertRaises(ValueError):
            collect(self.source, read)
        info["visibility"] = "public"
        pr["head"]["sha"] = "a" * 40
        comments[0]["updated_at"] = "later"
        row = collect(self.source, read)
        self.assertFalse(row["evidence"]["complete"])
        self.assertIsNone(row["evidence"]["diff"])
        comments[1]["body"] = "Authorization: sensitive"
        with self.assertRaises(ValueError):
            collect(self.source, read)

    def test_fail_closed(self):
        for p in (False, -0.1, 1.1, float("nan"), "0.5"):
            with self.assertRaises(RuntimeError):
                jev.ask(b"", lambda _, p=p: answer(p))
        for bad in (
            {"model": "jev-latest"},
            {"answers": {}},
            {"usage": {"input_tokens": True, "output_tokens": 0}},
        ):
            with self.assertRaises(RuntimeError):
                jev.ask(b"", lambda _, bad=bad: answer() | bad)
        with self.assertRaises(RuntimeError) as error:
            jev.ask(b"", Mock(side_effect=TimeoutError("sensitive")))
        self.assertIsNone(error.exception.__context__)

    def test_live_rechecks_content(self):
        with patch.object(
            cli, "collect", side_effect=lambda s: collect(s, github().__getitem__)
        ):
            row = cli.collect(self.source)
            row["review"]["finding"] = "local content"
            with self.assertRaises(ValueError):
                cli.verify(row)

    @patch.dict(os.environ, {}, clear=True)
    def test_simulated_live(self):
        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(Path, "home", return_value=Path(temp)),
            patch.object(cli, "require_api_key", return_value="sensitive"),
            patch.object(
                cli, "collect", side_effect=lambda s: collect(s, github().__getitem__)
            ),
            patch.object(jev, "post", return_value=answer()) as send,
        ):
            data = Path(temp) / "row"
            data.write_bytes(jev.encode(cli.collect(self.source)))
            args = [
                "live",
                data,
                "--audited-sha256",
                cli.digest(data.read_bytes()),
                "--max-nano-usd",
                1000000,
                "--max-input-tokens",
            ]
            self.invoke(*args, 1, code=1)
            send.assert_not_called()
            result = self.invoke(*args, 10000)
            self.assertEqual(result["usage"]["input_tokens"], 60)
            self.assertIsNone(result["metrics"][FIX]["agreement"])
            self.invoke(*args, 10000, code=1)
            self.assertEqual(send.call_count, 6)

    @patch.dict(os.environ, {"TYPESAFE_API_KEY": "legacy"}, clear=True)
    def test_live_key_selection(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(Path, "home", return_value=Path(tmp).resolve()),
            patch.object(cli, "verify") as verify,
            patch.object(cli, "once", jev.post),
            patch.object(jev, "exchange", return_value=answer()) as send,
            patch("subprocess.run") as op,
        ):
            root = Path.home() / ".config/yororaji/infra-config-private"
            config = root / "agent-eval" / "config.toml"
            config.parent.mkdir(parents=True)
            ref = "op://test/service/key"
            valid = f'[env]\nTYPESAFE_API_KEY_REF = "{ref}"'
            op.return_value.stdout = b"sensitive"
            digest = cli.digest(FILE.read_bytes())
            args = [
                "live",
                FILE,
                "--audited-sha256",
                digest,
                "--max-nano-usd",
                1000000,
                "--max-input-tokens",
                10000,
            ]
            flag = "--resolve-key-ref"

            def check_key(expected, *options):
                send.reset_mock()
                self.invoke(*args, *options)
                self.assertEqual(send.call_count, 6)
                for call in send.call_args_list:
                    self.assertEqual(
                        call.args[4]["Authorization"], "Bearer " + expected
                    )

            self.invoke(*args, flag, code=1)
            with patch.dict(os.environ, {}, clear=True):
                self.invoke(*args, code=1)
            config.parent.rmdir()
            config.parent.symlink_to("missing", target_is_directory=True)
            self.invoke(*args, code=1)
            config.parent.unlink()
            config.parent.mkdir()
            config.symlink_to("missing")
            self.invoke(*args, code=1)
            self.invoke(*args, flag, code=1)
            config.unlink()
            config.mkdir()
            self.invoke(*args, flag, code=1)
            config.rmdir()
            for bad in (
                "[",
                "",
                "[env]\nTYPESAFE_API_KEY_REF = 2",
                valid.replace(ref, "sensitive"),
                valid.replace(ref, "op://x/y"),
                valid + '\nTYPESAFE_API_KEY = "sensitive"',
                valid + "\n" + valid,
            ):
                config.write_text(bad)
                self.invoke(*args, flag, code=1)
            config.write_text(valid)
            self.invoke(*args, code=1)
            with (
                patch.object(Path, "open", side_effect=PermissionError),
                self.assertRaises(PermissionError),
            ):
                cli.selected_reference(True)
            self.invoke(*args[:3], "wrong", *args[4:], flag, code=1)
            self.invoke(*args[:-1], 1, flag, code=1)
            verify.assert_not_called()
            verify.side_effect = ValueError
            self.invoke(*args, flag, code=1)
            verify.side_effect = None
            op.assert_not_called()
            send.assert_not_called()
            op.side_effect = subprocess.CalledProcessError(1, "sensitive")
            self.invoke(*args, flag, code=1)
            send.assert_not_called()
            op.side_effect = None
            op.reset_mock()
            check_key("sensitive", flag)
            op.assert_called_once()
            self.assertEqual(op.call_args.args[0], ["op", "read", "--no-newline", ref])
            self.assertEqual(op.call_args.kwargs["stderr"], subprocess.DEVNULL)
            self.assertNotIn("TYPESAFE_API_KEY", op.call_args.kwargs["env"])
            config.rename(config.with_suffix(".away"))
            check_key("legacy")
            op.assert_called_once()

    def test_insufficient(self):
        send = Mock(side_effect=[answer(0.3), answer()] * 3)
        result = evaluate([self.record] * 2, [self.queries] * 2, send, cap=10000)
        self.assertEqual(send.call_count, 6)
        self.assertEqual(result["rows"][0][SCOPE]["candidate"], "unknown")


class ThreadState(unittest.TestCase):
    def setUp(self):
        self.db = github()
        info, pull, comments, *_ = self.db.values()
        info["node_id"] = "repo-id"
        pull["node_id"] = "pr-id"
        self.source = comments[1]["html_url"]
        comments[1]["node_id"] = "comment-id"

        def page(nodes):
            return {
                "nodes": nodes,
                "totalCount": len(nodes),
                "pageInfo": {"hasNextPage": False},
            }

        self.comments = page(
            [
                {"id": "comment-id", "url": self.source},
                {"id": "reply-id", "url": comments[-1]["html_url"]},
            ]
        )
        self.thread = {
            "comments": self.comments,
            "isResolved": True,
            "isOutdated": True,
        }
        self.threads = page([self.thread])
        self.pr = {
            "id": "pr-id",
            "number": 1,
            "headRefOid": "b" * 40,
            "reviewThreads": self.threads,
        }
        self.repo = {
            "id": "repo-id",
            "nameWithOwner": "example/synthetic",
            "visibility": "PUBLIC",
            "pullRequest": self.pr,
        }
        self.result = {"data": {"repository": self.repo}}
        self.graph = self.enterContext(
            patch("agent_eval.threads.exchange", return_value=self.result)
        )
        self.enterContext(
            patch.dict("os.environ", {"AGENT_EVAL_GITHUB_READ_TOKEN": "sensitive"})
        )

    def read(self):
        return collect(self.source, self.db.__getitem__, thread_state=True)

    def test_explicit_only_and_isolation(self):
        plain = collect(self.source, self.db.__getitem__)
        self.graph.assert_not_called()
        row = self.read()
        self.assertEqual(row["resolution"], {"isResolved": True, "isOutdated": True})
        self.assertEqual(row["actual"][FIX], "unknown")
        self.assertNotIn("sensitive", str(row))

        def requests(data):
            example, evidence = cli.parse(data)
            return plan(example.review, evidence)

        self.assertEqual(requests(plain), requests(row))
        host, method, path, body, _ = self.graph.call_args.args
        self.assertEqual((host, method, path), ("api.github.com", "POST", "/graphql"))
        self.assertTrue(json.loads(body)["query"].strip().startswith("query "))
        self.assertNotIn("body", json.loads(body)["query"])
        with patch.object(cli, "collect", return_value=plain):
            cli.verify(row)
        self.graph.assert_called_once()

    def test_anonymous_first(self):
        with patch.dict("os.environ", {"AGENT_EVAL_GITHUB_READ_TOKEN": ""}):
            self.assertEqual(self.read()["resolution"]["isResolved"], "unknown")
        self.db["/repos/example/synthetic"]["private"] = True
        with self.assertRaises(ValueError):
            self.read()
        self.graph.assert_not_called()

    def test_fail_closed(self):
        for obj, key, value in [
            (self.repo, "visibility", "PRIVATE"),
            (self.repo, "nameWithOwner", "other/repo"),
            (self.repo, "id", "private"),
            (self.pr, "id", "other"),
            (self.pr, "number", 2),
            (self.pr, "headRefOid", "a" * 40),
            (self.threads["pageInfo"], "hasNextPage", True),
            (self.comments["pageInfo"], "hasNextPage", True),
            (self.comments, "totalCount", 3),
            (self.comments["nodes"][0], "id", "other"),
            (self.comments["nodes"][0], "url", "other"),
            (self.comments["nodes"][1], "url", "private"),
            (self.thread, "isResolved", 1),
            (self.result, "errors", [{"message": "sensitive"}]),
        ]:
            with self.subTest(key=key), patch.dict(obj, {key: value}):
                self.assertEqual(
                    self.read()["resolution"],
                    {"isResolved": "unknown", "isOutdated": "unknown"},
                )
        self.graph.side_effect = PermissionError("sensitive")
        output = io.StringIO()
        with (
            patch(
                "agent_eval.collect.exchange",
                side_effect=lambda host, method, path, **kw: self.db[path],
            ),
            redirect_stdout(output),
            redirect_stderr(output),
        ):
            signature = cli.digest(jev.encode(self.read()))
            self.assertEqual(
                cli.main(
                    [
                        "collect",
                        self.source,
                        "--thread-state",
                        "--confirm-public",
                        signature,
                    ]
                ),
                0,
            )
        self.assertNotIn("sensitive", output.getvalue())
        self.assertEqual(
            json.loads(output.getvalue())["resolution"]["isOutdated"], "unknown"
        )
