# Milestones and dependency graph

```
M1 baseline reproduction
 └─> M2 read path (indexes, keyset cursor, N+1)
      ├─> M3 cache & hot posts (singleflight, TTL jitter, scoped keys)
      └─> M4 write path & capacity (counters, leaderboard, backpressure)
           (M4 also depends on M3)
M5 verifier calibration (depends on M1–M4)
```

Machine-readable DAG: `milestones/DAG.json`. Executable checkpoints:
`checkpoints/m1..m5/verify.sh`. Trace: `milestones/trace.jsonl`
(timestamp, wait_ms, token fields, milestone_id per event).

| Milestone | Input | Output | Checkpoint |
| --- | --- | --- | --- |
| M1 | fixed seed, Zipf generator | reproducible dataset + invariants | `checkpoints/m1/verify.sh` |
| M2 | M1 dataset | bounded-query keyset feed, composite indexes | `checkpoints/m2/verify.sh` |
| M3 | M2 read path | coalesced, viewer-scoped, fresh cache | `checkpoints/m3/verify.sh` |
| M4 | M2+M3 | reconciled counters, incremental leaderboard, shedding | `checkpoints/m4/verify.sh` |
| M5 | M1–M4 | reference/alt pass, nop fails, mutation + control reports | `checkpoints/m5/verify.sh` |

Rollback point for each milestone is the previous checkpoint passing on a
clean copy; solution patches apply only to `workspace/feedsvc/`.
