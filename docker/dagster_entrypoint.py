"""Build a URL-safe Dagster Postgres URL before starting the daemon."""

from __future__ import annotations

import os
import sys
from urllib.parse import quote


def build_dagster_url() -> str:
    explicit = os.getenv("DAGSTER_DATABASE_URL")
    if explicit:
        return explicit
    user = os.getenv("POSTGRES_USER", "news")
    password = os.getenv("POSTGRES_PASSWORD", "")
    host = os.getenv("POSTGRES_HOST", "postgres")
    port = os.getenv("POSTGRES_PORT", "5432")
    return f"postgresql://{quote(user, safe='')}:{quote(password, safe='')}@{host}:{port}/dagster"


def main() -> None:
    os.environ["DAGSTER_DATABASE_URL"] = build_dagster_url()
    if len(sys.argv) < 2:
        raise SystemExit("usage: dagster_entrypoint.py COMMAND [ARG ...]")
    os.execvp(sys.argv[1], sys.argv[1:])  # noqa: S606 - fixed container entrypoint argv


if __name__ == "__main__":
    main()
