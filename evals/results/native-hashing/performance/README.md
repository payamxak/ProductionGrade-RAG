# Native load smoke

Measured December 24, 2026 on Windows 11, AMD Ryzen 5 3500U (8 logical CPUs), 6,387,441,664 bytes of exposed RAM, Python 3.12.16, PostgreSQL 16.15, pgvector 0.8.6 and Locust 2.48.0. One API and one worker process ran on the same host with hashing embeddings, the extractive generator and local storage. Locust used two concurrent users and generated unique ~1 KB text uploads; query success required a grounded response. The upload timing ends at HTTP acceptance, before indexing completes.

```sh
uv sync --locked --group perf
uv run --group perf locust -f scripts/locustfile.py --headless --host http://127.0.0.1:18634 --users 2 --spawn-rate 2 --run-time 15s --stop-timeout 3 --csv evals/results/native-hashing/performance/load --only-summary
```

| Route | Requests | Errors | Requests/s | p50 ms | p95 ms | p99 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Query | 27 | 0 | 1.83 | 49 | 74 | 607 |
| Upload | 11 | 0 | 0.75 | 56 | 66 | 66 |
| All, including setup | 52 | 0 | 3.53 | 50 | 240 | 607 |

At one-second sampling intervals over 16 samples, API peak working set was 240,201,728 bytes with 3.78125 CPU seconds consumed; worker peak working set was 93,528,064 bytes with 0.3125 CPU seconds. These exclude PostgreSQL, the load generator and OS caches. [Single-run scoped SQL plans](../retrieval-plans.json) recorded 1.663 ms lexical and 0.861 ms vector execution. Tiny samples, the pre-hardening parser path, one workstation and an offline hash model make these smoke results unsuitable as production capacity or tail-latency estimates.
