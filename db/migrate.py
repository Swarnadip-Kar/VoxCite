"""Apply database migrations, search function, and seed data to DATABASE_URL."""
from __future__ import annotations

import json
import os
import socket
import sys
import urllib.parse
import urllib.request
from pathlib import Path

from dotenv import load_dotenv
import psycopg


def resolve_hostaddr_if_needed(dsn: str) -> str | None:
    """Fallback to DNS-over-HTTPS if the local OS resolver fails on *.neon.tech."""
    parsed = urllib.parse.urlparse(dsn)
    host = parsed.hostname
    if not host:
        return None
    try:
        socket.getaddrinfo(host, parsed.port or 5432)
        return None
    except socket.gaierror:
        url = f"https://dns.google/resolve?name={urllib.parse.quote(host)}&type=A"
        req = urllib.request.Request(url, headers={"Accept": "application/dns-json"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read())
        for ans in data.get("Answer", []):
            if ans.get("type") == 1 and ans.get("data"):
                return str(ans["data"])
        return None


def load_env() -> None:
    root_dir = Path(__file__).resolve().parent.parent
    for env_path in (root_dir / ".env.local", root_dir / ".env"):
        if env_path.exists():
            load_dotenv(env_path, override=False)


def apply_sql_files(dsn: str) -> None:
    db_dir = Path(__file__).resolve().parent
    migrations = sorted((db_dir / "migrations").glob("*.sql"))
    files = [*migrations, db_dir / "search.sql", db_dir / "seed.sql"]

    hostaddr = resolve_hostaddr_if_needed(dsn)
    conn_kwargs = {"hostaddr": hostaddr} if hostaddr else {}
    with psycopg.connect(dsn, autocommit=False, **conn_kwargs) as conn:
        with conn.cursor() as cur:
            for sql_path in files:
                print(f"Applying {sql_path.relative_to(db_dir.parent)}...")
                cur.execute(sql_path.read_text(encoding="utf-8"))
        conn.commit()
    print("Database migration and seed complete.")


def main() -> int:
    load_env()
    dsn = os.getenv("DATABASE_URL", "").strip()
    if not dsn:
        print(
            "ERROR: DATABASE_URL is not set. Add your Neon Postgres connection string to .env.",
            file=sys.stderr,
        )
        return 1
    apply_sql_files(dsn)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
