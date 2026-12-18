from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import logging
from typing import Any
import uuid

from redis_client import UpstashRedisClient

logger = logging.getLogger("voxcite.agent.events")

STREAM_NAME = "call-events"
DEAD_STREAM_NAME = "call-events-dead"
CONSUMER_GROUP = "db-consumers"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class EventPublisher:
    """Publishes session lifecycle and turn events to Redis Streams with in-memory fallback."""

    def __init__(
        self,
        redis_client: UpstashRedisClient | None = None,
        *,
        stream_name: str = STREAM_NAME,
        maxlen: int = 1000,
    ) -> None:
        self._redis = redis_client
        self._stream_name = stream_name
        self._maxlen = maxlen
        self._memory_buffer: list[dict[str, Any]] = []
        self._wake_event = asyncio.Event()

    @property
    def wake_event(self) -> asyncio.Event:
        return self._wake_event

    @property
    def buffered_count(self) -> int:
        return len(self._memory_buffer)

    def build_event(
        self,
        event_type: str,
        *,
        call_id: str,
        seq: int,
        payload: dict[str, Any],
        event_id: str | None = None,
        timestamp: str | None = None,
    ) -> dict[str, Any]:
        return {
            "event_id": event_id or str(uuid.uuid4()),
            "type": event_type,
            "call_id": call_id,
            "seq": seq,
            "timestamp": timestamp or utc_now_iso(),
            "payload": payload,
        }

    async def publish(
        self,
        event_type: str,
        *,
        call_id: str,
        seq: int,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        event = self.build_event(
            event_type,
            call_id=call_id,
            seq=seq,
            payload=payload,
        )

        if self._redis is None or not self._redis.is_configured:
            self._memory_buffer.append(event)
            self._wake_event.set()
            return event

        # Flush any previously buffered events first so ordering is preserved
        if self._memory_buffer:
            await self.flush_memory_buffer()

        try:
            await self._redis.xadd(
                self._stream_name,
                {"event": json.dumps(event)},
                maxlen=self._maxlen,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Redis publish failed, buffering event %s in memory: %s", event["event_id"], exc)
            self._memory_buffer.append(event)

        self._wake_event.set()
        return event

    async def flush_memory_buffer(self) -> int:
        if self._redis is None or not self._redis.is_configured or not self._memory_buffer:
            return 0

        flushed = 0
        remaining: list[dict[str, Any]] = []
        for idx, ev in enumerate(self._memory_buffer):
            try:
                await self._redis.xadd(
                    self._stream_name,
                    {"event": json.dumps(ev)},
                    maxlen=self._maxlen,
                )
                flushed += 1
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed flushing buffered event to Redis: %s", exc)
                remaining = self._memory_buffer[idx:]
                break
        self._memory_buffer = remaining
        if flushed:
            self._wake_event.set()
        return flushed

    def drain_memory_buffer(self) -> list[dict[str, Any]]:
        """Pop all buffered events (used when Redis is down and caller wants direct inspection)."""
        items = list(self._memory_buffer)
        self._memory_buffer.clear()
        return items
