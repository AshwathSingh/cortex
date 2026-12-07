"""Start local Uvicorn while retaining injected external-service credentials.

Usage: python -m scripts.run_local --env-file /path/.env -- --port 8000
Wrap this command in infisical run when using Infisical. Values are never printed.
"""
import argparse
import os
from pathlib import Path
import sys

from dotenv import dotenv_values

# Local databases and their encrypted records must use matching local settings.
# External credentials deliberately remain inherited from Infisical/the shell.
LOCAL_KEYS = frozenset({
    "DATABASE_URL", "NEO4J_URI", "NEO4J_USER", "NEO4J_PASSWORD",
    "TOKEN_ENCRYPTION_KEY", "TOKEN_ENCRYPTION_PREVIOUS_KEYS",
    "SECURE_COOKIES", "SESSION_TTL_DAYS",
})


def local_environment(env_file: Path, inherited: dict[str, str]) -> dict[str, str]:
    if not env_file.is_file():
        raise FileNotFoundError("Local configuration file does not exist")
    values = dotenv_values(env_file)
    environment = dict(inherited)
    for key, value in values.items():
        if value is not None and (key in LOCAL_KEYS or key not in environment):
            # A blank local JEV_API_KEY must never disable an injected key.
            environment[key] = value
    return environment


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("uvicorn_args", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    try:
        environment = local_environment(args.env_file, dict(os.environ))
    except (OSError, UnicodeError):
        parser.error("Cannot read the local configuration file")
    forwarded = args.uvicorn_args
    if forwarded[:1] == ["--"]:
        forwarded = forwarded[1:]
    os.execve(sys.executable, [sys.executable, "-m", "uvicorn", "app.main:app", *forwarded], environment)


if __name__ == "__main__":
    main()
