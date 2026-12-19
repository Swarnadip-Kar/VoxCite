from __future__ import annotations

import asyncio
from dataclasses import replace
import json
import logging
from pathlib import Path
import time
from typing import Any

from dotenv import load_dotenv
from livekit.agents import AgentServer, JobContext, JobProcess, cli, metrics
from livekit.plugins import silero

from consumer import StreamConsumer
from db import load_active_agent_version
from events import EventPublisher
from pipeline import (
    GROUNDED_VOICE_INSTRUCTIONS,
    AgentConfig,
    CampusVoiceAgent,
    create_agent_session,
    stt_settings_for_choice,
)
from redis_client import UpstashRedisClient


# Load root .env / .env.local or agent-local .env if present (never overrides existing env vars)
_AGENT_DIR = Path(__file__).resolve().parent
_ROOT_DIR = _AGENT_DIR.parent
for _env_file in (
    _AGENT_DIR / ".env.local",
    _AGENT_DIR / ".env",
    _ROOT_DIR / ".env.local",
    _ROOT_DIR / ".env",
):
    if _env_file.exists():
        load_dotenv(_env_file, override=False)

logger = logging.getLogger("voxcite.agent")
base_config = AgentConfig.from_env()

ACTIVE_SESSIONS_KEY = "vox:active_sessions"
DEFAULT_AGENT_VERSION_ID = "00000000-0000-0000-0000-000000000101"


def prewarm(proc: JobProcess) -> None:
    """Preload Silero VAD once per worker process."""
    proc.userdata["vad"] = silero.VAD.load()


server = AgentServer(setup_fnc=prewarm)


def _parse_job_metadata(raw: str | None) -> dict[str, str]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return {str(k): str(v) for k, v in parsed.items()}
    except json.JSONDecodeError:
        logger.warning("Ignoring non-JSON job metadata")
    return {}


@server.rtc_session(agent_name=base_config.agent_name)
async def entrypoint(ctx: JobContext) -> None:
    """Handle one voice session per LiveKit room dispatch."""
    metadata = _parse_job_metadata(ctx.job.metadata)
    call_id = metadata.get("call_id", ctx.job.id)
    slug = metadata.get("slug", "academic")
    client_hash = metadata.get("client_hash")
    ctx.log_context_fields = {
        "room": ctx.room.name,
        "call_id": call_id,
        "slug": slug,
    }

    redis_client = UpstashRedisClient()
    publisher = EventPublisher(redis_client)
    consumer = StreamConsumer(redis_client, publisher)
    consumer.start()

    # Load and pin active agent version for the whole session (§6 step 5)
    active_version = await load_active_agent_version(slug, redis_client=redis_client)
    session_config = base_config.with_agent_version(active_version)

    # Per-user spoken-language choice (web switch) overrides DB/env STT settings.
    lang_settings = stt_settings_for_choice(metadata.get("stt_language"))
    if lang_settings is not None:
        session_config = replace(
            session_config,
            stt_language=lang_settings[0],
            stt_language_hints=lang_settings[1],
            tts_model=lang_settings[2] or session_config.tts_model,
            reply_language=lang_settings[3],
        )
        logger.info(
            "STT language from user choice %r -> language=%s hints=%s tts=%s reply=%s",
            metadata.get("stt_language"),
            lang_settings[0],
            lang_settings[1],
            session_config.tts_model,
            lang_settings[3] or "English",
        )
    agent_version_id = (
        active_version.agent_version_id if active_version else DEFAULT_AGENT_VERSION_ID
    )
    instructions = (
        active_version.system_prompt if active_version else GROUNDED_VOICE_INSTRUCTIONS
    )

    logger.info(
        "Starting voice session",
        extra={
            "call_id": call_id,
            "slug": slug,
            "agent": session_config.agent_name,
            "agent_version_id": agent_version_id,
        },
    )

    seq_num = 0

    def next_seq() -> int:
        nonlocal seq_num
        seq_num += 1
        return seq_num

    agent = CampusVoiceAgent(
        instructions=instructions,
        config=session_config,
        call_id=call_id,
        publisher=publisher,
        seq_counter=next_seq,
    )

    vad_instance = ctx.proc.userdata.get("vad")
    session = create_agent_session(config=session_config, vad_instance=vad_instance)

    closed_event = asyncio.Event()
    end_reason = "completed"
    latest_metrics: dict[str, Any] = {}
    sources_sent_for_turn = False
    pending_publish_tasks: set[asyncio.Task[Any]] = set()

    def _spawn_publish(coro: Any) -> None:
        task = asyncio.create_task(coro)
        pending_publish_tasks.add(task)
        task.add_done_callback(pending_publish_tasks.discard)

    def _publish_sources_packet(raw_text: str, turn_seq: int) -> tuple[str, list[dict[str, Any]], bool]:
        # Record provenance on the agent (cited sources, unverified flag,
        # numbers unsupported by cited sources) so later source questions
        # and turn events read data, not re-parsed guesses.
        supplied = list(agent.last_turn_sources)
        cleaned_text, cited, unverified, unsupported = agent.record_cited_sources(raw_text)
        source_dicts = [s.to_client_dict() for s in cited]
        if supplied or unverified:
            data_payload = json.dumps(
                {
                    "type": "sources",
                    "turn_seq": turn_seq,
                    "sources": source_dicts,
                    "unverified": unverified,
                    "unsupported_numbers": unsupported,
                }
            ).encode("utf-8")
            if ctx.room.isconnected():
                asyncio.create_task(
                    ctx.room.local_participant.publish_data(
                        data_payload,
                        reliable=True,
                        topic="voxcite.sources",
                    )
                )
        return cleaned_text, source_dicts, unverified

    def _on_raw_reply(raw_full: str) -> None:
        nonlocal sources_sent_for_turn
        if agent.last_turn_sources and not sources_sent_for_turn:
            sources_sent_for_turn = True
            _publish_sources_packet(raw_full, seq_num + 1)

    agent._on_raw_reply_cb = _on_raw_reply

    await publisher.publish(
        "call.started",
        call_id=call_id,
        seq=next_seq(),
        payload={
            "agent_version_id": agent_version_id,
            "channel": "voice",
            "room_name": ctx.room.name,
            "client_hash": client_hash,
            "slug": slug,
        },
    )

    @session.on("metrics_collected")
    def _on_metrics_collected(ev) -> None:  # type: ignore[no-untyped-def]
        m = getattr(ev, "metrics", None)
        if isinstance(m, metrics.EOUMetrics):
            latest_metrics["eou_ms"] = round(m.end_of_utterance_delay * 1000.0, 1)
            latest_metrics["stt_delay_ms"] = round(m.transcription_delay * 1000.0, 1)
        elif isinstance(m, metrics.LLMMetrics):
            latest_metrics["llm_ttft_ms"] = round(m.ttft * 1000.0, 1)
            latest_metrics["llm_duration_ms"] = round(m.duration * 1000.0, 1)
        elif isinstance(m, metrics.TTSMetrics):
            latest_metrics["tts_ttfb_ms"] = round(m.ttfb * 1000.0, 1)

    @session.on("user_state_changed")
    def _on_user_state_changed(ev) -> None:  # type: ignore[no-untyped-def]
        nonlocal end_reason
        new_state = getattr(ev, "new_state", None)
        logger.info("User state -> %s", new_state)
        if new_state == "away":
            end_reason = "idle_timeout"
            logger.info("Ending session after idle timeout (%ss)", session_config.idle_timeout_seconds)
            session.shutdown(drain=True)

    @session.on("user_input_transcribed")
    def _on_user_input_transcribed(ev) -> None:  # type: ignore[no-untyped-def]
        if getattr(ev, "is_final", False):
            logger.info("User transcript: %s", getattr(ev, "transcript", ""))

    @session.on("conversation_item_added")
    def _on_conversation_item_added(ev) -> None:  # type: ignore[no-untyped-def]
        nonlocal sources_sent_for_turn
        item = getattr(ev, "item", None)
        role = getattr(item, "role", None)
        if role not in ("user", "assistant"):
            return

        text = (getattr(item, "text_content", "") or "").strip()
        if not text:
            return
        turn_seq = next_seq()
        interrupted = bool(getattr(item, "interrupted", False))

        if role == "user":
            sources_sent_for_turn = False
            _spawn_publish(
                publisher.publish(
                    "turn.completed",
                    call_id=call_id,
                    seq=turn_seq,
                    payload={
                        "speaker": "user",
                        "transcript": text,
                        "interrupted": interrupted,
                    },
                )
            )
            return

        # Assistant turn: use captured raw LLM text (which preserves [S#]) if available
        raw_for_citations = agent.last_raw_reply_text or text
        if not sources_sent_for_turn:
            cleaned_text, source_dicts, unverified = _publish_sources_packet(
                raw_for_citations, turn_seq
            )
        else:
            supplied = list(agent.last_turn_sources)
            cleaned_text, cited, unverified, unsupported = agent.record_cited_sources(
                raw_for_citations
            )
            source_dicts = [s.to_client_dict() for s in cited]
        sources_sent_for_turn = False
        agent.last_raw_reply_text = ""

        turn_latency = dict(latest_metrics)
        if agent.last_retrieval_ms is not None:
            turn_latency["retrieval_ms"] = agent.last_retrieval_ms
        e2e_parts = [
            v
            for k, v in turn_latency.items()
            if k in ("eou_ms", "retrieval_ms", "llm_ttft_ms", "tts_ttfb_ms")
            and isinstance(v, (int, float))
        ]
        if e2e_parts:
            turn_latency["e2e_ms"] = round(sum(e2e_parts), 1)
        latest_metrics.clear()

        _spawn_publish(
            publisher.publish(
                "turn.completed",
                call_id=call_id,
                seq=turn_seq,
                payload={
                    "speaker": "agent",
                    "transcript": cleaned_text,
                    "citations": {
                        "sources": source_dicts,
                        "unverified": unverified,
                        "unsupported_numbers": unsupported,
                    },
                    "latency": turn_latency or None,
                    "interrupted": interrupted,
                },
            )
        )

    @session.on("error")
    def _on_error(ev) -> None:  # type: ignore[no-untyped-def]
        logger.error("Session error: %s", getattr(ev, "error", ev))

    @session.on("close")
    def _on_close(_ev) -> None:  # type: ignore[no-untyped-def]
        closed_event.set()

    async def _enforce_max_duration() -> None:
        nonlocal end_reason
        try:
            await asyncio.wait_for(
                closed_event.wait(),
                timeout=float(session_config.max_session_seconds),
            )
        except asyncio.TimeoutError:
            end_reason = "max_duration"
            logger.info("Ending session at max duration (%ss)", session_config.max_session_seconds)
            session.shutdown(drain=True)

    async def _heartbeat_slot() -> None:
        if not redis_client.is_configured:
            return
        while not closed_event.is_set():
            try:
                expiry = int(time.time()) + 60
                await redis_client.zadd(ACTIVE_SESSIONS_KEY, expiry, call_id)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Redis slot heartbeat failed: %s", exc)
            try:
                await asyncio.wait_for(closed_event.wait(), timeout=20.0)
            except asyncio.TimeoutError:
                pass

    await ctx.connect()
    await session.start(room=ctx.room, agent=agent)

    duration_guard = asyncio.create_task(_enforce_max_duration())
    heartbeat_task = asyncio.create_task(_heartbeat_slot())
    try:
        await closed_event.wait()
    finally:
        duration_guard.cancel()
        heartbeat_task.cancel()
        if pending_publish_tasks:
            await asyncio.gather(*list(pending_publish_tasks), return_exceptions=True)
        await publisher.publish(
            "call.ended",
            call_id=call_id,
            seq=next_seq(),
            payload={"end_reason": end_reason},
        )
        if redis_client.is_configured:
            try:
                await redis_client.zrem(ACTIVE_SESSIONS_KEY, call_id)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Redis slot release failed: %s", exc)
        await consumer.drain_and_stop(timeout_s=8.0)
        await redis_client.aclose()


if __name__ == "__main__":
    cli.run_app(server)
