from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import sys
import uuid

from dotenv import load_dotenv
import psycopg
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from consumer import StreamConsumer
from db import open_async_pg
from events import EventPublisher
from pipeline import strip_markers_stream
from redis_client import UpstashRedisClient
from retrieval import SourceItem, parse_citation_markers, strip_citation_markers_for_speech

load_dotenv(Path(__file__).resolve().parent.parent.parent / ".env", override=False)


class InMemoryStreamRedis:
    """In-memory Redis Streams double for unit tests (mirrors UpstashRedisClient API)."""

    def __init__(self) -> None:
        self.is_configured = True
        self.streams: dict[str, list[tuple[str, dict[str, str]]]] = {}
        self.acked: set[str] = set()
        self.pending: dict[str, tuple[str, dict[str, str]]] = {}
        self._seq = 0

    async def xgroup_create(self, stream: str, group: str, start_id: str = "0") -> None:
        self.streams.setdefault(stream, [])

    async def xadd(self, stream: str, fields: dict[str, str], *, maxlen: int | None = 1000) -> str:
        self._seq += 1
        entry_id = f"{self._seq}-0"
        arr = self.streams.setdefault(stream, [])
        arr.append((entry_id, dict(fields)))
        if maxlen is not None and len(arr) > maxlen:
            del arr[: len(arr) - maxlen]
        return entry_id

    async def xreadgroup(
        self, group: str, consumer: str, stream: str, *, count: int = 20, last_id: str = ">"
    ) -> list[tuple[str, dict[str, str]]]:
        items = self.streams.get(stream, [])
        if last_id == "0":
            return [v for k, v in self.pending.items() if k not in self.acked][:count]
        out: list[tuple[str, dict[str, str]]] = []
        for eid, fields in items:
            if eid not in self.acked and eid not in self.pending:
                self.pending[eid] = (eid, fields)
                out.append((eid, fields))
                if len(out) >= count:
                    break
        return out

    async def xautoclaim(
        self,
        stream: str,
        group: str,
        consumer: str,
        *,
        min_idle_ms: int = 30_000,
        start_id: str = "0-0",
        count: int = 20,
    ) -> list[tuple[str, dict[str, str]]]:
        return [v for k, v in self.pending.items() if k not in self.acked][:count]

    async def xack(self, stream: str, group: str, entry_id: str) -> int:
        self.acked.add(entry_id)
        self.pending.pop(entry_id, None)
        return 1


@pytest.mark.asyncio
async def test_strip_markers_stream_handles_split_chunks() -> None:
    async def gen():
        for tok in ["Minimum ", "CGPA ", "is ", "4.5", " [", "\u200b", "S", "1", "]. ", "See ", "【S2】."]:
            yield tok

    chunks = [c async for c in strip_markers_stream(gen())]
    joined = "".join(chunks)
    assert "[S1]" not in joined
    assert "S2" not in joined
    assert "Minimum CGPA is 4.5." in joined or "4.5" in joined


def test_parse_citation_markers_drops_unsupplied() -> None:
    supplied = [
        SourceItem(
            id="S1",
            title="UG Manual",
            page=22,
            url="https://www.iitbhilai.ac.in/index.php?pid=ug_manual#page=22",
            snippet="CGPA >= 4.5",
            content="CGPA >= 4.5",
        )
    ]
    cleaned, cited = parse_citation_markers("Minimum CGPA is 4.5 【\u200bS1】 [S9].", supplied)
    assert cleaned == "Minimum CGPA is 4.5 [S1]."
    assert [s.id for s in cited] == ["S1"]
    assert strip_citation_markers_for_speech(cleaned) == "Minimum CGPA is 4.5."


def test_parse_citation_markers_translated_prefix() -> None:
    # Hindi replies may translate the marker word ("[स्रोत S1]"); it must
    # still parse as S1 and be stripped before speech.
    supplied = [
        SourceItem(
            id="S1",
            title="UG Manual",
            page=22,
            url="https://www.iitbhilai.ac.in/index.php?pid=ug_manual#page=22",
            snippet="Leave rules",
            content="Leave rules",
        )
    ]
    cleaned, cited = parse_citation_markers("छुट्टी का नियम [स्रोत S1] में है।", supplied)
    assert [s.id for s in cited] == ["S1"]
    assert cleaned == "छुट्टी का नियम [S1] में है।"
    assert strip_citation_markers_for_speech("छुट्टी [source S1] नियम।") == "छुट्टी नियम।"


@pytest.mark.asyncio
async def test_dlq_moves_bad_event_after_five_attempts() -> None:
    redis = InMemoryStreamRedis()
    pub = EventPublisher(redis)  # type: ignore[arg-type]
    await redis.xadd("call-events", {"event": "{not-valid-json"})

    class DummyConn:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    async def dummy_factory(_dsn: str):
        return DummyConn()

    consumer = StreamConsumer(
        redis,  # type: ignore[arg-type]
        pub,
        dsn="postgres://unused",
        max_attempts=5,
        conn_factory=dummy_factory,
    )
    for _ in range(5):
        await consumer.process_once()

    assert len(redis.acked) == 1
    dead = redis.streams.get("call-events-dead", [])
    assert len(dead) == 1
    assert dead[0][1]["original_id"] == "1-0"


@pytest.mark.asyncio
async def test_postgres_outage_recovery_integration() -> None:
    """M4 acceptance: simulate Postgres outage mid-session and confirm all turns arrive later."""
    dsn = os.getenv("DATABASE_URL", "").strip()
    if not dsn or not os.getenv("UPSTASH_REDIS_REST_URL"):
        pytest.skip("DATABASE_URL and UPSTASH_REDIS_REST_URL required for integration test")

    redis = UpstashRedisClient()
    test_stream = f"test-call-events-{uuid.uuid4().hex[:8]}"
    test_dead = f"{test_stream}-dead"
    pub = EventPublisher(redis, stream_name=test_stream)

    outage_active = True

    async def flaky_conn_factory(conn_dsn: str):
        if outage_active:
            raise psycopg.OperationalError("simulated Postgres outage")
        return await open_async_pg(conn_dsn)

    consumer = StreamConsumer(
        redis,
        pub,
        dsn=dsn,
        stream_name=test_stream,
        dead_stream_name=test_dead,
        group_name="test-db-consumers",
        conn_factory=flaky_conn_factory,
    )

    call_id = str(uuid.uuid4())
    try:
        # 1. Start call while Postgres is up? No, simulate outage right away and throughout turns
        await pub.publish(
            "call.started",
            call_id=call_id,
            seq=1,
            payload={
                "agent_version_id": "00000000-0000-0000-0000-000000000101",
                "channel": "voice",
                "room_name": f"vox-outage-{call_id[:8]}",
            },
        )
        await pub.publish(
            "turn.completed",
            call_id=call_id,
            seq=2,
            payload={"speaker": "user", "transcript": "What is the minimum CGPA?"},
        )
        await pub.publish(
            "turn.completed",
            call_id=call_id,
            seq=3,
            payload={
                "speaker": "agent",
                "transcript": "Minimum CGPA is 4.5 [S1].",
                "citations": {"sources": [{"id": "S1", "page": 22}], "unverified": False},
                "latency": {"e2e_ms": 620.0},
            },
        )
        await pub.publish(
            "call.ended",
            call_id=call_id,
            seq=4,
            payload={"end_reason": "completed"},
        )

        # Confirm consumer raises transient outage error without dropping events
        with pytest.raises(psycopg.OperationalError):
            await consumer.process_once()

        # 2. Postgres recovers; consumer drains + idempotent replay check
        outage_active = False
        consumer._reclaimed_once = False
        processed = await consumer.process_once()
        assert processed == 4

        # Verify all 4 events persisted cleanly in Neon Postgres
        async with await open_async_pg(dsn) as conn:
            async with conn.cursor() as cur:
                await cur.execute("select status from calls where id = %s", (call_id,))
                call_row = await cur.fetchone()
                assert call_row is not None and call_row[0] == "ended"

                await cur.execute(
                    "select seq, speaker, transcript from call_turns where call_id = %s order by seq",
                    (call_id,),
                )
                turns = await cur.fetchall()
                assert len(turns) == 2
                assert turns[0][1] == "user"
                assert turns[1][1] == "agent"

                # Cleanup test rows
                await cur.execute("delete from calls where id = %s", (call_id,))
    finally:
        try:
            await redis.command("DEL", test_stream, test_dead)
        except Exception:
            pass
        await redis.aclose()
