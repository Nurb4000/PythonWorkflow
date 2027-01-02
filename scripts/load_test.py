#!/usr/bin/env python3
"""Small HTTP load test for workflow run throughput and DB pool use.

Usage (against a running API):
    python scripts/load_test.py --base-url http://127.0.0.1:8000 \
        --username admin --password '...' --runs 200 --concurrency 20

The script logs in, creates a 3-step calculation workflow, triggers N runs
concurrently, waits for every run to reach a terminal status, samples
``/health`` for DB pool use, and prints one JSON summary. It uses only the
public API, so it works against any deployment layout (single process or
separate API + worker processes/containers).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import time

import httpx

TERMINAL = {"completed", "failed", "cancelled", "timeout"}
STEPS = [
    {"step_type": "calculation", "definition": {"expression": "data.get('x', 0) + 1"}},
    {"step_type": "calculation", "definition": {"expression": "data.get('x', 0) + 2"}},
    {"step_type": "calculation", "definition": {"expression": "data.get('x', 0) + 3"}},
]


async def _login(client: httpx.AsyncClient, username: str, password: str) -> str:
    # OAuth2 password form login (form-urlencoded, not JSON).
    resp = await client.post(
        "/api/v1/auth/login", data={"username": username, "password": password}
    )
    resp.raise_for_status()
    token = resp.json().get("access_token")
    if not token:
        raise RuntimeError(f"No access_token in login response: {resp.text}")
    return token


async def _pool_sample(client: httpx.AsyncClient) -> dict | None:
    try:
        resp = await client.get("/health")
        if resp.status_code == 200:
            return resp.json().get("components", {}).get("database", {}).get("pool")
    except Exception:  # noqa: BLE001
        pass
    return None


async def run_load(args) -> dict:
    limits = httpx.Limits(max_connections=max(args.concurrency * 2, 20))
    async with httpx.AsyncClient(
        base_url=args.base_url, timeout=60.0, limits=limits
    ) as client:
        token = await _login(client, args.username, args.password)
        headers = {"Authorization": f"Bearer {token}"}

        if args.workflow_id:
            workflow_id = args.workflow_id
        else:
            resp = await client.post(
                "/api/v1/workflows/",
                headers=headers,
                json={"name": f"Load test {int(time.time())}", "steps": STEPS},
            )
            if resp.status_code >= 400:
                raise RuntimeError(f"Workflow create failed {resp.status_code}: {resp.text}")
            workflow_id = resp.json()["id"]

        # Trigger N runs with bounded concurrency.
        sem = asyncio.Semaphore(args.concurrency)
        run_ids: list[int] = []
        trigger_latencies: list[float] = []
        trigger_errors = 0

        async def trigger_one():
            nonlocal trigger_errors
            async with sem:
                t0 = time.perf_counter()
                r = await client.post(
                    f"/api/v1/workflows/{workflow_id}/run",
                    headers=headers,
                    json={},
                )
                trigger_latencies.append(time.perf_counter() - t0)
                if r.status_code < 400:
                    run_ids.append(r.json()["id"])
                else:
                    trigger_errors += 1

        t_trigger_start = time.perf_counter()
        await asyncio.gather(*(trigger_one() for _ in range(args.runs)))
        trigger_seconds = time.perf_counter() - t_trigger_start

        # Wait for all runs to finish, sampling /health pool status.
        t_run_start = time.perf_counter()
        statuses: dict[str, int] = {}
        pool_samples: list[dict] = []
        pending = set(run_ids)
        deadline = time.monotonic() + args.timeout

        async def sample_pool():
            while time.monotonic() < deadline:
                p = await _pool_sample(client)
                if p:
                    pool_samples.append(p)
                await asyncio.sleep(args.pool_interval)

        sampler = asyncio.create_task(sample_pool())
        try:
            while pending and time.monotonic() < deadline:
                resp = await client.get(
                    f"/api/v1/workflows/{workflow_id}/runs/",
                    headers=headers,
                    params={"page": 1, "page_size": 100},
                )
                if resp.status_code == 200:
                    items = resp.json().get("items", [])
                    for item in items:
                        rid = item.get("id")
                        if rid in pending and item.get("status") in TERMINAL:
                            statuses[item["status"]] = statuses.get(item["status"], 0) + 1
                            pending.remove(rid)
                    # Page through if there are more than 100 runs.
                    total = resp.json().get("total", len(items))
                    page = 2
                    while page <= (total + 99) // 100 and pending:
                        r2 = await client.get(
                            f"/api/v1/workflows/{workflow_id}/runs/",
                            headers=headers,
                            params={"page": page, "page_size": 100},
                        )
                        if r2.status_code != 200:
                            break
                        for item in r2.json().get("items", []):
                            rid = item.get("id")
                            if rid in pending and item.get("status") in TERMINAL:
                                statuses[item["status"]] = statuses.get(item["status"], 0) + 1
                                pending.remove(rid)
                        page += 1
                await asyncio.sleep(args.poll_interval)
        finally:
            sampler.cancel()
            try:
                await sampler
            except asyncio.CancelledError:
                pass
        run_seconds = time.perf_counter() - t_run_start
        total_seconds = time.perf_counter() - t_trigger_start

        pool_summary = {}
        if pool_samples:
            pool_summary = {
                "samples": len(pool_samples),
                "max_checked_out": max(p.get("checked_out", 0) for p in pool_samples),
                "max_total": max(p.get("total", 0) for p in pool_samples),
                "pool_size": pool_samples[-1].get("pool_size"),
                "max_overflow": max(p.get("overflow", 0) for p in pool_samples),
            }

        completed = sum(statuses.values())
        return {
            "workflow_id": workflow_id,
            "runs_requested": args.runs,
            "runs_triggered": len(run_ids),
            "trigger_errors": trigger_errors,
            "trigger_seconds": round(trigger_seconds, 3),
            "trigger_rps": round(len(run_ids) / trigger_seconds, 2) if trigger_seconds > 0 else None,
            "trigger_latency_ms": {
                "p50": round(statistics.median(trigger_latencies) * 1000, 1) if trigger_latencies else None,
                "max": round(max(trigger_latencies) * 1000, 1) if trigger_latencies else None,
            },
            "terminal_statuses": statuses,
            "unfinished": len(pending),
            "run_seconds": round(run_seconds, 3),
            "runs_per_second": round(completed / run_seconds, 2) if run_seconds > 0 else None,
            "runs_per_second_including_trigger": round(completed / total_seconds, 2) if total_seconds > 0 else None,
            "db_pool": pool_summary,
            "config": {
                "concurrency": args.concurrency,
                "poll_interval": args.poll_interval,
            },
        }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--username", default="admin")
    parser.add_argument("--password", required=True)
    parser.add_argument("--workflow-id", type=int, default=None)
    parser.add_argument("--runs", type=int, default=100)
    parser.add_argument("--concurrency", type=int, default=10)
    parser.add_argument("--timeout", type=float, default=300.0)
    parser.add_argument("--poll-interval", type=float, default=0.5)
    parser.add_argument("--pool-interval", type=float, default=1.0)
    args = parser.parse_args(argv)
    result = asyncio.run(run_load(args))
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["unfinished"] == 0 and result["trigger_errors"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
