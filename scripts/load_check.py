"""Measure an explicitly selected running API; does not assess answer correctness."""
import argparse
import asyncio
import json
from pathlib import Path
import statistics
import time
import httpx


async def run(args):
    semaphore = asyncio.Semaphore(args.concurrency)
    async with httpx.AsyncClient(base_url=args.base_url, timeout=120) as client:
        state = await client.post('/api/session'); state.raise_for_status()
        mode = state.json()['mode']
        if mode == 'prototype' and not args.allow_prototype:
            raise ValueError('External paid API may be used. Pass --allow-prototype explicitly.')
        async def one(index):
            async with semaphore:
                started = time.monotonic()
                try:
                    response = await client.post('/api/ask', json={'question': args.question})
                    value = response.json()
                    return {'status': response.status_code, 'latency_ms': round((time.monotonic() - started) * 1000),
                        'fallback': value.get('needs_human_fallback'), 'request_id': value.get('request_id')}
                except (httpx.HTTPError, ValueError):
                    return {'status': 0, 'latency_ms': round((time.monotonic() - started) * 1000), 'fallback': None}
        rows = await asyncio.gather(*(one(i) for i in range(args.requests)))
    latencies = sorted(r['latency_ms'] for r in rows if r['status'] == 200)
    report = {'mode': mode, 'concurrency': args.concurrency, 'requests': len(rows),
        'http_successes': sum(r['status'] == 200 for r in rows),
        'fallbacks': sum(r['fallback'] is True for r in rows),
        'answered': sum(r['status'] == 200 and r['fallback'] is False for r in rows),
        'p50_ms': statistics.median(latencies) if latencies else None,
        'p95_ms': latencies[min(len(latencies) - 1, int(.95 * len(latencies)))] if latencies else None,
        'results': rows, 'note': 'Latency is for successful HTTP responses; failures/refusals are listed separately. Not a quality eval.'}
    target = Path(args.output); target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps({k: v for k, v in report.items() if k != 'results'}, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-url', required=True)
    parser.add_argument('--requests', type=int, default=6)
    parser.add_argument('--concurrency', type=int, default=3)
    parser.add_argument('--question', default='Как получить место в общежитии?')
    parser.add_argument('--allow-prototype', action='store_true')
    parser.add_argument('--output', default='.test-artifacts/load-check.json')
    args = parser.parse_args()
    if not 1 <= args.concurrency <= 8 or not 1 <= args.requests <= 100:
        parser.error('Use 1..8 concurrent requests and 1..100 total requests')
    asyncio.run(run(args))
