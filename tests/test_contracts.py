import json
import os
import unittest
from dataclasses import asdict
from itertools import product
from unittest.mock import Mock, patch

from agent_eval.config import require_api_key
from agent_eval.contracts import parse_line


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.row = {
            "source_url": "https://github.com/example/synthetic/pull/1#discussion_r123",
            "review": {
                "review_head": "a" * 40,
                "finding": "Check bounds",
                "previous": ["Check index"],
            },
            "actual": {
                "decision_head": "b" * 40,
                "scope": "out",
                "duplicate": "yes",
                "fixed_after_change": "unknown",
            },
        }

    def test_independent_labels_and_input_isolation(self):
        binary = ("yes", "no", "unknown")
        for scope, duplicate, fixed in product(
            ("in", "out", "unknown"), binary, binary
        ):
            self.row["actual"].update(
                scope=scope, duplicate=duplicate, fixed_after_change=fixed
            )
            verify = Mock(return_value=True)
            example = parse_line(json.dumps(self.row), verify_public=verify)
            verify.assert_called_once_with(example)
            self.assertEqual(asdict(example.actual), self.row["actual"])
            self.assertEqual(
                asdict(example.review),
                dict(self.row["review"], previous=("Check index",)),
            )

    def test_refuse_unverified_private_or_failed_source(self):
        line = json.dumps(self.row)
        for verify in (
            None,
            Mock(return_value=None),
            Mock(return_value=False),
            Mock(return_value="true"),
            Mock(side_effect=OSError("sensitive")),
        ):
            with self.assertRaisesRegex(
                ValueError, "^public source unverified$"
            ) as error:
                parse_line(line, verify_public=verify)
            self.assertIsNone(error.exception.__context__)

    def test_invalid_contract(self):
        for section, key, value in (
            ("actual", "scope", "yes"),
            ("actual", "duplicate", False),
            ("actual", "fixed_after_change", None),
            ("actual", "decision_head", "main"),
            ("review", "previous", [""]),
            ("review", "decision_head", "b" * 40),
            ("review", "actual", {}),
        ):
            with (
                patch.dict(self.row[section], {key: value}),
                self.assertRaises(ValueError),
            ):
                parse_line(json.dumps(self.row), verify_public=Mock(return_value=True))
        line = json.dumps(self.row)
        for invalid in (
            line.replace("github.com", "github.com.invalid"),
            '{"actual": {},' + line[1:],
            "{}",
        ):
            with self.assertRaises(ValueError):
                parse_line(invalid, verify_public=Mock(return_value=True))

    @patch.dict(os.environ, {}, clear=True)
    def test_key_from_environment_only(self):
        for key in (None, "", "  ", "dummy\nheader"):
            if key is not None:
                os.environ["TYPESAFE_API_KEY"] = key
            with self.assertRaisesRegex(RuntimeError, "^missing or invalid API key$"):
                require_api_key()
        os.environ["TYPESAFE_API_KEY"] = "dummy"
        self.assertEqual(require_api_key(), "dummy")
