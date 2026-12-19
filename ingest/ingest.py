"""Document ingestion CLI for VoxCite (Design Doc §8)."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import socket
import sys
import urllib.parse
import urllib.request
import uuid

from dotenv import load_dotenv
import psycopg
import requests
import truststore
import yaml

from chunker import (
    ChunkRecord,
    CourseRecord,
    chunk_pages,
    detect_doc_format,
    extract_course_catalogue,
    extract_html_pages,
    extract_pdf_pages,
)
from embeddings import embed_texts

DEFAULT_BUSINESS_ID = "00000000-0000-0000-0000-000000000001"


@dataclass
class DocReport:
    title: str
    url: str
    status: str
    pages: int = 0
    chunks: int = 0
    courses: int = 0
    table_pages: list[int] | None = None
    ocr_pages: list[int] | None = None
    error: str | None = None


def load_env() -> None:
    root_dir = Path(__file__).resolve().parent.parent
    for env_path in (root_dir / ".env.local", root_dir / ".env"):
        if env_path.exists():
            load_dotenv(env_path, override=False)


def format_pgvector(values: list[float]) -> str:
    return "[" + ",".join(f"{v:.8f}" for v in values) + "]"


def fetch_source(url: str) -> tuple[bytes, str | None]:
    resp = requests.get(
        url,
        timeout=30,
        headers={"User-Agent": "VoxCite-Ingestor/1.0 (+academic-helpdesk)"},
    )
    resp.raise_for_status()
    return resp.content, resp.headers.get("Content-Type")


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


def ingest_manifest(
    manifest_path: Path,
    *,
    dry_run: bool = False,
    force: bool = False,
    only_titles: list[str] | None = None,
    dsn: str = "",
    business_id: str = DEFAULT_BUSINESS_ID,
) -> list[DocReport]:
    truststore.inject_into_ssl()
    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8")) or {}
    entries = manifest.get("documents", [])
    if only_titles:
        wanted = {t.strip().lower() for t in only_titles if t.strip()}
        entries = [e for e in entries if str(e["title"]).strip().lower() in wanted]
    reports: list[DocReport] = []

    conn: psycopg.Connection | None = None
    conn_kwargs: dict = {}
    if not dry_run:
        if not dsn:
            raise RuntimeError("DATABASE_URL is required unless --dry-run is set.")
        hostaddr = resolve_hostaddr_if_needed(dsn)
        conn_kwargs = {"hostaddr": hostaddr} if hostaddr else {}
        conn = psycopg.connect(dsn, autocommit=False, **conn_kwargs)

    def _connect() -> psycopg.Connection:
        return psycopg.connect(dsn, autocommit=False, **conn_kwargs)

    try:
        for entry in entries:
            title = str(entry["title"])
            url = str(entry["url"])
            applies_to = entry.get("applies_to")
            academic_year = entry.get("academic_year")
            doc_type = entry.get("type")

            try:
                payload, content_type = fetch_source(url)
                sha256 = hashlib.sha256(payload).hexdigest()
                fmt = detect_doc_format(content_type, payload)

                if not dry_run and conn is None:
                    conn = _connect()
                # force re-embeds even when content is unchanged — required after
                # an embedding-model/pooling switch, where old vectors are invalid.
                if conn is not None and not force:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            select id from documents
                            where official_url = %s and sha256 = %s and status = 'active'
                            """,
                            (url, sha256),
                        )
                        if cur.fetchone() is not None:
                            reports.append(
                                DocReport(title=title, url=url, status="skipped-unchanged")
                            )
                            continue

                if fmt == "pdf":
                    pages = extract_pdf_pages(payload)
                else:
                    html_text = payload.decode("utf-8", errors="replace")
                    pages = extract_html_pages(html_text)

                table_pages = [p.page for p in pages if p.has_table and p.page is not None]
                ocr_pages = [p.page for p in pages if p.needs_ocr and p.page is not None]
                if doc_type in ("regulation", "handbook"):
                    chunks: list[ChunkRecord] = chunk_pages(
                        title, pages, max_tokens=200, overlap_tokens=40
                    )
                else:
                    chunks = chunk_pages(title, pages)

                # Structured course catalogue: curriculum document only.
                courses: list[CourseRecord] = (
                    extract_course_catalogue(pages) if doc_type == "curriculum" else []
                )

                if conn is not None:
                    vectors = embed_texts([c.content for c in chunks]) if chunks else []
                    # Neon suspends idle compute (~5 min) and drops the
                    # connection during long fetch/embed phases; reopen so the
                    # write transaction runs on a live connection.
                    if conn.closed:
                        conn = _connect()
                    doc_id = str(uuid.uuid4())
                    fetched_at = datetime.now(timezone.utc)

                    with conn.cursor() as cur:
                        # Supersede previous active versions and insert new version atomically
                        cur.execute(
                            """
                            update documents
                            set status = 'superseded'
                            where official_url = %s and status = 'active'
                            """,
                            (url,),
                        )
                        cur.execute(
                            """
                            insert into documents (
                              id, business_id, title, official_url, sha256,
                              applies_to, academic_year, doc_type, status, fetched_at
                            )
                            values (%s, %s, %s, %s, %s, %s, %s, %s, 'active', %s)
                            on conflict (official_url, sha256) do update
                              set status = 'active',
                                  title = excluded.title,
                                  applies_to = excluded.applies_to,
                                  academic_year = excluded.academic_year,
                                  doc_type = excluded.doc_type,
                                  fetched_at = excluded.fetched_at
                            returning id
                            """,
                            (
                                doc_id,
                                business_id,
                                title,
                                url,
                                sha256,
                                applies_to,
                                academic_year,
                                doc_type,
                                fetched_at,
                            ),
                        )
                        row = cur.fetchone()
                        active_doc_id = str(row[0]) if row else doc_id
                        cur.execute(
                            "delete from chunks where document_id = %s",
                            (active_doc_id,),
                        )
                        # Catalogue rows are replaced atomically with chunks.
                        # `courses` exists only after migration 012; if it is
                        # missing the whole ingest transaction rolls back, so
                        # apply migrations before re-ingesting (see report).
                        cur.execute(
                            "delete from courses where document_id = %s",
                            (active_doc_id,),
                        )
                        for course in courses:
                            cur.execute(
                                """
                                insert into courses (id, document_id, code, title, credits, ltp, page)
                                values (%s, %s, %s, %s, %s, %s, %s)
                                on conflict (document_id, code, page) do nothing
                                """,
                                (
                                    str(uuid.uuid4()),
                                    active_doc_id,
                                    course.code,
                                    course.title,
                                    course.credits,
                                    course.ltp,
                                    course.page,
                                ),
                            )

                        for chunk, vec in zip(chunks, vectors, strict=True):
                            cur.execute(
                                """
                                insert into chunks (id, document_id, page, heading, content, embedding)
                                values (%s, %s, %s, %s, %s, %s::vector)
                                """,
                                (
                                    str(uuid.uuid4()),
                                    active_doc_id,
                                    chunk.page,
                                    chunk.heading,
                                    chunk.content,
                                    format_pgvector(vec),
                                ),
                            )
                    conn.commit()

                reports.append(
                    DocReport(
                        title=title,
                        url=url,
                        status="dry-run" if dry_run else "ingested",
                        pages=len(pages),
                        chunks=len(chunks),
                        courses=len(courses),
                        table_pages=table_pages,
                        ocr_pages=ocr_pages,
                    )
                )
            except Exception as exc:  # noqa: BLE001
                if conn is not None:
                    try:
                        conn.rollback()
                    except Exception:  # noqa: BLE001 - connection may already be lost
                        pass
                    try:
                        conn.close()
                    except Exception:  # noqa: BLE001
                        pass
                    conn = None
                reports.append(
                    DocReport(
                        title=title,
                        url=url,
                        status="failed",
                        error=str(exc),
                    )
                )
    finally:
        if conn is not None:
            conn.close()

    return reports


def print_report(reports: list[DocReport]) -> None:
    print("\n=== Ingestion Report ===")
    total_pages = 0
    total_chunks = 0
    failures = 0

    for rep in reports:
        total_pages += rep.pages
        total_chunks += rep.chunks
        if rep.status == "failed":
            failures += 1
        print(
            f"- {rep.title} [{rep.status}]: pages={rep.pages}, chunks={rep.chunks}, "
            f"courses={rep.courses}, "
            f"table_pages={rep.table_pages or []}, ocr_flagged={rep.ocr_pages or []}"
        )
        if rep.error:
            print(f"    error: {rep.error}")

    print(
        f"Summary: docs={len(reports)}, total_pages={total_pages}, "
        f"total_chunks={total_chunks}, failures={failures}"
    )


def main() -> int:
    load_env()
    parser = argparse.ArgumentParser(description="Ingest academic documents into pgvector.")
    parser.add_argument(
        "--manifest",
        type=Path,
        default=Path(__file__).resolve().parent / "documents.yaml",
    )
    parser.add_argument("--dry-run", action="store_true", help="Extract and chunk without DB/embeddings")
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-embed and re-insert even when document content is unchanged "
        "(required after switching the embedding model or pooling)",
    )
    parser.add_argument(
        "--only",
        action="append",
        default=None,
        help="Optional document title to ingest (repeatable)",
    )
    args = parser.parse_args()

    dsn = os.getenv("DATABASE_URL", "").strip()
    reports = ingest_manifest(
        args.manifest,
        dry_run=args.dry_run,
        force=args.force,
        only_titles=args.only,
        dsn=dsn,
    )
    print_report(reports)
    return 1 if any(r.status == "failed" for r in reports) else 0


if __name__ == "__main__":
    raise SystemExit(main())
