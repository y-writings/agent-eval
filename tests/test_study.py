import io
import json
import tempfile
import tomllib
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from agent_eval import jev, study
from agent_eval.evaluate import AXES, DUP, FIX, SCOPE, UNKNOWN
from agent_eval.jev import encode

FILE = Path(__file__).with_name("study.ndjson")
DATA = FILE.read_bytes()


class StudyTests(unittest.TestCase):
    def test_entry_points_offline(self):
        with (
            patch("agent_eval.jev.HTTPSConnection") as network,
            patch("agent_eval.study.require_api_key") as key,
        ):
            for mode in ("dry-run", "mock"):
                with (
                    patch("sys.argv", ["study", mode, str(FILE)]),
                    redirect_stdout(io.StringIO()) as out,
                ):
                    study.main()
                report = json.loads(out.getvalue())
                self.assertEqual(report["mode"], mode)
                self.assertEqual(report["unique_requests"], 70)
                self.assertEqual("rows" in report, mode == "mock")
            network.assert_not_called()
            key.assert_not_called()

    def test_requests_and_collisions(self):
        send = Mock(side_effect=study.mock)
        report = study.study(DATA, send)
        self.assertEqual(send.call_count, 70)
        bodies = [call.args[0] for call in send.call_args_list]
        self.assertEqual(len(set(bodies)), 70)
        self.assertEqual(
            report["estimated_input_tokens"], sum(2 * len(b) + 512 for b in bodies)
        )
        self.assertEqual(
            report["estimated_nano_usd"], report["usage"]["standard_nano_usd"]
        )
        for body in bodies:
            self.assertLessEqual(len(body), 2048)
            payload = json.loads(body)
            self.assertEqual(set(payload), {"model", "state", "questions"})
            self.assertEqual(payload["model"], "jev-1.16.0")
            self.assertEqual(
                set(payload["questions"]),
                {a + "_" + q for a in AXES for q in ("yes", "sufficient")},
            )
            self.assertEqual(
                set(json.loads(payload["state"])),
                {
                    "requirement",
                    "cause",
                    "site",
                    "complete",
                    "reproduced",
                    "touched",
                    "after",
                },
            )
        rows = report["rows"]
        for i, axis in [(12, SCOPE), (14, FIX)]:
            self.assertNotEqual(
                rows[i]["expected"][axis], rows[i + 1]["expected"][axis]
            )
            self.assertEqual(rows[i]["scores"], rows[i + 1]["scores"])
            self.assertEqual(rows[i]["baseline"][axis], UNKNOWN)
        for split, n in (("development", 12), ("holdout", 60)):
            for axis in AXES:
                self.assertEqual(report[split]["baseline"][axis]["total"], n)
                self.assertEqual(report[split]["baseline"][axis]["dangerous_count"], 0)
        self.assertIn(17, report["holdout"]["candidate"]["active_excluded"])
        self.assertEqual(report["holdout"]["baseline"]["active_excluded"], [])
        self.assertIn(17, report["holdout"]["candidate"][DUP]["dangerous"])
        self.assertIn(17, report["holdout"]["candidate"][FIX]["dangerous"])

    def test_reject_before_first_attempt(self):
        send = Mock()
        lines = DATA.splitlines()

        def invalid(data, **limits):
            with self.assertRaises(ValueError):
                study.study(data, send, **limits)

        for field, value in (
            ("source", "https://invalid.example"),
            ("cause", "free text"),
            ("complete", 1),
            ("touched", None),
            ("site", []),
            ("requirement", {}),
        ):
            last = json.loads(lines[-1])
            last["features"][field] = value
            invalid(b"\n".join(lines[:-1] + [encode(last)]))
        invalid(DATA.replace(b'"scope":', b'"scope":"in","scope":', 1))
        invalid(DATA.replace(b'"scope":"in"', b'"scope":"other"', 1))
        invalid(DATA.replace(b'"expected":', b'"id":1,"expected":', 1))
        invalid(b"\n".join(lines[:-1] + lines[:1]))
        invalid(DATA + lines[0])
        invalid(b"\n".join(lines[:-1]))
        for cap in (0, True, 72 * 65536 + 1):
            invalid(DATA, token_cap=cap)
        for cap in (1, 200_000_001):
            invalid(DATA, nano_cap=cap)
        send.assert_not_called()

    def test_confidence_and_danger(self):
        f = json.loads(DATA.splitlines()[0])["features"]
        scores = dict.fromkeys(study.QUESTIONS, 0.9)
        scores["scope_sufficient"] = 0.79
        scores["duplicate_yes"] = 0.5
        scores["fixed_after_change_yes"] = 0.2
        self.assertEqual(
            study.candidate(f, scores), {SCOPE: UNKNOWN, DUP: UNKNOWN, FIX: "no"}
        )
        scores["duplicate_yes"] = 0.1
        self.assertEqual(study.candidate(f | {"complete": False}, scores)[DUP], UNKNOWN)
        rows = [
            {"id": i, "expected": {SCOPE: a}, "candidate": {SCOPE: p}}
            for i, (a, p) in enumerate(
                [("in", "out"), ("in", UNKNOWN), ("out", "out"), (UNKNOWN, "in")]
            )
        ]
        result = study.metrics(rows, "candidate", SCOPE)
        self.assertEqual(result["dangerous"], [0])
        self.assertEqual(result["confusion"]["in->unknown"], 1)
        self.assertEqual(result["coverage"], 0.75)
        self.assertEqual(result["labels"]["out"], {"precision": 0.5, "recall": 1})
        self.assertIsNone(result["labels"]["in"]["precision"])
        self.assertEqual(result["labels"]["in"]["recall"], 0)

    def test_actual_usage_and_no_retries(self):
        response = study.mock(b"")
        response["usage"]["input_tokens"] = 65536
        for limits, count in [
            ({"token_cap": 222000}, 4),
            ({"nano_cap": 10_000_000}, 4),
            ({"token_cap": 262144}, 4),
        ]:
            send = Mock(return_value=response)
            with self.assertRaises(ValueError):
                study.study(DATA, send, **limits)
            self.assertEqual(send.call_count, count)
        send = Mock(side_effect=TimeoutError)
        with self.assertRaises(TimeoutError):
            study.study(DATA, send)
        send.assert_called_once()

    def test_invalid_response_stops(self):
        response = study.mock(b"")
        for bad in (
            {"model": "other"},
            {"answers": {}},
            {"extra": 0},
            {"usage": {"input_tokens": True, "output_tokens": 0}},
            {"usage": {"input_tokens": 65537, "output_tokens": 0}},
            *(
                {
                    "answers": response["answers"]
                    | {"scope_yes": {"type": "noul", "noul": x}}
                }
                for x in (True, 1.1, float("nan"), "1")
            ),
        ):
            send = Mock(return_value=response | bad)
            with self.assertRaises(ValueError):
                study.study(DATA, send)
            send.assert_called_once()


class LiveStudyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        home_patch = patch.object(Path, "home", return_value=self.home)
        home_patch.start()
        self.addCleanup(home_patch.stop)
        self.external = (
            self.home / ".config/yororaji/infra-config-private/agent-eval/config.toml"
        )
        self.external.parent.mkdir(parents=True)
        self.external.write_text(
            '[env]\nTYPESAFE_API_KEY_REF = "op://example/service/key"\n'
        )

    def run_live(self, data=DATA, *, resolve=True, confirmed=True):
        return study.live(data, resolve_key_ref=resolve, confirmed_provider=confirmed)

    def test_live_cli_uses_reference_once_and_reserves_context(self):
        def maximum(body, key):
            self.assertEqual(key, "synthetic-key")
            result = study.mock(body)
            result["usage"]["input_tokens"] = study.CONTEXT
            return result

        with (
            patch(
                "agent_eval.config.subprocess.run",
                return_value=SimpleNamespace(stdout=b"synthetic-key"),
            ) as op,
            patch.object(jev, "post", side_effect=maximum) as send,
            patch(
                "sys.argv",
                [
                    "study",
                    "live",
                    str(FILE),
                    "--confirm-provider",
                    "--resolve-key-ref",
                ],
            ),
            redirect_stdout(io.StringIO()) as output,
        ):
            study.main()
            with self.assertRaisesRegex(study.LiveStop, "already attempted"):
                self.run_live()
        report = json.loads(output.getvalue())
        self.assertEqual(report["credential_source"], "1password-reference")
        self.assertEqual(
            report["credential_reference_sha256"],
            study.sha256(b"op://example/service/key").hexdigest(),
        )
        self.assertEqual(report["sha256"], study.FIXTURE_SHA256)
        self.assertEqual(report["request_sha256"], study.REQUEST_SHA256)
        self.assertEqual(report["usage"]["input_tokens"], 70 * study.CONTEXT)
        self.assertEqual(report["usage"]["standard_nano_usd"], 192675840)
        self.assertEqual(
            report["usage"]["standard_nano_usd"], report["context_bound_nano_usd"]
        )
        self.assertLessEqual(report["usage"]["standard_nano_usd"], study.MAX_COST)
        op.assert_called_once()
        self.assertEqual(
            op.call_args.args[0],
            ["op", "read", "--no-newline", "op://example/service/key"],
        )
        self.assertEqual(send.call_count, 70)
        self.assertEqual(len(list((self.home / ".agent-eval/sent").iterdir())), 70)
        self.assertNotIn("synthetic-key", output.getvalue())
        self.assertNotIn("op://", output.getvalue())
        bodies = [call.args[0] for call in send.call_args_list]
        self.assertEqual(len(set(bodies)), 70)
        self.assertEqual(
            study.sha256(b"\n".join(bodies)).hexdigest(), study.REQUEST_SHA256
        )

    def test_approval_checks_stop_before_credential_selection(self):
        with (
            patch.object(study, "selected_reference") as select,
            patch.object(study, "require_api_key") as key,
            patch.object(jev, "post") as send,
        ):
            with self.assertRaisesRegex(study.LiveStop, "Confirm the provider"):
                self.run_live(confirmed=False)
            changed = DATA.replace(b'"scope":"in"', b'"scope":"out"', 1)
            self.assertNotEqual(changed, DATA)
            with self.assertRaisesRegex(study.LiveStop, "differ"):
                self.run_live(changed)
            questions = study.QUESTIONS | {
                "scope_yes": {"type": "noul", "instructions": "Different question"}
            }
            with (
                patch.object(study, "QUESTIONS", questions),
                self.assertRaisesRegex(study.LiveStop, "differ"),
            ):
                self.run_live()
            with (
                patch.object(study, "MAX_COST", 192675839),
                self.assertRaisesRegex(study.LiveStop, "differ"),
            ):
                self.run_live()
            select.assert_not_called()
            key.assert_not_called()
            send.assert_not_called()
        self.assertFalse((self.home / ".agent-eval/sent").exists())

    def test_prior_attempt_anywhere_in_batch_stops_before_key(self):
        body = study.build(json.loads(DATA.splitlines()[5])["features"])
        path = jev.attempt_path(body)
        path.parent.mkdir(parents=True)
        path.touch()
        with (
            patch.object(study, "require_api_key") as key,
            patch.object(jev, "post") as send,
            self.assertRaisesRegex(study.LiveStop, "already attempted"),
        ):
            self.run_live()
        key.assert_not_called()
        send.assert_not_called()

    def test_invalid_selection_does_not_attempt_or_resolve(self):
        for config, resolve in (
            ('[env]\nTYPESAFE_API_KEY_REF = "invalid"\n', True),
            ('[env]\nTYPESAFE_API_KEY_REF = "op://example/service/key"\n', False),
            (None, True),
        ):
            if config is None:
                self.external.unlink()
            else:
                self.external.write_text(config)
            with (
                patch.object(study, "require_api_key") as key,
                patch.object(jev, "post") as send,
                self.assertRaisesRegex(study.LiveStop, "Could not select"),
            ):
                self.run_live(resolve=resolve)
            key.assert_not_called()
            send.assert_not_called()
        self.assertFalse((self.home / ".agent-eval/sent").exists())

    def test_failed_attempt_is_never_repeated(self):
        for failure, diagnostic in (
            (TimeoutError("private diagnostic"), "timed out"),
            (jev.HTTPStatusError(402), "HTTP 402"),
            ({"model": "invalid"}, "response or usage error"),
            (
                study.mock(b"")
                | {"usage": {"input_tokens": 65537, "output_tokens": 0}},
                "response or usage error",
            ),
        ):
            with (
                tempfile.TemporaryDirectory() as d,
                patch.object(Path, "home", return_value=Path(d)),
                patch.object(
                    study, "selected_reference", return_value="op://example/service/key"
                ),
                patch.object(
                    study, "require_api_key", return_value="synthetic-key"
                ) as key,
                patch.object(jev, "post") as send,
            ):
                if isinstance(failure, Exception):
                    send.side_effect = failure
                else:
                    send.return_value = failure
                with self.assertRaisesRegex(study.LiveStop, diagnostic) as error:
                    self.run_live()
                self.assertNotIn("private diagnostic", str(error.exception))
                self.assertNotIn("synthetic-key", str(error.exception))
                self.assertEqual(len(list((Path(d) / ".agent-eval/sent").iterdir())), 1)
                with self.assertRaisesRegex(study.LiveStop, "already attempted"):
                    self.run_live()
                key.assert_called_once()
                send.assert_called_once()

    def test_shared_ledger_rejects_duplicate_before_post(self):
        body = study.build(json.loads(DATA.splitlines()[0])["features"])
        with patch.object(jev, "post") as send:
            jev.once(body, key="synthetic-key")
            with self.assertRaises(FileExistsError):
                jev.once(body, key="synthetic-key")
        send.assert_called_once()

    def test_receipt_verification_never_resolves_key_or_network(self):
        with (
            patch.object(study, "require_api_key", return_value="synthetic-key"),
            patch.object(jev, "post", side_effect=lambda body, key: study.mock(body)),
        ):
            report = self.run_live()
        path = self.home / "receipt.json"
        report_path = self.home / "report.json"
        with (
            patch.object(study, "RECEIPT_PATH", path),
            patch.object(study, "REPORT_PATH", report_path),
            patch.object(study, "require_api_key") as key,
            patch.object(jev, "post") as send,
        ):
            study.save_results(report)
            self.assertEqual(
                study.verify_receipt(DATA),
                {"requests": 70, "standard_nano_usd": 9305436},
            )
            original = json.loads(path.read_text())
            for changed in (
                {"credential_source": "legacy-env"},
                {"credential_reference_sha256": "0" * 64},
                {"request_sha256": "0" * 64},
                {"unique_requests": 69},
                {"usage": original["usage"] | {"standard_nano_usd": 1}},
                {"usage": original["usage"] | {"input_tokens": 65536 * 71}},
            ):
                path.write_text(json.dumps(original | changed))
                with self.assertRaises(study.LiveStop):
                    study.verify_receipt(DATA)
            path.write_text(json.dumps(original))
            self.external.write_text(
                '[env]\nTYPESAFE_API_KEY_REF = "op://example/other/key"\n'
            )
            with self.assertRaises(study.LiveStop):
                study.verify_receipt(DATA)
            self.external.write_text(
                '[env]\nTYPESAFE_API_KEY_REF = "op://example/service/key"\n'
            )
            (next((self.home / ".agent-eval/sent").iterdir())).unlink()
            with self.assertRaises(study.LiveStop):
                study.verify_receipt(DATA)
            key.assert_not_called()
            send.assert_not_called()

    def test_mise_task_saves_results_and_minimal_receipt_only_on_success(self):
        config = Path(__file__).resolve().parents[1] / ".mise/config.toml"
        task = tomllib.loads(config.read_text())["tasks"]["study:live"]
        self.assertTrue(task["raw"])
        self.assertEqual(
            task["run"],
            "uv run --locked --offline python -I -m agent_eval.study live tests/study.ndjson "
            "--confirm-provider --resolve-key-ref --save-results",
        )
        result_path = self.home / "outputs/study-live.json"
        receipt_path = self.home / "outputs/study-live-receipt.json"
        argv = [
            "study",
            "live",
            str(FILE),
            "--confirm-provider",
            "--resolve-key-ref",
            "--save-results",
        ]
        with (
            patch.object(study, "REPORT_PATH", result_path),
            patch.object(study, "RECEIPT_PATH", receipt_path),
            patch("sys.argv", argv),
            patch.object(
                study, "live", side_effect=study.LiveStop("synthetic failure")
            ) as live,
            redirect_stderr(io.StringIO()) as errors,
            redirect_stdout(io.StringIO()) as output,
        ):
            with self.assertRaises(SystemExit):
                study.main()
            self.assertIn("synthetic failure", errors.getvalue())
            self.assertFalse(result_path.exists())
            self.assertFalse(receipt_path.exists())
            report = study.study(DATA, study.mock)
            report["credential_source"] = "1password-reference"
            report["credential_reference_sha256"] = study.sha256(
                b"op://example/service/key"
            ).hexdigest()
            live.side_effect = None
            live.return_value = report
            study.main()
            result = json.loads(result_path.read_text())
            receipt = json.loads(receipt_path.read_text())
            self.assertIn("rows", result)
            self.assertEqual(
                set(receipt),
                {
                    "mode",
                    "model",
                    "sha256",
                    "request_sha256",
                    "unique_requests",
                    "credential_source",
                    "credential_reference_sha256",
                    "usage",
                },
            )
            self.assertEqual(receipt["usage"], result["usage"])
            self.assertIn("study-live.json", output.getvalue())
            self.assertNotIn("scores", receipt_path.read_text())
            self.assertNotIn("op://", receipt_path.read_text())
            with self.assertRaises(SystemExit):
                study.main()
            self.assertEqual(live.call_count, 2)
            self.assertEqual(json.loads(result_path.read_text()), result)
