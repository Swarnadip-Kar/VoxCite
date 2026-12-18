"""Load test: 20 concurrent simulated text chat sessions (Design Doc §14)."""
from __future__ import annotations

import argparse
import asyncio
import json
import time

import aiohttp


async def run_one_session(
    session: aiohttp.ClientSession,
    url: str,
    idx: int,
) -> tuple[int, bool, float, str]:
    t0 = time.perf_counter()
    payload = {
        "messages": [
            {
                "role": "user",
                "content": f"[sim-{idx}] What is the minimum CGPA for BTech?",
            }
        ]
    }
    try:
        async with session.post(url, json=payload) as resp:
            body = await resp.text()
            dt = (time.perf_counter() - t0) * 1000.0
            ok = resp.status == 200 and "event: done" in body
            return idx, ok, dt, f"http={resp.status}"
    except Exception as exc:  # noqa: BLE001
        dt = (time.perf_counter() - t0) * 1000.0
        return idx, False, dt, str(exc)


async def main_async(url: str, concurrency: int) -> int:
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as http:
        t_start = time.perf_counter()
        results = await asyncio.gather(
            *(run_one_session(http, url, i) for i in range(concurrency))
        )
        total_ms = (time.perf_counter() - t_start) * 1000.0

    passed = sum(1 for _, ok, _, _ in results if ok)
    latencies = sorted(dt for _, _, dt, _ in results)
    p50 = latencies[len(latencies) // 2]
    p95 = latencies[min(len(latencies) - 1, int(len(latencies) * 0.95))]
    print(
        json.dumps(
            {
                "concurrency": concurrency,
                "passed": passed,
                "total": len(results),
                "total_wall_ms": round(total_ms, 1),
                "p50_ms": round(p50, 1),
                "p95_ms": round(p95, 1),
            }
        )
    )
    return 0 if passed == concurrency else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Run 20 concurrent simulated text sessions")
    parser.add_argument("--url", default="http://localhost:3000/api/chat")
    parser.add_argument("--concurrency", type=int, default=20)
    args = parser.parse_args()
    return asyncio.run(main_async(args.url, args.concurrency))


if __name__ == "__main__":
    raise SystemExit(main())
