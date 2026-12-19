"""Voice-pipeline end-to-end eval against CampusVoiceAgent + live DB + Groq LLM."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
import sys
import time

from dotenv import load_dotenv
from livekit.agents import llm
import truststore
import yaml

AGENT_DIR = Path(__file__).resolve().parent.parent / "agent"
ROOT_DIR = AGENT_DIR.parent
sys.path.insert(0, str(AGENT_DIR))

for env_path in (AGENT_DIR / ".env.local", AGENT_DIR / ".env", ROOT_DIR / ".env.local", ROOT_DIR / ".env"):
    if env_path.exists():
        load_dotenv(env_path, override=False)

from db import load_active_agent_version  # noqa: E402
from pipeline import GROUNDED_VOICE_INSTRUCTIONS, AgentConfig, CampusVoiceAgent, build_llm  # noqa: E402
from retrieval import parse_citation_markers, strip_citation_markers_for_speech  # noqa: E402


@dataclass
class _DummyUserMsg:
    text_content: str


async def run_voice_turn(
    agent: CampusVoiceAgent,
    voice_llm: llm.LLM,
    base_instructions: str,
    user_text: str,
    prior_turns: list[tuple[str, str]],
) -> tuple[str, list[dict], float]:
    t0 = time.perf_counter()
    ctx = llm.ChatContext()
    ctx.add_message(role="system", content=base_instructions)
    for role, content in prior_turns:
        ctx.add_message(role=role, content=content)
    ctx.add_message(role="user", content=user_text)

    await agent.on_user_turn_completed(ctx, _DummyUserMsg(user_text))  # type: ignore[arg-type]

    parts: list[str] = []
    async for chunk in voice_llm.chat(chat_ctx=ctx):
        if chunk.delta and chunk.delta.content:
            parts.append(chunk.delta.content)

    raw_reply = "".join(parts).strip()
    cleaned, cited = parse_citation_markers(raw_reply, agent.last_turn_sources)
    spoken = strip_citation_markers_for_speech(cleaned)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return spoken, [s.to_client_dict() for s in cited], elapsed_ms


async def main() -> int:
    truststore.inject_into_ssl()
    golden_path = Path(__file__).resolve().parent / "golden.yaml"
    data = yaml.safe_load(golden_path.read_text(encoding="utf-8")) or {}
    by_id = {q["id"]: q for q in data.get("questions", [])}

    # Test the exact failing user transcript scenarios + key golden questions
    cases = [
        ("transcript_leave", "So I want to know the leave policy of IIT Bhilai.", [], ["9", "nine"], "UG Manual", 27),
        ("transcript_puja", "I want to know what is the date for Puja holidays this year.", [], ["20 october 2026", "17 october 2026"], "Academic Calendar 2026-27 Monsoon", 1),
        ("transcript_split_holidays", "dates for holidays this year?", [("user", "So what are the")], ["republic day", "holi", "independence day", "dussehra", "diwali", "christmas"], "Academic Calendar 2026-27 Monsoon", 1),
        ("q01", by_id["q01"]["question"], [], ["4.5"], "UG Manual", 22),
        ("q25", by_id["q25"]["question"], [], ["april 2027", "may 2027"], "Academic Calendar 2026-27 Winter & Summer", 1),
        ("q41", by_id["q41"]["question"], [], ["4.5"], "UG Manual", 22),
        ("q42", by_id["q42"]["question"], [], ["5"], "UG Manual", 15),
        ("q51", by_id["q51"]["question"], [], ["17 october 2026", "17/10/2026"], "Academic Calendar 2026-27 Monsoon", 1),
        ("q52", by_id["q52"]["question"], [], ["mid-semester break", "inter-semester"], None, None),
        ("q56", by_id["q56"]["question"], [], ["republic day", "holi", "independence day", "diwali", "christmas"], "Academic Calendar 2026-27 Winter & Summer", 1),
        ("q57", by_id["q57"]["question"], [], ["26 august 2026"], "Academic Calendar 2026-27 Monsoon", 1),
        # Live regression 19 Dec 2026: model wrote "[UG Manual]" instead of
        # "[S1]" -> correct answer stored unverified, no source card. Covers
        # both layers (prompt compliance + code title-bracket mapping).
        ("title_bracket_awards", "I want to know about the awards given to top performing students in IIT Bhilai.", [], ["medal"], None, None),
    ]

    base_cfg = AgentConfig.from_env()
    active_version = await load_active_agent_version("academic")
    cfg = base_cfg.with_agent_version(active_version)
    instructions = active_version.system_prompt if active_version else GROUNDED_VOICE_INSTRUCTIONS
    voice_llm = build_llm(cfg)

    passed = 0
    for idx, (cid, q, prior, expected_facts, expected_doc, expected_page) in enumerate(cases):
        if idx > 0:
            await asyncio.sleep(3.5)
        agent = CampusVoiceAgent(instructions=instructions, config=cfg)
        spoken, sources, ms = await run_voice_turn(agent, voice_llm, instructions, q, prior)
        low = spoken.lower()
        mode_any = cid in ("transcript_leave", "transcript_puja", "q51", "q52")
        facts_ok = (
            any(f in low for f in expected_facts)
            if mode_any
            else all(f in low for f in expected_facts)
        )
        src_ok = len(sources) > 0 and (
            expected_doc is None
            or any(
                s.get("title") == expected_doc
                and (expected_page is None or s.get("page") == expected_page)
                for s in sources
            )
        )
        title_brackets_ok = "[" not in spoken or not any(
            marker in spoken
            for marker in ("[UG Manual]", "[Students' Handbook]", "[Courses of Study]")
        )
        ok = facts_ok and src_ok and title_brackets_ok
        if ok:
            passed += 1
        print(f"[{'PASS' if ok else 'FAIL'}] {cid} ({ms:.0f}ms): {q}")
        print(f"       spoken={spoken!r}")
        print(f"       sources={[(s.get('title'), s.get('page')) for s in sources]}")

    print(f"\nVoice Eval Summary: {passed}/{len(cases)} passed")
    return 0 if passed == len(cases) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
