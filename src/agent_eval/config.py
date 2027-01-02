"""Credential precondition for explicit live requests."""

import os
import re
import subprocess
import tomllib
from pathlib import Path


def selected_reference(resolve: bool) -> str | None:
    root = os.environ.get("YORORAJI_CONFIG_ROOT")
    if root is None and not resolve:
        return None
    if not resolve or not root or not Path(root).is_absolute():
        raise ValueError

    directory = Path(root).resolve(strict=True)
    path = directory / "agent-eval" / "config.toml"
    checkout = Path(__file__).resolve().parents[2]
    if (
        path.is_relative_to(checkout)
        or path.resolve(strict=True) != path
        or not path.is_file()
    ):
        raise ValueError
    with path.open("rb") as stream:
        data = tomllib.load(stream)
    if data.keys() != {"env"} or not isinstance(data["env"], dict):
        raise ValueError
    env = data["env"]
    if env.keys() != {"TYPESAFE_API_KEY_REF"}:
        raise ValueError
    ref = env["TYPESAFE_API_KEY_REF"]
    if not isinstance(ref, str) or not re.fullmatch(
        r"op://[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+){2,3}", ref
    ):
        raise ValueError
    return ref


def require_api_key(reference: str | None = None) -> str:
    if reference is None:
        key = os.environ.get("TYPESAFE_API_KEY", "")
    else:
        env = os.environ.copy()
        env.pop("TYPESAFE_API_KEY", None)
        key = subprocess.run(
            ["op", "read", "--no-newline", reference],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
        ).stdout.decode("ascii")
    if (
        not key
        or not key.isascii()
        or not key.isprintable()
        or any(c.isspace() for c in key)
    ):
        raise RuntimeError("missing or invalid API key")
    return key
