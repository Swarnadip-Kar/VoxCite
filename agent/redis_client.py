from __future__ import annotations

import os
from typing import Any

import aiohttp


class UpstashRedisError(RuntimeError):
    """Raised when Upstash Redis REST returns an HTTP or Redis error."""


class UpstashRedisClient:
    """Minimal async Upstash Redis REST client supporting Streams and Sorted Sets."""

    def __init__(
        self,
        rest_url: str | None = None,
        rest_token: str | None = None,
        *,
        http_session: aiohttp.ClientSession | None = None,
        timeout_seconds: float = 4.0,
    ) -> None:
        self.rest_url = (rest_url or os.getenv("UPSTASH_REDIS_REST_URL", "")).strip().rstrip("/")
        self.rest_token = (rest_token or os.getenv("UPSTASH_REDIS_REST_TOKEN", "")).strip()
        self._external_session = http_session
        self._owned_session: aiohttp.ClientSession | None = None
        self._timeout = aiohttp.ClientTimeout(total=timeout_seconds)

    @property
    def is_configured(self) -> bool:
        return bool(self.rest_url and self.rest_token)

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._external_session is not None and not self._external_session.closed:
            return self._external_session
        if self._owned_session is None or self._owned_session.closed:
            self._owned_session = aiohttp.ClientSession(timeout=self._timeout)
        return self._owned_session

    async def aclose(self) -> None:
        if self._owned_session is not None and not self._owned_session.closed:
            await self._owned_session.close()
            self._owned_session = None

    async def command(self, *args: str | int | float) -> Any:
        if not self.is_configured:
            raise UpstashRedisError("Upstash Redis REST credentials are not configured.")

        session = await self._get_session()
        headers = {
            "Authorization": f"Bearer {self.rest_token}",
            "Content-Type": "application/json",
        }
        async with session.post(self.rest_url, json=list(args), headers=headers) as resp:
            if resp.status >= 400:
                body = await resp.text()
                raise UpstashRedisError(f"Upstash HTTP {resp.status}: {body[:200]}")
            data = await resp.json()
            if isinstance(data, dict) and data.get("error"):
                raise UpstashRedisError(str(data["error"]))
            return data.get("result") if isinstance(data, dict) else data

    async def get(self, key: str) -> str | None:
        res = await self.command("GET", key)
        return str(res) if res is not None else None

    async def set(self, key: str, value: str, *, ex: int | None = None) -> Any:
        if ex is not None:
            return await self.command("SET", key, value, "EX", int(ex))
        return await self.command("SET", key, value)

    async def zadd(self, key: str, score: float, member: str) -> Any:
        return await self.command("ZADD", key, score, member)

    async def zrem(self, key: str, member: str) -> Any:
        return await self.command("ZREM", key, member)

    async def xgroup_create(self, stream: str, group: str, start_id: str = "0") -> None:
        try:
            await self.command("XGROUP", "CREATE", stream, group, start_id, "MKSTREAM")
        except UpstashRedisError as exc:
            if "BUSYGROUP" not in str(exc):
                raise

    async def xadd(
        self,
        stream: str,
        fields: dict[str, str],
        *,
        maxlen: int | None = 1000,
    ) -> str:
        cmd: list[str | int] = ["XADD", stream]
        if maxlen is not None:
            cmd.extend(["MAXLEN", "~", maxlen])
        cmd.append("*")
        for k, v in fields.items():
            cmd.extend([k, v])
        res = await self.command(*cmd)
        return str(res)

    async def xreadgroup(
        self,
        group: str,
        consumer: str,
        stream: str,
        *,
        count: int = 20,
        last_id: str = ">",
    ) -> list[tuple[str, dict[str, str]]]:
        res = await self.command(
            "XREADGROUP",
            "GROUP",
            group,
            consumer,
            "COUNT",
            count,
            "STREAMS",
            stream,
            last_id,
        )
        return _parse_stream_entries(res, single_stream=True)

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
        res = await self.command(
            "XAUTOCLAIM",
            stream,
            group,
            consumer,
            min_idle_ms,
            start_id,
            "COUNT",
            count,
        )
        if not isinstance(res, list) or len(res) < 2:
            return []
        return _parse_entry_list(res[1])

    async def xack(self, stream: str, group: str, entry_id: str) -> Any:
        return await self.command("XACK", stream, group, entry_id)


def _parse_entry_list(raw_entries: Any) -> list[tuple[str, dict[str, str]]]:
    if not isinstance(raw_entries, list):
        return []
    parsed: list[tuple[str, dict[str, str]]] = []
    for item in raw_entries:
        if not isinstance(item, list) or len(item) < 2:
            continue
        entry_id = str(item[0])
        kv_list = item[1]
        fields: dict[str, str] = {}
        if isinstance(kv_list, list):
            for i in range(0, len(kv_list) - 1, 2):
                fields[str(kv_list[i])] = str(kv_list[i + 1])
        parsed.append((entry_id, fields))
    return parsed


def _parse_stream_entries(res: Any, *, single_stream: bool = False) -> list[tuple[str, dict[str, str]]]:
    if not isinstance(res, list) or not res:
        return []
    if single_stream:
        first_stream = res[0]
        if isinstance(first_stream, list) and len(first_stream) >= 2:
            return _parse_entry_list(first_stream[1])
    return []
