from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import logging
import os
from typing import Any, Callable
import uuid

import psycopg

from db import open_async_pg
from events import CONSUMER_GROUP, DEAD_STREAM_NAME, EventPublisher, STREAM_NAME
from redis_client import UpstashRedisClient

logger = logging.getLogger("voxcite.agent.consumer")


def _parse_iso(ts: str | None) -> datetime:
    if not ts:
        return datetime.now(timezone.utc)
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return datetime.now(timezone.utc)


def _is_transient_db_error(exc: Exception) -> bool:
    return isinstance(
        exc,
        (
            psycopg.OperationalError,
            psycopg.InterfaceError,
            TimeoutError,
            OSError,
        ),
    )


async def persist_event(conn: psycopg.AsyncConnection[Any], event: dict[str, Any]) -> None:
    """Idempotently persist one event from call-events into Postgres."""
    ev_type = str(event.get("type", ""))
    event_id = str(event["event_id"])
    call_id = str(event["call_id"])
    seq = int(event.get("seq", 0))
    ts = _parse_iso(event.get("timestamp"))
    payload = dict(event.get("payload") or {})

    async with conn.cursor() as cur:
        if ev_type == "call.started":
            agent_version_id = str(
                payload.get("agent_version_id") or "00000000-0000-0000-0000-000000000101"
            )
            channel = str(payload.get("channel") or "voice")
            room_name = payload.get("room_name")
            client_hash = payload.get("client_hash")
            await cur.execute(
                """
                insert into calls (
                  id, agent_version_id, channel, room_name, client_hash, status, started_at
                )
                values (%s, %s, %s, %s, %s, 'active', %s)
                on conflict (id) do nothing
                """,
                (call_id, agent_version_id, channel, room_name, client_hash, ts),
            )
        elif ev_type == "turn.completed":
            speaker = str(payload["speaker"])
            transcript = str(payload["transcript"])
            citations = json.dumps(payload.get("citations")) if payload.get("citations") is not None else None
            latency = json.dumps(payload.get("latency")) if payload.get("latency") is not None else None
            interrupted = bool(payload.get("interrupted", False))
            await cur.execute(
                """
                insert into call_turns (
                  id, call_id, seq, speaker, transcript, citations, latency,
                  interrupted, event_id, created_at
                )
                values (%s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s, %s)
                on conflict (event_id) do nothing
                """,
                (
                    str(uuid.uuid4()),
                    call_id,
                    seq,
                    speaker,
                    transcript,
                    citations,
                    latency,
                    interrupted,
                    event_id,
                    ts,
                ),
            )
        elif ev_type == "call.ended":
            end_reason = payload.get("end_reason") or "completed"
            await cur.execute(
                """
                update calls
                set status = 'ended',
                    ended_at = coalesce(ended_at, %s),
                    end_reason = coalesce(end_reason, %s)
                where id = %s
                """,
                (ts, str(end_reason), call_id),
            )
        elif ev_type == "help.requested":
            help_id = str(payload.get("id") or event_id)
            question = str(payload["question"])
            contact_email = payload.get("contact_email")
            await cur.execute(
                """
                insert into help_requests (id, call_id, question, contact_email, status, created_at)
                values (%s, %s, %s, %s, 'open', %s)
                on conflict (id) do nothing
                """,
                (help_id, call_id, question, contact_email, ts),
            )
        else:
            raise ValueError(f"Unknown event type: {ev_type!r}")


class StreamConsumer:
    """In-process Redis Stream consumer group worker with backoff and DLQ."""

    def __init__(
        self,
        redis_client: UpstashRedisClient,
        publisher: EventPublisher,
        *,
        dsn: str | None = None,
        consumer_id: str | None = None,
        stream_name: str = STREAM_NAME,
        dead_stream_name: str = DEAD_STREAM_NAME,
        group_name: str = CONSUMER_GROUP,
        max_attempts: int = 5,
        conn_factory: Callable[[str], Any] = open_async_pg,
    ) -> None:
        self._redis = redis_client
        self._publisher = publisher
        self._dsn = (dsn if dsn is not None else os.getenv("DATABASE_URL", "")).strip()
        self._consumer_id = consumer_id or f"worker-{uuid.uuid4().hex[:8]}"
        self._stream_name = stream_name
        self._dead_stream_name = dead_stream_name
        self._group_name = group_name
        self._max_attempts = max_attempts
        self._conn_factory = conn_factory

        self._attempts: dict[str, int] = {}
        self._stop_requested = False
        self._task: asyncio.Task[None] | None = None
        self._backoff_seconds = 0.5
        self._reclaimed_once = False

    def start(self) -> asyncio.Task[None]:
        if self._task is None or self._task.done():
            self._stop_requested = False
            self._task = asyncio.create_task(self._run_loop())
        return self._task

    async def drain_and_stop(self, *, timeout_s: float = 10.0) -> None:
        """Flush buffered events, process pending items once, and stop cleanly."""
        self._stop_requested = True
        self._publisher.wake_event.set()
        if self._task is None:
            return
        try:
            await asyncio.wait_for(self._task, timeout=timeout_s)
        except asyncio.TimeoutError:
            logger.warning("Stream consumer did not finish within %.1fs; cancelling", timeout_s)
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def process_once(self) -> int:
        """Run one pass: flush buffer, reclaim stale pending (once), read new, persist & XACK."""
        if not self._redis.is_configured or not self._dsn:
            return 0

        await self._publisher.flush_memory_buffer()
        await self._redis.xgroup_create(self._stream_name, self._group_name, start_id="0")

        entries: list[tuple[str, dict[str, str]]] = []
        if not self._reclaimed_once:
            reclaimed = await self._redis.xautoclaim(
                self._stream_name,
                self._group_name,
                self._consumer_id,
                min_idle_ms=20_000,
                count=20,
            )
            entries.extend(reclaimed)
            self._reclaimed_once = True

        # Drain our own pending entries first (e.g. after transient DB outage or failed attempt)
        pending_entries = await self._redis.xreadgroup(
            self._group_name,
            self._consumer_id,
            self._stream_name,
            count=20,
            last_id="0",
        )
        seen_ids = {eid for eid, _ in entries}
        for eid, fields in pending_entries:
            if eid not in seen_ids:
                entries.append((eid, fields))
                seen_ids.add(eid)

        new_entries = await self._redis.xreadgroup(
            self._group_name,
            self._consumer_id,
            self._stream_name,
            count=20,
            last_id=">",
        )
        for eid, fields in new_entries:
            if eid not in seen_ids:
                entries.append((eid, fields))
                seen_ids.add(eid)
        if not entries:
            return 0

        processed = 0
        async with await self._conn_factory(self._dsn) as conn:
            for entry_id, fields in entries:
                raw_json = fields.get("event")
                try:
                    if not raw_json:
                        raise ValueError("Missing 'event' field in stream entry")
                    event = json.loads(raw_json)
                    await persist_event(conn, event)
                    await self._redis.xack(self._stream_name, self._group_name, entry_id)
                    self._attempts.pop(entry_id, None)
                    processed += 1
                except Exception as exc:  # noqa: BLE001
                    if _is_transient_db_error(exc):
                        # Bubble up so backoff pauses without burning dead-letter retries on DB outage
                        raise
                    attempts = self._attempts.get(entry_id, 0) + 1
                    self._attempts[entry_id] = attempts
                    logger.warning(
                        "Failed processing event %s (attempt %s/%s): %s",
                        entry_id,
                        attempts,
                        self._max_attempts,
                        exc,
                    )
                    if attempts >= self._max_attempts:
                        await self._redis.xadd(
                            self._dead_stream_name,
                            {
                                "original_id": entry_id,
                                "event": raw_json or "",
                                "error": str(exc)[:300],
                            },
                            maxlen=500,
                        )
                        await self._redis.xack(self._stream_name, self._group_name, entry_id)
                        self._attempts.pop(entry_id, None)
        return processed

    async def _run_loop(self) -> None:
        while True:
            try:
                processed = await self.process_once()
                self._backoff_seconds = 0.5
                if processed > 0:
                    continue
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Stream consumer error (retrying in %.1fs): %s",
                    self._backoff_seconds,
                    exc,
                )
                await asyncio.sleep(self._backoff_seconds)
                self._backoff_seconds = min(30.0, self._backoff_seconds * 2.0)
                if self._stop_requested:
                    # Try one final flush if stopping after recovery, otherwise exit cleanly
                    return
                continue

            if self._stop_requested:
                return

            self._publisher.wake_event.clear()
            try:
                await asyncio.wait_for(self._publisher.wake_event.wait(), timeout=5.0)
            except asyncio.TimeoutError:
                pass
