from __future__ import annotations

import asyncio
import json
import logging
import os
import socket
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

import psycopg

logger = logging.getLogger("voxcite.agent.db")

_HOSTADDR_CACHE: dict[str, str | None] = {}


def _resolve_doh_sync(host: str) -> str | None:
    url = f"https://dns.google/resolve?name={urllib.parse.quote(host)}&type=A"
    req = urllib.request.Request(url, headers={"Accept": "application/dns-json"})
    with urllib.request.urlopen(req, timeout=5) as resp:
        data = json.loads(resp.read())
    for ans in data.get("Answer", []):
        if ans.get("type") == 1 and ans.get("data"):
            return str(ans["data"])
    return None


async def resolve_hostaddr_if_needed(dsn: str) -> str | None:
    """Resolve DB host via DoH only when local OS DNS fails."""
    parsed = urllib.parse.urlparse(dsn)
    host = parsed.hostname
    if not host:
        return None

    if host in _HOSTADDR_CACHE:
        return _HOSTADDR_CACHE[host]

    port = parsed.port or 5432
    try:
        await asyncio.to_thread(socket.getaddrinfo, host, port)
        _HOSTADDR_CACHE[host] = None
        return None
    except socket.gaierror:
        try:
            ip = await asyncio.to_thread(_resolve_doh_sync, host)
            _HOSTADDR_CACHE[host] = ip
            return ip
        except Exception as exc:  # noqa: BLE001
            logger.warning("Fallback DNS lookup failed for %s: %s", host, exc)
            return None


async def open_async_pg(dsn: str, *, connect_timeout: float = 5.0) -> psycopg.AsyncConnection[Any]:
    """Open an async Postgres connection with DNS fallback for local routers."""
    hostaddr = await resolve_hostaddr_if_needed(dsn)
    kwargs: dict[str, Any] = {"connect_timeout": int(connect_timeout)}
    if hostaddr:
        kwargs["hostaddr"] = hostaddr
    return await psycopg.AsyncConnection.connect(dsn, autocommit=True, **kwargs)


@dataclass(frozen=True)
class ActiveAgentVersion:
    agent_version_id: str
    system_prompt: str
    model_config: dict[str, Any]
    tool_config: dict[str, Any]
    retrieval_config: dict[str, Any]


async def load_active_agent_version(
    slug: str,
    *,
    dsn: str | None = None,
    redis_client: Any = None,
) -> ActiveAgentVersion | None:
    """Load the active agent version for a slug (Redis cache -> Postgres)."""
    cache_key = f"vox:agent_cfg:{slug}"
    if redis_client is not None:
        try:
            cached = await redis_client.get(cache_key)
            if cached:
                raw = json.loads(cached)
                return ActiveAgentVersion(
                    agent_version_id=raw["agent_version_id"],
                    system_prompt=raw["system_prompt"],
                    model_config=raw.get("model_config") or {},
                    tool_config=raw.get("tool_config") or {},
                    retrieval_config=raw.get("retrieval_config") or {},
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Redis agent config read failed: %s", exc)

    resolved_dsn = (dsn if dsn is not None else os.getenv("DATABASE_URL", "")).strip()
    if not resolved_dsn:
        return None

    try:
        async with await open_async_pg(resolved_dsn) as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select
                      av.id::text,
                      av.system_prompt,
                      av.model_config,
                      av.tool_config,
                      av.retrieval_config
                    from web_endpoints we
                    join agents a on a.id = we.agent_id
                    join agent_versions av on av.id = a.active_version_id
                    where we.slug = %s
                    limit 1
                    """,
                    (slug,),
                )
                row = await cur.fetchone()
    except Exception as exc:  # noqa: BLE001
        logger.warning("Postgres agent config lookup failed: %s", exc)
        return None

    if row is None:
        return None

    version = ActiveAgentVersion(
        agent_version_id=str(row[0]),
        system_prompt=str(row[1]),
        model_config=dict(row[2] or {}),
        tool_config=dict(row[3] or {}),
        retrieval_config=dict(row[4] or {}),
    )

    if redis_client is not None:
        try:
            await redis_client.set(
                cache_key,
                json.dumps(
                    {
                        "agent_version_id": version.agent_version_id,
                        "system_prompt": version.system_prompt,
                        "model_config": version.model_config,
                        "tool_config": version.tool_config,
                        "retrieval_config": version.retrieval_config,
                    }
                ),
                ex=300,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Redis agent config write failed: %s", exc)

    return version
